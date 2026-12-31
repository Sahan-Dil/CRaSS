import json
import re
import time
from pathlib import Path
from typing import Any, Optional

from app.config import Settings
from app.db.database import OfficeDB
from app.db.schemas import AgentRole, TaskStatus, TaskType
from app.engine.extensions import (
    detect_local_domain_tools,
    load_project_skills_context,
    save_project_skill_file,
)
from app.engine.github_ops import (
    checkout_or_create_branch,
    comment_github_issue,
    create_github_issue,
    create_github_pr,
    deploy_to_test_branch,
    list_project_git_repos,
    resolve_repo_path,
    sanitize_branch_name,
)
from app.engine.indexer import load_workspace_knowledge
from app.engine.pipeline import EventEmitter, _extract_json, run_task_pipeline
from app.engine.pro_orchestrator import run_native_pro_agent, select_active_pro_engine
from app.engine.rollback import (
    capture_multi_repo_baseline,
    record_diff_snapshots_from_baseline,
)
from app.engine.skills import append_learned_skill, load_context_skills
from app.engine.workspace import extract_media_entries
from app.router.providers import MultiProviderRouter

DYNAMIC_PLANNER_PROMPT = """You are CRaSS Chief AI Orchestrator.
Your job is to design a CUSTOM, DYNAMIC, TOKEN-OPTIMIZED multi-agent workflow tailored to ANY user goal:
- Software feature build, architecture, or full-stack work
- Fast live production bugfix / DB-sync incident
- Video editing / FFmpeg / rendering / motion pipeline
- Photo editing / graphic design / batch image pipeline
- Audio production / podcast / sound engineering
- Game development (Unity, Godot, Blender, shaders, gameplay)
- Building a brand new AI bot / automation / scraper from scratch
- Research, market analysis, business operations, or documentation

NEVER force a generic TechLead/SSE/SE/QA template unless it genuinely fits the task!
Invent the exact specialist roles needed (2 to 6 focused stages), choose the cheapest accurate `model_tier` per stage ("high" ONLY for architecture/hard coding/complex debugging, "medium" for normal building/editing, "fast" for routine setup/status/docs/summarization) to save quota!

CRITICAL: Never use the em-dash character anywhere; use plain hyphen (-).
Return ONLY valid JSON matching this schema:
{
  "title": "Short clear workflow title (max 80 chars)",
  "domain": "software_feature|live_hotfix|video_editing|photo_editing|audio_production|game_dev|ai_bot|research|business_ops|general",
  "summary": "2-3 sentence summary of the plan and why these stages were chosen",
  "stages": [
    {
      "id": "stage_1",
      "name": "Short Stage Name",
      "role_title": "Specialist Role (e.g. Incident Tracer, FFmpeg Editor, Gameplay Engineer, QA Verifier)",
      "description": "Concrete real-world actions this specialist performs using real tools/files/commands",
      "depends_on": [],
      "model_tier": "high|medium|fast",
      "tools_needed": ["git", "ffmpeg", "node", "python"],
      "estimated_minutes": 10
    }
  ],
  "git_plan": {
    "enabled": true,
    "target_repo": "",
    "base_branch": "main",
    "feature_branch": "feat/short-slug",
    "test_branch": "test",
    "prod_branch": "main"
  },
  "github_card": {
    "recommended": true,
    "issue_title": "Short issue/card title",
    "labels": ["enhancement"],
    "checklist": ["Step 1", "Step 2"]
  },
  "skills_to_update": ["short-project-skill-name"]
}
"""


def _default_branch_slug(goal: str, domain: str) -> str:
    prefix = "fix" if "hotfix" in domain or "bug" in goal.lower() else "feat"
    words = re.findall(r"[a-zA-Z0-9]+", goal.lower())[:5]
    slug = "-".join(words) or "workflow-task"
    return sanitize_branch_name(f"{prefix}/{slug}")


