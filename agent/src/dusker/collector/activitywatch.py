"""ActivityWatch REST API collector (localhost:5600/api/0/) with AFK filtering."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx


def _parse_iso(ts: str) -> datetime:
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _intervals_overlap(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> float:
    """Return overlap duration in seconds between two intervals."""
    latest_start = max(a_start, b_start)
    earliest_end = min(a_end, b_end)
    delta = (earliest_end - latest_start).total_seconds()
    return max(0.0, delta)


def collect_activitywatch(
    base_url: str,
    start: datetime,
    end: datetime,
    persona: str = "default",
    transport: httpx.BaseTransport | None = None,
) -> tuple[bool, list[dict[str, Any]]]:
    """Query ActivityWatch buckets and return (aw_online, work_session_dicts).

    Gracefully returns (False, []) when ActivityWatch is offline or unreachable.
    """
    url = base_url.rstrip("/").replace("://localhost:", "://127.0.0.1:")
    params = {"start": start.isoformat(), "end": end.isoformat()}
    try:
        with httpx.Client(timeout=httpx.Timeout(1.5, connect=0.6), transport=transport, trust_env=False) as client:
            resp = client.get(f"{url}/buckets")
            resp.raise_for_status()
            buckets: dict[str, Any] = resp.json()

            window_buckets = [bid for bid in buckets if bid.startswith("aw-watcher-window")]
            afk_buckets = [bid for bid in buckets if bid.startswith("aw-watcher-afk")]

            afk_intervals: list[tuple[datetime, datetime]] = []
            for ab in afk_buckets:
                r = client.get(f"{url}/buckets/{ab}/events", params=params)
                if r.status_code != 200:
                    continue
                for ev in r.json():
                    if ev.get("data", {}).get("status") == "afk":
                        ev_start = _parse_iso(ev["timestamp"])
                        dur = float(ev.get("duration", 0.0))
                        afk_intervals.append((ev_start, ev_start + timedelta(seconds=dur)))

            grouped: dict[tuple[str, str], dict[str, Any]] = defaultdict(
                lambda: {"seconds": 0.0, "started_at": None, "ended_at": None}
            )

            for wb in window_buckets:
                r = client.get(f"{url}/buckets/{wb}/events", params=params)
                if r.status_code != 200:
                    continue
                for ev in r.json():
                    data = ev.get("data", {})
                    app = str(data.get("app") or "unknown").strip()
                    title = str(data.get("title") or "").strip()
                    dur = float(ev.get("duration", 0.0))
                    if dur <= 1.0:
                        continue
                    ev_start = _parse_iso(ev["timestamp"])
                    ev_end = ev_start + timedelta(seconds=dur)

                    afk_overlap = sum(
                        _intervals_overlap(ev_start, ev_end, a_s, a_e) for a_s, a_e in afk_intervals
                    )
                    active_secs = max(0.0, dur - afk_overlap)
                    if active_secs < 5.0:
                        continue

                    short_title = title[:80] if title else app
                    key = (app, short_title)
                    bucket = grouped[key]
                    bucket["seconds"] += active_secs
                    if bucket["started_at"] is None or ev_start < bucket["started_at"]:
                        bucket["started_at"] = ev_start
                    if bucket["ended_at"] is None or ev_end > bucket["ended_at"]:
                        bucket["ended_at"] = ev_end

            sessions: list[dict[str, Any]] = []
            session_date = start.astimezone().date().isoformat()
            for (app, title), info in sorted(grouped.items(), key=lambda item: -item[1]["seconds"]):
                mins = round(info["seconds"] / 60.0, 1)
                if mins < 0.5:
                    continue
                sessions.append(
                    {
                        "session_date": session_date,
                        "started_at": info["started_at"].isoformat(timespec="seconds"),
                        "ended_at": info["ended_at"].isoformat(timespec="seconds"),
                        "source": "activitywatch",
                        "app_or_repo": app,
                        "branch": "",
                        "window_or_commit_summary": title,
                        "duration_mins": mins,
                        "persona": persona,
                    }
                )
            return True, sessions
    except (httpx.HTTPError, ValueError):
        return False, []
