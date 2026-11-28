"""End-to-end tests for Multi-Turn Chat, Resume Studio (PDF/DOCX/MD/HTML), and Live LLM."""

from __future__ import annotations

import base64
import io
import threading
import zipfile
from pathlib import Path

import httpx
import pymupdf
import pytest

from dusker.config import DuskerConfig, LLMConfig, VaultConfig, save_config
from dusker.llm.loop import is_compact_model, run_chat_turn
from dusker.resume.builder import CandidateProfile, _resolve_resume_model, build_resume
from dusker.vault.bootstrap import bootstrap_vault
from dusker.vault.db import VaultDB
from dusker.web.server import create_server


def _sample_pdf(text: str) -> bytes:
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((72, 72), text)
    raw = doc.tobytes()
    doc.close()
    return raw


def test_chat_and_resume_studio_http_e2e(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.yaml"
    cfg = DuskerConfig(vault=VaultConfig(path=str(tmp_path / "Vault")))
    save_config(cfg, cfg_path)
    bootstrap_vault(cfg)

    srv = create_server(host="127.0.0.1", port=0, config_path=cfg_path)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"

    try:
        with httpx.Client(timeout=15.0) as client:
            # 1. Web check-in
            r_chk = client.post(
                f"{base}/api/actions",
                json={
                    "action": "web_checkin",
                    "mode": "interval",
                    "done": "Built FastAPI webhook relay, Optimized PostgreSQL indexes",
                    "planned": "Add OpenTelemetry tracing",
                },
            )
            assert r_chk.status_code == 200 and r_chk.json()["ok"] is True

            # 2. Upload proof of work PDF
            pdf_bytes = _sample_pdf("Reduced PostgreSQL p99 latency by 42% using partial indexes and Redis cache.")
            r_up = client.post(
                f"{base}/api/inbox/upload",
                json={
                    "filename": "postgres-benchmark.pdf",
                    "content_base64": base64.b64encode(pdf_bytes).decode("ascii"),
                    "tags": "postgresql redis performance",
                },
            )
            assert r_up.status_code == 200

            # 3. Multi-turn chat persistence
            r_c1 = client.post(
                f"{base}/api/chat",
                json={"session_id": "career", "message": "PostgreSQL latency"},
            )
            assert r_c1.status_code == 200
            assert "postgres-benchmark.pdf" in r_c1.json()["answer"]

            r_hist = client.get(f"{base}/api/chat?session_id=career")
            assert r_hist.status_code == 200
            assert len(r_hist.json()["messages"]) == 2

            # 4. Save Candidate Profile & Generate Resume
            prof = CandidateProfile(
                full_name="Alex Rivera",
                headline="Senior Backend Engineer",
                email="alex@example.com",
                location="Remote",
                links="github.com/arivera",
                extra_skills="Python, PostgreSQL, Redis, FastAPI",
            ).model_dump()
            r_prof = client.post(f"{base}/api/resume/profile", json=prof)
            assert r_prof.status_code == 200

            jd = (
                "We are hiring a Senior Backend Engineer with strong Python, PostgreSQL, Redis, "
                "FastAPI, and latency optimization experience."
            )
            r_res = client.post(
                f"{base}/api/resume/generate",
                json={"jd_text": jd, "target_role": "Senior Backend Engineer", "profile": prof},
            )
            assert r_res.status_code == 200
            res_data = r_res.json()
            assert res_data["ok"] is True
            assert res_data["ats_match"]["match_percent"] > 0

            # 5. Download PDF and DOCX and verify valid binary structure
            pdf_name = res_data["files"]["pdf"]
            docx_name = res_data["files"]["docx"]

            r_dl_pdf = client.get(f"{base}/api/resume/download?file={pdf_name}")
            assert r_dl_pdf.status_code == 200
            assert r_dl_pdf.headers["content-type"].startswith("application/pdf")
            parsed_pdf = pymupdf.open(stream=r_dl_pdf.content, filetype="pdf")
            pdf_text = "\n".join(page.get_text("text") for page in parsed_pdf)
            parsed_pdf.close()
            assert "Alex Rivera" in pdf_text
            assert "PostgreSQL" in pdf_text

            r_dl_docx = client.get(f"{base}/api/resume/download?file={docx_name}")
            assert r_dl_docx.status_code == 200
            with zipfile.ZipFile(io.BytesIO(r_dl_docx.content)) as zf:
                doc_xml = zf.read("word/document.xml").decode("utf-8")
                assert "Alex Rivera" in doc_xml
                assert "PostgreSQL" in doc_xml

            # 6. Clear chat & delete inbox file
            assert client.post(f"{base}/api/chat/clear", json={"session_id": "career"}).json()["deleted"] == 2
            assert client.post(f"{base}/api/inbox/delete", json={"path": r_up.json()["path"]}).json()["ok"] is True
    finally:
        srv.shutdown()
        srv.server_close()


def test_live_ollama_e2e_chat_and_resume(tmp_path: Path) -> None:
    """Runs against live local Ollama (if running) to verify real LLM chat + resume generation."""
    try:
        with httpx.Client(timeout=1.5, trust_env=False) as client:
            r = client.get("http://127.0.0.1:11434/v1/models")
            r.raise_for_status()
            models = [m["id"] for m in r.json().get("data", []) if "id" in m]
    except Exception:
        pytest.skip("Local Ollama server not running on 127.0.0.1:11434")

    if not models:
        pytest.skip("No models pulled in local Ollama")

    model_id = models[0]
    cfg = DuskerConfig(
        vault=VaultConfig(path=str(tmp_path / "Vault")),
        llm=LLMConfig(model=model_id, num_ctx=4096, num_thread=6, timeout_seconds=90),
    )
    bootstrap_vault(cfg)
    db = VaultDB(cfg.vault.db_path)
    db.upsert_fact("default", "Built a Go background daemon and Python SQLite FTS5 worklog engine.")
    db.record_work_sessions(
        [
            {
                "session_date": "2026-11-28",
                "started_at": "2026-11-28T10:00:00",
                "ended_at": "2026-11-28T12:00:00",
                "source": "git",
                "app_or_repo": "dusker",
                "branch": "main",
                "window_or_commit_summary": "Implemented FTS5 search, PyMuPDF PDF extraction, and Sarvam voice STT/TTS",
                "duration_mins": 120.0,
                "persona": "default",
            }
        ]
    )

    chat_res = run_chat_turn(
        cfg,
        db,
        user_message="What did I build in the dusker project?",
        session_id="live-e2e",
    )
    assert chat_res["ok"] is True
    assert chat_res["offline"] is False
    assert len(chat_res["answer"]) > 15

    resume_res = build_resume(
        cfg,
        db,
        jd_text="Seeking a Python & Go Systems Engineer experienced with SQLite FTS5, PDF tooling, and AI agents.",
        target_role="Systems & AI Engineer",
        profile=CandidateProfile(full_name="Gaurav Kumar", email="g@example.com", extra_skills="Python, Go, SQLite"),
    )
    assert resume_res["ok"] is True
    assert resume_res["offline"] is False
    assert (Path(resume_res["resumes_dir"]) / resume_res["files"]["pdf"]).is_file()
    assert (Path(resume_res["resumes_dir"]) / resume_res["files"]["docx"]).is_file()


def test_compact_model_detection_and_resume_model_fallback() -> None:
    assert is_compact_model("llama3.2:1b") is True
    assert is_compact_model("qwen2.5:1.5b") is True
    assert is_compact_model("gemma4:e4b") is False

    from dusker.llm.client import LocalLLMClient

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "llama3.2:1b"}]})

    cfg = DuskerConfig(llm=LLMConfig(model="llama3.2:1b", resume_model="gemma4:e4b"))
    client = LocalLLMClient(cfg.llm, transport=httpx.MockTransport(handler))
    assert _resolve_resume_model(cfg, client) == "llama3.2:1b"

    def handler_both(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "llama3.2:1b"}, {"id": "gemma4:e4b"}]})

    client_both = LocalLLMClient(cfg.llm, transport=httpx.MockTransport(handler_both))
    assert _resolve_resume_model(cfg, client_both) == "gemma4:e4b"
