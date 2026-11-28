"""Unit tests for Milestone 1: SQLite schema, FTS5 search, facts superseding, and vault indexer."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from dusker.config import DuskerConfig, VaultConfig
from dusker.vault.bootstrap import bootstrap_vault
from dusker.vault.db import VaultDB
from dusker.vault.indexer import index_vault
from dusker.vault.markdown import (
    parse_daily_log,
    read_unfinished_planned,
    update_daily_log_section,
)


def test_sqlite_fts5_search_and_date_filter(tmp_path: Path) -> None:
    db = VaultDB(tmp_path / "vault.db")
    db.initialize()

    db.upsert_file(
        path=str(tmp_path / "2026-11-20.md"),
        persona="default",
        doc_date="2026-11-20",
        file_type="daily_log",
        summary="Implemented OAuth2 token refresh in backend-api",
        tags="auth oauth",
        content_hash="h1",
        indexed_content="Implemented OAuth2 token refresh and fixed jwt expiry bug.",
    )
    db.upsert_file(
        path=str(tmp_path / "2026-11-28.md"),
        persona="default",
        doc_date="2026-11-28",
        file_type="daily_log",
        summary="Migrated SQLite schema to FTS5",
        tags="sqlite fts5",
        content_hash="h2",
        indexed_content="Migrated SQLite schema to FTS5 and added WAL mode.",
    )
    db.upsert_file(
        path=str(tmp_path / "other_persona.md"),
        persona="personal",
        doc_date="2026-11-28",
        file_type="note",
        summary="OAuth personal note",
        tags="oauth",
        content_hash="h3",
        indexed_content="OAuth personal note should be filtered out by persona.",
    )

    hits = db.search_files("OAuth2", persona="default")
    assert len(hits) == 1
    assert hits[0]["doc_date"] == "2026-11-20"

    ranged = db.search_files("SQLite", persona="default", start_date="2026-11-25", end_date="2026-11-30")
    assert len(ranged) == 1
    assert "FTS5" in ranged[0]["summary"]


def test_facts_supersede_without_deleting_history(tmp_path: Path) -> None:
    db = VaultDB(tmp_path / "vault.db")
    db.initialize()

    old_id = db.upsert_fact("default", "Check-in interval is every 2 hours.")
    new_id = db.upsert_fact("default", "Check-in interval is every 3 hours.", supersedes_id=old_id)

    active = db.search_facts("interval", persona="default", active_only=True)
    assert len(active) == 1
    assert active[0]["id"] == new_id
    assert "3 hours" in active[0]["fact_text"]

    all_facts = db.search_facts("interval", persona="default", active_only=False)
    assert len(all_facts) == 2


def test_daily_log_preserve_and_unfinished_planned(tmp_path: Path) -> None:
    logs_dir = tmp_path / "daily_logs"
    yesterday = date.today() - timedelta(days=1)
    update_daily_log_section(
        logs_dir,
        "Planned",
        ["- [ ] Finish OAuth refresh tests", "- [x] Setup repo"],
        log_date=yesterday,
    )
    update_daily_log_section(
        logs_dir,
        "Done",
        ["Setup repo"],
        log_date=yesterday,
    )

    unfinished = read_unfinished_planned(logs_dir)
    assert unfinished == ["- [ ] Finish OAuth refresh tests"]

    p = update_daily_log_section(logs_dir, "Observed Activity", ["2h in dusker"], log_date=yesterday)
    parsed = parse_daily_log(p.read_text(encoding="utf-8"))
    assert "Setup repo" in parsed["Done"][0]
    assert "2h in dusker" in parsed["Observed Activity"][0]


def test_bootstrap_and_incremental_indexer(tmp_path: Path) -> None:
    cfg = DuskerConfig(vault=VaultConfig(path=str(tmp_path / "Worklog_Vault")))
    res = bootstrap_vault(cfg)
    assert (tmp_path / "Worklog_Vault" / "personas" / "default.md").exists()
    assert res["index_stats"]["indexed"] >= 1

    # Second pass should skip unchanged files
    db = VaultDB(cfg.vault.db_path)
    second = index_vault(cfg.vault.resolved_path, db, "default")
    assert second["indexed"] == 0
    assert second["skipped"] >= 1
