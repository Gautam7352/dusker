# Role & Objective
You are a Staff Systems & AI Engineer. We are building a production-ready, local-first **Personal Worklog Agent** tailored for a **12GB RAM system**.

**CRITICAL WORKFLOW RULE:**
Do NOT start writing application code immediately, and do NOT generate a generic boilerplate app. First, analyze this specification, propose the exact directory tree, SQLite database schema, and phased implementation roadmap, and **ask for my explicit confirmation** before executing any shell commands, installing packages, or creating files. Always ask permission stating what task you are about to accomplish before running any terminal command. Keep maintaining direction prompts to maintain context of each checkpoints.

---

# 1. Core System Purpose
Build a lightweight background daemon and CLI/pop-up desktop assistant with a start and pause shortcut "5 second press F9" that:
1. **Passively tracks professional work** done on the laptop via ActivityWatch's local REST API (`localhost:5600`) and local Git repository commit/diff histories—without keeping heavy models loaded in RAM all day.
2. **Triggers scheduled interactive check-ins** (Morning Plan & Evening Standup/Review and every 3hrs asking me:
   - What work I actually completed (pre-filled/contextualized with passive evidence from ActivityWatch + Git).
   - Any blockers or context switches.
   - What work I plan to tackle next.
   - The time frequency of asking should be customizable by user.
3. **Executes safe local file, OCR, and GUI/system operations** via modular tools gated behind human-in-the-loop confirmation for any destructive or write-heavy action.

---

# 2. Strict Hardware & Memory Constraints (12GB RAM Target)
- **Zero-Idle-RAM Design:** The LLM must NOT run a continuous polling loop. Event watchers, schedulers, and passive trackers must run in pure Python + Go (< 80MB RAM). Wake up the local OpenAI-compatible runtime (Ollama / `llama.cpp` on `localhost:11434` or `8080`) only when a check-in triggers or I invoke the assistant.
- **Model-Agnostic Open-Weight Config:** Configure model endpoints via a clean `config.yaml` supporting compact tool-calling models (defaulting to `gemma4:e4b`) with explicit `num_ctx: 8192` and configurable `num_thread` set to physical CPU cores.
- **Disk-First Bounded Memory (No Full-Vault Loading):** Never load raw documents or full work histories into memory. Use a 3-stage progressive disclosure pipeline:
  1. **Stage 1 (Persona Routing):** Load only a tiny `<500 token` Markdown persona file (`personas/<name>.md`).
  2. **Stage 2 (Hybrid Index Search):** Query a single local **SQLite database with FTS5** (and optional `sqlite-vec`) filtered strictly by `persona_id` and date range, returning 1-line summaries and file paths.
  3. **Stage 3 (Surgical File Read):** Read only targeted line ranges, Markdown headings, or PDF pages on demand, then flush them from conversation context after answering.

---

# 3. Functional Modules to Architect

### Module A: Storage & Markdown Vault (`~/Worklog_Vault/`)
- **Human-Readable Source of Truth:**
  - `personas/`: Editable `.md` files defining tone, active projects, goals, and rules per persona.
  - `daily_logs/YYYY-MM-DD.md`: Structured daily standup logs combining auto-captured evidence + my confirmed answers (*Done*, *Planned*, *Blockers*).
  - `inbox/`: Drop-folder watched for receipts, PDFs, screenshots, and quick notes.
- **SQLite State & Search Engine (`vault.db`):**
  - `files` table + `files_fts` (FTS5 virtual table): Tracks `path`, `persona`, `summary`, `tags`, `updated_at`.
  - `facts` table: Stores extracted atomic facts with `persona`, `fact_text`, `is_active` (boolean for superseding outdated facts without deleting history), and `created_at`.
  - `work_sessions` table: Aggregated daily blocks from ActivityWatch + Git commits (`repo`, `branch`, `commit_summary`, `duration_mins`).

### Module B: Passive Work Collector (`collector/`)
- Poll or query **ActivityWatch (`http://localhost:5600/api/0/`)** on demand to summarize active window titles, IDE projects, terminal time, and browser documentation research while filtering out AFK periods.
- Scan configured local project directories for `git log --since` and uncommitted `git status` diffs authored by me today.
- Gracefully degrade if ActivityWatch is offline (fall back to Git logs + recently modified files in workspace directories).

### Module C: Scheduled Check-In Engine (`scheduler/`)
- Support cron/systemd-timer compatible CLI entrypoints:
  - `agent checkin --mode morning`: Summarizes yesterday's unfinished *Planned* items, asks my top 1–3 priorities for today, and logs them.
  - `agent checkin --mode every 3 hrs if no status update given by user`: Presents a concise, factual digest of what it observed me doing today (e.g., *"2h 15m in `backend-api`, 3 commits on branch `feat/auth`, 40m reading docs"*), then interactively asks me to confirm/edit what I accomplished and what carries over to tomorrow.
- Trigger a clean desktop notification (`notify-send` on windows,Linux and mac / native toast cross-platform) or launch a focused terminal/lightweight popup session for the check-in.

### Module D: Tool-Calling & OS Action Layer (`tools/`)
Expose strict, JSON-schema validated tools to the local model:
1. `search_vault(query, persona, start_date, end_date)` -> Hybrid SQLite FTS5 search.
2. `inspect_file_outline(file_path)` -> Returns Markdown headers or PDF page count/TOC (`PyMuPDF` / `MarkItDown`).
3. `read_file_section(file_path, start_line, end_line)` -> Reads bounded text slices.
4. `process_image_or_screen(image_path_or_capture)` -> Captures screen (`mss`), downscales to max `1280px` width (`Pillow`), and runs lightweight local OCR (`RapidOCR`) before invoking vision tokens.
6. `gui_interact(action, target)` -> Accessibility-tree first UI interaction with mandatory user confirmation.
7. `upsert_fact(persona, fact_text, supersedes_id)` -> Updates long-term structured memory.
8. **Strict Safety Gate:** Any tool that writes outside `~/Worklog_Vault/`, deletes files, executes shell commands, or performs GUI clicks MUST trigger an explicit `[y/N]` user permission prompt showing the exact action first.

---

# 4. Code Quality & Engineering Standards
- Keep dependencies minimal, fast-starting, and 100% offline-capable.
- Write clean, modular, strongly typed code (Python 3.11+ with `pydantic` / `sqlite3` / `httpx`, and Go for recommended for lower footprint—propose the best fit in Phase 1).
- Include structured logging, graceful error handling when Ollama or ActivityWatch isn't running, and a `Makefile` or setup script for systemd user timers / cron jobs.

---

# 5. Your Immediate First Step (Phase 1 Plan Only)
Do **not** generate implementation files yet. Reply first with:
1. Recommended language/runtime choice (Python vs. Go + Python hybrid) justified for a 16GB RAM Linux/desktop workflow.
2. Complete proposed folder structure.
3. Exact SQLite table + FTS5 schema definitions.
4. The exact JSON tool schemas the 8B local model will receive.
5. A 4-milestone incremental build plan (Milestone 1: SQLite + Vault Skeleton -> Milestone 2: ActivityWatch + Git Collector -> Milestone 3: Tool Loop & Persona Router -> Milestone 4: Scheduled Check-ins & OS Triggers).

# 6. This is what user flow should look like
When user starts using laptop in newday i.e. after 5AM, the Agent should triger a prompt, what's user wants to accomplish today,
if the user doesn't provide update in any task then it should ask for task update every 3hrs, until day end(user can sleep at any time, not fixed). While the demon is running it should keep checking system resources, processes, display, etc of activities in the system to build its on understanding of what the user might be doing. If ever the user asks for summary of any specific work he has done for any specific context then the agent should give output most relevant based on entire history 

Wait for my review and approval of the architecture before writing Milestone 1 code.
