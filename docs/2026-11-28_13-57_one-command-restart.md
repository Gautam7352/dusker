# Progress Snapshot — 2026-11-28 13:57 — One-Command Rebuild & Restart

- **Timestamp:** `2026-11-28 13:57 IST`
- **Task:** Simple One-Command Recompile & Restart for Backend + Frontend

## Changes Completed
1. Added [scripts/restart.ps1](../scripts/restart.ps1) (Windows PowerShell) and [scripts/restart.sh](../scripts/restart.sh) (macOS/Linux):
   - Gracefully stops running `duskerd` and `dusker dashboard` processes (preventing binary/venv file-lock errors).
   - Recompiles `daemon/bin/duskerd` (`go build`) and syncs the Python environment (`uv sync --python 3.12 --extra dev`), with `-NoBuild` / `--no-build` and `-StopOnly` / `--stop` flags.
   - Starts both backend (`duskerd`) and frontend (`dusker dashboard` on `http://127.0.0.1:7860`) in the background with logs in `logs/` (gitignored) and polls `/api/health` to confirm readiness.
2. Added `make restart` and `make stop` targets to [Makefile](../Makefile).
3. Added `logs/` to [.gitignore](../.gitignore).
