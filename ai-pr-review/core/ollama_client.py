"""
ollama_client.py
----------------
Thin wrapper around the Ollama REST API for local LLM inference.

Sends prompts to a locally running Ollama server and returns the
model's text response.  Designed to work fully offline once the
model has been pulled.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Optional

import requests

logger = logging.getLogger(__name__)


@dataclass
class OllamaConfig:
    """Configuration for the Ollama client."""

    base_url: str = "http://localhost:11434"
    model: str = "deepseek-coder:6.7b"
    temperature: float = 0.2
    timeout: int = 300           # seconds
    max_tokens: int = 4096
    top_p: float = 0.9
    repeat_penalty: float = 1.1


class OllamaClient:
    """Client that talks to a local Ollama instance."""

    def __init__(self, config: Optional[OllamaConfig] = None) -> None:
        self.config = config or OllamaConfig()

    # ------------------------------------------------------------------
    # Health check
    # ------------------------------------------------------------------

    def is_available(self) -> bool:
        """Return ``True`` if the Ollama server is reachable."""
        try:
            resp = requests.get(
                f"{self.config.base_url}/api/tags",
                timeout=5,
            )
            return resp.status_code == 200
        except requests.ConnectionError:
            return False

    def list_models(self) -> list[str]:
        """Return the names of locally available models."""
        resp = requests.get(
            f"{self.config.base_url}/api/tags",
            timeout=10,
        )
        resp.raise_for_status()
        return [m["name"] for m in resp.json().get("models", [])]

    # ------------------------------------------------------------------
    # Generation
    # ------------------------------------------------------------------

    def generate(
        self,
        prompt: str,
        *,
        system_prompt: Optional[str] = None,
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        raw_json: bool = False,
    ) -> str:
        """
        Send a prompt to Ollama and return the generated text.

        Parameters
        ----------
        prompt : str
            The user-facing prompt (may include the diff, question, etc.).
        system_prompt : str, optional
            A system-level instruction prepended to the conversation.
        model : str, optional
            Override the default model for this call.
        temperature : float, optional
            Override the default temperature.
        max_tokens : int, optional
            Override the default max token count.
        raw_json : bool
            When ``True``, ask Ollama to return raw JSON (``format: "json"``).

        Returns
        -------
        str
            The model's text response.
        """

        payload: dict = {
            "model": model or self.config.model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": temperature if temperature is not None else self.config.temperature,
                "num_predict": max_tokens or self.config.max_tokens,
                "top_p": self.config.top_p,
                "repeat_penalty": self.config.repeat_penalty,
            },
        }

        if system_prompt:
            payload["system"] = system_prompt

        if raw_json:
            payload["format"] = "json"

        url = f"{self.config.base_url}/api/generate"
        logger.debug("POST %s  model=%s  prompt_len=%d", url, payload["model"], len(prompt))

        try:
            resp = requests.post(url, json=payload, timeout=self.config.timeout)
            resp.raise_for_status()
        except requests.ConnectionError as exc:
            raise RuntimeError(
                f"Cannot reach Ollama at {self.config.base_url}. "
                "Is the server running?  Start it with: ollama serve"
            ) from exc
        except requests.HTTPError as exc:
            raise RuntimeError(
                f"Ollama returned HTTP {resp.status_code}: {resp.text}"
            ) from exc

        data = resp.json()
        response_text: str = data.get("response", "")

        logger.debug(
            "Response received  model=%s  eval_count=%s  total_duration=%s",
            data.get("model"),
            data.get("eval_count"),
            data.get("total_duration"),
        )

        return response_text.strip()

    def generate_json(
        self,
        prompt: str,
        *,
        system_prompt: Optional[str] = None,
        model: Optional[str] = None,
    ) -> dict | list:
        """
        Convenience wrapper: generate text and parse it as JSON.

        Falls back to extracting the first JSON block from the response
        if the model wraps output in markdown fences.
        """

        raw = self.generate(
            prompt,
            system_prompt=system_prompt,
            model=model,
            raw_json=True,
        )

        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass

        # Attempt to extract JSON from markdown code fences
        import re
        match = re.search(r"```(?:json)?\s*\n([\s\S]*?)\n```", raw)
        if match:
            return json.loads(match.group(1))

        raise ValueError(f"Could not parse JSON from model response:\n{raw[:500]}")