def _normalize_plan(
    raw: Optional[dict[str, Any]],
    goal: str,
    repos: list[dict[str, Any]],
) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    domain = str(data.get("domain") or "general").strip()
    title = str(data.get("title") or goal[:75]).replace("\u2014", "-").strip()
    summary = str(
        data.get("summary") or f"Dynamic workflow designed for: {goal[:160]}"
    ).replace("\u2014", "-").strip()

    raw_stages = data.get("stages") if isinstance(data.get("stages"), list) else []
    stages: list[dict[str, Any]] = []
    for idx, st in enumerate(raw_stages[:8], start=1):
        if not isinstance(st, dict):
            continue
        tier = str(st.get("model_tier") or "medium").lower()
        if tier not in ("orchestrator", "high", "medium", "fast"):
            tier = "medium"
        stages.append(
            {
                "id": str(st.get("id") or f"stage_{idx}"),
                "name": str(st.get("name") or f"Stage {idx}").replace("\u2014", "-"),
                "role_title": str(st.get("role_title") or "Specialist Agent").replace("\u2014", "-"),
                "description": str(st.get("description") or "").replace("\u2014", "-"),
                "depends_on": list(st.get("depends_on") or []),
                "model_tier": tier,
                "tools_needed": [str(t) for t in (st.get("tools_needed") or [])][:8],
                "estimated_minutes": int(st.get("estimated_minutes") or 5),
                "status": "pending",
                "duration_sec": 0.0,
                "model_used": "",
                "engine_used": "",
                "tokens_used": 0,
                "output_preview": "",
            }
        )

    if not stages:
        stages = [
            {
                "id": "stage_1",
                "name": "Inspect & Plan Execution",
                "role_title": "Lead Specialist",
                "description": f"Inspect workspace context and execute the core work for: {goal}",
                "depends_on": [],
                "model_tier": "high",
                "tools_needed": [],
                "estimated_minutes": 10,
                "status": "pending",
                "duration_sec": 0.0,
                "model_used": "",
                "engine_used": "",
                "tokens_used": 0,
                "output_preview": "",
            },
            {
                "id": "stage_2",
                "name": "Verify & Document",
                "role_title": "Quality Verifier",
                "description": "Verify real outputs, run checks/tests, and update project skills & docs.",
                "depends_on": ["stage_1"],
                "model_tier": "fast",
                "tools_needed": [],
                "estimated_minutes": 5,
                "status": "pending",
                "duration_sec": 0.0,
                "model_used": "",
                "engine_used": "",
                "tokens_used": 0,
                "output_preview": "",
            },
        ]

    has_git = len(repos) > 0
    raw_git = data.get("git_plan") if isinstance(data.get("git_plan"), dict) else {}
    default_repo_name = repos[0]["name"] if repos else ""
    default_branch = repos[0]["branch"] if repos else "main"
    git_plan = {
        "enabled": bool(raw_git.get("enabled", has_git)) and has_git,
        "target_repo": str(raw_git.get("target_repo") or default_repo_name),
        "base_branch": str(raw_git.get("base_branch") or default_branch or "main"),
        "feature_branch": sanitize_branch_name(
            str(raw_git.get("feature_branch") or _default_branch_slug(goal, domain))
        ),
        "test_branch": str(raw_git.get("test_branch") or "test"),
        "prod_branch": str(raw_git.get("prod_branch") or "main"),
    }

    raw_card = data.get("github_card") if isinstance(data.get("github_card"), dict) else {}
    github_card = {
        "recommended": bool(raw_card.get("recommended", has_git)),
        "issue_title": str(raw_card.get("issue_title") or title).replace("\u2014", "-"),
        "labels": [str(x) for x in (raw_card.get("labels") or [])][:5],
        "checklist": [str(x).replace("\u2014", "-") for x in (raw_card.get("checklist") or [s["name"] for s in stages])],
        "issue_number": None,
        "issue_url": None,
    }

    skills_plan = [
        str(s).replace("\u2014", "-").strip()
        for s in (data.get("skills_to_update") or [])
        if str(s).strip()
    ][:4]

    return {
        "title": title,
        "domain": domain,
        "summary": summary,
        "stages": stages,
        "git_plan": git_plan,
        "github_card": github_card,
        "skills_plan": skills_plan,
    }


