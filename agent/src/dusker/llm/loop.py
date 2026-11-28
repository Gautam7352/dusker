"""Bounded tool-calling loop with Stage 3 context flushing."""

from __future__ import annotations

from typing import Any

from dusker.config import DuskerConfig
from dusker.llm.client import LLMOfflineError, LocalLLMClient
from dusker.tools.registry import TOOL_SCHEMAS, ToolExecutor
from dusker.vault.db import VaultDB
from dusker.vault.router import load_persona_prompt


def run_agent_turn(
    cfg: DuskerConfig,
    db: VaultDB,
    user_prompt: str,
    persona: str | None = None,
    client: LocalLLMClient | None = None,
    executor: ToolExecutor | None = None,
    max_steps: int = 6,
) -> dict[str, Any]:
    """Run a single bounded turn (Stage 1 persona -> Stage 2 search -> Stage 3 slice -> flush)."""
    active_persona = persona or cfg.vault.default_persona
    persona_prompt = load_persona_prompt(cfg, active_persona)

    system_msg = (
        f"{persona_prompt}\n\n"
        "Progressive Disclosure Policy:\n"
        "1. Use `search_vault` first to locate relevant daily logs or facts.\n"
        "2. Use `inspect_file_outline` and `read_file_section` only on targeted lines.\n"
        "3. Answer concisely and factually using only observed evidence."
    )

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_msg},
        {"role": "user", "content": user_prompt},
    ]

    llm = client or LocalLLMClient(cfg.llm)
    tools = executor or ToolExecutor(cfg, db)
    tool_trace: list[str] = []

    try:
        for _ in range(max_steps):
            data = llm.chat(messages, tools=TOOL_SCHEMAS)
            choice = data["choices"][0]["message"]
            tool_calls = choice.get("tool_calls") or []
            if not tool_calls:
                answer = (choice.get("content") or "").strip()
                # Flush heavy tool outputs from transient messages before returning
                messages.clear()
                return {"ok": True, "offline": False, "answer": answer, "tools_used": tool_trace}

            messages.append(choice)
            for tc in tool_calls:
                fn_name = tc["function"]["name"]
                fn_args = tc["function"].get("arguments", "{}")
                tool_trace.append(fn_name)
                result_str = tools.execute(fn_name, fn_args)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.get("id", fn_name),
                        "name": fn_name,
                        "content": result_str,
                    }
                )
        return {
            "ok": False,
            "offline": False,
            "answer": "Reached maximum tool-call steps without a final response.",
            "tools_used": tool_trace,
        }
    except LLMOfflineError as exc:
        # Graceful offline fallback using Stage 2 FTS5 search directly
        fallback = tools.execute("search_vault", {"query": user_prompt, "persona": active_persona, "limit": 5})
        return {
            "ok": True,
            "offline": True,
            "answer": (
                f"[Local LLM offline: {exc}]\n"
                f"Direct vault search results:\n{fallback}"
            ),
            "tools_used": ["search_vault(fallback)"],
        }
