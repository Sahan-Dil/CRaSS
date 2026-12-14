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
from app.engine.rollback import snapshot_before_write
from app.engine.skills import append_learned_skill, load_context_skills
from app.engine.tools import (
    SKIP_DIRS,
    discover_repo_db_urls,
    tool_edit_file,
    tool_list_files,
    tool_read_file,
    tool_read_logs,
    tool_run_command,
    tool_run_readonly_sql,
    tool_search_code,
    tool_write_file,
)
from app.engine.worktree import create_task_worktree, get_worktree_diff, is_git_repo
from app.router.providers import MultiProviderRouter

EventEmitter = Callable[[dict[str, Any]], Awaitable[None]]

JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", re.DOTALL)
PATH_MENTION_RE = re.compile(r"([A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)+/?)")

SE_AGENT_TOOL_PROMPT = """You are a Senior Software Engineer executing REAL work inside a live codebase.
Do NOT write dummy placeholders, fake endpoints, or stub code. Inspect real files, check real DB rows if needed, make real edits/scripts/tests, and RUN them to verify they actually work!

STRICT RULES:
1. Never use the em-dash character anywhere; use a plain hyphen (-).
2. Never run git commit, git push, or destructive commands. All changes stay uncommitted for owner review in VS Code.
3. Always verify real routes, DTOs, imports, and types from the actual codebase before writing code.
4. After writing/editing code or scripts, call `run_command` to actually run tests or dry-run the script and verify exit_code == 0!
5. Respond ONLY with a single valid JSON object in ONE of these formats:

Tool call formats:
{"tool": "list_files", "args": {"subpath": ""}}
{"tool": "search_code", "args": {"query": "centerForming", "subpath": ""}}
{"tool": "read_file", "args": {"path": "fused-backend/src/modules/centerforming/router.ts", "start_line": 1, "end_line": 150}}
{"tool": "read_logs", "args": {"path": "", "tail_lines": 120}}
{"tool": "run_readonly_sql", "args": {"query": "SELECT id, name FROM m_group LIMIT 5", "repo": ""}}
{"tool": "write_file", "args": {"path": "relative/path.ts", "content": "complete file content"}}
{"tool": "edit_file", "args": {"path": "relative/path.ts", "target_text": "exact existing snippet", "replacement_text": "exact replacement"}}
{"tool": "run_command", "args": {"command": "npx jest tests/my.test.ts --runInBand", "cwd_subpath": "fused-backend"}}

Finish format (ONLY after files are written and verified):
{"finish": {"short_summary": "1 line summary of real work completed", "dependencies": [], "migrations": [], "permissions": []}}
"""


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
    configs/auth/AGENTS.md) BEFORE SSE plans or SE writes code.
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
            for child in sorted(cand.iterdir(), key=lambda p: p.name.lower()):
                if child.is_file() and child.suffix.lower() in (".ts", ".tsx", ".js", ".jsx", ".py", ".prisma"):
                    _add_file(child)
                elif child.is_dir() and child.name.lower() in ("data", "dto", "types", "service", "services"):
                    for sub in sorted(child.iterdir(), key=lambda p: p.name.lower())[:3]:
                        if sub.is_file():
                            _add_file(sub)

    target_repos = sorted(detected_child_repos) if detected_child_repos else [root]
    for repo in target_repos[:2]:
        for cfg_name in ("AGENTS.md", "package.json", "tsconfig.json", ".eslintrc.js", ".eslintrc.json", "jest.config.cjs"):
            _add_file(repo / cfg_name)

        if any(k in task_text.lower() for k in ("auth", "login", "token", "bearer", "credential")):
            for auth_dir in (repo / "src" / "modules" / "auth", repo / "src" / "auth"):
                if auth_dir.exists() and auth_dir.is_dir():
                    for f in sorted(auth_dir.glob("*.ts"))[:3]:
                        _add_file(f)

        for entry in (
            repo / "src" / "app.ts",
            repo / "src" / "routes.ts",
            repo / "src" / "router.ts",
            repo / "src" / "index.ts",
            repo / "src" / "modules" / "index.ts",
        ):
            _add_file(entry)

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


