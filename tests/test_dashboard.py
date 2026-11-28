"""Unit tests for the minimal web dashboard endpoints."""

from __future__ import annotations

import base64
import io
import threading
import zipfile
from pathlib import Path

import pymupdf
import httpx
import yaml

from dusker.config import DuskerConfig, VaultConfig, save_config
from dusker.vault.bootstrap import bootstrap_vault
from dusker.web.server import create_server


def _make_sample_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    raw = doc.tobytes()
    doc.close()
    return raw


def _make_sample_docx_bytes(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body>"
            "</w:document>",
        )
    return buf.getvalue()


def test_dashboard_health_overview_settings_and_actions(tmp_path: Path) -> None:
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
        with httpx.Client(timeout=10.0) as client:
            r_html = client.get(f"{base}/")
            assert r_html.status_code == 200
            assert "Dusker" in r_html.text

            r_health = client.get(f"{base}/api/health")
            assert r_health.status_code == 200
            health = r_health.json()
            assert "vault" in health and "system" in health and "sarvam_voice" in health

            # Toggle pause via /api/actions
            r_pause = client.post(f"{base}/api/actions", json={"action": "pause_toggle"})
            assert r_pause.status_code == 200
            assert r_pause.json()["tracking_paused"] is True

            # Add log entry & fact
            r_log = client.post(
                f"{base}/api/actions",
                json={"action": "log_entry", "section": "Done", "text": "Built dashboard"},
            )
            assert r_log.status_code == 200
            r_fact = client.post(
                f"{base}/api/actions",
                json={"action": "upsert_fact", "fact_text": "Dashboard listens on 7860"},
            )
            assert r_fact.status_code == 200

            r_ov = client.get(f"{base}/api/overview?q=Dashboard")
            assert r_ov.status_code == 200
            ov = r_ov.json()
            assert any("Built dashboard" in ln for ln in ov["sections"]["Done"])
            assert len(ov["search"]["facts"]) >= 1

            # Update settings via POST /api/settings
            r_get_set = client.get(f"{base}/api/settings")
            settings = r_get_set.json()["settings"]
            settings["scheduler"]["checkin_interval_minutes"] = 120
            r_post_set = client.post(f"{base}/api/settings", json=settings)
            assert r_post_set.status_code == 200
            saved_yaml = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
            assert saved_yaml["scheduler"]["checkin_interval_minutes"] == 120

            # Upload PDF and DOCX proof-of-work files and ask questions from dashboard
            pdf_bytes = _make_sample_pdf_bytes("Kubernetes cluster autoscaler migration completed.")
            r_up_pdf = client.post(
                f"{base}/api/inbox/upload",
                json={
                    "filename": "infra-proof.pdf",
                    "content_base64": base64.b64encode(pdf_bytes).decode("ascii"),
                    "tags": "infra k8s",
                    "note": "Autoscaler rollout proof",
                },
            )
            assert r_up_pdf.status_code == 200
            assert r_up_pdf.json()["file_type"] == "pdf"

            docx_bytes = _make_sample_docx_bytes("Billing webhook retry ledger verified in staging.")
            r_up_docx = client.post(
                f"{base}/api/inbox/upload",
                json={
                    "filename": "billing-signoff.docx",
                    "content_base64": base64.b64encode(docx_bytes).decode("ascii"),
                    "tags": "billing",
                },
            )
            assert r_up_docx.status_code == 200
            assert r_up_docx.json()["file_type"] == "doc"

            r_inbox = client.get(f"{base}/api/inbox")
            assert r_inbox.status_code == 200
            names = [f["name"] for f in r_inbox.json()["files"]]
            assert "infra-proof.pdf" in names
            assert "billing-signoff.docx" in names

            # Ask question via /api/actions (exercises Stage 2 + Stage 3 offline retrieval)
            r_ask = client.post(
                f"{base}/api/actions",
                json={"action": "ask", "query": "autoscaler"},
            )
            assert r_ask.status_code == 200
            ask_data = r_ask.json()
            assert ask_data["ok"] is True
            assert "infra-proof.pdf" in ask_data["answer"]

            r_ask_docx = client.post(
                f"{base}/api/actions",
                json={"action": "ask", "query": "webhook ledger"},
            )
            assert r_ask_docx.status_code == 200
            assert "billing-signoff.docx" in r_ask_docx.json()["answer"]
    finally:
        srv.shutdown()
        srv.server_close()
