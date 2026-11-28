# Progress Snapshot — 2026-11-28 14:00 — Cross-Platform Make & Task Runner

- **Timestamp:** `2026-11-28 14:00 IST`
- **Task:** Fix `make` Commands & Provide Zero-Dependency Task Runners (`dusker.cmd` / `dusker.sh`)

## Root Cause & Fixes
1. `make` was not installed on Windows `PATH`, and [Makefile](../Makefile) previously used Unix-only binary paths (`bin/duskerd` without `.exe` on Windows and missing `--config ../config.yaml` / `-agent-dir agent`).
2. Updated [Makefile](../Makefile) to detect `Windows_NT` cleanly (`EXE := .exe`, `RUN_DAEMON`, `restart`, `stop`, `dashboard`, `collect`, `status`, `init-vault`, `test`, `setup`, `build-daemon`).
3. Populated zero-dependency task runners [dusker.cmd](../dusker.cmd) (Windows) and [dusker.sh](../dusker.sh) (macOS/Linux) so every command works with or without GNU `make`.
4. Installed GNU `make` on Windows so `make <target>` commands execute directly from PowerShell.
