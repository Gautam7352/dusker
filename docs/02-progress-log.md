# Dusker Implementation Progress Log

Snapshots of completed phases, architectural decisions, and verification status.

---

## Phase 1: Architecture & Decisions (Completed)
- **Target Platforms:** Windows & macOS
- **Hybrid Stack:** Go lightweight background daemon (`duskerd`) + Python 3.11+ on-demand AI agent & tool worker (`dusker`, 0 MB idle RAM)
- **Check-Ins:** Priority native system notifications (Windows Toast / macOS UserNotifications)
- **Shortcuts:**
  - Hold `F9` for 5 seconds → Master Pause/Resume toggle for all tracking & prompts
  - Triple-press `F9` → Toggle optional Talk-to-Agent mode
- **Voice Provider:** Sarvam AI REST API (`saaras:v4` for STT, `bulbul:v4-flash` for TTS, `en-IN` default)

---

## Milestone 1: SQLite + Vault Skeleton (Completed)
- Added root [config.yaml](../config.yaml), [Makefile](../Makefile), and [.gitignore](../.gitignore).
- Created Python package `dusker` under [agent/pyproject.toml](../agent/pyproject.toml) managed via `uv` (Python 3.12).
- Implemented WAL-mode SQLite + FTS5 schema in [agent/src/dusker/vault/db.py](../agent/src/dusker/vault/db.py):
  - `personas`, `files` + `files_fts`, `facts` + `facts_fts` (with `supersedes_id`), `work_sessions`, and `agent_state`.
- Implemented structured Markdown daily log manager in [agent/src/dusker/vault/markdown.py](../agent/src/dusker/vault/markdown.py), SHA-256 incremental indexer in [agent/src/dusker/vault/indexer.py](../agent/src/dusker/vault/indexer.py), and vault bootstrapper in [agent/src/dusker/vault/bootstrap.py](../agent/src/dusker/vault/bootstrap.py).

---

## Milestone 2: Passive Work Collectors (Completed)
- ActivityWatch REST collector (`localhost:5600/api/0/`) with AFK interval overlap filtering and graceful offline handling: [agent/src/dusker/collector/activitywatch.py](../agent/src/dusker/collector/activitywatch.py).
- Git repository commit & uncommitted status scanner: [agent/src/dusker/collector/git_scan.py](../agent/src/dusker/collector/git_scan.py).
- Cross-platform fallback probe (recently modified workspace files & active desktop processes for Windows/macOS): [agent/src/dusker/collector/system_probe.py](../agent/src/dusker/collector/system_probe.py).
- Digest aggregator & daily log updater respecting `tracking_paused`: [agent/src/dusker/collector/aggregator.py](../agent/src/dusker/collector/aggregator.py).

---

## Milestone 3: Tool Loop, Progressive Disclosure & Sarvam Voice (Completed)
- Stage 1 Persona Router (`<500` tokens): [agent/src/dusker/vault/router.py](../agent/src/dusker/vault/router.py).
- Strict JSON tool schemas + Pydantic validation + `[y/N]` human-in-the-loop safety gate: [agent/src/dusker/tools/registry.py](../agent/src/dusker/tools/registry.py).
- Stage 2 & 3 tools: `search_vault`, `upsert_fact`, `inspect_file_outline`, `read_file_section`, `process_image_or_screen` (`mss` + `Pillow <=1280px` + `RapidOCR`), `gui_interact` (Windows UIA / macOS System Events).
- OpenAI-compatible local LLM client (`gemma4:e4b`, `num_ctx: 8192`, `num_thread: 6`) and bounded tool loop with offline FTS5 fallback: [agent/src/dusker/llm/client.py](../agent/src/dusker/llm/client.py), [agent/src/dusker/llm/loop.py](../agent/src/dusker/llm/loop.py).
- Sarvam AI voice STT/TTS client & microphone/playback helpers: [agent/src/dusker/voice/sarvam.py](../agent/src/dusker/voice/sarvam.py).
- Interactive check-in & talk workflows + CLI (`init-vault`, `index`, `status`, `collect`, `checkin`, `ask`, `talk`, `pause`, `talk-toggle`): [agent/src/dusker/scheduler/checkin.py](../agent/src/dusker/scheduler/checkin.py), [agent/src/dusker/cli.py](../agent/src/dusker/cli.py).

---

## Milestone 4: Go Daemon, Shortcuts & OS Triggers (Completed)
- Lightweight Go daemon (`duskerd`) built under [daemon/cmd/duskerd/main.go](../daemon/cmd/duskerd/main.go).
- `F9` state machine (`F9Detector` in [daemon/internal/hotkey/detector.go](../daemon/internal/hotkey/detector.go)) with Windows `GetAsyncKeyState` and macOS `CGEventSourceKeyState` backends:
  - Hold `F9` for 5 seconds → master pause/resume toggle.
  - Triple-press `F9` within 900ms → toggle Talk-to-Agent mode and launch `dusker talk`.
- Cross-platform priority notifications in [daemon/internal/notify/notify.go](../daemon/internal/notify/notify.go).
- Tick scheduler (`EvaluateTick` in [daemon/internal/scheduler/scheduler.go](../daemon/internal/scheduler/scheduler.go)) enforcing 5:00 AM morning plan, customizable 3h no-update check-ins, evening standup, and periodic collection.
- OS startup registration helpers: [scripts/install_windows_task.ps1](../scripts/install_windows_task.ps1) and [scripts/install_macos_launchd.sh](../scripts/install_macos_launchd.sh).

---

## Verification Snapshot (2026-11-28)
- **Python tests (`uv run pytest ../tests -v`):** `12 passed` across [tests/test_vault_db.py](../tests/test_vault_db.py), [tests/test_collector.py](../tests/test_collector.py), and [tests/test_tools_and_voice.py](../tests/test_tools_and_voice.py).
- **Go tests (`go test ./... -v`):** `PASS` for `internal/hotkey` (`TestHoldF9FiveSecondsTriggersMasterPauseOnce`, `TestTriplePressF9TriggersTalkToggle`) and `internal/scheduler` (`TestEvaluateTickRespectsPauseAndSchedules`).
- **Go build:** `daemon/bin/duskerd.exe` compiled cleanly.
