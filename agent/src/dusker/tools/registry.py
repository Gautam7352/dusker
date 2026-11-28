"""Strict JSON tool schemas, Pydantic validation, and [y/N] human-in-the-loop safety gate."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from dusker.config import DuskerConfig
from dusker.tools.file_tools import inspect_file_outline, read_file_section, resolve_vault_or_path
from dusker.tools.gui_tools import gui_interact
from dusker.tools.vault_tools import search_vault_tool, upsert_fact_tool
from dusker.tools.vision_tools import process_image_or_screen
from dusker.vault.db import VaultDB


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_vault",
            "description": (
                "Stage 2 hybrid FTS5 search over indexed vault files and active facts. "
                "Returns 1-line summaries, file paths, and matching facts."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Keywords or FTS5 query terms."},
                    "persona": {"type": "string", "description": "Persona ID filter (e.g. 'default')."},
                    "start_date": {"type": "string", "description": "Optional inclusive start date YYYY-MM-DD."},
                    "end_date": {"type": "string", "description": "Optional inclusive end date YYYY-MM-DD."},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 8},
                },
                "required": ["query", "persona"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_file_outline",
            "description": (
                "Stage 3 pre-read: returns Markdown headings with line numbers, "
                "or PDF page count and table of contents."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {"type": "string", "description": "Absolute or vault-relative file path."},
                },
                "required": ["file_path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file_section",
            "description": (
                "Stage 3 surgical read: reads a bounded slice of lines (Markdown/text) "
                "or page range (PDF)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {"type": "string", "description": "Path to file."},
                    "start_line": {"type": "integer", "minimum": 1},
                    "end_line": {"type": "integer", "minimum": 1},
                },
                "required": ["file_path", "start_line", "end_line"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "process_image_or_screen",
            "description": (
                "Captures the current screen (when image_path is null) or loads an image, "
                "downscales to <=1280px width, and runs local RapidOCR."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "image_path": {"type": ["string", "null"]},
                    "save_to_inbox": {"type": "boolean", "default": False},
                },
                "required": ["image_path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gui_interact",
            "description": (
                "Accessibility-tree first GUI interaction. Mutating actions ALWAYS require "
                "explicit user [y/N] confirmation."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["inspect_tree", "click", "type_text", "hotkey"]},
                    "target": {"type": "string"},
                    "text": {"type": "string"},
                },
                "required": ["action", "target"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "upsert_fact",
            "description": "Stores a concise long-term atomic fact for a persona, optionally superseding an old fact ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "persona": {"type": "string"},
                    "fact_text": {"type": "string"},
                    "supersedes_id": {"type": ["integer", "null"]},
                    "source_path": {"type": ["string", "null"]},
                },
                "required": ["persona", "fact_text"],
                "additionalProperties": False,
            },
        },
    },
]


class SearchVaultArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str
    persona: str = "default"
    start_date: str | None = None
    end_date: str | None = None
    limit: int = Field(default=8, ge=1, le=20)


class InspectOutlineArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_path: str


class ReadSectionArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_path: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)


class ProcessImageArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    image_path: str | None = None
    save_to_inbox: bool = False


class GuiInteractArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["inspect_tree", "click", "type_text", "hotkey"]
    target: str
    text: str | None = None


class UpsertFactArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    persona: str
    fact_text: str
    supersedes_id: int | None = None
    source_path: str | None = None


def default_confirm_prompt(action_summary: str) -> bool:
    """Explicit [y/N] human-in-the-loop safety gate."""
    try:
        ans = input(f"\n[SAFETY GATE] Allow action?\n  {action_summary}\nProceed? [y/N]: ").strip().lower()
        return ans in ("y", "yes")
    except EOFError:
        return False


def is_within_dir(target: Path, parent: Path) -> bool:
    try:
        target.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


class ToolExecutor:
    """Validates and executes tool calls behind the strict safety gate."""

    def __init__(
        self,
        cfg: DuskerConfig,
        db: VaultDB,
        confirm_fn: Callable[[str], bool] | None = None,
    ) -> None:
        self.cfg = cfg
        self.db = db
        self.confirm_fn = confirm_fn or default_confirm_prompt

    def execute(self, name: str, raw_args: dict[str, Any] | str) -> str:
        args_dict = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
        vault_root = self.cfg.vault.resolved_path

        try:
            if name == "search_vault":
                a = SearchVaultArgs.model_validate(args_dict)
                out = search_vault_tool(
                    self.db,
                    query=a.query,
                    persona=a.persona,
                    start_date=a.start_date,
                    end_date=a.end_date,
                    limit=a.limit,
                )
                return json.dumps(out, ensure_ascii=False)

            if name == "inspect_file_outline":
                a = InspectOutlineArgs.model_validate(args_dict)
                target = resolve_vault_or_path(vault_root, a.file_path)
                if not is_within_dir(target, vault_root):
                    if not self.confirm_fn(f"inspect_file_outline outside vault: {target}"):
                        return json.dumps({"denied": True, "reason": "User denied access outside vault."})
                return json.dumps(inspect_file_outline(vault_root, str(target)), ensure_ascii=False)

            if name == "read_file_section":
                a = ReadSectionArgs.model_validate(args_dict)
                target = resolve_vault_or_path(vault_root, a.file_path)
                if not is_within_dir(target, vault_root):
                    if not self.confirm_fn(f"read_file_section outside vault: {target}"):
                        return json.dumps({"denied": True, "reason": "User denied access outside vault."})
                return json.dumps(
                    read_file_section(vault_root, str(target), a.start_line, a.end_line),
                    ensure_ascii=False,
                )

            if name == "process_image_or_screen":
                a = ProcessImageArgs.model_validate(args_dict)
                if a.image_path is None:
                    if not self.confirm_fn("Capture current screen and run local OCR"):
                        return json.dumps({"denied": True, "reason": "User denied screen capture."})
                return json.dumps(
                    process_image_or_screen(
                        vault_root=vault_root,
                        inbox_dir=self.cfg.vault.inbox_dir,
                        image_path=a.image_path,
                        save_to_inbox=a.save_to_inbox,
                    ),
                    ensure_ascii=False,
                )

            if name == "gui_interact":
                a = GuiInteractArgs.model_validate(args_dict)
                if a.action != "inspect_tree":
                    desc = f"gui_interact(action={a.action!r}, target={a.target!r}, text={a.text!r})"
                    if not self.confirm_fn(desc):
                        return json.dumps({"denied": True, "reason": "User denied GUI action."})
                return json.dumps(gui_interact(a.action, a.target, a.text), ensure_ascii=False)

            if name == "upsert_fact":
                a = UpsertFactArgs.model_validate(args_dict)
                return json.dumps(
                    upsert_fact_tool(
                        self.db,
                        persona=a.persona,
                        fact_text=a.fact_text,
                        supersedes_id=a.supersedes_id,
                        source_path=a.source_path,
                    ),
                    ensure_ascii=False,
                )

            return json.dumps({"error": f"Unknown tool: {name}"})
        except Exception as exc:
            return json.dumps({"error": str(exc)})
