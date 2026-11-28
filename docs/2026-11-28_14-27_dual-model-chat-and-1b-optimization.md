# Progress Snapshot — 2026-11-28 14:27 — Dual-Model Routing & Compact Chat Optimization

- **Timestamp:** `2026-11-28 14:27 IST`
- **Task:** Optimize Chat/Voice for `llama3.2:1b` & Add Optional Dual-Model Routing (`resume_model`)

## Changes Completed
1. **Compact-Model Chat Optimization (`agent/src/dusker/llm/loop.py`):**
   - Added `is_compact_model` (`<=2B` models such as `llama3.2:1b`). When Stage 2+3 context is pre-injected (`inject_context=True`), compact models bypass the 6-tool schema payload, cutting prompt tokens and eliminating tool-call misfires while preserving full `TOOL_SCHEMAS` for `gemma4:e4b` and `3B+` models.
2. **Dual-Model Routing & JSON Mode for Resume Studio (`config.py`, `client.py`, `resume/builder.py`):**
   - Added `llm.resume_model` setting (auto-selects `gemma4:e4b` when pulled on Ollama, falling back cleanly to `llm.model`).
   - Added `response_format={"type": "json_object"}` (with HTTP 400 fallback) and surfaced `model_used` + `llm_tailored` status in the Resume Studio UI.
3. **Unified Voice + Dashboard Chat (`scheduler/checkin.py`, `web/index.html`):**
   - Switched `run_talk_session` (`3× F9` / `dusker talk`) to use `run_chat_turn(..., session_id="voice")` so Sarvam voice conversations share multi-turn memory and appear in the Dashboard (`Session: Voice (Sarvam)`).
4. **Tests & Verification:**
   - Added `test_compact_model_detection_and_resume_model_fallback` in [test_chat_and_resume.py](../tests/test_chat_and_resume.py).
