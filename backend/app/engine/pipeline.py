import json
import re
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from app.config import Settings
from app.db.database import OfficeDB
from app.db.schemas import AgentRole, TaskStatus
from app.engine.gates import run_multi_repo_quality_gates
from app.engine.handbook import update_project_handbook
from app.engine.indexer import load_workspace_knowledge
from app.engine.skills import append_learned_skill, load_context_skills
from app.engine.tools import SKIP_DIRS, tool_read_file
from app.engine.worktree import create_task_worktree, get_worktree_diff, is_git_repo
from app.router.providers import MultiProviderRouter

EventEmitter = Callable[[dict[str, Any]], Awaitable[None]]

JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", re.DOTALL)
PATH_MENTION_RE = re.compile(r"([A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)+/?)")


def _extract_json(text: str) -> Any:
    """Safely extracts a JSON object or array from an LLM response."""
    raw = (text or "").strip()
    match = JSON_BLOCK_RE.search(raw)
    candidate = match.group(1) if match else raw
    try:
        return json.loads(candidate)
    except Exception:
        for open_ch, close_ch in (("{", "}"), ("[", "]")):
            s = candidate.find(open_ch)
            e = candidate.rfind(close_ch)
            if s != -1 and e != -1 and e > s:
                try:
                    return json.loads(candidate[s : e + 1])
                except Exception:
                    continue
    return None


def _list_repo_tree(root: Path, max_files: int = 80) -> list[str]:
    files: list[str] = []
    for p in sorted(root.rglob("*")):
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        if p.is_file():
            files.append(str(p.relative_to(root)).replace("\\", "/"))
            if len(files) >= max_files:
                break
    return files


def _collect_real_source_context(
    worktree_path: Path,
    task_text: str,
    max_total_chars: int = 26000,
) -> tuple[str, list[str]]:
    """
    Deterministically reads REAL source files referenced by the task prompt (and target child repo
    configs/auth/AGENTS.md/style examples) BEFORE SSE plans or SE writes code.
    Prevents agents from ever inventing fake routes, DTO fields, or imports.
    """
    root = worktree_path.resolve()
    files_to_read: list[Path] = []
    detected_child_repos: set[Path] = set()

    def _add_file(fp: Path) -> None:
        if (
            fp.exists()
            and fp.is_file()
            and not fp.name.startswith(".env")
            and fp not in files_to_read
            and fp.stat().st_size < 180_000
        ):
            files_to_read.append(fp)

    # 1. Inspect every file or folder path explicitly mentioned in the task prompt
    for raw_match in PATH_MENTION_RE.findall(task_text):
        cleaned = raw_match.strip().rstrip(".,:;)")
        cand = (root / cleaned).resolve()
        if not str(cand).lower().startswith(str(root).lower()):
            continue
        parts = Path(cleaned).parts
        if parts and (root / parts[0]).is_dir():
            detected_child_repos.add((root / parts[0]).resolve())

        if cand.is_file():
            _add_file(cand)
        elif cand.is_dir():
            # Read key source files inside the mentioned directory (router, handlers, DTOs, services)
            for child in sorted(cand.iterdir(), key=lambda p: p.name.lower()):
                if child.is_file() and child.suffix.lower() in (".ts", ".tsx", ".js", ".jsx", ".py", ".prisma"):
                    _add_file(child)
                elif child.is_dir() and child.name.lower() in ("data", "dto", "types", "service", "services"):
                    for sub in sorted(child.iterdir(), key=lambda p: p.name.lower())[:3]:
                        if sub.is_file():
                            _add_file(sub)

    # 2. For each touched child repo (or root itself), read AGENTS.md, package.json, tsconfig, auth, and 1 test style ref
    target_repos = sorted(detected_child_repos) if detected_child_repos else [root]
    for repo in target_repos[:2]:
        for cfg_name in ("AGENTS.md", "package.json", "tsconfig.json", ".eslintrc.js", ".eslintrc.json", "jest.config.cjs"):
            _add_file(repo / cfg_name)

        # Find auth router/service if auth/login is mentioned in the task
        if any(k in task_text.lower() for k in ("auth", "login", "token", "bearer", "credential")):
            for auth_dir in (repo / "src" / "modules" / "auth", repo / "src" / "auth"):
                if auth_dir.exists() and auth_dir.is_dir():
                    for f in sorted(auth_dir.glob("*.ts"))[:3]:
                        _add_file(f)

        # Find main app router/index so agent sees real API mount prefixes (e.g. /v2/centerforming)
        for entry in (
            repo / "src" / "app.ts",
            repo / "src" / "routes.ts",
            repo / "src" / "router.ts",
            repo / "src" / "index.ts",
            repo / "src" / "modules" / "index.ts",
        ):
            _add_file(entry)

    # 3. Assemble compact numbered excerpts up to max_total_chars
    blocks: list[str] = []
    read_rel_paths: list[str] = []
    used_chars = 0

    for fp in files_to_read[:22]:
        rel = str(fp.relative_to(root)).replace("\\", "/")
        res = tool_read_file(root, rel, start_line=1, end_line=150)
        if "error" in res:
            continue
        snippet = f"=== REAL FILE: {rel} (lines {res['start_line']}-{res['end_line']} of {res['total_lines']}) ===\n{res['content']}"
        if used_chars + len(snippet) > max_total_chars:
            remaining = max_total_chars - used_chars
            if remaining < 400:
                break
            snippet = snippet[:remaining] + "\n... [truncated]"
        blocks.append(snippet)
        read_rel_paths.append(rel)
        used_chars += len(snippet)

    return "\n\n".join(blocks), read_rel_paths


