"""Vault skeleton bootstrapper (~/Worklog_Vault/)."""

from __future__ import annotations

from pathlib import Path

from dusker.config import DuskerConfig
from dusker.vault.db import VaultDB
from dusker.vault.indexer import index_vault
from dusker.vault.markdown import update_daily_log_section


DEFAULT_PERSONA_MD = """# Persona: Default

## Role & Tone
- Concise, pragmatic engineering and worklog assistant.
- Rely strictly on observed ActivityWatch/Git evidence and confirmed user updates.

## Active Focus
- Daily work tracking, standups, blocker resolution, and recall of past engineering context.

## Rules
- Keep responses brief and factual.
- Never fabricate completed tasks or commit summaries.
- Ask permission before modifying files outside the vault or running shell/GUI actions.
"""


def bootstrap_vault(cfg: DuskerConfig) -> dict[str, object]:
    """Create ~/Worklog_Vault/ folders, default persona, vault.db, and initial index."""
    root = cfg.vault.resolved_path
    cfg.vault.personas_dir.mkdir(parents=True, exist_ok=True)
    cfg.vault.daily_logs_dir.mkdir(parents=True, exist_ok=True)
    cfg.vault.inbox_dir.mkdir(parents=True, exist_ok=True)

    persona_file = cfg.vault.personas_dir / f"{cfg.vault.default_persona}.md"
    if not persona_file.exists():
        persona_file.write_text(DEFAULT_PERSONA_MD, encoding="utf-8")

    db = VaultDB(cfg.vault.db_path)
    db.initialize()
    if db.get_state("tracking_paused") is None:
        db.set_state("tracking_paused", "false")
    if db.get_state("talk_mode_enabled") is None:
        db.set_state("talk_mode_enabled", "false")

    # Ensure today's log file exists cleanly
    today_log = update_daily_log_section(
        cfg.vault.daily_logs_dir,
        section="Notes",
        entries=[],
    )

    stats = index_vault(root, db, cfg.vault.default_persona)
    return {
        "vault_root": str(root),
        "db_path": str(cfg.vault.db_path),
        "today_log": str(today_log),
        "index_stats": stats,
    }
