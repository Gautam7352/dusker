"""Incremental disk-first indexer for ~/Worklog_Vault/."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from dusker.vault.db import VaultDB


TEXT_EXTS = {".md", ".txt", ".log", ".csv", ".json", ".yaml", ".yml"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_doc_date(path: Path) -> str | None:
    m = re.search(r"(\d{4}-\d{2}-\d{2})", path.stem)
    return m.group(1) if m else None


def summarize_text(text: str, fallback: str) -> str:
    for line in text.splitlines():
        stripped = line.strip().lstrip("#").strip()
        if stripped:
            return stripped[:160]
    return fallback


def extract_text_for_index(path: Path) -> tuple[str, str]:
    """Extract compact searchable text & file_type without loading huge payloads into RAM."""
    ext = path.suffix.lower()
    if ext in TEXT_EXTS:
        # Cap indexed preview to 128 KB per file for bounded memory
        raw = path.read_text(encoding="utf-8", errors="replace")[:131072]
        ftype = "daily_log" if path.parent.name == "daily_logs" else "markdown"
        return raw, ftype

    if ext == ".pdf":
        try:
            import fitz  # PyMuPDF (lazy import)

            doc = fitz.open(str(path))
            pages_text: list[str] = []
            for idx in range(min(len(doc), 15)):
                pages_text.append(doc[idx].get_text("text"))
            doc.close()
            return "\n".join(pages_text)[:131072], "pdf"
        except Exception as exc:
            return f"[PDF metadata only: {path.name}; error={exc}]", "pdf"

    if ext in IMAGE_EXTS:
        return f"Image file: {path.name}", "image"

    return f"Binary/other file: {path.name}", "note"


def index_vault(vault_root: Path, db: VaultDB, default_persona: str = "default") -> dict[str, int]:
    """Scan daily_logs/ and inbox/ incrementally; skip files with unchanged SHA-256."""
    stats = {"indexed": 0, "skipped": 0, "personas": 0}

    personas_dir = vault_root / "personas"
    if personas_dir.is_dir():
        for md in sorted(personas_dir.glob("*.md")):
            text = md.read_text(encoding="utf-8", errors="replace")
            token_est = max(1, len(text.split()) * 4 // 3)
            db.upsert_persona(md.stem, md.stem.capitalize(), str(md), token_est)
            stats["personas"] += 1

    scan_dirs = [vault_root / "daily_logs", vault_root / "inbox"]
    for folder in scan_dirs:
        if not folder.is_dir():
            continue
        for file_path in sorted(folder.rglob("*")):
            if not file_path.is_file():
                continue
            digest = sha256_file(file_path)
            str_path = str(file_path.resolve())
            if db.get_file_hash(str_path) == digest:
                stats["skipped"] += 1
                continue
            content, ftype = extract_text_for_index(file_path)
            summary = summarize_text(content, file_path.name)
            doc_date = extract_doc_date(file_path)
            tags = f"{ftype} {file_path.parent.name}"
            db.upsert_file(
                path=str_path,
                persona=default_persona,
                doc_date=doc_date,
                file_type=ftype,
                summary=summary,
                tags=tags,
                content_hash=digest,
                indexed_content=content,
            )
            stats["indexed"] += 1

    return stats