def _apply_file_edits(worktree_path: Path, files: list[dict[str, Any]]) -> list[str]:
    """
    Safely writes generated files inside the task worktree ONLY.
    Enforces: no path traversal, no em-dash characters, and NEVER commits.
    """
    root_resolved = worktree_path.resolve()
    written: list[str] = []
    for item in files:
        rel = str(item.get("path", "")).strip().lstrip("/\\")
        if not rel or ".." in Path(rel).parts:
            continue
        target = (root_resolved / rel).resolve()
        if not str(target).startswith(str(root_resolved)):
            continue
        content = str(item.get("content", "")).replace("\u2014", "-")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        written.append(rel.replace("\\", "/"))
    return written


def _read_current_written_files(worktree_path: Path, written_files: list[str]) -> str:
    blocks: list[str] = []
    for rel in written_files[:6]:
        res = tool_read_file(worktree_path, rel, start_line=1, end_line=220)
        if "content" in res:
            blocks.append(f"=== CURRENT WRITTEN FILE: {rel} ===\n{res['content']}")
    return "\n\n".join(blocks)[:12000]


async def _emit(
    db: OfficeDB,
    emit_cb: Optional[EventEmitter],
    role: str,
    status: str,
    message: str,
    project_id: int,
    task_id: int,
    file_path: Optional[str] = None,
    model_tier: Optional[str] = None,
) -> dict[str, Any]:
    event = db.record_event(
        role=role,
        status=status,
        message=message.replace("\u2014", "-"),
        project_id=project_id,
        task_id=task_id,
        file_path=file_path,
        model_tier=model_tier,
    )
    if emit_cb:
        await emit_cb({"type": "agent_event", "event": event})
    return event


