# CRaSS - Virtual AI Engineering Office

A portable, Dockerized, multi-project AI software engineering and **live debugging** office with a chat-first web UI, an embedded visual floorplan + Kanban control panel, a **multi-provider failover LLM router** (with independent live toggles for **Claude Code Pro** and **Google One Pro** plus free/ultra-cheap APIs), central shared `skills/` updated inside this main repo, isolated Git branches (**never auto-committed until you say so**), deterministic quality gates, VS Code integration, and a single auto-maintained project handbook (`docs/PROJECT_HANDBOOK.md`).

## Supported Target Stacks
- **Next.js / React** (TypeScript & JavaScript)
- **Node.js / NestJS / Express**
- **React Native** (Expo & Bare CLI)
- **Python** (FastAPI & ML workflows)

## Cost-Optimized Multi-Provider Routing (Zero Lock-In)
- **Pro Subscription Live Toggles (`ENABLE_CLAUDE_CODE_PRO` & `ENABLE_GOOGLE_ONE_PRO`):** Turn either ON anytime via `.env` or UI. If both are OFF or you unsubscribe later, CRaSS seamlessly routes through your free/cheap API pool.
- **Free Permanent Pool (`$0/mo`):** NVIDIA NIM (DeepSeek-V4 / Qwen Coder), Google AI Studio (Gemini Flash 1M context), Groq (Llama 3.3 70B), and OpenRouter (`:free`).
- **Ultra-Cheap Paid & Private Backup:** DeepSeek Direct, OpenRouter, OpenAI, and Anthropic API.
- **Optional Local Ollama:** Auto-skipped when not running so 16GB laptops stay fast and lightweight.

## Core Safety & Workspace Rules
- **Workspace Root + Multi-Project:** Select one workspace root folder and create or attach multiple local Git project repos inside it.
- **Shared Skills in Main Repo:** All agents read `skills/` from CRaSS and automatically append learned patterns into `skills/learned-patterns.md` so every project improves together.
- **No Auto-Commit:** Agent work is always left uncommitted on a dedicated task branch so you can review every diff in VS Code and commit only when you explicitly approve.

## Quick Start

### 1. Configure Environment
```powershell
Copy-Item .env.example .env
# Enable Claude Code Pro / Google One Pro toggles or add free/cheap API keys
```

### 2. Run Natively (Recommended on 16GB Windows Laptops - ~200MB RAM)
```powershell
.\scripts\start-native.ps1
```

### 3. Run with Docker (Any Machine / Oracle Cloud Always Free 24GB VM)
```bash
docker compose up -d --build
```

## Build Phases
- [x] **Phase 1:** Foundation, Docker, Persistent Multi-Project SQLite Core, Git Worktrees, Stack Scanner & Templates
- [x] **Phase 2:** Multi-Provider Failover Router, Live Claude Code Pro & Google One Pro Toggles, Credit Guardrails, Log Compressor & Live/DB-Sync Debugger
- [x] **Phase 3:** Workspace Multi-Project Creator, Shared CRaSS `skills/`, Context Project Chatbot, Full Agent Pipeline (SSE -> SE -> Gates -> QA -> Tech Lead -> Human Review), Handbook Updater & Explicit-Only Commit
- [x] **Phase 4:** Unified Local Chat-First Web UI with Embedded Virtual Office Floorplan, Task Dashboard, Diff Viewer, VS Code Launcher & Pro Toggles
- [x] **Phase 5:** Real Agentic Tool Loop (`search_code`, `read_file`, `list_files`, strictly read-only SQL with whitespace anomaly detection), Deep Workspace Indexer (`Scan & Learn Codebase`), Unified Default Master Project & Logical Projects on Shared Workspace
- [x] **Phase 6:** Real Execution Engine (Multi-Step Tool-Driven SE & Debugger Loop, Real `.log` Trace Reader, Surgical `edit_file`, Live Script & Test Runner `run_command`, Real Child-Repo `tsc`/`eslint`/`jest`/`pytest` Quality Gates & 1-Click Tech Lead Rework Loop)
- [x] **Phase 7:** Multi-Repo Git & GitHub Integration (`gh` CLI: Create GitHub Cards/Issues, Pull Cards into CRaSS Tasks, Create PRs, Strict AI Tech Lead PR Reviews, Post Review to GitHub & Owner-Confirmed PR Merge)
