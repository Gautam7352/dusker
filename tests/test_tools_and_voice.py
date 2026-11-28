"""Unit tests for Milestone 3: Tool loop, safety gate, file slicing, OCR, and Sarvam voice."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx
from PIL import Image, ImageDraw

from dusker.config import DuskerConfig, VaultConfig, VoiceConfig
from dusker.llm.client import LocalLLMClient
from dusker.llm.loop import run_agent_turn
from dusker.tools.registry import TOOL_SCHEMAS, ToolExecutor
from dusker.vault.bootstrap import bootstrap_vault
from dusker.vault.db import VaultDB
from dusker.voice.sarvam import SarvamVoiceClient


def test_tool_schemas_valid_openai_format() -> None:
    names = [t["function"]["name"] for t in TOOL_SCHEMAS]
    assert names == [
        "search_vault",
        "inspect_file_outline",
        "read_file_section",
        "process_image_or_screen",
        "gui_interact",
        "upsert_fact",
    ]


def test_safety_gate_blocks_denied_gui_and_outside_reads(tmp_path: Path) -> None:
    cfg = DuskerConfig(vault=VaultConfig(path=str(tmp_path / "Vault")))
    bootstrap_vault(cfg)
    db = VaultDB(cfg.vault.db_path)

    outside_file = tmp_path / "secret.txt"
    outside_file.write_text("top secret", encoding="utf-8")

    denied_exec = ToolExecutor(cfg, db, confirm_fn=lambda _: False)
    res_gui = json.loads(denied_exec.execute("gui_interact", {"action": "click", "target": "Notepad"}))
    assert res_gui["denied"] is True

    res_read = json.loads(
        denied_exec.execute(
            "read_file_section",
            {"file_path": str(outside_file), "start_line": 1, "end_line": 5},
        )
    )
    assert res_read["denied"] is True

    allowed_exec = ToolExecutor(cfg, db, confirm_fn=lambda _: True)
    res_ok = json.loads(
        allowed_exec.execute(
            "read_file_section",
            {"file_path": str(outside_file), "start_line": 1, "end_line": 5},
        )
    )
    assert "top secret" in res_ok["content"]


def test_llm_tool_loop_progressive_disclosure(tmp_path: Path) -> None:
    cfg = DuskerConfig(vault=VaultConfig(path=str(tmp_path / "Vault")))
    bootstrap_vault(cfg)
    db = VaultDB(cfg.vault.db_path)
    note = cfg.vault.inbox_dir / "architecture.md"
    note.write_text("# Auth Design\nWe use rotating refresh tokens.\n", encoding="utf-8")

    from dusker.vault.indexer import index_vault

    index_vault(cfg.vault.resolved_path, db, "default")

    turn_count = {"n": 0}

    def llm_handler(request: httpx.Request) -> httpx.Response:
        turn_count["n"] += 1
        if turn_count["n"] == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "search_vault",
                                            "arguments": json.dumps({"query": "refresh tokens", "persona": "default"}),
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        if turn_count["n"] == 2:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "tool_calls": [
                                    {
                                        "id": "call_2",
                                        "type": "function",
                                        "function": {
                                            "name": "read_file_section",
                                            "arguments": json.dumps(
                                                {"file_path": str(note), "start_line": 1, "end_line": 5}
                                            ),
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "You documented rotating refresh tokens in inbox/architecture.md.",
                        }
                    }
                ]
            },
        )

    client = LocalLLMClient(cfg.llm, transport=httpx.MockTransport(llm_handler))
    res = run_agent_turn(cfg, db, "How did we design auth?", client=client)
    assert res["ok"] is True
    assert res["tools_used"] == ["search_vault", "read_file_section"]
    assert "rotating refresh tokens" in res["answer"]


def test_image_downscale_and_ocr(tmp_path: Path) -> None:
    cfg = DuskerConfig(vault=VaultConfig(path=str(tmp_path / "Vault")))
    bootstrap_vault(cfg)
    db = VaultDB(cfg.vault.db_path)

    img_path = tmp_path / "wide.png"
    img = Image.new("RGB", (2000, 400), color="white")
    draw = ImageDraw.Draw(img)
    draw.text((40, 150), "DUSKER TEST", fill="black")
    img.save(img_path)

    executor = ToolExecutor(cfg, db)
    out = json.loads(
        executor.execute(
            "process_image_or_screen",
            {"image_path": str(img_path), "save_to_inbox": True},
        )
    )
    assert out["width"] == 1280
    assert Path(out["saved_path"]).exists()


def test_sarvam_stt_and_tts_rest_client(monkeypatch) -> None:
    monkeypatch.setenv("SARVAM_API_KEY", "test-sarvam-key")
    fake_wav = b"RIFF....WAVEfmt "

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("api-subscription-key") == "test-sarvam-key"
        if request.url.path == "/speech-to-text":
            return httpx.Response(200, json={"request_id": "1", "transcript": "Finished API routing"})
        if request.url.path == "/text-to-speech":
            b64 = base64.b64encode(fake_wav).decode("ascii")
            return httpx.Response(200, json={"request_id": "2", "audios": [b64]})
        return httpx.Response(404)

    vc = SarvamVoiceClient(VoiceConfig(), transport=httpx.MockTransport(handler))
    assert vc.transcribe_wav(fake_wav) == "Finished API routing"
    assert vc.synthesize_wav("Logged your update.") == fake_wav