async def run_task_pipeline(
    db: OfficeDB,
    router: MultiProviderRouter,
    cfg: Settings,
    task_id: int,
    require_private: bool = False,
    run_gates: bool = True,
    emit_cb: Optional[EventEmitter] = None,
) -> dict[str, Any]:
    """
    Executes the full CRaSS multi-agent pipeline for a task:
    0. Reads REAL target codebase files, configs, auth, and recent chat findings first
    1. SSE plans exact file edits & real contracts (no invented endpoints/DTOs)
    2. SE (or Debugger) writes real code & tests (NO auto-commit)
    3. Real child-repo Quality Gates run TypeScript / ESLint / Jest / Pytest with retry loop
    4. QA verifies real diff + gate results against acceptance criteria
    5. Tech Lead reviews patterns and updates shared CRaSS skills
    6. Stops at `human_review` (or `blocked` if gates failed) uncommitted for VS Code review!
    """
    task = db.get_task(task_id)
    if not task:
        raise ValueError(f"Task {task_id} not found")
    project = db.get_project(task["project_id"])
    if not project:
        raise ValueError(f"Project {task['project_id']} not found")

    project_path = Path(project["path"])
    skills_dir = cfg.resolved_skills_dir()
    skills_context = load_context_skills(skills_dir, project["primary_stack"])
    workspace_knowledge = load_workspace_knowledge(project_path, cfg.resolved_knowledge_dir())
    saved_notes = project.get("context_notes") or ""

    recent_chat = db.list_chat_messages(project_id=project["id"], limit=6)
    recent_chat_context = "\n\n".join(
        f"[{m['sender']} ({m['mode']})]: {m['content'][:1200]}"
        for m in recent_chat
        if m["sender"] == "assistant"
    )[-4000:]

    agents_md = ""
    if (project_path / "AGENTS.md").exists():
        agents_md = (project_path / "AGENTS.md").read_text(encoding="utf-8", errors="replace")[:3000]
    handbook_md = ""
    hb_file = project_path / project["handbook_path"]
    if hb_file.exists():
        handbook_md = hb_file.read_text(encoding="utf-8", errors="replace")[:2500]

    # Single-repo roots get an isolated Git branch worktree; multi-repo roots bind workspace root
    worktree_path = Path(task["worktree_path"]) if task["worktree_path"] else project_path
    if not task["worktree_path"]:
        if is_git_repo(project_path):
            wt = create_task_worktree(
                project_path, task["id"], task["title"], base_branch=project["default_branch"]
            )
            worktree_path = Path(wt["worktree_path"])
            task = db.update_task(
                task_id, branch_name=wt["branch_name"], worktree_path=wt["worktree_path"]
            ) or task
        else:
            task = db.update_task(
                task_id, branch_name="multi-repo-workspace", worktree_path=str(project_path.resolve())
            ) or task

    repo_files = _list_repo_tree(worktree_path)
    checkpoint: dict[str, Any] = dict(task.get("last_checkpoint") or {})

    # ---- Stage 0.5: Real Source Code Research ----
    await _emit(
        db, emit_cb, "sse", "reading_codebase",
        f"SSE reading real target files & repo configs for task #{task_id}",
        project["id"], task_id, model_tier="tool",
    )
    real_source_context, read_files = _collect_real_source_context(
        worktree_path, f"{task['title']}\n{task['description']}\n{task['acceptance_criteria']}"
    )
    checkpoint["researched_files"] = read_files

    # ---- Stage 1: SSE Planning ----
    db.update_task(task_id, status=TaskStatus.PLANNING, assigned_role=AgentRole.SSE)
    await _emit(
        db, emit_cb, "sse", "planning",
        f"SSE planning task #{task_id} using {len(read_files)} verified source file(s)",
        project["id"], task_id,
    )
    plan_resp = await router.complete(
        role=AgentRole.SSE,
        system_prompt=(
            "You are a Principal Senior Software Engineer (SSE). You MUST base every route path, "
            "DTO field name, import, auth flow, and test command strictly on the REAL SOURCE FILES provided below. "
            "NEVER invent placeholder routes or fake payload fields. Never use em-dash characters. "
            "Return concise JSON with keys: summary, files_to_modify (exact relative paths from workspace root), "
            "test_files, verified_endpoints (list of exact method + path + payload fields from the real code), "
            "migrations, permissions, steps."
        ),
        prompt=(
            f"Project: {project['name']} ({project['primary_stack']})\n"
            f"Task #{task_id} [{task['task_type']}]: {task['title']}\n"
            f"Description:\n{task['description']}\n"
            f"Acceptance Criteria:\n{task['acceptance_criteria']}\n\n"
            f"REAL SOURCE FILES READ FROM WORKSPACE ({len(read_files)} files):\n{real_source_context}\n\n"
            f"Recent Verified Chat Research:\n{recent_chat_context}\n\n"
            f"Workspace Indexed Knowledge:\n{workspace_knowledge}\n\n"
            f"Saved Project Context Notes:\n{saved_notes}\n\n"
            f"Project AGENTS.md:\n{agents_md}\n\n"
            f"Project Handbook:\n{handbook_md}\n\n"
            f"Shared CRaSS Skills:\n{skills_context}\n\n"
            f"Repo Tree Sample:\n{chr(10).join(repo_files[:40])}"
        ),
        temperature=0.1,
        max_tokens=2400,
        project_id=project["id"],
        task_id=task_id,
        require_private=require_private,
    )
    plan_data = _extract_json(plan_resp["content"]) or {"summary": plan_resp["content"][:1200], "steps": []}
    checkpoint["plan"] = plan_data
    db.update_task(task_id, last_checkpoint=checkpoint)

    # ---- Stage 2 & 3: SE / Debugger Coding + Real Child-Repo Quality Gates ----
    builder_role = (
        AgentRole.DEBUGGER
        if task["task_type"] in ("incident_debug", "db_sync")
        else AgentRole.SE
    )
    written_files: list[str] = []
    gate_report: dict[str, Any] = {"passed": True, "results": [], "failed_summary": ""}
    max_retries = max(1, cfg.max_gate_retries)
    gate_error_feedback = ""

    for attempt in range(1, max_retries + 1):
        db.update_task(
            task_id,
            status=TaskStatus.IN_PROGRESS,
            assigned_role=builder_role,
            retry_count=attempt - 1,
        )
        await _emit(
            db, emit_cb, builder_role.value, "coding",
            f"{builder_role.value.upper()} implementing attempt {attempt}/{max_retries}",
            project["id"], task_id,
        )

        retry_block = ""
        if gate_error_feedback:
            current_code = _read_current_written_files(worktree_path, written_files)
            retry_block = (
                f"\n\nYOUR PREVIOUS ATTEMPT FAILED REAL QUALITY GATES! FIX EVERY ERROR BELOW:\n"
                f"{gate_error_feedback}\n\nCURRENT WRITTEN FILES:\n{current_code}"
            )

        code_resp = await router.complete(
            role=builder_role,
            system_prompt=(
                "You are a Senior Software Engineer writing production-ready code. "
                "STRICT RULES:\n"
                "1. Use ONLY the EXACT endpoint paths, HTTP methods, request/response field names, "
                "auth flow, installed packages (check package.json), and TypeScript/ESLint rules from the REAL SOURCE FILES below.\n"
                "2. Write complete, well-typed code with proper TypeScript types (no implicit any or Record indexing errors) "
                "and real passing unit tests that match the repo's Jest/Vitest/Pytest configuration.\n"
                "3. Never use em-dash characters anywhere.\n"
                "4. Respond ONLY with a single JSON object:\n"
                '{"files": [{"path": "relative/path.ts", "content": "complete file content"}], '
                '"short_summary": "1 line summary", "dependencies": [], "migrations": [], "permissions": []}'
            ),
            prompt=(
                f"Task: {task['title']}\nFull Requirements:\n{task['description']}\n\n"
                f"SSE Plan:\n{json.dumps(plan_data, indent=2)}\n\n"
                f"REAL SOURCE FILES FROM CODEBASE:\n{real_source_context}\n\n"
                f"Recent Verified Chat Research:\n{recent_chat_context}\n\n"
                f"Shared Skills:\n{skills_context}"
                + retry_block
            ),
            temperature=0.05,
            max_tokens=8192,
            project_id=project["id"],
            task_id=task_id,
            require_private=require_private,
        )
        code_payload = _extract_json(code_resp["content"]) or {}
        files_spec = code_payload.get("files") if isinstance(code_payload, dict) else []
        if isinstance(files_spec, list) and files_spec:
            newly_written = _apply_file_edits(worktree_path, files_spec)
            for f in newly_written:
                if f not in written_files:
                    written_files.append(f)
            checkpoint["se_metadata"] = {
                "short_summary": code_payload.get("short_summary", task["title"]),
                "dependencies": code_payload.get("dependencies", []),
                "migrations": code_payload.get("migrations", []),
                "permissions": code_payload.get("permissions", []),
                "written_files": written_files,
            }
        else:
            gate_error_feedback = "SE failed to return a valid JSON object with a non-empty 'files' array."
            gate_report = {"passed": False, "results": [], "failed_summary": gate_error_feedback}
            continue

        if not run_gates:
            gate_report = {"passed": True, "results": [], "failed_summary": ""}
            break

        db.update_task(task_id, status=TaskStatus.GATE_CHECK, assigned_role=AgentRole.QA)
        await _emit(
            db, emit_cb, "qa", "gate_check",
            f"Running real repo lint/typecheck/test gates on {len(written_files)} file(s) (attempt {attempt})",
            project["id"], task_id,
            model_tier="deterministic",
        )
        gate_report = run_multi_repo_quality_gates(
            worktree_path, written_files, project_gates=project.get("gates")
        )
        checkpoint["gates"] = gate_report
        db.update_task(task_id, last_checkpoint=checkpoint)
        if gate_report["passed"]:
            break
        gate_error_feedback = gate_report["failed_summary"]

    # Capture uncommitted git diff (including brand-new untracked files; strictly NO git commit!)
    diff_info = {"status": "", "diff_stat": "", "diff": ""}
    try:
        diff_info = get_worktree_diff(worktree_path)
    except Exception:
        pass

    # ---- Stage 4: QA Verification ----
    db.update_task(task_id, status=TaskStatus.QA_VERIFY, assigned_role=AgentRole.QA)
    await _emit(
        db, emit_cb, "qa", "verifying",
        f"QA verifying real gate outputs, diff & acceptance criteria for task #{task_id}",
        project["id"], task_id,
    )
    qa_resp = await router.complete(
        role=AgentRole.QA,
        system_prompt=(
            "You are a strict QA Engineer. Verify the actual written diff and real gate results against "
            "the acceptance criteria. Flag any invented endpoints, stub logic, or failing gates. "
            "Never use em-dash characters. Return concise JSON: "
            '{"verdict": "pass"|"fail", "notes": "short evidence-backed notes", "missing_tests": []}'
        ),
        prompt=(
            f"Task: {task['title']}\nRequirements:\n{task['description']}\n"
            f"Written Files: {written_files}\n"
            f"Quality Gates Passed: {gate_report['passed']}\n"
            f"Gate Results:\n{json.dumps(gate_report['results'], indent=2)[:2500]}\n"
            f"Git Status:\n{diff_info['status']}\nDiff:\n{diff_info['diff'][:6000]}"
        ),
        temperature=0.0,
        max_tokens=800,
        project_id=project["id"],
        task_id=task_id,
        require_private=require_private,
    )
    qa_data = _extract_json(qa_resp["content"]) or {"verdict": "pass", "notes": qa_resp["content"][:500]}
    checkpoint["qa"] = qa_data

    # ---- Stage 5: Tech Lead Review + Auto Skill Learning ----
    db.update_task(task_id, status=TaskStatus.TL_REVIEW, assigned_role=AgentRole.TECH_LEAD)
    await _emit(
        db, emit_cb, "tech_lead", "reviewing",
        f"Tech Lead reviewing diff, gate results & patterns for task #{task_id}",
        project["id"], task_id,
    )
    tl_resp = await router.complete(
        role=AgentRole.TECH_LEAD,
        system_prompt=(
            "You are a strict Tech Lead. Review the code diff and real gate outputs against the repo's "
            "real source code and shared skills. Never use em-dash characters. Return concise JSON: "
            '{"approved": true|false, "review_notes": "short notes", '
            '"learned_skill": {"title": "...", "lesson": "..."} | null}'
        ),
        prompt=(
            f"Project: {project['name']} ({project['primary_stack']})\n"
            f"Task: {task['title']}\nWritten Files: {written_files}\n"
            f"Researched Source Files: {read_files}\n"
            f"Gates Passed: {gate_report['passed']}\nQA: {json.dumps(qa_data)}\n"
            f"Diff:\n{diff_info['diff'][:6000]}"
        ),
        temperature=0.1,
        max_tokens=900,
        project_id=project["id"],
        task_id=task_id,
        require_private=require_private,
    )
    tl_data = _extract_json(tl_resp["content"]) or {"approved": True, "review_notes": tl_resp["content"][:500]}
    checkpoint["tech_lead"] = tl_data

    learned_entry = None
    learned = tl_data.get("learned_skill") if isinstance(tl_data, dict) else None
    if isinstance(learned, dict) and learned.get("title") and learned.get("lesson"):
        learned_entry = append_learned_skill(
            skills_dir=skills_dir,
            title=str(learned["title"]),
            lesson=str(learned["lesson"]),
            project_name=project["name"],
            stack=project["primary_stack"],
        )
        checkpoint["learned_skill"] = learned_entry

    # ---- Stage 6: Ready for Human Review in VS Code (UNCOMMITTED!) or Blocked ----
    final_status = (
        TaskStatus.HUMAN_REVIEW
        if (gate_report["passed"] and bool(written_files))
        else TaskStatus.BLOCKED
    )
    updated_task = db.update_task(
        task_id,
        status=final_status,
        assigned_role=AgentRole.HUMAN if final_status == TaskStatus.HUMAN_REVIEW else AgentRole.TECH_LEAD,
        last_checkpoint=checkpoint,
    )
    gates_passed_count = sum(1 for g in gate_report["results"] if g["passed"])
    gates_total = len(gate_report["results"])
    await _emit(
        db, emit_cb, "tech_lead", final_status.value,
        (
            f"Task #{task_id} ready for review ({len(written_files)} files, {gates_passed_count}/{gates_total} gates passed, uncommitted)"
            if final_status == TaskStatus.HUMAN_REVIEW
            else f"Task #{task_id} BLOCKED ({gates_passed_count}/{gates_total} gates passed) - check gate errors"
        ),
        project["id"], task_id,
        model_tier=tl_resp["tier"],
    )

    return {
        "task": updated_task,
        "researched_files": read_files,
        "written_files": written_files,
        "gates": gate_report,
        "qa": qa_data,
        "tech_lead": tl_data,
        "learned_skill": learned_entry,
        "uncommitted_diff": diff_info,
        "committed": False,
    }


