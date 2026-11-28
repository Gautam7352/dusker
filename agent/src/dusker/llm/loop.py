"""Bounded tool-calling loop with Stage 3 context flushing."""

from __future__ import annotations

from typing import Any

from dusker.config import DuskerConfig
from dusker.llm.client import LLMOfflineError, LocalLLMClient
from dusker.tools.file_tools import read_file_section
from dusker.tools.registry import TOOL_SCHEMAS, ToolExecutor
from dusker.vault.db import VaultDB
from dusker.vault.router import load_persona_prompt


def _format_offline_answer(
    cfg: DuskerConfig,
    db: VaultDB,
    user_prompt: str,
    persona: str,
    exc: Exception,
) -> dict[str, Any]:
    """Stage 2 + Stage 3 local synthesis when the LLM server is offline."""
    import json

    files = db.search_files(query=user_prompt, persona=persona, limit=5)
    facts = db.search_facts(query=user_prompt, persona=persona, active_only=True, limit=5)

    lines = [
        f"Local LLM is currently offline ({cfg.llm.model} at {cfg.llm.base_url}).",
        "Here is the most relevant evidence retrieved directly from your vault:",
        "",
    ]
    sources: list[dict[str, Any]] = []
    if facts:
        lines.append("Matching Facts:")
        for fa in facts:
            lines.append(f"- #{fa['id']}: {fa['fact_text']}")
        lines.append("")

    if files:
        lines.append("Matching Proof-of-Work & Worklog Files:")
        for f in files:
            lines.append(f"- {f['path']} ({f.get('file_type')}, {f.get('doc_date') or 'undated'}): {f['summary']}")
            snippet_data = read_file_section(cfg.vault.resolved_path, f["path"], 1, 15)
            excerpt = ""
            if "content" in snippet_data and snippet_data["content"]:
                excerpt = snippet_data["content"][:500]
            elif "pages" in snippet_data and snippet_data["pages"]:
                excerpt = snippet_data["pages"][0].get("text", "")[:500]
            if excerpt:
                lines.append(f"  Excerpt: {excerpt.replace(chr(10), ' ')[:320]}")
            sources.append({"path": f["path"], "summary": f["summary"], "doc_date": f.get("doc_date")})
    else:
        lines.append("No matching files or facts found for that query yet.")

    return {
        "ok": True,
        "offline": True,
        "answer": "\n".join(lines).strip(),
        "sources": sources,
        "facts": facts,
        "tools_used": ["search_vault(fallback)", "read_file_section(fallback)"],
        "raw_error": str(exc),
    }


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
        return _format_offline_answer(cfg, db, user_prompt, active_persona, exc)