async def plan_dynamic_workflow(
    db: OfficeDB,
    router: MultiProviderRouter,
    cfg: Settings,
    project_id: int,
    goal: str,
    preferred_engine: str = "auto",
    require_private: bool = False,
    chat_message_id: Optional[int] = None,
    emit_cb: Optional[EventEmitter] = None,
) -> dict[str, Any]:
    """
    Phase A (Plan First): Uses the active Pro CLI (`agy` / `claude` in plan mode) or Free router
    to dynamically design the exact custom multi-agent workflow for ANY domain, without modifying files yet.
    """
    project = db.get_project(project_id)
    if not project:
        raise ValueError(f"Project #{project_id} not found")

    workspace_root = Path(project["path"]).resolve()
    repos = list_project_git_repos(workspace_root) if workspace_root.exists() else []
    installed_tools = [t["name"] for t in detect_local_domain_tools() if t["installed"]]
    knowledge_txt = load_workspace_knowledge(workspace_root, cfg.resolved_knowledge_dir())
    proj_skills = load_project_skills_context(cfg, project)
    shared_skills = load_context_skills(cfg.resolved_skills_dir(), project["primary_stack"])

    active_engine = select_active_pro_engine(router, preferred=preferred_engine) or "free"

    planner_input = (
        f"Project: {project['name']} ({project.get('description') or 'General workspace'})\n"
        f"Workspace Root: {workspace_root}\n"
        f"Git Repos Detected: {json.dumps([{'name': r['name'], 'branch': r['branch'], 'github_repo': r['github_repo']} for r in repos])}\n"
        f"Installed Local CLI Tools: {installed_tools}\n"
        f"Active Orchestration Engine: {active_engine}\n"
        + (f"\nWorkspace Knowledge:\n{knowledge_txt[:2200]}\n" if knowledge_txt else "")
        + (f"\nProject Skills:\n{proj_skills[:1800]}\n" if proj_skills else "")
        + (f"\nShared CRaSS Skills:\n{shared_skills[:1200]}\n" if shared_skills else "")
        + f"\nUSER GOAL:\n{goal}\n\n"
        "Respond ONLY with the valid JSON workflow plan matching the required schema."
    )

    ev_start = db.record_event(
        role="orchestrator",
        status="planning_workflow",
        message=f"Designing dynamic workflow ({active_engine}) for: {goal[:100]}",
        project_id=project_id,
        model_tier=active_engine,
    )
    if emit_cb:
        await emit_cb({"type": "agent_event", "event": ev_start})

    raw_text = ""
    plan_provider = active_engine
    try:
        if active_engine in ("agy", "claude"):
            res = await run_native_pro_agent(
                db=db,
                router=router,
                cfg=cfg,
                engine=active_engine,
                workspace_root=workspace_root,
                prompt=f"{DYNAMIC_PLANNER_PROMPT}\n\n{planner_input}",
                role_label="orchestrator",
                model_tier="medium",
                mode="plan",
                project_id=project_id,
                emit_cb=emit_cb,
                timeout_sec=120.0,
            )
            raw_text = res["content"]
            plan_provider = f"{res['engine']}:{res['model']}"
        else:
            resp = await router.complete(
                role=AgentRole.SSE,
                system_prompt=DYNAMIC_PLANNER_PROMPT,
                prompt=planner_input,
                temperature=0.15,
                max_tokens=1800,
                project_id=project_id,
                require_private=require_private,
            )
            raw_text = resp["content"]
            plan_provider = f"{resp['provider']}:{resp['model']}"
    except Exception:
        # Fallback cleanly to Free router if Pro CLI fails during planning
        resp = await router.complete(
            role=AgentRole.SSE,
            system_prompt=DYNAMIC_PLANNER_PROMPT,
            prompt=planner_input,
            temperature=0.15,
            max_tokens=1800,
            project_id=project_id,
            require_private=require_private,
        )
        raw_text = resp["content"]
        plan_provider = f"{resp['provider']}:{resp['model']}"

    parsed = _extract_json(raw_text)
    plan = _normalize_plan(parsed, goal=goal, repos=repos)

    wf = db.create_workflow(
        project_id=project_id,
        chat_message_id=chat_message_id,
        title=plan["title"],
        goal=goal,
        domain=plan["domain"],
        engine=active_engine,
        stages=plan["stages"],
        git_plan=plan["git_plan"],
        github_card=plan["github_card"],
        skills_plan=plan["skills_plan"],
        options={"plan_provider": plan_provider},
    )
    wf = db.update_workflow(wf["id"], summary=plan["summary"]) or wf

    ev_done = db.record_event(
        role="orchestrator",
        status="plan_ready",
        message=f"Workflow #{wf['id']} planned ({len(wf['stages'])} stages, domain={wf['domain']}). Awaiting your confirmation.",
        project_id=project_id,
        model_tier=plan_provider,
    )
    if emit_cb:
        await emit_cb({"type": "agent_event", "event": ev_done})
        await emit_cb({"type": "workflow_update", "workflow": wf})

    return wf


