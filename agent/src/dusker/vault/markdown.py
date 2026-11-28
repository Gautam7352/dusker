"""Structured Markdown daily log manager (~/Worklog_Vault/daily_logs/YYYY-MM-DD.md)."""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path


SECTION_ORDER = [
    "Planned",
    "Observed Activity",
    "Done",
    "Blockers",
    "Notes",
]


def daily_log_path(daily_logs_dir: Path, log_date: date | str | None = None) -> Path:
    if log_date is None:
        d_str = date.today().isoformat()
    elif isinstance(log_date, date):
        d_str = log_date.isoformat()
    else:
        d_str = log_date
    daily_logs_dir.mkdir(parents=True, exist_ok=True)
    return daily_logs_dir / f"{d_str}.md"


def parse_daily_log(text: str) -> dict[str, list[str]]:
    """Parse a structured daily log into section -> lines."""
    sections: dict[str, list[str]] = {name: [] for name in SECTION_ORDER}
    current: str | None = None
    for raw_line in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", raw_line)
        if m:
            heading = m.group(1)
            if heading not in sections:
                sections[heading] = []
            current = heading
            continue
        if current is not None:
            sections[current].append(raw_line)
    # Trim leading/trailing blank lines per section
    for key, lines in sections.items():
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
    return sections


def render_daily_log(log_date: str, sections: dict[str, list[str]]) -> str:
    parts = [f"# Worklog — {log_date}", ""]
    ordered_keys = list(SECTION_ORDER) + [k for k in sections if k not in SECTION_ORDER]
    for key in ordered_keys:
        parts.append(f"## {key}")
        lines = sections.get(key, [])
        if lines:
            parts.extend(lines)
        else:
            parts.append("- (none yet)")
        parts.append("")
    return "\n".join(parts).rstrip() + "\n"


def update_daily_log_section(
    daily_logs_dir: Path,
    section: str,
    entries: list[str],
    log_date: date | str | None = None,
    replace: bool = False,
) -> Path:
    """Append or replace bullets in a daily log section while preserving other sections."""
    d_str = log_date.isoformat() if isinstance(log_date, date) else (log_date or date.today().isoformat())
    path = daily_log_path(daily_logs_dir, d_str)
    if path.exists():
        sections = parse_daily_log(path.read_text(encoding="utf-8"))
    else:
        sections = {name: [] for name in SECTION_ORDER}

    formatted = [e if e.lstrip().startswith(("-", "*")) else f"- {e}" for e in entries if e.strip()]
    existing = [ln for ln in sections.get(section, []) if ln.strip() != "- (none yet)"]

    if replace:
        sections[section] = formatted
    else:
        seen = set(existing)
        for item in formatted:
            if item not in seen:
                existing.append(item)
                seen.add(item)
        sections[section] = existing

    path.write_text(render_daily_log(d_str, sections), encoding="utf-8")
    return path


def read_unfinished_planned(daily_logs_dir: Path, before_date: date | None = None) -> list[str]:
    """Read unchecked/planned items from the most recent prior daily log."""
    ref = before_date or date.today()
    for offset in range(1, 8):
        candidate = daily_log_path(daily_logs_dir, ref - timedelta(days=offset))
        if candidate.exists():
            sections = parse_daily_log(candidate.read_text(encoding="utf-8"))
            planned = [
                ln.strip()
                for ln in sections.get("Planned", [])
                if ln.strip() and ln.strip() != "- (none yet)" and not ln.strip().startswith("- [x]")
            ]
            if planned:
                return planned
    return []
