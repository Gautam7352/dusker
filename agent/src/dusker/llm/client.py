"""OpenAI-compatible client for Ollama (11434) and llama.cpp (8080)."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import httpx

from dusker.config import LLMConfig


class LLMOfflineError(RuntimeError):
    """Raised when the local LLM endpoint is unreachable."""


class LLMModelError(RuntimeError):
    """Raised when the endpoint rejects a model/request (e.g. model not pulled or tools unsupported)."""

    def __init__(self, message: str, status_code: int = 0) -> None:
        super().__init__(message)
        self.status_code = status_code


def is_local_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1")


class LocalLLMClient:
    def __init__(self, cfg: LLMConfig, transport: httpx.BaseTransport | None = None) -> None:
        self.cfg = cfg
        self.transport = transport

    def list_models(self) -> list[str]:
        raw_base = self.cfg.base_url.rstrip("/")
        if is_local_url(raw_base):
            raw_base = raw_base.replace("://localhost:", "://127.0.0.1:")
        url = f"{raw_base}/models"
        trust_env = not is_local_url(url)
        try:
            with httpx.Client(timeout=httpx.Timeout(1.5, connect=0.6), transport=self.transport, trust_env=trust_env) as client:
                resp = client.get(url)
                resp.raise_for_status()
                data = resp.json()
                return [m["id"] for m in data.get("data", []) if isinstance(m, dict) and m.get("id")]
        except Exception:
            return []

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model_override: str | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw_base = self.cfg.base_url.rstrip("/")
        if is_local_url(raw_base):
            raw_base = raw_base.replace("://localhost:", "://127.0.0.1:")
        url = f"{raw_base}/chat/completions"

        payload: dict[str, Any] = {
            "model": model_override or self.cfg.model,
            "messages": messages,
            "temperature": self.cfg.temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if response_format:
            payload["response_format"] = response_format

        if self.cfg.provider.lower() == "ollama":
            payload["options"] = {
                "num_ctx": self.cfg.num_ctx,
                "num_thread": self.cfg.num_thread,
            }

        headers = {
            "Authorization": f"Bearer {self.cfg.api_key}",
            "Content-Type": "application/json",
        }
        trust_env = not is_local_url(url)
        try:
            with httpx.Client(
                timeout=self.cfg.timeout_seconds,
                transport=self.transport,
                trust_env=trust_env,
            ) as client:
                resp = client.post(url, json=payload, headers=headers)
                if resp.status_code >= 400:
                    raise LLMModelError(
                        f"LLM HTTP {resp.status_code} from {url}: {resp.text[:300]}",
                        status_code=resp.status_code,
                    )
                return resp.json()
        except LLMModelError:
            raise
        except httpx.HTTPError as exc:
            raise LLMOfflineError(f"Local LLM endpoint unavailable at {url}: {exc}") from exc
