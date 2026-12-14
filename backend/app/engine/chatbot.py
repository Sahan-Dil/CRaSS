from pathlib import Path
from typing import Any, Optional

from app.config import Settings
from app.db.database import OfficeDB
from app.db.schemas import AgentRole, TaskType
from app.engine.pipeline import EventEmitter, run_task_pipeline
from app.engine.skills import load_context_skills
from app.router.debugger import inspect_repo_health, triage_incident
from app.router.providers import MultiProviderRouter


async def handle_project_chat(
    db: OfficeDB,
    router: MultiProviderRouter,
    cfg: Settings,
    project_id: int,
    message: str,
    mode: str = "chat",
    raw_logs: str = "",
    require_private: bool = False,
    emit_cb: Optional[EventEmitter] = None,
) -> dict[str, Any]:
    """
    Unified Project Context Chatbot:
    - mode="chat": Context-aware conversation with full knowledge of the active project
      (AGENTS.md, PROJECT_HANDBOOK.md, active tasks, repo health, and shared CRaSS skills).
    - mode="debug": Runs live incident & DB-sync triage directly on the active project.
    - mode="assign_task": Creates a tracked task and runs the full agent pipeline (no auto-commit).
    """
    project = db.get_project(project_id)
    if not project:
        raise ValueError(f"Project {project_id} not found")

    user_msg = db.add_chat_message(
        project_id=project_id,
        sender="user",
        role="human",
        mode=mode,
        content=message,
    )

    if mode == "debug":
        triage = await triage_incident(
            db=db,
            router=router,
            symptom=message,
            raw_logs=raw_logs,
            environment="production",
            project_id=project_id,
            use_llm_diagnosis=True,
            create_task=True,
            require_private=require_private,
        )
        findings_txt = "\n".join(
            f"- [{f['severity']}] {f['detail']}"
            for f in (triage.get("repo_health") or {}).get("findings", [])
        ) or "- No deterministic DB/env drift findings."
        reply_text = (
            f"Debug Triage ({triage['detected_kind']})\n\n"
            f"Findings:\n{findings_txt}\n\n"
            f"Recommended Checks:\n"
            + "\n".join(f"- {c}" for c in triage["recommended_checks"])
            + (f"\n\nDiagnosis:\n{triage['diagnosis']}" if triage.get("diagnosis") else "")
        ).replace("\u2014", "-")
        bot_msg = db.add_chat_message(
            project_id=project_id,
            sender="assistant",
            role="debugger",
            mode="debug",
            content=reply_text,
            metadata={"triage": triage},
        )
        return {"user_message": user_msg, "assistant_message": bot_msg, "triage": triage}

    if mode == "assign_task":
        created = db.create_task(
            project_id=project_id,
            title=message[:120],
            description=message,
            acceptance_criteria="Follow project AGENTS.md, pass all quality gates, include tests, leave uncommitted on branch.",
            task_type=TaskType.FEATURE.value,
            priority=2,
            assigned_role=AgentRole.SSE.value,
        )
        run_res = await run_task_pipeline(
            db=db,
            router=router,
            cfg=cfg,
            task_id=created["id"],
            require_private=require_private,
            run_gates=True,
            emit_cb=emit_cb,
        )
        task_out = run_res["task"]
        reply_text = (
            f"Task #{task_out['id']} finished pipeline with status: {task_out['status']}.\n"
            f"Branch: {task_out.get('branch_name') or 'local'} (uncommitted for your VS Code review)\n"
            f"Files touched: {', '.join(run_res['written_files']) or 'none'}\n"
            f"VS Code Link: {task_out.get('vscode_uri') or project['vscode_uri']}"
        ).replace("\u2014", "-")
        bot_msg = db.add_chat_message(
            project_id=project_id,
            sender="assistant",
            role="tech_lead",
            mode="assign_task",
            content=reply_text,
            metadata={"task_id": task_out["id"], "pipeline": run_res},
        )
        return {"user_message": user_msg, "assistant_message": bot_msg, "pipeline": run_res}

    # Standard context-aware project chat
    project_path = Path(project["path"])
    agents_md = (
        (project_path / "AGENTS.md").read_text(encoding="utf-8", errors="replace")[:2200]
        if (project_path / "AGENTS.md").exists()
        else ""
    )
    handbook_md = (
        (project_path / project["handbook_path"]).read_text(encoding="utf-8", errors="replace")[:2200]
        if (project_path / project["handbook_path"]).exists()
        else ""
    )
    skills_txt = load_context_skills(cfg.resolved_skills_dir(), project["primary_stack"])
    health = inspect_repo_health(project_path)
    recent_tasks = db.list_tasks(project_id=project_id)[:10]
    history = db.list_chat_messages(project_id=project_id, limit=8)
    history_txt = "\n".join(f"{m['sender']}: {m['content'][:400]}" for m in history[:-1])

    resp = await router.complete(
        role=AgentRole.TECH_LEAD,
        system_prompt=(
            "You are the CRaSS Project Tech Lead & Assistant. You have full context of the user's "
            "selected project, its handbook, git state, and shared CRaSS skills. "
            "Never use em-dash characters. Be clear, practical, and concise."
        ),
        prompt=(
            f"Project: {project['name']} ({project['primary_stack']}) at {project['path']}\n"
            f"Git Status: {health['git_status'] or 'clean'}\n"
            f"Active Tasks: {[(t['id'], t['title'], t['status']) for t in recent_tasks]}\n\n"
            f"AGENTS.md:\n{agents_md}\n\n"
            f"PROJECT_HANDBOOK.md:\n{handbook_md}\n\n"
            f"Shared Skills:\n{skills_txt}\n\n"
            f"Recent Chat:\n{history_txt}\n\n"
            f"User Message:\n{message}"
        ),
        temperature=0.2,
        max_tokens=1500,
        project_id=project_id,
        require_private=require_private,
    )
    reply_text = resp["content"].replace("\u2014", "-")
    bot_msg = db.add_chat_message(
        project_id=project_id,
        sender="assistant",
        role="tech_lead",
        mode="chat",
        content=reply_text,
        metadata={"provider": resp["provider"], "model": resp["model"], "cost_usd": resp["cost_usd"]},
    )
    return {"user_message": user_msg, "assistant_message": bot_msg, "llm": resp}
