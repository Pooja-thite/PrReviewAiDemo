"""
summary_agent.py
----------------
Agent that produces a high-level Pull Request summary by sending the
full diff to the Ollama LLM with the summary prompt template.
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

_PROMPT_PATH = os.path.join(os.path.dirname(__file__), "..", "prompts", "summary_prompt.txt")

# Truncate diff to this many characters to fit the model context window
_MAX_DIFF_CHARS = 12000


@dataclass
class PRSummary:
    """Structured Pull Request summary."""

    overview: str
    key_changes: List[str]
    impact: str
    reviewer_notes: str

    def to_markdown(self) -> str:
        lines = [
            "## 📋 PR Summary",
            "",
            self.overview,
            "",
            "### Key Changes",
        ]
        for change in self.key_changes:
            lines.append(f"- {change}")
        lines += [
            "",
            "### Impact",
            self.impact,
            "",
            "### Notes for Reviewers",
            self.reviewer_notes,
        ]
        return "\n".join(lines)


def _load_prompt_template() -> str:
    with open(_PROMPT_PATH, "r", encoding="utf-8") as fh:
        return fh.read()


class SummaryAgent:
    """Generates a PR summary via an Ollama model."""

    def __init__(self, client: OllamaClient) -> None:
        self.client = client
        self._template = _load_prompt_template()

    def summarize(self, file_diffs: List[FileDiff]) -> PRSummary:
        """Generate a summary for the entire PR."""

        # Combine all patches into one block
        combined = "\n\n".join(
            f"--- {fd.file_path} ---\n{fd.patch_text}" for fd in file_diffs
        )

        # Truncate if necessary
        if len(combined) > _MAX_DIFF_CHARS:
            combined = combined[:_MAX_DIFF_CHARS] + "\n\n... [diff truncated] ..."

        prompt = self._template.replace("{diff}", combined)

        try:
            data = self.client.generate_json(prompt)
        except Exception:
            logger.debug("JSON generation failed for summary, falling back to text")
            raw = self.client.generate(prompt)
            # Attempt to extract JSON
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                import re
                match = re.search(r"```(?:json)?\s*\n([\s\S]*?)\n```", raw)
                if match:
                    data = json.loads(match.group(1))
                else:
                    return PRSummary(
                        overview=raw[:500],
                        key_changes=["Could not parse structured summary"],
                        impact="Unknown",
                        reviewer_notes="Review the raw model output above.",
                    )

        if isinstance(data, str):
            data = json.loads(data)

        return PRSummary(
            overview=data.get("overview", ""),
            key_changes=data.get("key_changes", []),
            impact=data.get("impact", ""),
            reviewer_notes=data.get("reviewer_notes", ""),
        )
