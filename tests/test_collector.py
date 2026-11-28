"""Unit tests for Milestone 2: ActivityWatch collector, Git scanner, and fallback probe."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from dusker.collector.activitywatch import collect_activitywatch
from dusker.collector.aggregator import build_digest_lines, collect_and_log
from dusker.collector.git_scan import collect_git_activity
from dusker.config import CollectorConfig, DuskerConfig, VaultConfig
from dusker.vault.bootstrap import bootstrap_vault
from dusker.vault.db import VaultDB


def test_activitywatch_filters_afk_intervals() -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    t0 = (now - timedelta(hours=1)).isoformat()
    t_afk = (now - timedelta(minutes=30)).isoformat()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/buckets"):
            return httpx.Response(
                200,
                json={
                    "aw-watcher-window_host": {"id": "aw-watcher-window_host"},
                    "aw-watcher-afk_host": {"id": "aw-watcher-afk_host"},
                },
            )
        if "aw-watcher-afk_host/events" in request.url.path:
            return httpx.Response(
                200,
                json=[{"timestamp": t_afk, "duration": 1200.0, "data": {"status": "afk"}}],
            )
        if "aw-watcher-window_host/events" in request.url.path:
            return httpx.Response(
                200,
                json=[
                    {"timestamp": t0, "duration": 2400.0, "data": {"app": "Code.exe", "title": "dusker - VS Code"}},
                ],
            )
        return httpx.Response(404)

    online, sessions = collect_activitywatch(
        "http://localhost:5600/api/0",
        start=now - timedelta(hours=2),
        end=now,
        transport=httpx.MockTransport(handler),
    )
    assert online is True
    assert len(sessions) == 1
    # 2400s total overlap with 600s of AFK interval (t-30m to t-20m because window ended at t-20m) -> 1800s = 30.0m
    assert sessions[0]["app_or_repo"] == "Code.exe"
    assert sessions[0]["duration_mins"] == 30.0


def test_activitywatch_graceful_offline() -> None:
    def fail_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    now = datetime.now(timezone.utc)
    online, sessions = collect_activitywatch(
        "http://localhost:5600/api/0",
        start=now - timedelta(hours=1),
        end=now,
        transport=httpx.MockTransport(fail_handler),
    )
    assert online is False
    assert sessions == []


def test_git_scan_and_respects_pause_gate(tmp_path: Path) -> None:
    repo = tmp_path / "demo-repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    (repo / "app.py").write_text("print('hi')\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Initial commit"], cwd=repo, check=True, capture_output=True)
    (repo / "wip.txt").write_text("uncommitted", encoding="utf-8")

    since = datetime.now().astimezone() - timedelta(hours=2)
    sessions = collect_git_activity([repo], since=since, author="Test User")
    assert any("Initial commit" in s["window_or_commit_summary"] for s in sessions)
    assert any("modified/untracked" in s["window_or_commit_summary"] for s in sessions)

    # Verify pause gate halts collection
    cfg = DuskerConfig(
        vault=VaultConfig(path=str(tmp_path / "Vault")),
        collector=CollectorConfig(watched_repos=[str(repo)]),
    )
    bootstrap_vault(cfg)
    db = VaultDB(cfg.vault.db_path)
    db.set_state("tracking_paused", "true")
    paused_res = collect_and_log(cfg, db)
    assert paused_res["paused"] is True

    db.set_state("tracking_paused", "false")
    res = collect_and_log(cfg, db)
    assert res["paused"] is False
    assert res["sessions_added"] >= 1
    assert any("demo-repo" in line for line in build_digest_lines(db.get_work_sessions(datetime.now().date().isoformat())))