def _apply_file_edits(
    worktree_path: Path,
    files: list[dict[str, Any]],
    db: Optional[OfficeDB] = None,
    project_id: Optional[int] = None,
    task_id: Optional[int] = None,
) -> list[str]:
    """Safely snapshots and writes generated files inside the task worktree ONLY (never commits)."""
    written: list[str] = []
    for item in files:
        rel = str(item.get("path", "")).strip().lstrip("/\\")
        if not rel or ".." in Path(rel).parts:
            continue
        if db is not None and project_id is not None and task_id is not None:
            snapshot_before_write(db, project_id, task_id, worktree_path, rel)
        res = tool_write_file(worktree_path, rel, str(item.get("content", "")))
        if res.get("written"):
            written.append(res["path"])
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


async def _run_agentic_se_attempt(
    db: OfficeDB,
    router: MultiProviderRouter,
    worktree_path: Path,
    project_id: int,
    task_id: int,
    builder_role: AgentRole,
    base_prompt: str,
    written_files: list[str],
    execution_trace: list[dict[str, Any]],
    require_private: bool,
    emit_cb: Optional[EventEmitter],
    max_tool_steps: int = 10,
) -> dict[str, Any]:
    """
    Real multi-step tool-driven SE/Debugger execution loop:
    can inspect files, read logs, run read-only SQL, surgically edit/write code,
    and run tests/scripts before calling `finish`.
    Also cleanly accepts direct `{"files": [...]}` responses for compatibility.
    """
    scratchpad: list[str] = []
    metadata: dict[str, Any] = {}

    for step in range(1, max_tool_steps + 1):
        step_prompt = base_prompt
        if scratchpad:
            step_prompt += "\n\nTool Execution History:\n" + "\n\n".join(scratchpad[-8:])
            if step == max_tool_steps:
                step_prompt += (
                    "\n\nFinal step reached. Return ONLY "
                    '{"finish": {"short_summary": "...", "dependencies": [], "migrations": [], "permissions": []}}.'
                )

        resp = await router.complete(
            role=builder_role,
            system_prompt=SE_AGENT_TOOL_PROMPT,
            prompt=step_prompt,
            temperature=0.05,
            max_tokens=8192,
            project_id=project_id,
            task_id=task_id,
            require_private=require_private,
        )
        parsed = _extract_json(resp["content"])
        if not isinstance(parsed, dict):
            return {"ok": bool(written_files), "metadata": metadata, "error": "Non-JSON response from SE"}

        # Legacy / batch file-list shortcut support
        if isinstance(parsed.get("files"), list) and parsed["files"]:
            newly = _apply_file_edits(
                worktree_path, parsed["files"], db=db, project_id=project_id, task_id=task_id
            )
            for f in newly:
                if f not in written_files:
                    written_files.append(f)
            metadata = {
                "short_summary": parsed.get("short_summary", ""),
                "dependencies": parsed.get("dependencies", []),
                "migrations": parsed.get("migrations", []),
                "permissions": parsed.get("permissions", []),
            }
            execution_trace.append({"step": step, "tool": "batch_write_files", "files": newly})
            return {"ok": True, "metadata": metadata}

        if isinstance(parsed.get("finish"), dict):
            fin = parsed["finish"]
            metadata = {
                "short_summary": fin.get("short_summary", ""),
                "dependencies": fin.get("dependencies", []),
                "migrations": fin.get("migrations", []),
                "permissions": fin.get("permissions", []),
            }
            return {"ok": bool(written_files), "metadata": metadata}

        tool_name = str(parsed.get("tool") or "").strip()
        args = parsed.get("args") if isinstance(parsed.get("args"), dict) else {}

        if tool_name == "list_files":
            sub = str(args.get("subpath") or "")
            await _emit(db, emit_cb, builder_role.value, "listing_files", f"Listing {sub or '.'}", project_id, task_id, model_tier="tool")
            out = tool_list_files(worktree_path, subpath=sub)
        elif tool_name == "search_code":
            q = str(args.get("query") or "")
            sub = str(args.get("subpath") or "")
            await _emit(db, emit_cb, builder_role.value, "searching_code", f"Searching '{q}'", project_id, task_id, model_tier="tool")
            out = tool_search_code(worktree_path, query=q, subpath=sub)
        elif tool_name == "read_file":
            p = str(args.get("path") or "")
            s = int(args.get("start_line") or 1)
            e = int(args.get("end_line") or 150)
            await _emit(db, emit_cb, builder_role.value, "reading_file", f"Reading {p} (L{s}-L{e})", project_id, task_id, file_path=p, model_tier="tool")
            out = tool_read_file(worktree_path, path=p, start_line=s, end_line=e)
        elif tool_name == "read_logs":
            lp = str(args.get("path") or "")
            tl = int(args.get("tail_lines") or 120)
            await _emit(db, emit_cb, "debugger", "reading_logs", f"Reading logs: {lp or 'scan'}", project_id, task_id, file_path=lp or None, model_tier="tool")
            out = tool_read_logs(worktree_path, path=lp, tail_lines=tl)
        elif tool_name == "run_readonly_sql":
            sql = str(args.get("query") or "")
            repo_arg = str(args.get("repo") or "")
            await _emit(db, emit_cb, "debugger", "querying_db", f"Read-only SQL ({repo_arg or 'auto'}): {sql[:80]}", project_id, task_id, model_tier="tool")
            out = tool_run_readonly_sql(worktree_path, query=sql, repo=repo_arg)
        elif tool_name == "write_file":
            p = str(args.get("path") or "")
            c = str(args.get("content") or "")
            await _emit(db, emit_cb, builder_role.value, "writing_file", f"Writing {p}", project_id, task_id, file_path=p, model_tier="tool")
            snapshot_before_write(db, project_id, task_id, worktree_path, p)
            out = tool_write_file(worktree_path, path=p, content=c)
            if out.get("written") and out["path"] not in written_files:
                written_files.append(out["path"])
        elif tool_name == "edit_file":
            p = str(args.get("path") or "")
            t = str(args.get("target_text") or "")
            r = str(args.get("replacement_text") or "")
            await _emit(db, emit_cb, builder_role.value, "editing_file", f"Editing {p}", project_id, task_id, file_path=p, model_tier="tool")
            snapshot_before_write(db, project_id, task_id, worktree_path, p)
            out = tool_edit_file(worktree_path, path=p, target_text=t, replacement_text=r)
            if out.get("edited") and out["path"] not in written_files:
                written_files.append(out["path"])
        elif tool_name == "run_command":
            cmd = str(args.get("command") or "")
            cwd_sub = str(args.get("cwd_subpath") or "")
            await _emit(db, emit_cb, "qa", "running_command", f"Running in {cwd_sub or '.'}: {cmd[:85]}", project_id, task_id, model_tier="tool")
            out = tool_run_command(worktree_path, command=cmd, cwd_subpath=cwd_sub)
        else:
            return {"ok": bool(written_files), "metadata": metadata}

        compact = json.dumps(out, ensure_ascii=False)[:3600]
        execution_trace.append(
            {
                "step": len(execution_trace) + 1,
                "tool": tool_name,
                "args": {k: (v[:120] + "..." if isinstance(v, str) and len(v) > 120 else v) for k, v in args.items()},
                "passed": out.get("passed") if "passed" in out else ("error" not in out),
                "summary": compact[:260],
            }
        )
        scratchpad.append(f"[SE Tool Step {step}: {tool_name}]\n{compact}")

    return {"ok": bool(written_files), "metadata": metadata}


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
    Executes the full CRaSS real multi-agent engineering pipeline:
    0. Reads real target source files, repo configs, recent chat & any owner Tech Lead feedback
    1. SSE plans (or Tech Lead creates a targeted Rework Plan when owner feedback exists)
    2. SE / Debugger executes a real multi-step tool loop (read, SQL, logs, edit/write, run scripts/tests)
    3. Deterministic multi-repo Quality Gates run real tsc / eslint / jest / pytest with retry loop
    4. QA verifies real diff + gate results
    5. Tech Lead reviews and records reusable skills into CRaSS/skills/learned-patterns.md
    6. Stops uncommitted at `human_review` (or `blocked` if gates failed) for VS Code inspection!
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
    detected_db_repos = list(discover_repo_db_urls(project_path).keys())

    recent_chat = db.list_chat_messages(project_id=project["id"], limit=6)
    recent_chat_context = "\n\n".join(
        f"[{m['sender']} ({m['mode']})]: {m['content'][:1200]}"
        for m in recent_chat
        if m["sender"] == "assistant"
    )[-4000:]

    # Collect any owner feedback directed to Tech Lead for this task (Real Rework Loop!)
    all_lead_msgs = db.list_lead_messages(project["id"], limit=30)
    task_feedback_msgs = [
        m for m in all_lead_msgs if m.get("task_id") == task_id and m.get("sender") == "human"
    ]
    owner_feedback_block = "\n".join(
        f"- [{m['created_at']}] Owner feedback: {m['content']}" for m in task_feedback_msgs[-5:]
    )

    agents_md = ""
    if (project_path / "AGENTS.md").exists():
        agents_md = (project_path / "AGENTS.md").read_text(encoding="utf-8", errors="replace")[:3000]
    handbook_md = ""
    hb_file = project_path / project["handbook_path"]
    if hb_file.exists():
        handbook_md = hb_file.read_text(encoding="utf-8", errors="replace")[:2500]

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
    written_files: list[str] = list((checkpoint.get("se_metadata") or {}).get("written_files") or [])
    execution_trace: list[dict[str, Any]] = []

    # ---- Stage 0.5: Real Source Code Research ----
    await _emit(
        db, emit_cb, "sse", "reading_codebase",
        f"Reading real target source files & repo configs for task #{task_id}",
        project["id"], task_id, model_tier="tool",
    )
    real_source_context, read_files = _collect_real_source_context(
        worktree_path,
        f"{task['title']}\n{task['description']}\n{task['acceptance_criteria']}\n{owner_feedback_block}",
    )
    checkpoint["researched_files"] = read_files

    # ---- Stage 1: SSE Planning (or Tech Lead Rework Planning if Owner Feedback Exists) ----
    is_rework = bool(owner_feedback_block)
    planner_role = AgentRole.TECH_LEAD if is_rework else AgentRole.SSE
    db.update_task(task_id, status=TaskStatus.PLANNING, assigned_role=planner_role)
    await _emit(
        db, emit_cb, planner_role.value, "planning",
        (
            f"Tech Lead triaging owner feedback & related impacts for task #{task_id}"
            if is_rework
            else f"SSE planning task #{task_id} using {len(read_files)} verified source file(s)"
        ),
        project["id"], task_id,
    )
    plan_resp = await router.complete(
        role=planner_role,
        system_prompt=(
            "You are a Principal Senior Software Engineer (SSE) / Tech Lead. Base every route path, "
            "DTO field name, DB query, import, auth flow, and test strictly on the REAL SOURCE FILES below. "
            "NEVER invent fake routes or dummy data. Never use em-dash characters. "
            "Return concise JSON with keys: summary, files_to_modify, test_files, verified_endpoints, "
            "migrations, permissions, steps."
        ),
        prompt=(
            f"Project: {project['name']} ({project['primary_stack']})\n"
            f"Task #{task_id} [{task['task_type']}]: {task['title']}\n"
            f"Description:\n{task['description']}\n"
            f"Acceptance Criteria:\n{task['acceptance_criteria']}\n"
            f"Repos with Auto-Detected Local DB Config: {detected_db_repos or 'None'}\n"
            + (f"\nOWNER FEEDBACK REQUIRING FIXES (HIGHEST PRIORITY):\n{owner_feedback_block}\n" if owner_feedback_block else "")
            + f"\nREAL SOURCE FILES READ FROM WORKSPACE ({len(read_files)} files):\n{real_source_context}\n\n"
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

    # ---- Stage 2 & 3: Real Agentic SE/Debugger Tool Loop + Deterministic Quality Gates ----
    builder_role = (
        AgentRole.DEBUGGER
        if task["task_type"] in ("incident_debug", "db_sync")
        else AgentRole.SE
    )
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
            f"{builder_role.value.upper()} executing real code/test loop (attempt {attempt}/{max_retries})",
            project["id"], task_id,
        )

        retry_block = ""
        if gate_error_feedback:
            current_code = _read_current_written_files(worktree_path, written_files)
            retry_block = (
                f"\n\nPREVIOUS QUALITY GATES FAILED - FIX EVERY ERROR BELOW:\n"
                f"{gate_error_feedback}\n\nCURRENT WRITTEN FILES:\n{current_code}"
            )

        se_prompt = (
            f"Task: {task['title']}\nFull Requirements:\n{task['description']}\n"
            f"Repos with Local DB Config: {detected_db_repos or 'None'}\n"
            + (f"\nOWNER FEEDBACK TO FIX:\n{owner_feedback_block}\n" if owner_feedback_block else "")
            + f"\nPlan:\n{json.dumps(plan_data, indent=2)}\n\n"
            f"REAL SOURCE FILES FROM CODEBASE:\n{real_source_context}\n\n"
            f"Recent Verified Chat Research:\n{recent_chat_context}\n\n"
            f"Shared Skills:\n{skills_context}"
            + retry_block
        )

        se_res = await _run_agentic_se_attempt(
            db=db,
            router=router,
            worktree_path=worktree_path,
            project_id=project["id"],
            task_id=task_id,
            builder_role=builder_role,
            base_prompt=se_prompt,
            written_files=written_files,
            execution_trace=execution_trace,
            require_private=require_private,
            emit_cb=emit_cb,
        )
        checkpoint["execution_trace"] = execution_trace[-30:]
        meta = se_res.get("metadata") or {}
        if written_files:
            checkpoint["se_metadata"] = {
                "short_summary": meta.get("short_summary") or task["title"],
                "dependencies": meta.get("dependencies", []),
                "migrations": meta.get("migrations", []),
                "permissions": meta.get("permissions", []),
                "written_files": written_files,
            }
        else:
            gate_error_feedback = "No files were written or edited yet. Use write_file or edit_file to implement real changes."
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

    diff_info = {"status": "", "diff_stat": "", "diff": ""}
    try:
        diff_info = get_worktree_diff(worktree_path)
    except Exception:
        pass

    # ---- Stage 4: QA Verification ----
    db.update_task(task_id, status=TaskStatus.QA_VERIFY, assigned_role=AgentRole.QA)
    await _emit(
        db, emit_cb, "qa", "verifying",
        f"QA verifying real gate outputs, execution trace & diff for task #{task_id}",
        project["id"], task_id,
    )
    qa_resp = await router.complete(
        role=AgentRole.QA,
        system_prompt=(
            "You are a strict QA Engineer. Verify the actual written diff, real command/test executions, "
            "and quality gate outputs against requirements. Reject dummy stubs or failing gates. "
            "Never use em-dash characters. Return concise JSON: "
            '{"verdict": "pass"|"fail", "notes": "short evidence-backed notes", "missing_tests": []}'
        ),
        prompt=(
            f"Task: {task['title']}\nRequirements:\n{task['description']}\n"
            f"Written Files: {written_files}\n"
            f"Execution Trace:\n{json.dumps(execution_trace[-12:], indent=2)[:2500]}\n"
            f"Quality Gates Passed: {gate_report['passed']}\n"
            f"Gate Results:\n{json.dumps(gate_report['results'], indent=2)[:2500]}\n"
            f"Diff:\n{diff_info['diff'][:6000]}"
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
            "You are a strict Tech Lead. Review the real code diff and gate outputs against existing codebase rules. "
            "Never use em-dash characters. Return concise JSON: "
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

    if is_rework:
        db.add_lead_message(
            project_id=project["id"],
            task_id=task_id,
            sender="tech_lead",
            content=f"Completed rework for owner feedback. Status: {'ready for review' if gate_report['passed'] else 'blocked'}.",
            action_taken=f"Updated {', '.join(written_files)}",
        )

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
            else f"Task #{task_id} BLOCKED ({gates_passed_count}/{gates_total} gates passed) - inspect gate output"
        ),
        project["id"], task_id,
        model_tier=tl_resp["tier"],
    )

    return {
        "task": updated_task,
        "researched_files": read_files,
        "written_files": written_files,
        "execution_trace": execution_trace,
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

    snapshot_before_write(db, project["id"], task["id"], target_dir, project["handbook_path"])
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
