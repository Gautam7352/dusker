"""Incremental disk-first indexer for ~/Worklog_Vault/ (PDF, DOCX/DOC, Office, OCR, Markdown)."""

from __future__ import annotations

import hashlib
import re
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

from dusker.vault.db import VaultDB


TEXT_EXTS = {".md", ".txt", ".log", ".csv", ".json", ".yaml", ".yml", ".html", ".htm", ".xml"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
OFFICE_EXTS = {".docx", ".doc", ".pptx", ".xlsx", ".rtf", ".odt"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_doc_date(path: Path) -> str | None:
    for candidate in (path.stem, path.parent.name):
        m = re.search(r"(\d{4}-\d{2}-\d{2})", candidate)
        if m:
            return m.group(1)
    return None


def summarize_text(text: str, fallback: str) -> str:
    for line in text.splitlines():
        stripped = line.strip().lstrip("#").strip()
        if stripped:
            return stripped[:160]
    return fallback


def _extract_docx_xml_fallback(path: Path) -> str:
    """Zero-dependency fallback to read paragraphs from a .docx ZIP XML."""
    with zipfile.ZipFile(path) as zf:
        if "word/document.xml" not in zf.namelist():
            return ""
        root = ET.fromstring(zf.read("word/document.xml"))
    texts = [el.text for el in root.iter() if el.tag.endswith("}t") and el.text]
    return "\n".join(texts)


def _extract_legacy_doc_strings(path: Path) -> str:
    """Best-effort ASCII/UTF-16 readable text extraction for legacy binary .doc files."""
    raw = path.read_bytes()[:524288]
    ascii_runs = re.findall(rb"[\x20-\x7e]{5,}", raw)
    decoded = " ".join(r.decode("ascii", errors="ignore") for r in ascii_runs)
    return re.sub(r"\s+", " ", decoded).strip()


def extract_document_text(path: Path) -> tuple[str, str]:
    """Extract compact searchable text & file_type without loading huge payloads into RAM."""
    ext = path.suffix.lower()
    if ext in TEXT_EXTS:
        raw = path.read_text(encoding="utf-8", errors="replace")[:131072]
        ftype = "daily_log" if path.parent.name == "daily_logs" else "markdown"
        return raw, ftype

    if ext == ".pdf":
        try:
            import pymupdf

            doc = pymupdf.open(str(path))
            pages_text: list[str] = []
            for idx in range(min(len(doc), 25)):
                pages_text.append(doc[idx].get_text("text"))
            doc.close()
            text = "\n".join(pages_text)[:131072]
            return text or f"[PDF with no selectable text: {path.name}]", "pdf"
        except Exception as exc:
            return f"[PDF metadata only: {path.name}; error={exc}]", "pdf"

    if ext in OFFICE_EXTS:
        ftype = "doc" if ext in (".doc", ".docx", ".odt", ".rtf") else ext.lstrip(".")
        if ext == ".docx":
            try:
                content = _extract_docx_xml_fallback(path)
                if content:
                    return content[:131072], ftype
            except Exception:
                pass
        try:
            from markitdown import MarkItDown

            md = MarkItDown()
            res = md.convert(str(path))
            content = (getattr(res, "text_content", None) or "").strip()
            if content:
                return content[:131072], ftype
        except Exception:
            pass

        if ext == ".doc":
            content = _extract_legacy_doc_strings(path)
            if content:
                return content[:131072], ftype
        return f"[Document metadata only: {path.name}]", ftype

    if ext in IMAGE_EXTS:
        try:
            import numpy as np
            from PIL import Image
            from rapidocr_onnxruntime import RapidOCR

            img = Image.open(path).convert("RGB")
            if img.width > 1280:
                ratio = 1280 / float(img.width)
                img = img.resize((1280, max(1, int(round(img.height * ratio)))), Image.Resampling.LANCZOS)
            ocr = RapidOCR()
            result, _ = ocr(np.array(img))
            lines = [item[1] for item in result] if result else []
            ocr_text = "\n".join(lines).strip()
            return (f"Image OCR ({path.name}):\n{ocr_text}" if ocr_text else f"Image file: {path.name}")[:131072], "image"
        except Exception:
            return f"Image file: {path.name}", "image"

    return f"Attachment file: {path.name}", "attachment"


# Backwards-compatible alias
extract_text_for_index = extract_document_text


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
            content, ftype = extract_document_text(file_path)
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