def _build_claude_agents_dict(stages: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """Converts dynamic workflow stages into Claude Code `--agents` custom subagent definitions."""
    agents: dict[str, dict[str, str]] = {}
    for st in stages:
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(st.get("id") or st.get("role_title") or "agent").lower()).strip("-")
        if not slug:
            continue
        agents[slug] = {
            "description": f"{st.get('role_title', 'Specialist')}: {st.get('name', '')}",
            "prompt": (
                f"You are {st.get('role_title', 'Specialist')}. "
                f"Own this stage strictly and accurately: {st.get('description', '')}. "
                "Never use em-dash characters."
            ),
        }
    return agents


async def execute_dynamic_workflow(
    db: OfficeDB,
    router: MultiProviderRouter,
    cfg: Settings,
    workflow_id: int,
    options: dict[str, Any],
    emit_cb: Optional[EventEmitter] = None,
) -> dict[str, Any]:
    """
    Phase B (Confirmed Execution):
    1. Captures a pre-run multi-repo workspace baseline so Undo/Rewind ALWAYS works cleanly.
    2. Creates/switches to the approved Git feature branch (if enabled).
    3. Creates a GitHub Issue/Card (if enabled) and updates it with stage status + tracked time.
    4. Runs EVERY dynamic stage using the real native Pro CLI (`agy` or `claude`) when Pro is ON,
       or CRaSS's Free multi-agent pipeline when Pro is OFF!
    5. Auto-updates project-wise AI Skill files (`knowledge/<project>/skills/`) & records post-run snapshots.
    6. Optionally deploys to test branch or opens PR to prod when explicitly opted in by the user.
    """
    wf = db.get_workflow(workflow_id)
    if not wf:
        raise ValueError(f"Workflow #{workflow_id} not found")

    project = db.get_project(wf["project_id"])
    if not project:
        raise ValueError(f"Project #{wf['project_id']} not found")

    workspace_root = Path(project["path"]).resolve()
    t_start = time.perf_counter()

    # Apply any user edits to stages / branch / engine
    stages: list[dict[str, Any]] = (
        list(options["stages_override"])
        if options.get("stages_override")
        else list(wf["stages"])
    )
    git_plan = dict(wf.get("git_plan") or {})
    if options.get("feature_branch"):
        git_plan["feature_branch"] = sanitize_branch_name(str(options["feature_branch"]))
    if options.get("target_repo"):
        git_plan["target_repo"] = str(options["target_repo"])
    if options.get("test_branch"):
        git_plan["test_branch"] = str(options["test_branch"])
    if options.get("prod_branch"):
        git_plan["prod_branch"] = str(options["prod_branch"])

    github_card = dict(wf.get("github_card") or {})
    preferred_engine = str(options.get("preferred_engine") or wf.get("engine") or "auto")
    active_engine = select_active_pro_engine(router, preferred=preferred_engine) or "free"

    # Link a tracked Task record so Tasks panel, Diff, Commit & Time-Travel Undo all integrate seamlessly
    task_id = wf.get("task_id")
    if not task_id:
        created_task = db.create_task(
            project_id=project["id"],
            title=wf["title"][:180],
            description=wf["goal"],
            acceptance_criteria=wf.get("summary") or "Complete all workflow stages accurately.",
            task_type=TaskType.BUGFIX.value if "hotfix" in wf["domain"] else TaskType.FEATURE.value,
            priority=2,
            assigned_role=AgentRole.SSE.value,
        )
        task_id = created_task["id"]

    wf = db.update_workflow(
        workflow_id,
        task_id=task_id,
        engine=active_engine,
        status="running",
        stages=stages,
        git_plan=git_plan,
        options=options,
    ) or wf
    db.update_task(
        task_id,
        status=TaskStatus.IN_PROGRESS,
        branch_name=git_plan.get("feature_branch") if git_plan.get("enabled") else None,
        worktree_path=str(workspace_root),
    )
    if emit_cb:
        await emit_cb({"type": "workflow_update", "workflow": wf})

    # 1. Capture pre-run multi-repo workspace baseline BEFORE any native agent touches disk
    baseline = capture_multi_repo_baseline(workspace_root)

    # 2. Optional Git Feature Branch creation
    target_repo_path: Optional[Path] = None
    branch_result: Optional[dict[str, Any]] = None
    if options.get("create_branch", True) and git_plan.get("enabled"):
        try:
            target_repo_path = resolve_repo_path(workspace_root, git_plan.get("target_repo", ""))
            branch_result = checkout_or_create_branch(
                repo_path=target_repo_path,
                branch_name=git_plan.get("feature_branch") or _default_branch_slug(wf["goal"], wf["domain"]),
                base_branch=git_plan.get("base_branch", ""),
            )
            git_plan["feature_branch"] = branch_result["branch"]
            db.update_task(task_id, branch_name=branch_result["branch"])
            ev_br = db.record_event(
                role="orchestrator",
                status="branch_ready",
                message=f"Checked out branch '{branch_result['branch']}' in {target_repo_path.name}",
                project_id=project["id"],
                task_id=task_id,
                model_tier="git",
            )
            if emit_cb:
                await emit_cb({"type": "agent_event", "event": ev_br})
        except Exception as exc:
            git_plan["branch_warning"] = str(exc)

    # 3. Optional GitHub Card / Issue creation
    if options.get("create_github_card") and target_repo_path:
        try:
            checklist_md = "\n".join(f"- [ ] {s['name']} ({s['role_title']})" for s in stages)
            issue_body = (
                f"## CRaSS Workflow #{workflow_id}\n"
                f"**Domain:** `{wf['domain']}` | **Engine:** `{active_engine}` | **Branch:** `{git_plan.get('feature_branch', '-')}`\n\n"
                f"### Goal\n{wf['goal']}\n\n"
                f"### Dynamic Workflow Stages\n{checklist_md}\n"
            )
            created_issue = create_github_issue(
                repo_path=target_repo_path,
                title=github_card.get("issue_title") or wf["title"],
                body=issue_body,
                labels=github_card.get("labels") or [],
            )
            github_card["issue_number"] = created_issue.get("number")
            github_card["issue_url"] = created_issue.get("url")
            wf = db.update_workflow(workflow_id, github_card=github_card) or wf
            if emit_cb:
                await emit_cb({"type": "workflow_update", "workflow": wf})
        except Exception as exc:
            github_card["card_warning"] = str(exc)

    # 4. Execute each dynamic stage!
    resume_mode = bool(options.get("resume_failed", False))
    prior_outputs: list[str] = []
    session_id: Optional[str] = wf.get("session_id")
    total_tokens = int(wf.get("total_tokens") or 0) if resume_mode else 0
    prior_duration = float(wf.get("total_duration_sec") or 0.0) if resume_mode else 0.0
    claude_agents = _build_claude_agents_dict(stages) if active_engine == "claude" else None
    project_skills_ctx = load_project_skills_context(cfg, project)
    shared_skills_ctx = load_context_skills(cfg.resolved_skills_dir(), project["primary_stack"])

    if active_engine in ("agy", "claude"):
        for idx, st in enumerate(stages):
            if resume_mode and st.get("status") == "done":
                prior_outputs.append(
                    f"[{st['name']} - {st['role_title']}]\n{str(st.get('output_preview') or '')[:1200]}"
                )
                continue

            st["status"] = "running"
            wf = db.update_workflow(workflow_id, stages=stages) or wf
            if emit_cb:
                await emit_cb({"type": "workflow_update", "workflow": wf})

            stage_t0 = time.perf_counter()
            prior_block = "\n\n".join(prior_outputs[-3:])
            stage_prompt = (
                f"You are acting as '{st['role_title']}' executing Stage {idx + 1}/{len(stages)}: '{st['name']}' "
                f"in a dynamic CRaSS orchestrated workflow.\n"
                f"Project: {project['name']} (Root: {workspace_root})\n"
                f"Domain: {wf['domain']}\n"
                f"Overall User Goal: {wf['goal']}\n"
                f"Your Stage Ownership: {st['description']}\n"
                f"Recommended Tools: {', '.join(st.get('tools_needed') or []) or 'use native tools/MCPs/subagents as needed'}\n"
                "Rules:\n"
                "- Do REAL work directly in the workspace (inspect real files, run real commands/scripts/tests/media tools, spawn native subagents if helpful).\n"
                "- NEVER run `git commit`, `git push`, or merge PRs unless explicitly instructed in this stage.\n"
                "- Never use the em-dash character anywhere; use regular hyphens (-).\n"
                + (f"\nProject Skills:\n{project_skills_ctx[:1800]}\n" if project_skills_ctx else "")
                + (f"\nShared Rules:\n{shared_skills_ctx[:1000]}\n" if shared_skills_ctx else "")
                + (f"\nPrevious Stage Outputs:\n{prior_block[:2500]}\n" if prior_block else "")
                + "\nEnd with a concise summary of exact actions executed, files/outputs created, and verification results."
            )

            try:
                res = await run_native_pro_agent(
                    db=db,
                    router=router,
                    cfg=cfg,
                    engine=active_engine,
                    workspace_root=workspace_root,
                    prompt=stage_prompt,
                    role_label=st["role_title"].lower().replace(" ", "_")[:24],
                    model_tier=st.get("model_tier", "medium"),
                    mode="auto",
                    project_id=project["id"],
                    task_id=task_id,
                    session_id=session_id,
                    dynamic_agents=claude_agents,
                    emit_cb=emit_cb,
                    timeout_sec=360.0,
                )
                session_id = res.get("session_id") or session_id
                st["status"] = "done"
                st["duration_sec"] = res["duration_sec"]
                st["model_used"] = res["model"]
                st["engine_used"] = res["engine"]
                st["tokens_used"] = int(res.get("total_tokens") or 0)
                st["output_preview"] = res["content"][:1500]
                total_tokens += st["tokens_used"]
                prior_outputs.append(f"[{st['name']} - {st['role_title']}]\n{res['content'][:1200]}")
            except Exception as exc:
                st["status"] = "failed"
                st["duration_sec"] = round(time.perf_counter() - stage_t0, 2)
                st["output_preview"] = f"Stage failed: {exc}"
                partial_written = record_diff_snapshots_from_baseline(
                    db, project["id"], task_id, workspace_root, baseline
                )
                # Also discover any media files already generated by earlier completed stages
                all_rel_candidates = list(partial_written)
                if workspace_root.exists():
                    for p in workspace_root.rglob("*"):
                        if p.is_file() and len(all_rel_candidates) < 100:
                            all_rel_candidates.append(str(p.relative_to(workspace_root)).replace("\\", "/"))
                partial_media = extract_media_entries(workspace_root, all_rel_candidates)
                wf = db.update_workflow(
                    workflow_id,
                    status="failed",
                    stages=stages,
                    session_id=session_id,
                    total_duration_sec=round(prior_duration + (time.perf_counter() - t_start), 2),
                    total_tokens=total_tokens,
                    summary=f"Failed at stage '{st['name']}': {exc}",
                ) or wf
                db.update_task(task_id, status=TaskStatus.BLOCKED)
                bot_fail_msg = db.add_chat_message(
                    project_id=project["id"],
                    sender="assistant",
                    role="orchestrator",
                    mode="plan_workflow",
                    content=(
                        f"Workflow #{workflow_id} paused at stage '{st['name']}'.\n"
                        f"Error: {str(exc)[:300]}\n"
                        + (
                            f"Earlier stages already generated {len(partial_media)} media file(s) shown below.\n"
                            if partial_media
                            else ""
                        )
                        + "Click 'Resume Failed Stage' to retry only this stage without re-running completed stages."
                    ).replace("\u2014", "-"),
                    metadata={
                        "workflow_id": workflow_id,
                        "task_id": task_id,
                        "can_resume": True,
                        "written_files": partial_written,
                        "media_files": partial_media,
                        "rollback_available": bool(partial_written),
                    },
                )
                if emit_cb:
                    await emit_cb({"type": "workflow_update", "workflow": wf})
                return {
                    "workflow": wf,
                    "task": db.get_task(task_id),
                    "written_files": partial_written,
                    "media_files": partial_media,
                    "assistant_message": bot_fail_msg,
                }

            wf = db.update_workflow(
                workflow_id,
                stages=stages,
                session_id=session_id,
                total_duration_sec=round(prior_duration + (time.perf_counter() - t_start), 2),
                total_tokens=total_tokens,
            ) or wf
            if emit_cb:
                await emit_cb({"type": "workflow_update", "workflow": wf})
    else:
        # Free fallback mode when neither Google One Pro nor Claude Code Pro is turned ON
        for st in stages:
            st["status"] = "running"
            st["engine_used"] = "free"
        wf = db.update_workflow(workflow_id, stages=stages) or wf
        if emit_cb:
            await emit_cb({"type": "workflow_update", "workflow": wf})

        pipe_res = await run_task_pipeline(
            db=db,
            router=router,
            cfg=cfg,
            task_id=task_id,
            require_private=bool(options.get("require_private", False)),
            run_gates=True,
            emit_cb=emit_cb,
        )
        for st in stages:
            st["status"] = "done"
            st["duration_sec"] = round((time.perf_counter() - t_start) / max(1, len(stages)), 2)
            st["model_used"] = "free_pool"
            st["output_preview"] = (pipe_res.get("tech_lead") or {}).get("review_notes", "")[:400]
        prior_outputs.append(json.dumps(pipe_res.get("tech_lead") or {})[:1200])

    # 5. Record exact multi-repo file snapshots from pre-run baseline so Time-Travel Undo works 100%!
    written_files = record_diff_snapshots_from_baseline(
        db=db,
        project_id=project["id"],
        task_id=task_id,
        workspace_root=workspace_root,
        baseline=baseline,
    )

    total_sec = round(time.perf_counter() - t_start, 2)

    # 6. Auto-update Project-Wise AI Skill files so the project gets smarter after every workflow
    updated_skills: list[str] = []
    if options.get("auto_update_skills", True):
        skill_slug = (wf.get("skills_plan") or [f"{wf['domain']}-notes"])[0]
        skill_md = (
            f"# {wf['title']}\n\n"
            f"- Domain: {wf['domain']}\n"
            f"- Engine: {active_engine}\n"
            f"- Duration: {total_sec}s\n"
            f"- Files Touched: {', '.join(written_files[:15]) or 'none'}\n\n"
            f"## Key Outcomes\n"
            + "\n\n".join(prior_outputs[-3:])[:2400]
        )
        saved_sk = save_project_skill_file(cfg, project, skill_slug, skill_md)
        updated_skills.append(saved_sk["filename"])
        append_learned_skill(
            cfg.resolved_skills_dir(),
            title=wf["title"],
            lesson=f"[{wf['domain']}] Completed via {active_engine} in {total_sec}s. Files: {', '.join(written_files[:6]) or 'none'}.",
            project_name=project["name"],
            stack=project["primary_stack"],
        )

    # 7. Update GitHub Card with live checklist completion + tracked elapsed time
    if github_card.get("issue_number") and target_repo_path:
        try:
            done_lines = "\n".join(
                f"- [x] **{s['name']}** ({s['role_title']}) - `{s.get('model_used') or active_engine}` ({s.get('duration_sec', 0)}s)"
                for s in stages
            )
            comment_body = (
                f"### CRaSS Workflow #{workflow_id} Completed\n"
                f"- **Total Time Tracked:** `{total_sec}s` (`{round(total_sec / 60.0, 2)} min`)\n"
                f"- **Engine:** `{active_engine}` | **Tokens:** `{total_tokens}`\n"
                f"- **Branch:** `{git_plan.get('feature_branch', '-')}`\n"
                f"- **Files Changed (uncommitted for review):** `{len(written_files)}`\n\n"
                f"#### Stage Report\n{done_lines}"
            )
            comment_github_issue(target_repo_path, int(github_card["issue_number"]), comment_body)
            github_card["time_logged_sec"] = total_sec
        except Exception as exc:
            github_card["comment_warning"] = str(exc)

    final_summary = (
        f"Workflow #{workflow_id} ({wf['domain']}) completed via {active_engine} in {total_sec}s. "
        f"Stages done: {len(stages)}/{len(stages)}. "
        f"Files touched: {len(written_files)} (uncommitted for your VS Code review)."
    )

    wf = db.update_workflow(
        workflow_id,
        status="human_review",
        stages=stages,
        git_plan=git_plan,
        github_card=github_card,
        session_id=session_id,
        total_duration_sec=total_sec,
        total_tokens=total_tokens,
        summary=final_summary,
    ) or wf

    db.update_task(
        task_id,
        status=TaskStatus.HUMAN_REVIEW,
        assigned_role=AgentRole.HUMAN,
        cloud_tokens=total_tokens,
        last_checkpoint={
            "workflow_id": workflow_id,
            "engine": active_engine,
            "written_files": written_files,
            "updated_skills": updated_skills,
            "total_duration_sec": total_sec,
            "github_issue": github_card.get("issue_url"),
        },
    )

    # Also include media files generated in earlier stages when resuming a workflow
    media_candidates = list(written_files)
    if resume_mode and workspace_root.exists():
        for p in workspace_root.rglob("*"):
            if p.is_file() and len(media_candidates) < 120:
                media_candidates.append(str(p.relative_to(workspace_root)).replace("\\", "/"))
    media_files = extract_media_entries(workspace_root, media_candidates)

    branch_line = (
        f"Branch: {git_plan.get('feature_branch')}\n"
        if git_plan.get("enabled") and git_plan.get("feature_branch")
        else ""
    )

    bot_msg = db.add_chat_message(
        project_id=project["id"],
        sender="assistant",
        role="orchestrator",
        mode="plan_workflow",
        content=(
            f"### Workflow #{workflow_id} Completed ({wf['domain']} via {active_engine})\n"
            f"- **Time Tracked:** {total_sec}s | **Tokens:** {total_tokens}\n"
            + (f"- **{branch_line.strip()}**\n" if branch_line else "")
            + (f"- **GitHub Card:** {github_card['issue_url']}\n" if github_card.get("issue_url") else "")
            + f"- **Files created/modified:** {', '.join(f'`{f}`' for f in written_files[:12]) or 'none'}\n"
            + f"- **Skills updated:** {', '.join(updated_skills) or 'none'}\n\n"
            + "\n\n".join(
                f"#### {s['name']} ({s['role_title']}, {s.get('duration_sec', 0)}s)\n{s.get('output_preview', '')[:900]}"
                for s in stages
            )
        ).replace("\u2014", "-"),
        metadata={
            "workflow_id": workflow_id,
            "task_id": task_id,
            "engine": active_engine,
            "written_files": written_files,
            "media_files": media_files,
            "rollback_available": True,
        },
    )

    ev_finish = db.record_event(
        role="human",
        status="workflow_ready_for_review",
        message=final_summary,
        project_id=project["id"],
        task_id=task_id,
        model_tier=active_engine,
    )
    if emit_cb:
        await emit_cb({"type": "agent_event", "event": ev_finish})
        await emit_cb({"type": "workflow_update", "workflow": wf})

    return {
        "workflow": wf,
        "task": db.get_task(task_id),
        "written_files": written_files,
        "updated_skills": updated_skills,
        "assistant_message": bot_msg,
    }


