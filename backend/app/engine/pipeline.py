import json
import re
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from app.config import Settings
from app.db.database import OfficeDB
from app.db.schemas import AgentRole, TaskStatus
from app.engine.gates import run_quality_gates
from app.engine.handbook import update_project_handbook
from app.engine.indexer import load_workspace_knowledge
from app.engine.skills import append_learned_skill, load_context_skills
from app.engine.worktree import create_task_worktree, get_worktree_diff, is_git_repo
from app.router.providers import MultiProviderRouter

EventEmitter = Callable[[dict[str, Any]], Awaitable[None]]

JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", re.DOTALL)


def _extract_json(text: str) -> Any:
    """Safely extracts a JSON object or array from an LLM response."""
    raw = (text or "").strip()
    match = JSON_BLOCK_RE.search(raw)
    candidate = match.group(1) if match else raw
    try:
        return json.loads(candidate)
    except Exception:
        # Fallback: try slicing between first {/[ and last }/]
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
    skip = {".git", "node_modules", ".next", "dist", "build", ".venv", "__pycache__", ".crass-worktrees"}
    files: list[str] = []
    for p in sorted(root.rglob("*")):
        if any(part in skip for part in p.parts):
            continue
        if p.is_file():
            files.append(str(p.relative_to(root)).replace("\\", "/"))
            if len(files) >= max_files:
                break
    return files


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
    1. SSE plans the changes using project AGENTS.md + Handbook + shared CRaSS skills
    2. SE (or Debugger) writes code & tests inside an isolated Git branch worktree (NO auto-commit)
    3. Deterministic Quality Gates run lint/typecheck/build/test with retry loop
    4. QA verifies diff & acceptance criteria
    5. Tech Lead reviews patterns and updates shared CRaSS skills if a new lesson is learned
    6. Stops at `human_review` so owner can inspect the uncommitted branch in VS Code!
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

    agents_md = ""
    if (project_path / "AGENTS.md").exists():
        agents_md = (project_path / "AGENTS.md").read_text(encoding="utf-8", errors="replace")[:3000]
    handbook_md = ""
    hb_file = project_path / project["handbook_path"]
    if hb_file.exists():
        handbook_md = hb_file.read_text(encoding="utf-8", errors="replace")[:2500]

    # Ensure isolated branch worktree for single-repo roots, or bind workspace root for multi-repo roots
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

    # ---- Stage 1: SSE Planning ----
    db.update_task(task_id, status=TaskStatus.PLANNING, assigned_role=AgentRole.SSE)
    await _emit(
        db, emit_cb, "sse", "planning",
        f"SSE planning task #{task_id}: {task['title']}",
        project["id"], task_id,
    )
    plan_resp = await router.complete(
        role=AgentRole.SSE,
        system_prompt=(
            "You are a Senior Software Engineer (SSE). Follow all shared skills and project rules. "
            "Never use em-dash characters. Return concise JSON with keys: "
            "summary, files_to_modify (list of paths), test_files (list of paths), "
            "migrations (list), permissions (list), steps (list of strings)."
        ),
        prompt=(
            f"Project: {project['name']} ({project['primary_stack']})\n"
            f"Task #{task_id} [{task['task_type']}]: {task['title']}\n"
            f"Description:\n{task['description']}\n"
            f"Acceptance Criteria:\n{task['acceptance_criteria']}\n\n"
            f"Repo Files:\n{chr(10).join(repo_files)}\n\n"
            f"Project AGENTS.md:\n{agents_md}\n\n"
            f"Project Handbook:\n{handbook_md}\n\n"
            f"Workspace Indexed Knowledge:\n{workspace_knowledge}\n\n"
            f"Saved Project Context Notes:\n{saved_notes}\n\n"
            f"Shared CRaSS Skills:\n{skills_context}"
        ),
        temperature=0.1,
        max_tokens=1400,
        project_id=project["id"],
        task_id=task_id,
        require_private=require_private,
    )
    plan_data = _extract_json(plan_resp["content"]) or {"summary": plan_resp["content"][:800], "steps": []}
    checkpoint["plan"] = plan_data
    db.update_task(task_id, last_checkpoint=checkpoint)

    # ---- Stage 2 & 3: SE / Debugger Coding + Quality Gate Retry Loop ----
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
            f"{builder_role.value.upper()} implementing attempt {attempt}/{max_retries} on branch {task.get('branch_name') or 'workspace'}",
            project["id"], task_id,
        )

        code_resp = await router.complete(
            role=builder_role,
            system_prompt=(
                "You are an expert Software Engineer. Implement the plan cleanly following existing codebase rules. "
                "Include automated tests for new logic/APIs. Never use em-dash characters anywhere. "
                "Respond ONLY with JSON: "
                '{"files": [{"path": "relative/path.ts", "content": "full file content"}], '
                '"short_summary": "1 line summary", "dependencies": [], "migrations": [], "permissions": []}'
            ),
            prompt=(
                f"Task: {task['title']}\nPlan:\n{json.dumps(plan_data, indent=2)}\n"
                f"Workspace Indexed Knowledge:\n{workspace_knowledge}\n"
                f"Saved Project Context Notes:\n{saved_notes}\n"
                f"Shared Skills:\n{skills_context}\n"
                + (f"\nPrevious Gate Failure to Fix:\n{gate_error_feedback}" if gate_error_feedback else "")
            ),
            temperature=0.1,
            max_tokens=3000,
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

        if not run_gates or not project.get("gates"):
            gate_report = {"passed": True, "results": [], "failed_summary": ""}
            break

        db.update_task(task_id, status=TaskStatus.GATE_CHECK, assigned_role=AgentRole.QA)
        await _emit(
            db, emit_cb, "qa", "gate_check",
            f"Running deterministic lint/typecheck/test/build gates (attempt {attempt})",
            project["id"], task_id,
            model_tier="deterministic",
        )
        gate_report = run_quality_gates(worktree_path, project["gates"])
        checkpoint["gates"] = gate_report
        db.update_task(task_id, last_checkpoint=checkpoint)
        if gate_report["passed"]:
            break
        gate_error_feedback = gate_report["failed_summary"]

    # Capture uncommitted git diff across single repo or multi-repo child repos (strictly NO git commit!)
    diff_info = {"status": "", "diff_stat": "", "diff": ""}
    try:
        diff_info = get_worktree_diff(worktree_path)
    except Exception:
        pass

    # ---- Stage 4: QA Verification ----
    db.update_task(task_id, status=TaskStatus.QA_VERIFY, assigned_role=AgentRole.QA)
    await _emit(
        db, emit_cb, "qa", "verifying",
        f"QA verifying validations, tests & acceptance criteria for task #{task_id}",
        project["id"], task_id,
    )
    qa_resp = await router.complete(
        role=AgentRole.QA,
        system_prompt=(
            "You are a QA Engineer. Verify the diff and gate output against acceptance criteria. "
            "Never use em-dash characters. Return concise JSON: "
            '{"verdict": "pass"|"fail", "notes": "short notes", "missing_tests": []}'
        ),
        prompt=(
            f"Task: {task['title']}\nAcceptance Criteria: {task['acceptance_criteria']}\n"
            f"Written Files: {written_files}\nGates Passed: {gate_report['passed']}\n"
            f"Git Status:\n{diff_info['status']}\nDiff:\n{diff_info['diff'][:4000]}"
        ),
        temperature=0.0,
        max_tokens=600,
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
        f"Tech Lead reviewing diff and codebase patterns for task #{task_id}",
        project["id"], task_id,
    )
    tl_resp = await router.complete(
        role=AgentRole.TECH_LEAD,
        system_prompt=(
            "You are a Tech Lead. Review the code diff against AGENTS.md and shared skills. "
            "Never use em-dash characters. Return concise JSON: "
            '{"approved": true|false, "review_notes": "short notes", '
            '"learned_skill": {"title": "...", "lesson": "..."} | null}'
        ),
        prompt=(
            f"Project: {project['name']} ({project['primary_stack']})\n"
            f"Task: {task['title']}\nWritten Files: {written_files}\n"
            f"Gates Passed: {gate_report['passed']}\nQA: {json.dumps(qa_data)}\n"
            f"Diff:\n{diff_info['diff'][:4000]}"
        ),
        temperature=0.1,
        max_tokens=700,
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

    # ---- Stage 6: Ready for Human Review in VS Code (UNCOMMITTED ON BRANCH!) ----
    final_status = TaskStatus.HUMAN_REVIEW if gate_report["passed"] else TaskStatus.BLOCKED
    updated_task = db.update_task(
        task_id,
        status=final_status,
        assigned_role=AgentRole.HUMAN if final_status == TaskStatus.HUMAN_REVIEW else AgentRole.TECH_LEAD,
        last_checkpoint=checkpoint,
    )
    await _emit(
        db, emit_cb, "tech_lead", final_status.value,
        (
            f"Task #{task_id} ready for your review in VS Code (uncommitted on branch {task.get('branch_name') or 'local'})"
            if final_status == TaskStatus.HUMAN_REVIEW
            else f"Task #{task_id} blocked after gate retries; Tech Lead review needed"
        ),
        project["id"], task_id,
        model_tier=tl_resp["tier"],
    )

    return {
        "task": updated_task,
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