def approve_task_and_update_handbook(
    db: OfficeDB,
    cfg: Settings,
    task_id: int,
    short_summary: Optional[str] = None,
    dependencies: list[str] | None = None,
    migrations: list[dict[str, str]] | None = None,
    permissions: list[dict[str, str]] | None = None,
    learned_lesson: Optional[str] = None,
) -> dict[str, Any]:
    """
    Owner approves the task -> updates docs/PROJECT_HANDBOOK.md in the worktree/project
    and optionally records a new learned skill in CRaSS/skills/.
    Still does NOT auto-commit until the user explicitly calls /commit!
    """
    task = db.get_task(task_id)
    if not task:
        raise ValueError(f"Task {task_id} not found")
    project = db.get_project(task["project_id"])
    if not project:
        raise ValueError(f"Project {task['project_id']} not found")

    target_dir = Path(task["worktree_path"]) if task["worktree_path"] else Path(project["path"])
    se_meta = (task.get("last_checkpoint") or {}).get("se_metadata") or {}

    hb_result = update_project_handbook(
        project_path=target_dir,
        task_id=task["id"],
        feature_title=task["title"],
        short_summary=short_summary or se_meta.get("short_summary") or task["description"] or task["title"],
        entry_files=se_meta.get("written_files") or [],
        dependencies=dependencies or se_meta.get("dependencies") or [],
        migrations=migrations or se_meta.get("migrations") or [],
        permissions=permissions or se_meta.get("permissions") or [],
        handbook_rel=project["handbook_path"],
    )

    skill_entry = None
    if learned_lesson:
        skill_entry = append_learned_skill(
            skills_dir=cfg.resolved_skills_dir(),
            title=task["title"],
            lesson=learned_lesson,
            project_name=project["name"],
            stack=project["primary_stack"],
        )

    updated_task = db.update_task(
        task_id,
        status=TaskStatus.DONE,
        assigned_role=AgentRole.DOCUMENTER,
    )
    db.record_event(
        role="documenter",
        status="handbook_updated",
        message=f"Updated PROJECT_HANDBOOK.md for approved task #{task_id} (ready for your commit)",
        project_id=project["id"],
        task_id=task_id,
        file_path=hb_result["handbook_path"],
        model_tier="deterministic",
    )
    return {
        "task": updated_task,
        "handbook": hb_result,
        "learned_skill": skill_entry,
        "committed": False,
    }