def deploy_workflow_to_test(
    db: OfficeDB,
    workflow_id: int,
    test_branch: str = "test",
    push: bool = False,
) -> dict[str, Any]:
    wf = db.get_workflow(workflow_id)
    if not wf:
        raise ValueError(f"Workflow #{workflow_id} not found")
    project = db.get_project(wf["project_id"])
    if not project:
        raise ValueError("Project not found")
    git_plan = dict(wf.get("git_plan") or {})
    repo_path = resolve_repo_path(Path(project["path"]).resolve(), git_plan.get("target_repo", ""))
    result = deploy_to_test_branch(
        repo_path=repo_path,
        feature_branch=git_plan.get("feature_branch", ""),
        test_branch=test_branch or git_plan.get("test_branch", "test"),
        push=push,
    )
    git_plan["deployed_to_test"] = result
    db.update_workflow(workflow_id, git_plan=git_plan)
    return result


def open_workflow_pr_to_prod(
    db: OfficeDB,
    workflow_id: int,
    base_branch: str = "main",
    title: Optional[str] = None,
    body: Optional[str] = None,
    draft: bool = False,
    push_branch_first: bool = True,
) -> dict[str, Any]:
    wf = db.get_workflow(workflow_id)
    if not wf:
        raise ValueError(f"Workflow #{workflow_id} not found")
    project = db.get_project(wf["project_id"])
    if not project:
        raise ValueError("Project not found")
    git_plan = dict(wf.get("git_plan") or {})
    repo_path = resolve_repo_path(Path(project["path"]).resolve(), git_plan.get("target_repo", ""))
    pr_body = body or (
        f"## CRaSS Workflow #{workflow_id}: {wf['title']}\n\n"
        f"{wf.get('summary') or wf['goal']}\n\n"
        f"- Domain: `{wf['domain']}`\n"
        f"- Time Tracked: `{wf.get('total_duration_sec', 0)}s`\n"
        + (f"- Related Issue: {wf['github_card']['issue_url']}\n" if (wf.get("github_card") or {}).get("issue_url") else "")
    )
    pr = create_github_pr(
        repo_path=repo_path,
        title=title or wf["title"],
        body=pr_body,
        base_branch=base_branch or git_plan.get("prod_branch", "main"),
        draft=draft,
        push_branch_first=push_branch_first,
    )
    git_plan["pr"] = pr
    db.update_workflow(workflow_id, git_plan=git_plan)
    return pr
