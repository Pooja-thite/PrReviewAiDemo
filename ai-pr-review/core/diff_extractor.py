"""
diff_extractor.py
-----------------
Extracts and parses unified diffs from a GitHub Pull Request.

Uses the GitHub API to fetch PR metadata (base/head SHAs) and then
either clones the repo locally or fetches the diff directly via the API,
parsing it into structured FileDiff objects.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
import os
import shutil
from dataclasses import dataclass, field
from typing import List, Optional

import requests


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class HunkLine:
    """A single line inside a diff hunk."""

    line_number: int          # line number in the *new* file (0 if deleted)
    old_line_number: int      # line number in the *old* file (0 if added)
    content: str              # raw text of the line (without +/- prefix)
    change_type: str          # "added", "removed", or "context"


@dataclass
class DiffHunk:
    """One hunk (@@-block) of a unified diff."""

    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: List[HunkLine] = field(default_factory=list)


@dataclass
class FileDiff:
    """Parsed diff for a single file in the PR."""

    file_path: str
    old_path: Optional[str]   # set when file was renamed
    status: str               # added | modified | removed | renamed
    hunks: List[DiffHunk] = field(default_factory=list)

    @property
    def patch_text(self) -> str:
        """Reconstruct the unified-diff text for this file."""
        lines: list[str] = []
        for hunk in self.hunks:
            lines.append(
                f"@@ -{hunk.old_start},{hunk.old_count} "
                f"+{hunk.new_start},{hunk.new_count} @@"
            )
            for hl in hunk.lines:
                prefix = {"added": "+", "removed": "-", "context": " "}[hl.change_type]
                lines.append(f"{prefix}{hl.content}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------

_HUNK_HEADER_RE = re.compile(
    r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@"
)

_DIFF_FILE_HEADER_RE = re.compile(r"^diff --git a/(.*) b/(.*)")


def parse_unified_diff(diff_text: str) -> List[FileDiff]:
    """Parse a full unified-diff string into a list of ``FileDiff`` objects."""

    file_diffs: List[FileDiff] = []
    current_file: Optional[FileDiff] = None
    current_hunk: Optional[DiffHunk] = None
    old_line = 0
    new_line = 0

    for raw_line in diff_text.splitlines():
        # --- detect file boundary ---
        m = _DIFF_FILE_HEADER_RE.match(raw_line)
        if m:
            current_file = FileDiff(
                file_path=m.group(2),
                old_path=m.group(1) if m.group(1) != m.group(2) else None,
                status="modified",
            )
            file_diffs.append(current_file)
            current_hunk = None
            continue

        if current_file is None:
            continue

        # --- file status hints ---
        if raw_line.startswith("new file"):
            current_file.status = "added"
            continue
        if raw_line.startswith("deleted file"):
            current_file.status = "removed"
            continue
        if raw_line.startswith("similarity index") or raw_line.startswith("rename"):
            current_file.status = "renamed"
            continue

        # --- hunk header ---
        hm = _HUNK_HEADER_RE.match(raw_line)
        if hm:
            current_hunk = DiffHunk(
                old_start=int(hm.group(1)),
                old_count=int(hm.group(2) or 1),
                new_start=int(hm.group(3)),
                new_count=int(hm.group(4) or 1),
            )
            current_file.hunks.append(current_hunk)
            old_line = current_hunk.old_start
            new_line = current_hunk.new_start
            continue

        if current_hunk is None:
            continue

        # --- diff content lines ---
        if raw_line.startswith("+"):
            current_hunk.lines.append(
                HunkLine(new_line, 0, raw_line[1:], "added")
            )
            new_line += 1
        elif raw_line.startswith("-"):
            current_hunk.lines.append(
                HunkLine(0, old_line, raw_line[1:], "removed")
            )
            old_line += 1
        elif raw_line.startswith(" "):
            current_hunk.lines.append(
                HunkLine(new_line, old_line, raw_line[1:], "context")
            )
            old_line += 1
            new_line += 1
        # ignore lines like "\ No newline at end of file"

    return file_diffs


# ---------------------------------------------------------------------------
# Diff extraction strategies
# ---------------------------------------------------------------------------

def fetch_pr_diff_via_api(
    owner: str,
    repo: str,
    pr_number: int,
    github_token: str,
) -> str:
    """Fetch the raw unified diff of a PR through the GitHub REST API."""

    url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{pr_number}"
    headers = {
        "Authorization": f"token {github_token}",
        "Accept": "application/vnd.github.v3.diff",
    }
    resp = requests.get(url, headers=headers, timeout=60)
    resp.raise_for_status()
    return resp.text


def fetch_pr_diff_via_git(
    clone_url: str,
    base_sha: str,
    head_sha: str,
    github_token: Optional[str] = None,
) -> str:
    """Clone the repo into a temp dir and run ``git diff base..head``."""

    tmp_dir = tempfile.mkdtemp(prefix="ai_pr_review_")
    try:
        # Inject token into HTTPS URL for private repos
        if github_token and clone_url.startswith("https://"):
            clone_url = clone_url.replace(
                "https://", f"https://x-access-token:{github_token}@"
            )

        subprocess.run(
            ["git", "clone", "--bare", "--filter=blob:none", clone_url, tmp_dir],
            check=True,
            capture_output=True,
            text=True,
        )

        result = subprocess.run(
            ["git", "diff", f"{base_sha}...{head_sha}"],
            cwd=tmp_dir,
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def extract_pr_diff(
    owner: str,
    repo: str,
    pr_number: int,
    github_token: str,
    *,
    use_git_clone: bool = False,
    base_sha: Optional[str] = None,
    head_sha: Optional[str] = None,
) -> List[FileDiff]:
    """
    High-level helper: fetch a PR diff and parse it.

    By default uses the GitHub API.  Pass ``use_git_clone=True`` plus
    ``base_sha`` / ``head_sha`` to use local git instead.
    """

    if use_git_clone:
        if not base_sha or not head_sha:
            raise ValueError("base_sha and head_sha are required for git-clone mode")
        clone_url = f"https://github.com/{owner}/{repo}.git"
        raw_diff = fetch_pr_diff_via_git(clone_url, base_sha, head_sha, github_token)
    else:
        raw_diff = fetch_pr_diff_via_api(owner, repo, pr_number, github_token)

    return parse_unified_diff(raw_diff)
