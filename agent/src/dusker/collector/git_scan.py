"""Local Git repository commit & uncommitted status collector."""

from __future__ import annotations

import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any


def _run_git(repo: Path, args: list[str]) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=8,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else ""


def collect_git_activity(
    repos: list[Path],
    since: datetime,
    author: str = "",
    persona: str = "default",
) -> list[dict[str, Any]]:
    """Scan local Git repositories for recent commits and uncommitted workspace state."""
    sessions: list[dict[str, Any]] = []
    since_iso = since.isoformat()
    session_date = since.astimezone().date().isoformat()

    for repo in repos:
        if not (repo / ".git").exists():
            continue

        resolved_author = author or _run_git(repo, ["config", "user.name"])
        branch = _run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"]) or "HEAD"

        log_args = ["log", f"--since={since_iso}", "--format=%H%x1f%aI%x1f%s"]
        if resolved_author:
            log_args.append(f"--author={resolved_author}")

        log_out = _run_git(repo, log_args)
        for line in log_out.splitlines():
            parts = line.split("\x1f")
            if len(parts) != 3:
                continue
            sha, committed_at, subject = parts
            sessions.append(
                {
                    "session_date": session_date,
                    "started_at": committed_at,
                    "ended_at": committed_at,
                    "source": "git",
                    "app_or_repo": repo.name,
                    "branch": branch,
                    "window_or_commit_summary": f"Commit {sha[:7]}: {subject}",
                    "duration_mins": 0.0,
                    "persona": persona,
                }
            )

        status_out = _run_git(repo, ["status", "--short"])
        if status_out:
            changed_count = len(status_out.splitlines())
            now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
            sessions.append(
                {
                    "session_date": session_date,
                    "started_at": now_iso,
                    "ended_at": now_iso,
                    "source": "git",
                    "app_or_repo": repo.name,
                    "branch": branch,
                    "window_or_commit_summary": f"Working tree: {changed_count} modified/untracked file(s)",
                    "duration_mins": 0.0,
                    "persona": persona,
                }
            )

    return sessions
