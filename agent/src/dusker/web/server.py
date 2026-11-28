"""Minimal, zero-bloat stdlib HTTP dashboard server for Dusker."""

from __future__ import annotations

import base64
import json
import platform
import re
import subprocess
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
from dusker.llm.loop import run_agent_turn
from dusker.tools.vault_tools import search_vault_tool, upsert_fact_tool
from dusker.vault.db import VaultDB, utc_now_iso
from dusker.vault.indexer import extract_doc_date, extract_document_text, index_vault, sha256_file, summarize_text
from dusker.vault.markdown import daily_log_path, parse_daily_log, update_daily_log_section


INDEX_HTML_PATH = Path(__file__).parent / "index.html"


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
    base = cfg.llm.base_url.rstrip("/").replace("://localhost:", "://127.0.0.1:")
    models_url = f"{base}/models"
    try:
        with httpx.Client(timeout=httpx.Timeout(0.8, connect=0.4)) as client:
            r = client.get(models_url)
            r.raise_for_status()
            data = r.json()
            ids = [m.get("id") for m in data.get("data", []) if isinstance(m, dict) and m.get("id")]
            return {
                "online": True,
                "provider": cfg.llm.provider,
                "model": cfg.llm.model,
                "model_available": cfg.llm.model in ids or any(cfg.llm.model.split(":")[0] in m for m in ids),
                "available_models": ids[:20],
            }
    except Exception as exc:
        return {
            "online": False,
            "provider": cfg.llm.provider,
            "model": cfg.llm.model,
            "model_available": False,
            "error": str(exc),
        }


def _probe_activitywatch(cfg: DuskerConfig) -> dict[str, Any]:
    url = f"{cfg.collector.activitywatch_url.rstrip('/').replace('://localhost:', '://127.0.0.1:')}/info"
    try:
        with httpx.Client(timeout=httpx.Timeout(0.8, connect=0.4)) as client:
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

    with ThreadPoolExecutor(max_workers=3) as pool:
        f_daemon = pool.submit(_is_daemon_running)
        f_llm = pool.submit(_probe_llm, cfg)
        f_aw = pool.submit(_probe_activitywatch, cfg)
        daemon_running = f_daemon.result()
        llm_status = f_llm.result()
        aw_status = f_aw.result()

    with db.connect() as conn:
        files_count = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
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

        def _send_json(self, payload: Any, status: int = 200) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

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
                html = INDEX_HTML_PATH.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return

            cfg, db = self._ctx()

            if path == "/api/health":
                self._send_json(collect_health_payload(cfg, db))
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
                        }
                    )
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, status=400)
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
                search_res = search_vault_tool(db, query=query, persona=persona, limit=10) if query else None
                self._send_json(
                    {
                        "today": today_str,
                        "persona": persona,
                        "sections": sections,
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
                items = [
                    {**dict(r), "name": Path(r["path"]).name}
                    for r in rows
                ]
                self._send_json({"inbox_dir": inbox_prefix, "files": items})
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
                        }
                    )
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, status=400)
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
                    res = run_agent_turn(cfg, db, user_prompt=q, persona=persona)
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
