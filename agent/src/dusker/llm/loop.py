"""Bounded tool-calling & multi-turn chat loop with Stage 2+3 progressive disclosure."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

from dusker.config import DuskerConfig
from dusker.llm.client import LLMModelError, LLMOfflineError, LocalLLMClient
from dusker.tools.file_tools import read_file_section
from dusker.tools.registry import TOOL_SCHEMAS, ToolExecutor
from dusker.vault.db import VaultDB
from dusker.vault.router import load_persona_prompt


def _gather_stage2_context(
    cfg: DuskerConfig,
    db: VaultDB,
    query: str,
    persona: str,
    max_files: int = 4,
) -> tuple[str, list[dict[str, Any]]]:
    """Retrieve compact Stage 2 summaries, active facts, today's sessions, and bounded Stage 3 excerpts."""
    files = db.search_files(query=query, persona=persona, limit=max_files)
    if not files:
        # Broaden to most recent indexed files in this persona so general questions ("summarize my work") have context
        files = db.search_files(query="", persona=persona, limit=max_files)
    facts = db.search_facts(query=query, persona=persona, active_only=True, limit=6)
    if not facts:
        facts = db.search_facts(query="", persona=persona, active_only=True, limit=5)

    today_str = date.today().isoformat()
    sessions = db.get_work_sessions(today_str, persona=persona)

    ctx_parts: list[str] = []
    sources: list[dict[str, Any]] = []

    if sessions:
        sess_lines = [
            f"- [{s['source']}] {s['app_or_repo']} ({s.get('branch') or 'n/a'}): {s['window_or_commit_summary']}"
            for s in sessions[:8]
        ]
        ctx_parts.append("Today's Observed Activity:\n" + "\n".join(sess_lines))

    if facts:
        ctx_parts.append(
            "Relevant Active Facts:\n" + "\n".join(f"- #{f['id']}: {f['fact_text']}" for f in facts)
        )

    if files:
        file_blocks: list[str] = []
        for f in files:
            snippet_data = read_file_section(cfg.vault.resolved_path, f["path"], 1, 25)
            excerpt = ""
            if snippet_data.get("content"):
                excerpt = snippet_data["content"][:700]
            elif snippet_data.get("pages"):
                excerpt = snippet_data["pages"][0].get("text", "")[:700]
            name = Path(f["path"]).name
            file_blocks.append(
                f"File: {name} (type={f.get('file_type')}, date={f.get('doc_date') or 'undated'})\n"
                f"Summary: {f.get('summary')}\n"
                f"Excerpt:\n{excerpt}"
            )
            sources.append(
                {
                    "name": name,
                    "path": f["path"],
                    "file_type": f.get("file_type"),
                    "doc_date": f.get("doc_date"),
                    "summary": f.get("summary"),
                }
            )
        ctx_parts.append("Retrieved Vault & Proof-of-Work Evidence:\n" + "\n---\n".join(file_blocks))

    return "\n\n".join(ctx_parts).strip(), sources


def _format_offline_answer(
    cfg: DuskerConfig,
    db: VaultDB,
    user_prompt: str,
    persona: str,
    reason: str,
) -> dict[str, Any]:
    """Stage 2 + Stage 3 local synthesis when the LLM server is offline or model unavailable."""
    _, sources = _gather_stage2_context(cfg, db, user_prompt, persona, max_files=5)
    facts = db.search_facts(query=user_prompt, persona=persona, active_only=True, limit=5)

    lines = [
        f"Local LLM unavailable ({reason}). Showing grounded evidence retrieved directly from your vault:",
        "",
    ]
    if facts:
        lines.append("Matching Facts:")
        for fa in facts:
            lines.append(f"- #{fa['id']}: {fa['fact_text']}")
        lines.append("")

    if sources:
        lines.append("Matching Proof-of-Work & Worklog Files:")
        for src in sources:
            lines.append(
                f"- {src['path']} ({src.get('file_type')}, {src.get('doc_date') or 'undated'}): {src['summary']}"
            )
            snippet_data = read_file_section(cfg.vault.resolved_path, src["path"], 1, 15)
            excerpt = ""
            if snippet_data.get("content"):
                excerpt = snippet_data["content"][:500]
            elif snippet_data.get("pages"):
                excerpt = snippet_data["pages"][0].get("text", "")[:500]
            if excerpt:
                lines.append(f"  Excerpt: {excerpt.replace(chr(10), ' ')[:320]}")
    else:
        lines.append("No matching files or facts found for that query yet.")

    return {
        "ok": True,
        "offline": True,
        "answer": "\n".join(lines).strip(),
        "sources": sources,
        "facts": facts,
        "tools_used": ["search_vault(fallback)", "read_file_section(fallback)"],
    }


def is_compact_model(model_name: str) -> bool:
    """Detect ultra-compact <=2B models where pre-injected context outperforms 6-tool schemas."""
    low = model_name.lower()
    return any(tag in low for tag in (":1b", ":0.5b", ":1.5b", ":2b", "-1b", "-1.5b", "-2b"))


