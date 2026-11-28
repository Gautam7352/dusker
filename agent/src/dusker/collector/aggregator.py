"""Aggregates passive work evidence into vault.db and daily_logs/YYYY-MM-DD.md."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from dusker.collector.activitywatch import collect_activitywatch
from dusker.collector.git_scan import collect_git_activity
from dusker.collector.system_probe import collect_fallback_probe
from dusker.config import DuskerConfig
from dusker.vault.db import VaultDB
from dusker.vault.indexer import index_vault
from dusker.vault.markdown import update_daily_log_section


def format_duration(mins: float) -> str:
    total = int(round(mins))
    if total >= 60:
        return f"{total // 60}h {total % 60}m"
    return f"{total}m"


def build_digest_lines(sessions: list[dict[str, Any]]) -> list[str]:
    """Summarize raw work_sessions into compact human-readable bullets."""
    if not sessions:
        return ["No passive activity captured yet."]

    aw_totals: dict[str, float] = defaultdict(float)
    git_lines: list[str] = []
    probe_lines: list[str] = []

    for s in sessions:
        src = s["source"]
        if src == "activitywatch":
            aw_totals[s["app_or_repo"]] += float(s.get("duration_mins", 0.0))
        elif src == "git":
            branch = f" ({s['branch']})" if s.get("branch") else ""
            git_lines.append(f"`{s['app_or_repo']}`{branch}: {s['window_or_commit_summary']}")
        else:
            probe_lines.append(s["window_or_commit_summary"])

    bullets: list[str] = []
    for app, mins in sorted(aw_totals.items(), key=lambda x: -x[1])[:5]:
        bullets.append(f"{format_duration(mins)} in `{app}`")
    bullets.extend(git_lines[:8])
    bullets.extend(probe_lines[:4])
    return bullets


def collect_and_log(
    cfg: DuskerConfig,
    db: VaultDB,
    persona: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Run passive collectors (respecting master pause state) and update daily log."""
    if not force and db.get_state("tracking_paused", "false") == "true":
        return {"paused": True, "aw_online": False, "sessions_added": 0, "digest": []}

    active_persona = persona or cfg.vault.default_persona
    now = datetime.now().astimezone()
    start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    lookback = now - timedelta(hours=cfg.collector.lookback_hours)
    since = max(start_of_day, lookback) if now.hour >= 5 else lookback

    aw_online, aw_sessions = collect_activitywatch(
        cfg.collector.activitywatch_url,
        start=since,
        end=now,
        persona=active_persona,
    )
    git_sessions = collect_git_activity(
        cfg.collector.resolved_repos(),
        since=since,
        author=cfg.collector.git_author,
        persona=active_persona,
    )

    all_sessions = aw_sessions + git_sessions
    if not aw_online:
        probe_dirs = cfg.collector.resolved_dirs() or cfg.collector.resolved_repos()
        all_sessions.extend(collect_fallback_probe(probe_dirs, since=since, persona=active_persona))

    added = db.record_work_sessions(all_sessions)
    today_str = now.date().isoformat()
    todays_sessions = db.get_work_sessions(today_str, persona=active_persona)
    digest = build_digest_lines(todays_sessions)

    update_daily_log_section(
        cfg.vault.daily_logs_dir,
        section="Observed Activity",
        entries=digest,
        log_date=today_str,
        replace=True,
    )
    index_vault(cfg.vault.resolved_path, db, active_persona)

    return {
        "paused": False,
        "aw_online": aw_online,
        "sessions_added": added,
        "digest": digest,
    }
