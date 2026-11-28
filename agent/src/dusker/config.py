"""Configuration loader and strongly-typed settings for Dusker."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class VaultConfig(BaseModel):
    path: str = "~/Worklog_Vault"
    default_persona: str = "default"

    @property
    def resolved_path(self) -> Path:
        return Path(os.path.expandvars(self.path)).expanduser().resolve()

    @property
    def db_path(self) -> Path:
        return self.resolved_path / "vault.db"

    @property
    def personas_dir(self) -> Path:
        return self.resolved_path / "personas"

    @property
    def daily_logs_dir(self) -> Path:
        return self.resolved_path / "daily_logs"

    @property
    def inbox_dir(self) -> Path:
        return self.resolved_path / "inbox"


class LLMConfig(BaseModel):
    provider: str = "ollama"
    base_url: str = "http://localhost:11434/v1"
    api_key: str = "ollama"
    model: str = "gemma4:e4b"
    resume_model: str = "" # Optional stronger model for resume tailoring; falls back to `model`
    num_ctx: int = 8192
    num_thread: int = 6
    temperature: float = 0.2
    timeout_seconds: int = 120


class CollectorConfig(BaseModel):
    activitywatch_url: str = "http://localhost:5600/api/0"
    watched_repos: list[str] = Field(default_factory=list)
    watched_dirs: list[str] = Field(default_factory=list)
    git_author: str = ""
    poll_interval_seconds: int = 300
    afk_threshold_seconds: int = 180
    lookback_hours: int = 16

    def resolved_repos(self) -> list[Path]:
        return [Path(os.path.expandvars(p)).expanduser().resolve() for p in self.watched_repos]

    def resolved_dirs(self) -> list[Path]:
        return [Path(os.path.expandvars(p)).expanduser().resolve() for p in self.watched_dirs]


class SchedulerConfig(BaseModel):
    morning_start_hour: int = 5
    checkin_interval_minutes: int = 180
    evening_review_hour: int = 19
    notification_priority: str = "high"


class ShortcutsConfig(BaseModel):
    master_pause_key: str = "F9"
    master_pause_hold_ms: int = 5000
    talk_toggle_key: str = "F9"
    talk_press_count: int = 3
    talk_window_ms: int = 900


class VoiceConfig(BaseModel):
    enabled_by_default: bool = False
    provider: str = "sarvam"
    api_key_env: str = "SARVAM_API_KEY"
    base_url: str = "https://api.sarvam.ai"
    stt_model: str = "saaras:v4"
    stt_mode: str = "transcribe"
    tts_model: str = "bulbul:v4-flash"
    tts_speaker: str = "simran_en_customer"
    language_code: str = "en-IN"
    max_record_seconds: int = 28
    play_tts_reply: bool = True

    def get_api_key(self) -> str | None:
        return os.environ.get(self.api_key_env) or None


class DuskerConfig(BaseModel):
    vault: VaultConfig = Field(default_factory=VaultConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    collector: CollectorConfig = Field(default_factory=CollectorConfig)
    scheduler: SchedulerConfig = Field(default_factory=SchedulerConfig)
    shortcuts: ShortcutsConfig = Field(default_factory=ShortcutsConfig)
    voice: VoiceConfig = Field(default_factory=VoiceConfig)


def find_config_path(explicit_path: str | Path | None = None) -> Path | None:
    """Locate config.yaml from explicit arg, DUSKER_CONFIG env, cwd, or parent dirs."""
    if explicit_path is not None:
        p = Path(explicit_path).expanduser()
        return p.resolve() if p.is_file() else None
    candidates: list[Path] = []
    env_cfg = os.environ.get("DUSKER_CONFIG")
    if env_cfg:
        candidates.append(Path(env_cfg).expanduser())
    cwd = Path.cwd()
    candidates.extend([cwd / "config.yaml", cwd.parent / "config.yaml"])
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def load_config(path: str | Path | None = None) -> DuskerConfig:
    """Load config.yaml if found, otherwise return validated defaults."""
    cfg_path = find_config_path(path)
    if cfg_path is None:
        return DuskerConfig()
    with cfg_path.open("r", encoding="utf-8") as fh:
        raw: dict[str, Any] = yaml.safe_load(fh) or {}
    return DuskerConfig.model_validate(raw)


def save_config(cfg: DuskerConfig, path: str | Path | None = None) -> Path:
    """Persist validated DuskerConfig back to config.yaml."""
    if path is not None:
        target = Path(path).expanduser().resolve()
    else:
        target = find_config_path(None) or (Path.cwd() / "config.yaml").resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as fh:
        yaml.safe_dump(cfg.model_dump(mode="json"), fh, sort_keys=False, allow_unicode=True)
    return target
