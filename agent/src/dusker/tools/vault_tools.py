"""Stage 2 & memory tools: search_vault and upsert_fact."""

from __future__ import annotations

from typing import Any

from dusker.vault.db import VaultDB


def search_vault_tool(
    db: VaultDB,
    query: str,
    persona: str = "default",
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    """Stage 2 progressive disclosure: returns 1-line summaries, paths, and matching active facts."""
    files = db.search_files(
        query=query,
        persona=persona,
        start_date=start_date,
        end_date=end_date,
        limit=min(max(1, limit), 20),
    )
    facts = db.search_facts(query=query, persona=persona, active_only=True, limit=8)
    return {
        "files": [
            {
                "path": f["path"],
                "doc_date": f["doc_date"],
                "file_type": f["file_type"],
                "summary": f["summary"],
                "tags": f["tags"],
            }
            for f in files
        ],
        "facts": [
            {"id": fa["id"], "fact_text": fa["fact_text"], "created_at": fa["created_at"]}
            for fa in facts
        ],
    }


def upsert_fact_tool(
    db: VaultDB,
    persona: str,
    fact_text: str,
    supersedes_id: int | None = None,
    source_path: str | None = None,
) -> dict[str, Any]:
    fact_id = db.upsert_fact(
        persona=persona,
        fact_text=fact_text.strip(),
        supersedes_id=supersedes_id,
        source_path=source_path,
    )
    return {"fact_id": fact_id, "persona": persona, "supersedes_id": supersedes_id, "status": "saved"}
