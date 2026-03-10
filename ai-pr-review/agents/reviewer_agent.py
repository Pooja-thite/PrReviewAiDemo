"""
reviewer_agent.py
-----------------
Agent that analyzes individual file diffs for bugs, security issues,
performance problems, missing validations, and code quality concerns.

Sends each file's diff to the Ollama LLM with the review prompt and
parses the structured JSON response.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from typing import List, Optional

from core.diff_extractor import FileDiff
from core.ollama_client import OllamaClient

logger = logging.getLogger(__name__)

# Max characters per chunk sent to the model (conservative to fit context)
_MAX_CHUNK_CHARS = 6000

# Path to the review prompt template
_PROMPT_PATH = os.path.join(os.path.dirname(__file__), "..", "prompts", "review_prompt.txt")


@dataclass
class ReviewIssue:
    """A single issue found during code review."""

    file: str
    line: int
    issue: str
    severity: str          # critical | high | medium | low
    category: str          # bug | security | performance | validation | quality
    suggestion: str


def _load_prompt_template() -> str:
    with open(_PROMPT_PATH, "r", encoding="utf-8") as fh:
        return fh.read()


def _chunk_diff(patch: str, max_chars: int = _MAX_CHUNK_CHARS) -> List[str]:
    """Split a large patch into smaller chunks on hunk boundaries."""
    if len(patch) <= max_chars:
        return [patch]

    chunks: List[str] = []
    current: List[str] = []
    current_len = 0

    for line in patch.splitlines(keepends=True):
        if line.startswith("@@") and current_len > 0 and current_len + len(line) > max_chars:
            chunks.append("".join(current))
            current = []
            current_len = 0
        current.append(line)
        current_len += len(line)

    if current:
        chunks.append("".join(current))

    return chunks


def _parse_issues(raw: str | dict | list, fallback_file: str) -> List[ReviewIssue]:
    """Parse the LLM response into ReviewIssue objects."""
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            # Try to extract JSON from markdown fences
            import re
            match = re.search(r"```(?:json)?\s*\n([\s\S]*?)\n```", raw)
            if match:
                data = json.loads(match.group(1))
            else:
                logger.warning("Could not parse reviewer JSON for %s", fallback_file)
                return []
    else:
        data = raw

    if isinstance(data, dict):
        # Model might wrap the array in an object
        data = data.get("issues", data.get("results", [data]))

    issues: List[ReviewIssue] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        try:
            issues.append(ReviewIssue(
                file=item.get("file", fallback_file),
                line=int(item.get("line", 0)),
                issue=item.get("issue", ""),
                severity=item.get("severity", "medium"),
                category=item.get("category", "quality"),
                suggestion=item.get("suggestion", ""),
            ))
        except (ValueError, TypeError) as exc:
            logger.debug("Skipping malformed issue entry: %s (%s)", item, exc)

    return issues


class ReviewerAgent:
    """Runs per-file code review via an Ollama model."""

    def __init__(self, client: OllamaClient) -> None:
        self.client = client
        self._template = _load_prompt_template()

    def review_file(self, file_diff: FileDiff) -> List[ReviewIssue]:
        """Analyze a single file diff and return found issues."""
        patch = file_diff.patch_text
        if not patch.strip():
            return []

        all_issues: List[ReviewIssue] = []

        for chunk in _chunk_diff(patch):
            prompt = self._template.replace("{diff}", chunk)

            try:
                result = self.client.generate_json(prompt)
            except Exception:
                # Fall back to plain-text generation if JSON mode fails
                logger.debug("JSON generation failed, falling back to text mode")
                raw = self.client.generate(prompt)
                result = raw

            all_issues.extend(_parse_issues(result, file_diff.file_path))

        return all_issues

    def review_all(self, file_diffs: List[FileDiff]) -> List[ReviewIssue]:
        """Analyze every file diff and return aggregated issues."""
        all_issues: List[ReviewIssue] = []

        for fd in file_diffs:
            logger.info("Reviewing %s …", fd.file_path)
            issues = self.review_file(fd)
            all_issues.extend(issues)
            logger.info("  → %d issue(s) found", len(issues))

        return all_issues
