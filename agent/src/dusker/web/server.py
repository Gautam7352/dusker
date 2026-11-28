"""Minimal, zero-bloat stdlib HTTP dashboard server for Dusker."""

from __future__ import annotations

import base64
import json
import mimetypes
import platform
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import psutil

from dusker.collector.aggregator import collect_and_log
from dusker.config import DuskerConfig, find_config_path, load_config, save_config
from dusker.llm.client import is_local_url
from dusker.llm.loop import run_agent_turn, run_chat_turn
from dusker.resume.builder import (
    CandidateProfile,
    build_resume,
    load_resume_profile,
    save_resume_profile,
)
from dusker.scheduler.notify import send_priority_notification
from dusker.tools.vault_tools import search_vault_tool, upsert_fact_tool
from dusker.vault.db import VaultDB, utc_now_iso
from dusker.vault.indexer import extract_doc_date, extract_document_text, index_vault, sha256_file, summarize_text
from dusker.vault.markdown import daily_log_path, parse_daily_log, read_unfinished_planned, update_daily_log_section


INDEX_HTML_PATH = Path(__file__).parent / "index.html"
RESUME_MIME = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".md": "text/markdown; charset=utf-8",
    ".html": "text/html; charset=utf-8",
}


def _is_daemon_running() -> bool:
    for proc in psutil.process_iter(["name"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if name in ("duskerd", "duskerd.exe"):
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def _probe_llm(cfg: DuskerConfig) -> dict[str, Any]:
    raw_base = cfg.llm.base_url.rstrip("/")
    local = is_local_url(raw_base)
    base = raw_base.replace("://localhost:", "://127.0.0.1:") if local else raw_base
    models_url = f"{base}/models"
    try:
        with httpx.Client(timeout=httpx.Timeout(1.0, connect=0.5), trust_env=not local) as client:
            r = client.get(models_url)
            r.raise_for_status()
            data = r.json()
            ids = [m.get("id") for m in data.get("data", []) if isinstance(m, dict) and m.get("id")]
            return {
                "online": True,
                "provider": cfg.llm.provider,
                "model": cfg.llm.model,
                "resume_model": cfg.llm.resume_model,
                "model_available": cfg.llm.model in ids,
                "resume_model_available": bool(cfg.llm.resume_model and cfg.llm.resume_model in ids),
                "available_models": ids[:20],
            }
    except Exception as exc:
        return {
            "online": False,
            "provider": cfg.llm.provider,
            "model": cfg.llm.model,
            "resume_model": cfg.llm.resume_model,
            "model_available": False,
            "resume_model_available": False,
            "available_models": [],
            "error": str(exc),
        }


def _probe_activitywatch(cfg: DuskerConfig) -> dict[str, Any]:
    url = f"{cfg.collector.activitywatch_url.rstrip('/').replace('://localhost:', '://127.0.0.1:')}/info"
    try:
        with httpx.Client(timeout=httpx.Timeout(0.8, connect=0.4), trust_env=False) as client:
            r = client.get(url)
            r.raise_for_status()
            return {"online": True, "url": cfg.collector.activitywatch_url, "info": r.json()}
    except Exception as exc:
        return {"online": False, "url": cfg.collector.activitywatch_url, "error": str(exc)}


def collect_health_payload(cfg: DuskerConfig, db: VaultDB) -> dict[str, Any]:
    vm = psutil.virtual_memory()
    db_file = cfg.vault.db_path
    db_size_kb = round(db_file.stat().st_size / 1024.0, 1) if db_file.exists() else 0.0
    today = date.today().isoformat()
    inbox_prefix = str(cfg.vault.inbox_dir.resolve())

    with ThreadPoolExecutor(max_workers=3) as pool:
        f_daemon = pool.submit(_is_daemon_running)
        f_llm = pool.submit(_probe_llm, cfg)
        f_aw = pool.submit(_probe_activitywatch, cfg)
        daemon_running = f_daemon.result()
        llm_status = f_llm.result()
        aw_status = f_aw.result()

    with db.connect() as conn:
        files_count = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        inbox_count = conn.execute("SELECT COUNT(*) FROM files WHERE path LIKE ?", (f"{inbox_prefix}%",)).fetchone()[0]
        facts_count = conn.execute("SELECT COUNT(*) FROM facts WHERE is_active = 1").fetchone()[0]
        sessions_today = conn.execute(
            "SELECT COUNT(*) FROM work_sessions WHERE session_date = ?", (today,)
        ).fetchone()[0]

    return {
        "timestamp": utc_now_iso(),
        "daemon_running": daemon_running,
        "llm": llm_status,
        "activitywatch": aw_status,
        "sarvam_voice": {
            "provider": cfg.voice.provider,
            "key_configured": bool(cfg.voice.get_api_key()),
            "api_key_env": cfg.voice.api_key_env,
            "stt_model": cfg.voice.stt_model,
            "tts_model": cfg.voice.tts_model,
            "language_code": cfg.voice.language_code,
        },
        "vault": {
            "path": str(cfg.vault.resolved_path),
            "db_size_kb": db_size_kb,
            "files_count": files_count,
            "inbox_count": inbox_count,
            "active_facts": facts_count,
            "sessions_today": sessions_today,
        },
        "state": {
            "tracking_paused": db.get_state("tracking_paused", "false") == "true",
            "talk_mode_enabled": db.get_state("talk_mode_enabled", "false") == "true",
            "last_morning_date": db.get_state("last_morning_date"),
            "last_checkin_at": db.get_state("last_checkin_at"),
            "last_user_update_at": db.get_state("last_user_update_at"),
        },
        "setup": {
            "has_watched_repos": len(cfg.collector.watched_repos) > 0,
            "llm_ready": llm_status["online"] and llm_status["model_available"],
            "voice_ready": bool(cfg.voice.get_api_key()),
            "daemon_running": daemon_running,
        },
        "system": {
            "os": platform.system(),
            "memory_total_gb": round(vm.total / (1024**3), 2),
            "memory_available_gb": round(vm.available / (1024**3), 2),
            "memory_percent": vm.percent,
        },
    }


def make_handler(config_path: Path | None) -> type[BaseHTTPRequestHandler]:
    class DashboardHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _safe_send_bytes(self, content: bytes, content_type: str, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(content)))
                if extra_headers:
                    for k, v in extra_headers.items():
                        self.send_header(k, v)
                self.end_headers()
                self.wfile.write(content)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return

        def _send_json(self, payload: Any, status: int = 200) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._safe_send_bytes(raw, "application/json; charset=utf-8", status=status)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def _ctx(self) -> tuple[DuskerConfig, VaultDB]:
            cfg = load_config(config_path)
            db = VaultDB(cfg.vault.db_path)
            db.initialize()
            return cfg, db

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/" or path == "/index.html":
                self._safe_send_bytes(INDEX_HTML_PATH.read_bytes(), "text/html; charset=utf-8", status=HTTPStatus.OK)
                return

            cfg, db = self._ctx()

            if path == "/api/health":
                self._send_json(collect_health_payload(cfg, db))
                return

            if path == "/api/settings":
                resolved_cfg_path = find_config_path(config_path)
                self._send_json(
                    {
                        "config_path": str(resolved_cfg_path) if resolved_cfg_path else None,
                        "settings": cfg.model_dump(mode="json"),
                    }
                )
                return

            if path == "/api/overview":
                qs = urllib.parse.parse_qs(parsed.query)
                query = qs.get("q", [""])[0].strip()
                persona = qs.get("persona", [cfg.vault.default_persona])[0]
                today_str = date.today().isoformat()
                log_file = daily_log_path(cfg.vault.daily_logs_dir, today_str)
                sections = parse_daily_log(log_file.read_text(encoding="utf-8")) if log_file.exists() else {}
                sessions = db.get_work_sessions(today_str, persona=persona)
                facts = db.search_facts("", persona=persona, active_only=True, limit=25)
                unfinished = read_unfinished_planned(cfg.vault.daily_logs_dir)
                search_res = search_vault_tool(db, query=query, persona=persona, limit=10) if query else None
                self._send_json(
                    {
                        "today": today_str,
                        "persona": persona,
                        "sections": sections,
                        "unfinished_yesterday": unfinished,
                        "work_sessions": sessions,
                        "facts": facts,
                        "search": search_res,
                    }
                )
                return

            if path == "/api/inbox":
                inbox_prefix = str(cfg.vault.inbox_dir.resolve())
                with db.connect() as conn:
                    rows = conn.execute(
                        """
                        SELECT id, path, persona, doc_date, file_type, summary, tags, updated_at
                        FROM files
                        WHERE path LIKE ?
                        ORDER BY updated_at DESC, id DESC
                        LIMIT 100
                        """,
                        (f"{inbox_prefix}%",),
                    ).fetchall()
                items = [{**dict(r), "name": Path(r["path"]).name} for r in rows]
                self._send_json({"inbox_dir": inbox_prefix, "files": items})
                return

            if path == "/api/chat":
                qs = urllib.parse.parse_qs(parsed.query)
                session_id = qs.get("session_id", ["default"])[0]
                msgs = db.get_chat_messages(session_id=session_id, limit=50)
                for m in msgs:
                    try:
                        m["sources"] = json.loads(m.pop("sources_json", "[]"))
                    except Exception:
                        m["sources"] = []
                    try:
                        m["tools_used"] = json.loads(m.pop("tools_json", "[]"))
                    except Exception:
                        m["tools_used"] = []
                self._send_json({"session_id": session_id, "messages": msgs})
                return

            if path == "/api/resume/profile":
                self._send_json({"profile": load_resume_profile(db).model_dump()})
                return

            if path == "/api/resume/list":
                resumes_dir = cfg.vault.resolved_path / "resumes"
                items = []
                if resumes_dir.is_dir():
                    for f in sorted(resumes_dir.iterdir(), key=lambda p: -p.stat().st_mtime):
                        if f.is_file():
                            items.append({"name": f.name, "ext": f.suffix.lstrip("."), "size_bytes": f.stat().st_size})
                self._send_json({"resumes_dir": str(resumes_dir), "files": items[:40]})
                return

            if path == "/api/resume/download":
                qs = urllib.parse.parse_qs(parsed.query)
                raw_file = qs.get("file", [""])[0].strip()
                safe_name = Path(raw_file).name
                resumes_dir = (cfg.vault.resolved_path / "resumes").resolve()
                target = (resumes_dir / safe_name).resolve()
                if not safe_name or not target.is_file() or target.parent != resumes_dir:
                    self._send_json({"error": "Resume file not found"}, status=404)
                    return
                ctype = RESUME_MIME.get(target.suffix.lower()) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
                self._safe_send_bytes(
                    target.read_bytes(),
                    ctype,
                    status=200,
                    extra_headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
                )
                return

            self._send_json({"error": "Not found"}, status=404)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            cfg, db = self._ctx()

            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json({"error": f"Invalid JSON: {exc}"}, status=400)
                return

            if path == "/api/chat":
                message = str(body.get("message") or "").strip()
                if not message:
                    self._send_json({"ok": False, "error": "Empty message"}, status=400)
                    return
                session_id = str(body.get("session_id") or "default").strip() or "default"
                persona = str(body.get("persona") or cfg.vault.default_persona)
                res = run_chat_turn(cfg, db, user_message=message, session_id=session_id, persona=persona)
                self._send_json(res)
                return

            if path == "/api/chat/clear":
                session_id = str(body.get("session_id") or "default").strip() or "default"
                deleted = db.clear_chat_messages(session_id=session_id)
                self._send_json({"ok": True, "deleted": deleted})
                return

            if path == "/api/resume/profile":
                try:
                    prof = CandidateProfile.model_validate(body)
                    save_resume_profile(db, prof)
                    self._send_json({"ok": True, "profile": prof.model_dump()})
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, status=400)
                return

            if path == "/api/resume/generate":
                jd_text = str(body.get("jd_text") or "").strip()
                if not jd_text:
                    self._send_json({"ok": False, "error": "Job description text is required"}, status=400)
                    return
                target_role = str(body.get("target_role") or "").strip()
                persona = str(body.get("persona") or cfg.vault.default_persona)
                prof = None
                if isinstance(body.get("profile"), dict):
                    prof = CandidateProfile.model_validate(body["profile"])
                res = build_resume(
                    cfg=cfg,
                    db=db,
                    jd_text=jd_text,
                    target_role=target_role,
                    profile=prof,
                    persona=persona,
                )
                self._send_json(res)
                return

            if path == "/api/inbox/upload":
                try:
                    raw_name = str(body.get("filename") or "").strip()
                    b64 = str(body.get("content_base64") or "").strip()
                    if not raw_name or not b64:
                        self._send_json({"ok": False, "error": "filename and content_base64 are required"}, status=400)
                        return

                    safe_name = re.sub(r"[^A-Za-z0-9._\- ]+", "_", Path(raw_name).name).strip(" .") or "upload.bin"
                    payload_bytes = base64.b64decode(b64, validate=True)
                    if len(payload_bytes) > 25 * 1024 * 1024:
                        self._send_json({"ok": False, "error": "File exceeds 25 MB limit"}, status=413)
                        return

                    persona = str(body.get("persona") or cfg.vault.default_persona)
                    today_str = str(body.get("doc_date") or date.today().isoformat())
                    target_dir = cfg.vault.inbox_dir / today_str
                    target_dir.mkdir(parents=True, exist_ok=True)
                    dest = target_dir / safe_name
                    stem, suffix = dest.stem, dest.suffix
                    counter = 1
                    while dest.exists():
                        dest = target_dir / f"{stem}_{counter}{suffix}"
                        counter += 1

                    dest.write_bytes(payload_bytes)
                    content, ftype = extract_document_text(dest)
                    user_note = str(body.get("note") or "").strip()
                    if user_note:
                        content = f"Note: {user_note}\n\n{content}"[:131072]

                    summary = summarize_text(user_note or content, dest.name)
                    extra_tags = str(body.get("tags") or "").strip()
                    tags = " ".join(part for part in (ftype, "inbox", "proof_of_work", extra_tags) if part)
                    doc_date = extract_doc_date(dest) or today_str
                    digest = sha256_file(dest)

                    file_id = db.upsert_file(
                        path=str(dest.resolve()),
                        persona=persona,
                        doc_date=doc_date,
                        file_type=ftype,
                        summary=summary,
                        tags=tags,
                        content_hash=digest,
                        indexed_content=content,
                    )

                    if body.get("log_to_daily", True):
                        section = str(body.get("log_section") or "Notes")
                        note_suffix = f" — {user_note}" if user_note else ""
                        update_daily_log_section(
                            cfg.vault.daily_logs_dir,
                            section,
                            [f"Proof of work dumped: `{dest.name}` ({ftype}){note_suffix}"],
                            log_date=today_str,
                        )
                        db.set_state("last_user_update_at", utc_now_iso())

                    self._send_json(
                        {
                            "ok": True,
                            "file_id": file_id,
                            "name": dest.name,
                            "path": str(dest.resolve()),
                            "file_type": ftype,
                            "doc_date": doc_date,
                            "summary": summary,
                            "indexed_chars": len(content),
                            "extracted_text": content[:4000],
                        }
                    )
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, status=400)
                return

            if path == "/api/inbox/delete":
                target_path = Path(str(body.get("path") or "")).resolve()
                inbox_root = cfg.vault.inbox_dir.resolve()
                try:
                    target_path.relative_to(inbox_root)
                except ValueError:
                    self._send_json({"ok": False, "error": "Invalid inbox path"}, status=400)
                    return
                if target_path.is_file():
                    target_path.unlink()
                deleted = db.delete_file_record(str(target_path))
                self._send_json({"ok": True, "deleted_records": deleted})
                return

            if path == "/api/settings":
                try:
                    updated = DuskerConfig.model_validate(body)
                    saved_path = save_config(updated, config_path)
                    self._send_json({"ok": True, "config_path": str(saved_path), "settings": updated.model_dump(mode="json")})
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, status=400)
                return

            if path == "/api/actions":
                action = body.get("action")
                persona = body.get("persona") or cfg.vault.default_persona
                today_str = date.today().isoformat()

                if action == "pause_toggle":
                    cur = db.get_state("tracking_paused", "false") == "true"
                    nxt = not cur
                    db.set_state("tracking_paused", "true" if nxt else "false")
                    self._send_json({"ok": True, "tracking_paused": nxt})
                    return

                if action == "talk_toggle":
                    cur = db.get_state("talk_mode_enabled", "false") == "true"
                    nxt = not cur
                    db.set_state("talk_mode_enabled", "true" if nxt else "false")
                    self._send_json({"ok": True, "talk_mode_enabled": nxt})
                    return

                if action == "collect":
                    res = collect_and_log(cfg, db, persona=persona, force=bool(body.get("force", False)))
                    self._send_json({"ok": True, "result": res})
                    return

                if action == "index":
                    stats = index_vault(cfg.vault.resolved_path, db, persona)
                    self._send_json({"ok": True, "stats": stats})
                    return

                if action == "switch_model":
                    new_model = str(body.get("model") or "").strip()
                    if not new_model:
                        self._send_json({"ok": False, "error": "model is required"}, status=400)
                        return
                    cfg.llm.model = new_model
                    saved_path = save_config(cfg, config_path)
                    self._send_json({"ok": True, "model": new_model, "config_path": str(saved_path)})
                    return

                if action == "test_notification":
                    ok = send_priority_notification(
                        "Dusker Priority Check-In Test",
                        "Desktop notifications are active on this machine.",
                    )
                    self._send_json({"ok": ok})
                    return

                if action == "web_checkin":
                    mode = str(body.get("mode") or "interval")
                    done_txt = str(body.get("done") or "").strip()
                    blockers_txt = str(body.get("blockers") or "").strip()
                    planned_txt = str(body.get("planned") or "").strip()
                    if done_txt:
                        update_daily_log_section(
                            cfg.vault.daily_logs_dir,
                            "Done",
                            [x.strip() for x in done_txt.split(",") if x.strip()],
                            log_date=today_str,
                        )
                    if blockers_txt:
                        update_daily_log_section(cfg.vault.daily_logs_dir, "Blockers", [blockers_txt], log_date=today_str)
                    if planned_txt:
                        update_daily_log_section(
                            cfg.vault.daily_logs_dir,
                            "Planned",
                            [f"[ ] {x.strip()}" for x in planned_txt.split(",") if x.strip()],
                            log_date=today_str,
                        )
                    if mode == "morning":
                        db.set_state("last_morning_date", today_str)
                    db.set_state("last_checkin_at", utc_now_iso())
                    if done_txt or blockers_txt or planned_txt:
                        db.set_state("last_user_update_at", utc_now_iso())
                    index_vault(cfg.vault.resolved_path, db, persona)
                    self._send_json({"ok": True, "mode": mode})
                    return

                if action == "log_entry":
                    section = str(body.get("section") or "Notes")
                    text = str(body.get("text") or "").strip()
                    if not text:
                        self._send_json({"ok": False, "error": "Empty text"}, status=400)
                        return
                    update_daily_log_section(cfg.vault.daily_logs_dir, section, [text], log_date=today_str)
                    db.set_state("last_user_update_at", utc_now_iso())
                    index_vault(cfg.vault.resolved_path, db, persona)
                    self._send_json({"ok": True})
                    return

                if action == "upsert_fact":
                    fact_text = str(body.get("fact_text") or "").strip()
                    if not fact_text:
                        self._send_json({"ok": False, "error": "Empty fact_text"}, status=400)
                        return
                    sup = body.get("supersedes_id")
                    out = upsert_fact_tool(db, persona=persona, fact_text=fact_text, supersedes_id=sup)
                    self._send_json({"ok": True, **out})
                    return

                if action == "ask":
                    q = str(body.get("query") or "").strip()
                    if not q:
                        self._send_json({"ok": False, "error": "Empty query"}, status=400)
                        return
                    res = run_agent_turn(cfg, db, user_prompt=q, persona=persona, inject_context=True)
                    self._send_json(res)
                    return

                self._send_json({"ok": False, "error": f"Unknown action: {action}"}, status=400)
                return

            self._send_json({"error": "Not found"}, status=404)

    return DashboardHandler


def create_server(host: str = "127.0.0.1", port: int = 7860, config_path: str | Path | None = None) -> ThreadingHTTPServer:
    resolved = Path(config_path) if config_path else find_config_path(None)
    handler = make_handler(resolved)
    return ThreadingHTTPServer((host, port), handler)


def serve_dashboard(host: str = "127.0.0.1", port: int = 7860, config_path: str | Path | None = None) -> None:
    srv = create_server(host=host, port=port, config_path=config_path)
    actual_port = srv.server_address[1]
    print(f"Dusker Dashboard running at http://{host}:{actual_port} (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Dusker Dashboard.")
    finally:
        srv.server_close()