def run_agent_turn(
    cfg: DuskerConfig,
    db: VaultDB,
    user_prompt: str,
    persona: str | None = None,
    client: LocalLLMClient | None = None,
    executor: ToolExecutor | None = None,
    history: list[dict[str, Any]] | None = None,
    inject_context: bool = False,
    max_steps: int = 6,
) -> dict[str, Any]:
    """Run a single bounded turn (Stage 1 persona -> Stage 2 search -> Stage 3 slice -> flush)."""
    active_persona = persona or cfg.vault.default_persona
    persona_prompt = load_persona_prompt(cfg, active_persona)

    system_msg = (
        f"{persona_prompt}\n\n"
        "Progressive Disclosure Policy:\n"
        "1. Ground every answer strictly in retrieved vault files, work sessions, and facts.\n"
        "2. Use `search_vault` / `inspect_file_outline` / `read_file_section` if additional details are needed.\n"
        "3. Cite specific filenames or dates when referencing proof-of-work documents."
    )

    messages: list[dict[str, Any]] = [{"role": "system", "content": system_msg}]
    if history:
        for h in history[-8:]:
            if h.get("role") in ("user", "assistant") and h.get("content"):
                messages.append({"role": h["role"], "content": h["content"]})

    sources: list[dict[str, Any]] = []
    if inject_context:
        context_block, sources = _gather_stage2_context(cfg, db, user_prompt, active_persona)
        if context_block:
            messages.append(
                {
                    "role": "user",
                    "content": f"Vault Evidence Context:\n{context_block}\n\nUser Question: {user_prompt}",
                }
            )
        else:
            messages.append({"role": "user", "content": user_prompt})
    else:
        messages.append({"role": "user", "content": user_prompt})

    llm = client or LocalLLMClient(cfg.llm)
    tools = executor or ToolExecutor(cfg, db)
    tool_trace: list[str] = []
    seen_calls: set[tuple[str, str]] = set()
    compact = is_compact_model(cfg.llm.model)

    try:
        # For <=2B models when context is already pre-injected, skip heavy tool schemas for fast, reliable replies
        use_tools = not (inject_context and compact)
        if inject_context and compact:
            tool_trace.append("stage2_context_direct")
        for step in range(max_steps):
            allow_tools_this_step = use_tools and (step < max_steps - 1)
            try:
                data = llm.chat(messages, tools=TOOL_SCHEMAS if allow_tools_this_step else None)
            except LLMModelError as mod_err:
                if allow_tools_this_step and mod_err.status_code == 400:
                    # Compact models/templates that don't support tool schemas: retry with injected context
                    use_tools = False
                    if not inject_context:
                        ctx_block, sources = _gather_stage2_context(cfg, db, user_prompt, active_persona)
                        if ctx_block:
                            messages[-1] = {
                                "role": "user",
                                "content": f"Vault Evidence Context:\n{ctx_block}\n\nUser Question: {user_prompt}",
                            }
                    continue
                raise

            choice = data["choices"][0]["message"]
            tool_calls = choice.get("tool_calls") or []
            if not tool_calls:
                answer = (choice.get("content") or "").strip()
                messages.clear()
                return {
                    "ok": True,
                    "offline": False,
                    "model_used": cfg.llm.model,
                    "answer": answer,
                    "sources": sources,
                    "tools_used": tool_trace,
                }

            messages.append(choice)
            repeated = False
            for tc in tool_calls:
                fn_name = tc["function"]["name"]
                fn_args = tc["function"].get("arguments", "{}")
                sig = (fn_name, str(fn_args))
                if sig in seen_calls:
                    repeated = True
                seen_calls.add(sig)
                tool_trace.append(fn_name)
                result_str = tools.execute(fn_name, fn_args)
                if fn_name == "search_vault":
                    try:
                        parsed = json.loads(result_str)
                        for f in parsed.get("files", []):
                            sources.append(
                                {
                                    "name": Path(f["path"]).name,
                                    "path": f["path"],
                                    "file_type": f.get("file_type"),
                                    "doc_date": f.get("doc_date"),
                                    "summary": f.get("summary"),
                                }
                            )
                    except Exception:
                        pass
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.get("id", fn_name),
                        "name": fn_name,
                        "content": result_str,
                    }
                )
            if repeated:
                # Force final synthesis instead of repeating identical tool calls
                use_tools = False
        return {
            "ok": False,
            "offline": False,
            "answer": "Reached maximum tool-call steps without a final response.",
            "sources": sources,
            "tools_used": tool_trace,
        }
    except (LLMOfflineError, LLMModelError) as exc:
        return _format_offline_answer(cfg, db, user_prompt, active_persona, str(exc))


def run_chat_turn(
    cfg: DuskerConfig,
    db: VaultDB,
    user_message: str,
    session_id: str = "default",
    persona: str | None = None,
    client: LocalLLMClient | None = None,
) -> dict[str, Any]:
    """Multi-turn conversational chat grounded in worklogs, facts, and proof-of-work docs."""
    active_persona = persona or cfg.vault.default_persona
    history = db.get_chat_messages(session_id=session_id, limit=8)
    result = run_agent_turn(
        cfg,
        db,
        user_prompt=user_message,
        persona=active_persona,
        client=client,
        history=history,
        inject_context=True,
    )
    db.add_chat_message(session_id=session_id, persona=active_persona, role="user", content=user_message)
    db.add_chat_message(
        session_id=session_id,
        persona=active_persona,
        role="assistant",
        content=result["answer"],
        sources_json=json.dumps(result.get("sources", []), ensure_ascii=False),
        tools_json=json.dumps(result.get("tools_used", []), ensure_ascii=False),
        offline=bool(result.get("offline", False)),
    )
    return result
