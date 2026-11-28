"""OpenAI-compatible client for Ollama (11434) and llama.cpp (8080)."""

from __future__ import annotations

from typing import Any

import httpx

from dusker.config import LLMConfig


class LLMOfflineError(RuntimeError):
    """Raised when the local LLM endpoint is unreachable."""


class LocalLLMClient:
    def __init__(self, cfg: LLMConfig, transport: httpx.BaseTransport | None = None) -> None:
        self.cfg = cfg
        self.transport = transport

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.cfg.base_url.rstrip('/')}/chat/completions"
        payload: dict[str, Any] = {
            "model": self.cfg.model,
            "messages": messages,
            "temperature": self.cfg.temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        # Pass explicit ctx/thread constraints for Ollama / llama.cpp
        if self.cfg.provider.lower() == "ollama":
            payload["options"] = {
                "num_ctx": self.cfg.num_ctx,
                "num_thread": self.cfg.num_thread,
            }

        headers = {
            "Authorization": f"Bearer {self.cfg.api_key}",
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(timeout=self.cfg.timeout_seconds, transport=self.transport) as client:
                resp = client.post(url, json=payload, headers=headers)
                resp.raise_for_status()
                return resp.json()
        except httpx.HTTPError as exc:
            raise LLMOfflineError(f"Local LLM endpoint unavailable at {url}: {exc}") from exc
