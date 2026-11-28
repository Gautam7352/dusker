"""Unit tests for the minimal web dashboard endpoints."""

from __future__ import annotations

import threading
from pathlib import Path

import httpx
import yaml

from dusker.config import DuskerConfig, VaultConfig, save_config
from dusker.vault.bootstrap import bootstrap_vault
from dusker.web.server import create_server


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
    finally:
        srv.shutdown()
        srv.server_close()
