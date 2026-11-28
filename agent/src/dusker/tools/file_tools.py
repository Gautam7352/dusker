"""Stage 3 surgical file tools: inspect_file_outline and read_file_section."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


MAX_LINES_PER_READ = 150
MAX_PDF_PAGES_PER_READ = 3


def resolve_vault_or_path(vault_root: Path, raw_path: str) -> Path:
    p = Path(raw_path).expanduser()
    if not p.is_absolute():
        p = vault_root / p
    return p.resolve()


def inspect_file_outline(vault_root: Path, file_path: str) -> dict[str, Any]:
    """Return Markdown headings with line numbers, or PDF page count and TOC."""
    path = resolve_vault_or_path(vault_root, file_path)
    if not path.is_file():
        return {"error": f"File not found: {path}"}

    if path.suffix.lower() == ".pdf":
        import fitz

        doc = fitz.open(str(path))
        toc = [{"level": item[0], "title": item[1], "page": item[2]} for item in doc.get_toc()[:50]]
        info = {
            "file_path": str(path),
            "file_type": "pdf",
            "page_count": len(doc),
            "toc": toc,
        }
        doc.close()
        return info

    headings: list[dict[str, Any]] = []
    line_count = 0
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for idx, line in enumerate(fh, start=1):
            line_count = idx
            m = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
            if m:
                headings.append({"line": idx, "level": len(m.group(1)), "heading": m.group(2)})
    return {
        "file_path": str(path),
        "file_type": "text",
        "total_lines": line_count,
        "headings": headings[:80],
    }


def read_file_section(
    vault_root: Path,
    file_path: str,
    start_line: int,
    end_line: int,
) -> dict[str, Any]:
    """Read bounded line slice (text/Markdown) or bounded page slice (PDF)."""
    path = resolve_vault_or_path(vault_root, file_path)
    if not path.is_file():
        return {"error": f"File not found: {path}"}

    start = max(1, start_line)
    end = max(start, end_line)

    if path.suffix.lower() == ".pdf":
        import fitz

        doc = fitz.open(str(path))
        capped_end = min(len(doc), start + MAX_PDF_PAGES_PER_READ - 1, end)
        pages = []
        for pno in range(start, capped_end + 1):
            pages.append({"page": pno, "text": doc[pno - 1].get_text("text")[:8000]})
        doc.close()
        return {
            "file_path": str(path),
            "start_page": start,
            "end_page": capped_end,
            "pages": pages,
        }

    capped_end = min(end, start + MAX_LINES_PER_READ - 1)
    lines: list[str] = []
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for idx, line in enumerate(fh, start=1):
            if idx < start:
                continue
            if idx > capped_end:
                break
            lines.append(f"{idx}: {line.rstrip()}")
    return {
        "file_path": str(path),
        "start_line": start,
        "end_line": start + len(lines) - 1 if lines else start,
        "content": "\n".join(lines),
    }
