"""
main.py — AI-Powered Pull Request Review
=========================================

CLI entry point that orchestrates the full PR review pipeline:

1. Fetch PR diff from GitHub
2. Analyze with Reviewer, Summary, and Risk agents (via Ollama)
3. Post review comments and summary back to the GitHub PR

Usage
-----
    python main.py --repo owner/repo --pr 42
    python main.py --repo owner/repo --pr 42 --dry-run
    python main.py --repo owner/repo --pr 42 --model llama3
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import textwrap
from typing import List

# Ensure the package root is on sys.path so relative imports work
# when invoked as `python main.py` from inside the ai-pr-review dir.
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from core.diff_extractor import extract_pr_diff, FileDiff
from core.ollama_client import OllamaClient, OllamaConfig
from agents.reviewer_agent import ReviewerAgent, ReviewIssue
from agents.summary_agent import SummaryAgent
from agents.risk_agent import RiskAgent
from integrations.github_pr import GitHubPRClient, build_review_comments


# ------------------------------------------------------------------
# Logging setup
# ------------------------------------------------------------------

def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
        datefmt="%H:%M:%S",
    )


# ------------------------------------------------------------------
# Pipeline logic
# ------------------------------------------------------------------

def _print_header(text: str) -> None:
    width = min(len(text) + 6, 72)
    print("\n" + "═" * width)
    print(f"   {text}")
    print("═" * width + "\n")


def _print_issues(issues: List[ReviewIssue]) -> None:
    if not issues:
        print("  ✅  No issues found.\n")
        return

    severity_order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    issues_sorted = sorted(issues, key=lambda i: severity_order.get(i.severity, 4))

    for i, issue in enumerate(issues_sorted, 1):
        badge = {
            "critical": "🔴 CRITICAL",
            "high": "🟠 HIGH",
            "medium": "🟡 MEDIUM",
            "low": "🟢 LOW",
        }.get(issue.severity, issue.severity)

        print(f"  {i}. [{badge}] {issue.file}:{issue.line}")
        print(f"     Category : {issue.category}")
        print(f"     Issue    : {issue.issue}")
        print(f"     Fix      : {issue.suggestion}")
        print()


def run_review(
    owner: str,
    repo: str,
    pr_number: int,
    github_token: str,
    ollama_config: OllamaConfig,
    *,
    dry_run: bool = False,
    skip_review: bool = False,
    skip_summary: bool = False,
    skip_risk: bool = False,
) -> dict:
    """
    Execute the full PR review pipeline.

    Returns a result dict with keys: issues, summary, risk.
    """

    # -- 1. Fetch diff -----------------------------------------------
    _print_header("Fetching PR diff")
    file_diffs = extract_pr_diff(owner, repo, pr_number, github_token)
    print(f"  📂  {len(file_diffs)} file(s) changed\n")

    if not file_diffs:
        print("  ⚠️  No diff content found. Nothing to review.")
        return {"issues": [], "summary": None, "risk": None}

    # -- 2. Ollama client --------------------------------------------
    client = OllamaClient(ollama_config)

    if not client.is_available():
        print(
            "  ❌  Cannot reach Ollama at {config.base_url}.\n"
            "     Start it with:  ollama serve\n"
        )
        sys.exit(1)

    print(f"  🤖  Using model: {ollama_config.model}")
    print(f"  🌐  Ollama URL : {ollama_config.base_url}\n")

    result: dict = {"issues": [], "summary": None, "risk": None}

    # -- 3. Code review ----------------------------------------------
    if not skip_review:
        _print_header("Running Code Review Agent")
        reviewer = ReviewerAgent(client)
        issues = reviewer.review_all(file_diffs)
        result["issues"] = issues
        _print_issues(issues)

    # -- 4. PR summary -----------------------------------------------
    if not skip_summary:
        _print_header("Running Summary Agent")
        summary_agent = SummaryAgent(client)
        summary = summary_agent.summarize(file_diffs)
        result["summary"] = summary
        print(summary.to_markdown())
        print()

    # -- 5. Risk assessment ------------------------------------------
    if not skip_risk:
        _print_header("Running Risk Assessment Agent")
        risk_agent = RiskAgent(client)
        risk = risk_agent.assess(file_diffs)
        result["risk"] = risk
        print(risk.to_markdown())
        print()

    # -- 6. Post to GitHub -------------------------------------------
    if dry_run:
        _print_header("DRY RUN — skipping GitHub posting")
        print("  Results printed above. No comments were posted.\n")
    else:
        _print_header("Posting results to GitHub")
        gh = GitHubPRClient(github_token)
        pr_info = gh.get_pr_info(owner, repo, pr_number)

        # 6a. Post inline review comments
        issues = result.get("issues", [])
        if issues:
            review_comments = build_review_comments(issues, pr_info.head_sha)
            body_parts: list[str] = ["## 🤖 AI Code Review"]

            if result.get("risk"):
                body_parts.append(
                    f"\n**Risk Level:** {result['risk'].risk_emoji} "
                    f"{result['risk'].risk_level.upper()}"
                )

            body_parts.append(f"\n*{len(issues)} issue(s) found across "
                              f"{len(file_diffs)} file(s).*")

            try:
                gh.post_review(
                    owner, repo, pr_number,
                    body="\n".join(body_parts),
                    event="COMMENT",
                    comments=review_comments,
                )
                print(f"  ✅  Posted review with {len(review_comments)} inline comment(s)")
            except Exception as exc:
                logging.getLogger(__name__).warning("Batch review failed: %s", exc)
                # Fall back to individual comments
                posted = 0
                for comment in review_comments:
                    try:
                        if "line" in comment:
                            gh.post_review_comment(
                                owner, repo, pr_number,
                                body=comment["body"],
                                commit_sha=pr_info.head_sha,
                                path=comment["path"],
                                line=comment["line"],
                            )
                        else:
                            gh.post_issue_comment(
                                owner, repo, pr_number,
                                body=f"**{comment['path']}**\n\n{comment['body']}",
                            )
                        posted += 1
                    except Exception as inner_exc:
                        logging.getLogger(__name__).warning(
                            "Failed to post comment on %s: %s",
                            comment.get("path"), inner_exc,
                        )
                print(f"  ✅  Posted {posted}/{len(review_comments)} comment(s) individually")
        else:
            print("  ✅  No issues to post.")

        # 6b. Post summary + risk as a top-level comment
        summary_body_parts: list[str] = []

        if result.get("summary"):
            summary_body_parts.append(result["summary"].to_markdown())
        if result.get("risk"):
            summary_body_parts.append(result["risk"].to_markdown())

        if summary_body_parts:
            summary_body_parts.insert(0, "# 🤖 AI PR Review Report\n")
            summary_body_parts.append(
                "\n---\n*Generated by [ai-pr-review](https://github.com) "
                "using Ollama*"
            )
            gh.post_issue_comment(
                owner, repo, pr_number,
                body="\n\n".join(summary_body_parts),
            )
            print("  ✅  Posted summary & risk report as PR comment")

    return result


# ------------------------------------------------------------------
# CLI
# ------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        prog="ai-pr-review",
        description="AI-powered Pull Request review using Ollama (offline).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""\
            examples:
              python main.py --repo owner/repo --pr 42
              python main.py --repo owner/repo --pr 42 --dry-run
              python main.py --repo owner/repo --pr 42 --model llama3
        """),
    )

    # Required
    parser.add_argument(
        "--repo", required=True,
        help="GitHub repository in owner/repo format (e.g. octocat/Hello-World)",
    )
    parser.add_argument(
        "--pr", required=True, type=int,
        help="Pull Request number to review",
    )

    # Optional — Ollama
    parser.add_argument(
        "--model", default="deepseek-coder:6.7b",
        help="Ollama model to use (default: deepseek-coder:6.7b)",
    )
    parser.add_argument(
        "--ollama-url", default="http://localhost:11434",
        help="Ollama server URL (default: http://localhost:11434)",
    )
    parser.add_argument(
        "--temperature", type=float, default=0.2,
        help="LLM sampling temperature (default: 0.2)",
    )

    # Optional — behaviour
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Print results to console without posting to GitHub",
    )
    parser.add_argument(
        "--skip-review", action="store_true",
        help="Skip the code-review agent",
    )
    parser.add_argument(
        "--skip-summary", action="store_true",
        help="Skip the summary agent",
    )
    parser.add_argument(
        "--skip-risk", action="store_true",
        help="Skip the risk-assessment agent",
    )
    parser.add_argument(
        "--output-json", metavar="FILE",
        help="Write raw JSON results to FILE",
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true",
        help="Enable debug logging",
    )

    args = parser.parse_args()

    _setup_logging(args.verbose)

    # Parse owner/repo
    parts = args.repo.split("/")
    if len(parts) != 2:
        parser.error("--repo must be in owner/repo format")
    owner, repo = parts

    # GitHub token
    github_token = os.environ.get("GITHUB_TOKEN", "")
    if not github_token:
        print("❌  GITHUB_TOKEN environment variable is not set.")
        print("   Set it with:  set GITHUB_TOKEN=ghp_your_token_here")
        sys.exit(1)

    # Ollama config
    ollama_config = OllamaConfig(
        base_url=args.ollama_url,
        model=args.model,
        temperature=args.temperature,
    )

    # Run the pipeline
    result = run_review(
        owner, repo, args.pr, github_token, ollama_config,
        dry_run=args.dry_run,
        skip_review=args.skip_review,
        skip_summary=args.skip_summary,
        skip_risk=args.skip_risk,
    )

    # Optionally write JSON output
    if args.output_json:
        serializable = {
            "issues": [
                {
                    "file": i.file,
                    "line": i.line,
                    "issue": i.issue,
                    "severity": i.severity,
                    "category": i.category,
                    "suggestion": i.suggestion,
                }
                for i in result.get("issues", [])
            ],
            "summary": (
                {
                    "overview": result["summary"].overview,
                    "key_changes": result["summary"].key_changes,
                    "impact": result["summary"].impact,
                    "reviewer_notes": result["summary"].reviewer_notes,
                }
                if result.get("summary") else None
            ),
            "risk": (
                {
                    "risk_level": result["risk"].risk_level,
                    "risk_factors": result["risk"].risk_factors,
                    "affected_areas": result["risk"].affected_areas,
                    "suggested_tests": result["risk"].suggested_tests,
                    "rollback_considerations": result["risk"].rollback_considerations,
                }
                if result.get("risk") else None
            ),
        }
        with open(args.output_json, "w", encoding="utf-8") as fh:
            json.dump(serializable, fh, indent=2)
        print(f"\n  📄  JSON results written to {args.output_json}")

    _print_header("Done")


if __name__ == "__main__":
    main()
