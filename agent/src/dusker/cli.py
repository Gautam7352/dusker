"""CLI entrypoint for Dusker Personal Worklog Agent."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from dusker.collector.aggregator import collect_and_log
from dusker.config import find_config_path, load_config
from dusker.llm.loop import run_agent_turn, run_chat_turn
from dusker.resume.builder import build_resume
from dusker.scheduler.checkin import run_checkin, run_talk_session
from dusker.vault.bootstrap import bootstrap_vault
from dusker.vault.db import VaultDB, utc_now_iso
from dusker.vault.indexer import extract_document_text, index_vault
from dusker.web.server import collect_health_payload, serve_dashboard


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dusker", description="Local-first Personal Worklog & Career Agent")
    parser.add_argument("--config", help="Path to config.yaml", default=None)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-vault", help="Initialize ~/Worklog_Vault/ and SQLite FTS5 vault.db")
    sub.add_parser("index", help="Incrementally index vault files into vault.db")
    sub.add_parser("status", help="Show vault, tracking pause state, and talk-mode state")
    sub.add_parser("doctor", help="Run full DX/runtime diagnostics across Python, Go, LLM, AW, and Voice")

    p_collect = sub.add_parser("collect", help="Run ActivityWatch + Git + fallback passive collectors")
    p_collect.add_argument("--force", action="store_true", help="Run even if tracking_paused is true")
    p_collect.add_argument("--persona", default=None)

    p_checkin = sub.add_parser("checkin", help="Run scheduled or manual check-in")
    p_checkin.add_argument("--mode", choices=["morning", "interval", "evening"], required=True)
    p_checkin.add_argument("--persona", default=None)
    p_checkin.add_argument("--no-notify", action="store_true")
    p_checkin.add_argument("--non-interactive", action="store_true")

    p_ask = sub.add_parser("ask", help="Query work history using 3-stage progressive disclosure")
    p_ask.add_argument("query", help="Question about past work, context, or files")
    p_ask.add_argument("--persona", default=None)

    p_chat = sub.add_parser("chat", help="Interactive multi-turn chat grounded in your work vault")
    p_chat.add_argument("--session", default="default")
    p_chat.add_argument("--persona", default=None)

    p_resume = sub.add_parser("resume", help="Build tailored PDF/DOCX/MD resume from worklogs + JD")
    p_resume.add_argument("--jd-file", required=True, help="Path to job description (.txt, .md, .pdf, .docx)")
    p_resume.add_argument("--role", default="", help="Target role title")
    p_resume.add_argument("--persona", default=None)

    p_talk = sub.add_parser("talk", help="Start a Talk-to-Agent session (Sarvam STT/TTS + text fallback)")
    p_talk.add_argument("--persona", default=None)
    p_talk.add_argument("--seconds", type=int, default=10)

    p_pause = sub.add_parser("pause", help="Toggle or set master tracking pause state (5s F9)")
    p_pause.add_argument("--state", choices=["on", "off", "toggle"], default="toggle")

    p_talk_toggle = sub.add_parser("talk-toggle", help="Toggle or set Talk-to-Agent mode (3x F9)")
    p_talk_toggle.add_argument("--state", choices=["on", "off", "toggle"], default="toggle")

    p_dash = sub.add_parser("dashboard", help="Launch minimal local web dashboard")
    p_dash.add_argument("--host", default="127.0.0.1")
    p_dash.add_argument("--port", type=int, default=7860)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = load_config(args.config)

    if args.command == "init-vault":
        print(json.dumps(bootstrap_vault(cfg), indent=2))
        return 0

    db = VaultDB(cfg.vault.db_path)
    db.initialize()

    if args.command == "doctor":
        health = collect_health_payload(cfg, db)
        report = {
            "config_path": str(find_config_path(args.config) or "defaults"),
            "binaries": {
                "uv": shutil.which("uv"),
                "go": shutil.which("go"),
                "git": shutil.which("git"),
                "ollama": shutil.which("ollama"),
            },
            "health": health,
        }
        print(json.dumps(report, indent=2))
        return 0

    if args.command == "index":
        stats = index_vault(cfg.vault.resolved_path, db, cfg.vault.default_persona)
        print(json.dumps(stats, indent=2))
        return 0

    if args.command == "status":
        status = {
            "vault_path": str(cfg.vault.resolved_path),
            "db_path": str(cfg.vault.db_path),
            "tracking_paused": db.get_state("tracking_paused", "false") == "true",
            "talk_mode_enabled": db.get_state("talk_mode_enabled", "false") == "true",
            "last_morning_date": db.get_state("last_morning_date"),
            "last_checkin_at": db.get_state("last_checkin_at"),
            "last_user_update_at": db.get_state("last_user_update_at"),
            "personas": [p["id"] for p in db.list_personas()],
        }
        print(json.dumps(status, indent=2))
        return 0

    if args.command == "collect":
        print(json.dumps(collect_and_log(cfg, db, persona=args.persona, force=args.force), indent=2))
        return 0

    if args.command == "checkin":
        res = run_checkin(
            cfg,
            db,
            mode=args.mode,
            persona=args.persona,
            notify=not args.no_notify,
            non_interactive=args.non_interactive,
        )
        print(json.dumps(res, indent=2))
        return 0

    if args.command == "ask":
        res = run_agent_turn(cfg, db, user_prompt=args.query, persona=args.persona, inject_context=True)
        print(res["answer"])
        return 0

    if args.command == "chat":
        print(f"Dusker Chat (session={args.session}). Type 'exit' to quit.")
        while True:
            try:
                q = input("\nYou> ").strip()
            except EOFError:
                break
            if not q or q.lower() in ("exit", "quit"):
                break
            res = run_chat_turn(cfg, db, user_message=q, session_id=args.session, persona=args.persona)
            print(f"\nDusker> {res['answer']}")
        return 0

    if args.command == "resume":
        jd_path = Path(args.jd_file).expanduser().resolve()
        if not jd_path.is_file():
            print(json.dumps({"ok": False, "error": f"JD file not found: {jd_path}"}))
            return 1
        jd_text, _ = extract_document_text(jd_path)
        res = build_resume(cfg, db, jd_text=jd_text, target_role=args.role, persona=args.persona)
        print(json.dumps({k: v for k, v in res.items() if k not in ("html", "markdown")}, indent=2))
        return 0

    if args.command == "talk":
        print(json.dumps(run_talk_session(cfg, db, persona=args.persona, record_seconds=args.seconds), indent=2))
        return 0

    if args.command == "pause":
        current = db.get_state("tracking_paused", "false") == "true"
        new_val = (not current) if args.state == "toggle" else (args.state == "on")
        db.set_state("tracking_paused", "true" if new_val else "false")
        print(json.dumps({"tracking_paused": new_val, "updated_at": utc_now_iso()}))
        return 0

    if args.command == "talk-toggle":
        current = db.get_state("talk_mode_enabled", "false") == "true"
        new_val = (not current) if args.state == "toggle" else (args.state == "on")
        db.set_state("talk_mode_enabled", "true" if new_val else "false")
        print(json.dumps({"talk_mode_enabled": new_val, "updated_at": utc_now_iso()}))
        return 0

    if args.command == "dashboard":
        serve_dashboard(host=args.host, port=args.port, config_path=args.config)
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
