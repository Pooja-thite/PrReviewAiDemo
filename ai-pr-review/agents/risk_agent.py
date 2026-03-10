"""
risk_agent.py
-------------
Agent that performs a risk assessment of a Pull Request by analyzing
the diff and returning a structured risk report.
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

_PROMPT_PATH = os.path.join(os.path.dirname(__file__), "..", "prompts", "risk_prompt.txt")

_MAX_DIFF_CHARS = 12000


@dataclass
class RiskReport:
    """Structured risk assessment for a Pull Request."""

    risk_level: str             # low | medium | high | critical
    risk_factors: List[str]
    affected_areas: List[str]
    suggested_tests: List[str]
    rollback_considerations: str

    @property
    def risk_emoji(self) -> str:
        return {
            "low": "🟢",
            "medium": "🟡",
            "high": "🟠",
            "critical": "🔴",
        }.get(self.risk_level, "⚪")

    def to_markdown(self) -> str:
        lines = [
            f"## {self.risk_emoji} Risk Assessment — {self.risk_level.upper()}",
            "",
            "### Risk Factors",
        ]
        for factor in self.risk_factors:
            lines.append(f"- {factor}")

        lines += ["", "### Affected Areas"]
        for area in self.affected_areas:
            lines.append(f"- {area}")

        lines += ["", "### Suggested Tests"]
        for test in self.suggested_tests:
            lines.append(f"- {test}")

        lines += [
            "",
            "### Rollback Considerations",
            self.rollback_considerations,
        ]
        return "\n".join(lines)


def _load_prompt_template() -> str:
    with open(_PROMPT_PATH, "r", encoding="utf-8") as fh:
        return fh.read()


class RiskAgent:
    """Performs AI-powered risk assessment of a PR."""

    def __init__(self, client: OllamaClient) -> None:
        self.client = client
        self._template = _load_prompt_template()

    def assess(self, file_diffs: List[FileDiff]) -> RiskReport:
        """Analyze all file diffs and return a risk report."""

        combined = "\n\n".join(
            f"--- {fd.file_path} ---\n{fd.patch_text}" for fd in file_diffs
        )

        if len(combined) > _MAX_DIFF_CHARS:
            combined = combined[:_MAX_DIFF_CHARS] + "\n\n... [diff truncated] ..."

        prompt = self._template.replace("{diff}", combined)

        try:
            data = self.client.generate_json(prompt)
        except Exception:
            logger.debug("JSON generation failed for risk, falling back to text")
            raw = self.client.generate(prompt)
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                import re
                match = re.search(r"```(?:json)?\s*\n([\s\S]*?)\n```", raw)
                if match:
                    data = json.loads(match.group(1))
                else:
                    return RiskReport(
                        risk_level="medium",
                        risk_factors=["Could not parse model output"],
                        affected_areas=["Unknown"],
                        suggested_tests=["Run full regression suite"],
                        rollback_considerations=raw[:300],
                    )

        if isinstance(data, str):
            data = json.loads(data)

        return RiskReport(
            risk_level=data.get("risk_level", "medium"),
            risk_factors=data.get("risk_factors", []),
            affected_areas=data.get("affected_areas", []),
            suggested_tests=data.get("suggested_tests", []),
            rollback_considerations=data.get("rollback_considerations", ""),
        )
