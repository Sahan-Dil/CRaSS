# CRaSS — Virtual AI Engineering Office

A portable, Dockerized, multi-project AI software engineering & **live debugging** office with a visual floorplan + Kanban control center, a **multi-provider failover LLM router** (with a live **Google One Pro / Antigravity toggle** + free/ultra-cheap API pool), isolated Git worktrees, deterministic quality gates, VS Code integration, and a single auto-maintained project handbook (`docs/PROJECT_HANDBOOK.md`).

## Supported Target Stacks
- **Next.js / React** (TypeScript & JavaScript)
- **Node.js / NestJS / Express**
- **React Native** (Expo & Bare CLI)
- **Python** (FastAPI & ML workflows)

## Cost-Optimized Multi-Provider Routing (No Lock-In)
- **Google One Pro Toggle (`ENABLE_GOOGLE_ONE_PRO`):** Turn **ON** to use Antigravity frontier models for Tech Lead, SSE & hard Debugging; turn **OFF** (or unsubscribe later) and CRaSS seamlessly falls back to your free/cheap pool with zero downtime.
- **Free Permanent Pool (`$0/mo`):** NVIDIA NIM (DeepSeek-V4 / Qwen Coder), Google AI Studio (Gemini Flash 1M context), Groq (Llama 3.3 70B), and OpenRouter (`:free`).
- **Ultra-Cheap Paid & Private Backup:** DeepSeek Direct (`deepseek-chat` / `deepseek-reasoner`), OpenRouter (one-time `$10` unlocks `1,000 :free req/day` + paid frontier models), and OpenAI.
- **Optional Local Ollama:** Auto-skipped when not running so 16GB laptops stay fast and lightweight.

## Quick Start

### 1. Configure Environment
```powershell
Copy-Item .env.example .env
# Add one or more free/cheap API keys (NVIDIA NIM, Gemini AI Studio, Groq, OpenRouter, or DeepSeek)
```

### 2. Run Natively (Recommended on 16GB Windows Laptops — ~200MB RAM)
```powershell
.\scripts\start-native.ps1
# Open API docs at http://localhost:8100/docs
```

### 3. Run with Docker (Any Machine / Oracle Cloud Always Free 24GB VM)
```bash
docker compose up -d --build

# Or with bundled Ollama container on a GPU server:
DOCKER_OLLAMA_BASE_URL=http://ollama:11434 docker compose --profile with-ollama up -d --build
```

## Build Phases
- [x] **Phase 1:** Foundation, Docker, Persistent Multi-Project SQLite Core, Git Worktrees, Stack Scanner & Templates
- [x] **Phase 2:** Multi-Provider Failover Router, Live Google One Pro Toggle, Credit Guardrails, Log Compressor & Live/DB-Sync Debugger Triage
- [ ] **Phase 3:** LangGraph Engineering Team (SSE, SE, QA, Debugger, Tech Lead, Documenter), Quality Gates & Handbook Updater
- [ ] **Phase 4:** Dual Visual UI (Animated Virtual Office Floorplan + Multi-Project Kanban, Diff Viewer, VS Code Launcher & Tech Lead Console)
- [ ] **Phase 5:** End-to-End Pilot Verification, Docker Smoke Test & Release Polish
