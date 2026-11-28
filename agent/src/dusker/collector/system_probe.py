"""Fallback system probe (recently modified files & active apps) when ActivityWatch is offline."""

from __future__ import annotations

import os
import platform
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any


IGNORE_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build", "target"}


def scan_recent_files(dirs: list[Path], since: datetime, limit: int = 12) -> list[Path]:
    """Find files modified since `since` across configured workspace directories."""
    cutoff = since.timestamp()
    found: list[tuple[float, Path]] = []
    for root in dirs:
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS]
            for fname in filenames:
                fpath = Path(dirpath) / fname
                try:
                    mtime = fpath.stat().st_mtime
                except OSError:
                    continue
                if mtime >= cutoff:
                    found.append((mtime, fpath))
    found.sort(key=lambda item: -item[0])
    return [p for _, p in found[:limit]]


def sample_active_processes(limit: int = 8) -> list[str]:
    """Cross-platform lightweight active process snapshot (Windows & macOS/Linux)."""
    sys_name = platform.system().lower()
    try:
        if sys_name == "windows":
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    f"Get-Process | Where-Object {{$_.MainWindowTitle -ne ''}} | Select-Object -First {limit} -ExpandProperty ProcessName",
                ],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
        proc = subprocess.run(
            ["ps", "-eo", "comm=", "-r"],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
        seen: list[str] = []
        for ln in proc.stdout.splitlines():
            name = Path(ln.strip()).name
            if name and name not in seen:
                seen.append(name)
            if len(seen) >= limit:
                break
        return seen
    except Exception:
        return []


def collect_fallback_probe(
    dirs: list[Path],
    since: datetime,
    persona: str = "default",
) -> list[dict[str, Any]]:
    """Produce fallback work_sessions from recently modified files and windowed apps."""
    now = datetime.now().astimezone()
    now_iso = now.isoformat(timespec="seconds")
    session_date = now.date().isoformat()
    sessions: list[dict[str, Any]] = []

    recent = scan_recent_files(dirs, since)
    if recent:
        names = ", ".join(p.name for p in recent[:6])
        sessions.append(
            {
                "session_date": session_date,
                "started_at": since.isoformat(timespec="seconds"),
                "ended_at": now_iso,
                "source": "process_probe",
                "app_or_repo": "workspace_files",
                "branch": "",
                "window_or_commit_summary": f"Recently modified files: {names}",
                "duration_mins": 0.0,
                "persona": persona,
            }
        )

    procs = sample_active_processes()
    if procs:
        sessions.append(
            {
                "session_date": session_date,
                "started_at": now_iso,
                "ended_at": now_iso,
                "source": "process_probe",
                "app_or_repo": "active_windows",
                "branch": "",
                "window_or_commit_summary": f"Active desktop apps: {', '.join(procs)}",
                "duration_mins": 0.0,
                "persona": persona,
            }
        )
    return sessions
