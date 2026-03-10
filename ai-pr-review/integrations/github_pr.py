"""
github_pr.py
------------
Integration layer for the GitHub REST API.

Provides helpers to:
- Fetch PR metadata (base/head SHAs, changed files).
- Post inline review comments on specific lines.
- Post a top-level PR comment (used for the summary / risk report).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

_API_BASE = "https://api.github.com"


@dataclass
class PRInfo:
    """Metadata about a GitHub Pull Request."""

    owner: str
    repo: str
    pr_number: int
    title: str
    base_sha: str
    head_sha: str
    base_ref: str
    head_ref: str
    diff_url: str
    html_url: str
    state: str
    changed_files: int


class GitHubPRClient:
    """Minimal GitHub REST API client scoped to PR operations."""

    def __init__(self, token: str) -> None:
        self._session = requests.Session()
        self._session.headers.update({
            "Authorization": f"token {token}",
            "Accept": "application/vnd.github.v3+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })

    # ------------------------------------------------------------------
    # Read helpers
    # ------------------------------------------------------------------

    def get_pr_info(self, owner: str, repo: str, pr_number: int) -> PRInfo:
        """Fetch core PR metadata."""
        url = f"{_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}"
        resp = self._session.get(url, timeout=30)
        resp.raise_for_status()
        data = resp.json()

        return PRInfo(
            owner=owner,
            repo=repo,
            pr_number=pr_number,
            title=data["title"],
            base_sha=data["base"]["sha"],
            head_sha=data["head"]["sha"],
            base_ref=data["base"]["ref"],
            head_ref=data["head"]["ref"],
            diff_url=data["diff_url"],
            html_url=data["html_url"],
            state=data["state"],
            changed_files=data.get("changed_files", 0),
        )

    def get_pr_files(self, owner: str, repo: str, pr_number: int) -> List[Dict[str, Any]]:
        """Return the list of files changed in the PR (paginated)."""
        files: List[Dict[str, Any]] = []
        page = 1
        while True:
            url = f"{_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}/files"
            resp = self._session.get(url, params={"per_page": 100, "page": page}, timeout=30)
            resp.raise_for_status()
            batch = resp.json()
            if not batch:
                break
            files.extend(batch)
            page += 1
        return files

    # ------------------------------------------------------------------
    # Write helpers
    # ------------------------------------------------------------------

    def post_review_comment(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        body: str,
        commit_sha: str,
        path: str,
        line: int,
        side: str = "RIGHT",
    ) -> Dict[str, Any]:
        """
        Post an inline review comment on a specific line of a PR diff.

        Uses the single-comment endpoint so each comment appears
        individually on the PR's "Files changed" tab.
        """
        url = f"{_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}/comments"
        payload = {
            "body": body,
            "commit_id": commit_sha,
            "path": path,
            "line": line,
            "side": side,
        }
        resp = self._session.post(url, json=payload, timeout=30)
        if resp.status_code == 422:
            # GitHub returns 422 when the line is not part of the diff —
            # fall back to posting as an issue comment instead.
            logger.warning(
                "Could not post inline on %s:%d (422). Falling back to issue comment.",
                path, line,
            )
            return self.post_issue_comment(
                owner, repo, pr_number,
                body=f"**{path}:{line}**\n\n{body}",
            )
        resp.raise_for_status()
        return resp.json()

    def post_issue_comment(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        body: str,
    ) -> Dict[str, Any]:
        """Post a top-level comment on the PR (visible on the Conversation tab)."""
        url = f"{_API_BASE}/repos/{owner}/{repo}/issues/{pr_number}/comments"
        resp = self._session.post(url, json={"body": body}, timeout=30)
        resp.raise_for_status()
        return resp.json()

    def post_review(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        body: str,
        event: str = "COMMENT",
        comments: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Submit a full pull-request review (batch of inline comments
        plus an overall review body).

        ``event`` is one of: APPROVE, REQUEST_CHANGES, COMMENT.
        """
        url = f"{_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}/reviews"
        payload: Dict[str, Any] = {
            "body": body,
            "event": event,
        }
        if comments:
            payload["comments"] = comments
        resp = self._session.post(url, json=payload, timeout=60)
        resp.raise_for_status()
        return resp.json()


# ------------------------------------------------------------------
# Helper: convert ReviewIssue objects into GitHub review comments
# ------------------------------------------------------------------

def build_review_comments(
    issues: list,
    head_sha: str,
) -> List[Dict[str, Any]]:
    """
    Convert a list of ``ReviewIssue`` objects into the format expected
    by the GitHub ``POST /pulls/{pr}/reviews`` endpoint.
    """
    comments: List[Dict[str, Any]] = []
    for issue in issues:
        severity_badge = {
            "critical": "🔴 CRITICAL",
            "high": "🟠 HIGH",
            "medium": "🟡 MEDIUM",
            "low": "🟢 LOW",
        }.get(issue.severity, issue.severity)

        body_lines = [
            f"**{severity_badge}** — {issue.category}",
            "",
            issue.issue,
            "",
            f"💡 **Suggestion:** {issue.suggestion}",
        ]

        comment: Dict[str, Any] = {
            "path": issue.file,
            "body": "\n".join(body_lines),
        }

        if issue.line and issue.line > 0:
            comment["line"] = issue.line
            comment["side"] = "RIGHT"

        comments.append(comment)

    return comments
