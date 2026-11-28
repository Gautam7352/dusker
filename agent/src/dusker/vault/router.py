"""Stage 1 Persona Router (<500 tokens)."""

from __future__ import annotations

from pathlib import Path

from dusker.config import DuskerConfig


def load_persona_prompt(cfg: DuskerConfig, persona: str | None = None) -> str:
    """Load <500 token persona instructions from ~/Worklog_Vault/personas/<name>.md."""
    name = persona or cfg.vault.default_persona
    p_path: Path = cfg.vault.personas_dir / f"{name}.md"
    if not p_path.is_file():
        p_path = cfg.vault.personas_dir / f"{cfg.vault.default_persona}.md"
    if not p_path.is_file():
        return (
            "You are Dusker, a concise local-first worklog assistant. "
            "Use tools to search the vault before answering."
        )
    text = p_path.read_text(encoding="utf-8", errors="replace").strip()
    # Hard cap at ~380 words (~500 tokens) to protect compact 8192-ctx budget
    words = text.split()
    if len(words) > 380:
        text = " ".join(words[:380]) + "\n[Persona truncated to stay within 500-token budget]"
    return text
