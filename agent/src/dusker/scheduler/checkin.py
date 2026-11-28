"""Interactive check-in & Talk-to-Agent flows (morning, interval, evening, talk)."""

from __future__ import annotations

from datetime import date
from typing import Any, Callable

from dusker.collector.aggregator import collect_and_log
from dusker.config import DuskerConfig
from dusker.llm.loop import run_chat_turn
from dusker.scheduler.notify import send_priority_notification
from dusker.vault.db import VaultDB, utc_now_iso
from dusker.vault.indexer import index_vault
from dusker.vault.markdown import read_unfinished_planned, update_daily_log_section
from dusker.voice.sarvam import SarvamVoiceClient, SarvamVoiceError, play_wav_bytes, record_microphone_wav


def run_checkin(
    cfg: DuskerConfig,
    db: VaultDB,
    mode: str,
    persona: str | None = None,
    notify: bool = True,
    input_fn: Callable[[str], str] = input,
    non_interactive: bool = False,
) -> dict[str, Any]:
    """Execute morning, interval (3h), or evening check-in workflow."""
    if db.get_state("tracking_paused", "false") == "true":
        return {"skipped": True, "reason": "tracking_paused"}

    active_persona = persona or cfg.vault.default_persona
    today_str = date.today().isoformat()
    evidence = collect_and_log(cfg, db, persona=active_persona)
    digest = evidence.get("digest", [])

    if mode == "morning":
        unfinished = read_unfinished_planned(cfg.vault.daily_logs_dir)
        summary_hint = (
            f"Carry-over items ({len(unfinished)}): " + "; ".join(unfinished[:3])
            if unfinished
            else "No carry-over tasks from yesterday."
        )
        if notify:
            send_priority_notification("Dusker Morning Plan", summary_hint)

        print(f"\n=== Morning Plan ({today_str}) ===")
        if unfinished:
            print("Unfinished from previous log:")
            for item in unfinished:
                print(f"  {item}")

        if non_interactive:
            db.set_state("last_morning_date", today_str)
            return {"mode": "morning", "unfinished": unfinished, "interactive": False}

        raw = input_fn("Top 1-3 priorities for today (comma-separated, or Enter to skip): ").strip()
        if raw:
            items = [f"[ ] {x.strip()}" for x in raw.split(",") if x.strip()]
            update_daily_log_section(cfg.vault.daily_logs_dir, "Planned", items, log_date=today_str)
            db.set_state("last_user_update_at", utc_now_iso())
        db.set_state("last_morning_date", today_str)
        db.set_state("last_checkin_at", utc_now_iso())
        index_vault(cfg.vault.resolved_path, db, active_persona)
        return {"mode": "morning", "unfinished": unfinished, "logged": bool(raw)}

    # Interval or Evening check-in
    title = "Dusker 3h Check-In" if mode == "interval" else "Dusker Evening Standup"
    digest_preview = " | ".join(digest[:3]) if digest else "No passive activity logged yet."
    if notify:
        send_priority_notification(title, digest_preview[:180])

    print(f"\n=== {title} ({today_str}) ===")
    print("Observed passive activity:")
    for line in digest:
        print(f"  - {line}")

    if non_interactive:
        db.set_state("last_checkin_at", utc_now_iso())
        return {"mode": mode, "digest": digest, "interactive": False}

    done_raw = input_fn("\nWhat did you complete? (comma-separated, Enter to skip): ").strip()
    blockers_raw = input_fn("Any blockers or context switches? (Enter if none): ").strip()
    next_raw = input_fn("What is planned next? (comma-separated, Enter to skip): ").strip()

    if done_raw:
        update_daily_log_section(
            cfg.vault.daily_logs_dir,
            "Done",
            [x.strip() for x in done_raw.split(",") if x.strip()],
            log_date=today_str,
        )
    if blockers_raw:
        update_daily_log_section(
            cfg.vault.daily_logs_dir,
            "Blockers",
            [blockers_raw],
            log_date=today_str,
        )
    if next_raw:
        update_daily_log_section(
            cfg.vault.daily_logs_dir,
            "Planned",
            [f"[ ] {x.strip()}" for x in next_raw.split(",") if x.strip()],
            log_date=today_str,
        )

    if done_raw or blockers_raw or next_raw:
        db.set_state("last_user_update_at", utc_now_iso())
    db.set_state("last_checkin_at", utc_now_iso())
    index_vault(cfg.vault.resolved_path, db, active_persona)
    return {"mode": mode, "digest": digest, "updated": bool(done_raw or blockers_raw or next_raw)}


def run_talk_session(
    cfg: DuskerConfig,
    db: VaultDB,
    persona: str | None = None,
    record_seconds: int = 10,
) -> dict[str, Any]:
    """Optional Talk-to-Agent session (Sarvam STT/TTS with graceful text fallback)."""
    active_persona = persona or cfg.vault.default_persona
    today_str = date.today().isoformat()
    voice_client = SarvamVoiceClient(cfg.voice)
    has_key = bool(cfg.voice.get_api_key())

    user_text = ""
    used_voice = False
    if has_key:
        try:
            print(f"[Sarvam Voice] Recording up to {record_seconds}s... Speak your update or question.")
            wav_bytes = record_microphone_wav(duration_seconds=min(record_seconds, cfg.voice.max_record_seconds))
            user_text = voice_client.transcribe_wav(wav_bytes)
            used_voice = True
            print(f"You (transcribed): {user_text}")
        except (SarvamVoiceError, Exception) as exc:
            print(f"[Voice unavailable ({exc}), falling back to text input]")

    if not user_text:
        try:
            user_text = input("Talk to Dusker (type your update or question): ").strip()
        except EOFError:
            return {"ok": False, "reason": "no_input"}

    if not user_text:
        return {"ok": False, "reason": "empty_input"}

    update_daily_log_section(cfg.vault.daily_logs_dir, "Notes", [f"Voice/Talk update: {user_text}"], log_date=today_str)
    db.set_state("last_user_update_at", utc_now_iso())
    index_vault(cfg.vault.resolved_path, db, active_persona)

    reply = run_chat_turn(cfg, db, user_message=user_text, session_id="voice", persona=active_persona)
    answer = reply.get("answer", "")
    print(f"\nDusker: {answer}")

    if used_voice and cfg.voice.play_tts_reply and answer:
        try:
            tts_wav = voice_client.synthesize_wav(answer)
            play_wav_bytes(tts_wav)
        except Exception as exc:
            print(f"[Sarvam TTS playback skipped: {exc}]")

    return {"ok": True, "used_voice": used_voice, "transcript": user_text, "answer": answer}
