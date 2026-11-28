# Dusker — Local-First Personal Worklog, Chat & Career Agent

A lightweight, privacy-first personal worklog daemon, multi-turn vault chat, and tailored resume studio designed for **12GB RAM Windows & macOS** machines.

## Architecture

- **Go Background Daemon (`daemon/bin/duskerd`):** Always-on (~15–25 MB RSS) hotkey listener (`F9`), check-in scheduler (5:00 AM morning plan, customizable 3h no-update check-in, evening standup), and native priority notifications.
- **Python On-Demand Agent (`agent/src/dusker/`):** Spawns only when needed (`0 MB` idle RAM) for ActivityWatch/Git passive collection, 3-stage SQLite FTS5 progressive disclosure, local OCR (`RapidOCR`), Sarvam Voice STT/TTS, multi-turn chat, Resume Studio, and the local web dashboard.
- **Local Vault (`~/Worklog_Vault/`):** Human-readable Markdown logs (`daily_logs/`, `personas/`, `inbox/`, `resumes/`) backed by WAL-mode SQLite (`vault.db`).

## Quickstart

### 1. Configure
Copy the template and set your watched Git repositories:
```bash
cp config.example.yaml config.yaml
```

### 2. Setup, Build & Launch Everything
- **Windows:**
  ```powershell
  .\dusker.cmd setup
  .\dusker.cmd init-vault
  .\dusker.cmd restart      # Compiles Go daemon, syncs Python, starts daemon + dashboard
  ```
- **macOS / Linux:**
  ```bash
  ./dusker.sh setup
  ./dusker.sh init-vault
  ./dusker.sh restart
  ```
- Or using `make`:
  ```bash
  make setup && make init-vault && make restart
  ```

Open **`http://127.0.0.1:7860`** in your browser for:
- **Overview & Check-In:** Today's stats, interactive browser check-in, and daily logs.
- **Chat with Data:** Multi-turn chat grounded in your commits, logs, facts, and proof-of-work documents.
- **Proof of Work:** Drag-and-drop `PDF`, `DOCX`/`DOC`, `PPTX`, `XLSX`, `PNG`/`JPG` (OCR), and `MD`/`TXT` files into `inbox/`.
- **Resume Studio:** Paste/upload a Job Description, view ATS keyword match %, preview your tailored resume, and download **PDF**, **DOCX**, **Markdown**, or **HTML**.
- **Health & Settings:** Live component health, 1-click Ollama model switcher, priority notification tester, and `config.yaml` editor.

## Global Shortcuts
- **Hold `F9` for 5 seconds:** Master Pause / Resume (pauses all tracking and scheduled prompts).
- **Press `F9` 3 times:** Toggle Talk-to-Agent mode (Sarvam AI `saaras:v4` STT + `bulbul:v4-flash` TTS when `SARVAM_API_KEY` is set, with text fallback).

## CLI Commands
```bash
cd agent
uv run dusker --config ../config.yaml doctor
uv run dusker --config ../config.yaml collect
uv run dusker --config ../config.yaml checkin --mode morning
uv run dusker --config ../config.yaml chat
uv run dusker --config ../config.yaml resume --jd-file ../jd.txt --role "Senior Systems Engineer"
uv run dusker --config ../config.yaml dashboard
```

## Testing
```bash
make test
# or: .\dusker.cmd test
```
