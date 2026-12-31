import json
from pathlib import Path
from typing import Any, Optional

from app.config import Settings
from app.db.database import OfficeDB
from app.db.schemas import AgentRole, TaskType
from app.engine.extensions import load_project_skills_context
from app.engine.github_ops import (
    get_github_pr_diff,
    list_github_issues,
    list_github_prs,
    resolve_repo_path,
)
from app.engine.indexer import load_workspace_knowledge
from app.engine.pipeline import EventEmitter, _extract_json, run_task_pipeline
from app.engine.pro_orchestrator import (
    AgentCancelledError,
    run_native_pro_agent,
    select_active_pro_engine,
)
from app.engine.rollback import (
    capture_multi_repo_baseline,
    record_diff_snapshots_from_baseline,
)
from app.engine.skills import append_learned_skill, load_context_skills
from app.engine.workspace import extract_media_entries
from app.engine.workflow_engine import plan_dynamic_workflow
from app.engine.tools import (
    discover_repo_db_urls,
    tool_list_files,
    tool_read_file,
    tool_read_logs,
    tool_run_command,
    tool_run_readonly_sql,
    tool_search_code,
)
from app.router.debugger import inspect_repo_health, triage_incident
from app.router.providers import MultiProviderRouter

AGENT_TOOLS_PROMPT = """You are the CRaSS Project Tech Lead & Debugger Agent.
You have REAL local tools to inspect the user's actual codebase (all repos inside their workspace) and read-only database.

CRITICAL RULES:
1. NEVER guess file contents, routes, or database values. ALWAYS call tools first to verify real code and real DB rows!
2. Never use the em-dash character anywhere; use a plain hyphen (-).
3. Stay strictly read-only during chat/debug (never claim you modified code).
4. Respond ONLY with a single valid JSON object in ONE of these two formats:

Format A - Call a tool:
{"tool": "search_code", "args": {"query": "centerForming", "subpath": ""}}
{"tool": "read_file", "args": {"path": "frontend/src/services/center.ts", "start_line": 1, "end_line": 120}}
{"tool": "list_files", "args": {"subpath": ""}}
{"tool": "read_logs", "args": {"path": "", "tail_lines": 120}}
{"tool": "run_readonly_sql", "args": {"query": "SELECT id, name, LENGTH(name) FROM m_group WHERE name LIKE '%ALUTHPARA%' LIMIT 20", "repo": ""}}
{"tool": "run_command", "args": {"command": "npx jest tests/example.test.ts --runInBand", "cwd_subpath": "fused-backend"}}
{"tool": "list_github_prs", "args": {"repo": ""}}
{"tool": "get_pr_diff", "args": {"pr_number": 12, "repo": ""}}
{"tool": "list_github_issues", "args": {"repo": ""}}
{"tool": "save_context", "args": {"note": "Short verified fact about a module, repo, or DB table"}}

Format B - Give your final verified answer (ONLY after inspecting the real files / DB):
{"final_answer": "Concise, evidence-backed answer citing exact file paths, line numbers, and/or SQL output."}
"""


async def _emit_tool_event(
    db: OfficeDB,
    emit_cb: Optional[EventEmitter],
    role: str,
    status: str,
    message: str,
    project_id: int,
    file_path: Optional[str] = None,
) -> None:
    ev = db.record_event(
        role=role,
        status=status,
        message=message.replace("\u2014", "-"),
        project_id=project_id,
        file_path=file_path,
        model_tier="tool",
    )
    if emit_cb:
        await emit_cb({"type": "agent_event", "event": ev})


def _format_attachments_context(workspace_root: Path, attachments: list[dict[str, Any]]) -> str:
    """Formats uploaded images, PDFs, media, and code files into structured context for Pro CLIs & Free LLMs."""
    if not attachments:
        return ""
    lines = ["USER UPLOADED ATTACHMENTS (saved inside workspace; inspect/read/use them directly!):"]
    text_exts = {".txt", ".md", ".json", ".csv", ".tsv", ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".sql", ".yml", ".yaml", ".xml", ".env", ".log"}
    for att in attachments[:10]:
        rel = str(att.get("rel_path") or "").strip()
        fname = str(att.get("filename") or Path(rel).name)
        mtype = str(att.get("media_type") or att.get("content_type") or "file")
        full = (workspace_root / rel).resolve() if rel else None
        lines.append(f"- {fname} ({mtype}) -> relative: `{rel}` | absolute: `{full}`")
        if full and full.exists() and full.is_file() and full.suffix.lower() in text_exts and full.stat().st_size <= 64_000:
            try:
                snippet = full.read_text(encoding="utf-8", errors="replace")[:2500]
                lines.append(f"  Preview of {fname}:\n```\n{snippet}\n```")
            except Exception:
                pass
    return "\n".join(lines)


async def _run_agentic_tool_chat(
    db: OfficeDB,
    router: MultiProviderRouter,
    cfg: Settings,
    project: dict[str, Any],
    workspace_root: Path,
    user_message: str,
    role: AgentRole,
    extra_context: str = "",
    require_private: bool = False,
    emit_cb: Optional[EventEmitter] = None,
    max_steps: int = 6,
    model_override: Optional[str] = None,
) -> dict[str, Any]:
    """
    Real multi-step tool-use loop:
    - When Google One Pro (`agy`) or Claude Code Pro (`claude`) is ON: delegates directly to the
      native production agent CLI in read-only `plan` mode so it uses all native tools, MCPs,
      and subagents with live WebSocket streaming!
    - When both Pro toggles are OFF: runs CRaSS's Free API tool-use loop.
    """
    pro_engine = None if (model_override and model_override.startswith("provider:")) else select_active_pro_engine(router)
    if pro_engine in ("agy", "claude"):
        proj_skills = load_project_skills_context(cfg, project)
        shared_skills = load_context_skills(cfg.resolved_skills_dir(), project["primary_stack"])
        all_projects_summary = db.get_all_projects_context_summary() if project.get("is_default") else ""
        history = db.list_chat_messages(project_id=project["id"], limit=8)
        history_txt = "\n".join(f"{m['sender']}: {m['content'][:400]}" for m in history[:-1])
        is_scratch = bool(project.get("is_managed_workspace")) or project.get("kind") == "quick_chat"
        run_mode = "auto" if is_scratch else "plan"
        safety_rule = (
            "Save any generated images, videos, audio, or scripts directly into the workspace root folder so the user can preview them immediately."
            if is_scratch
            else "Stay strictly read-only (do NOT modify or edit files unless asked)."
        )
        native_prompt = (
            f"You are assisting on '{project['name']}' (folder: {workspace_root}).\n"
            f"Role focus: {role.value}. {safety_rule}\n"
            "Never use the em-dash character anywhere; use regular hyphens (-).\n"
            "Inspect real files, logs, git status, or run checks directly before answering.\n"
            + (f"\nProject Scope: {project.get('description')}\n" if project.get("description") else "")
            + (f"\nSaved Context Notes:\n{project.get('context_notes')}\n" if project.get("context_notes") else "")
            + (f"\nAll Projects Summary:\n{all_projects_summary}\n" if all_projects_summary else "")
            + (f"\nProject Skills:\n{proj_skills[:1800]}\n" if proj_skills else "")
            + (f"\nShared Rules:\n{shared_skills[:1000]}\n" if shared_skills else "")
            + (f"\nAdditional Evidence:\n{extra_context}\n" if extra_context else "")
            + (f"\nRecent Chat:\n{history_txt}\n" if history_txt else "")
            + f"\nUser Request:\n{user_message}"
        )
        baseline = capture_multi_repo_baseline(workspace_root) if is_scratch else None
        try:
            pro_res = await run_native_pro_agent(
                db=db,
                router=router,
                cfg=cfg,
                engine=pro_engine,
                workspace_root=workspace_root,
                prompt=native_prompt,
                role_label=role.value,
                model_tier="high" if role == AgentRole.DEBUGGER else "medium",
                mode=run_mode,
                project_id=project["id"],
                emit_cb=emit_cb,
                timeout_sec=240.0,
                model_override=model_override,
            )
            media_files: list[dict[str, Any]] = []
            written_files: list[str] = []
            if baseline is not None:
                # Detect newly created media/files in managed quick-chat / creative folder
                tmp_task = db.create_task(
                    project_id=project["id"],
                    title=f"Chat output: {user_message[:80]}",
                    description=user_message,
                )
                written_files = record_diff_snapshots_from_baseline(
                    db, project["id"], tmp_task["id"], workspace_root, baseline
                )
                media_files = extract_media_entries(workspace_root, written_files)
                if not written_files:
                    # Clean up empty placeholder task if chat only answered text
                    with db.connect() as conn:
                        conn.execute("DELETE FROM tasks WHERE id = ?", (tmp_task["id"],))
            return {
                "answer": pro_res["content"],
                "tool_trace": pro_res["tool_trace"],
                "media_files": media_files,
                "written_files": written_files,
                "llm": {
                    "provider": pro_res["provider"],
                    "model": pro_res["model"],
                    "tier": pro_res["tier"],
                    "cost_usd": 0.0,
                    "engine": pro_res["engine"],
                    "session_id": pro_res.get("session_id"),
                },
            }
        except AgentCancelledError:
            return {
                "answer": "Stopped by user.",
                "tool_trace": [],
                "media_files": [],
                "written_files": [],
                "llm": {"provider": "cancelled", "model": "stopped", "cost_usd": 0.0},
            }
        except Exception:
            # Seamlessly fall back to Free tool loop if Pro CLI fails or quota exhausted
            pass

    detected_db_repos = list(discover_repo_db_urls(workspace_root).keys())

    knowledge_txt = load_workspace_knowledge(workspace_root, cfg.resolved_knowledge_dir())
    skills_txt = load_context_skills(cfg.resolved_skills_dir(), project["primary_stack"])
    all_projects_summary = db.get_all_projects_context_summary() if project.get("is_default") else ""
    history = db.list_chat_messages(project_id=project["id"], limit=8)
    history_txt = "\n".join(f"{m['sender']}: {m['content'][:500]}" for m in history[:-1])

    base_context = (
        f"Active Project: {project['name']} (is_default={project.get('is_default', False)})\n"
        f"Project Scope: {project.get('description') or 'Full workspace'}\n"
        f"Workspace Root (contains all repos): {workspace_root}\n"
        f"Repos with Auto-Detected Local DB Config: {detected_db_repos or 'None detected'}\n"
        + (f"\nSaved Project Context Notes:\n{project.get('context_notes')}\n" if project.get("context_notes") else "")
        + (f"\nAll Logical Projects Summary:\n{all_projects_summary}\n" if all_projects_summary else "")
        + (f"\nWorkspace Indexed Knowledge:\n{knowledge_txt}\n" if knowledge_txt else "")
        + f"\nShared CRaSS Skills:\n{skills_txt}\n"
        + (f"\nAdditional Evidence:\n{extra_context}\n" if extra_context else "")
        + (f"\nRecent Conversation:\n{history_txt}\n" if history_txt else "")
        + f"\nUser Request:\n{user_message}"
    )

    scratchpad: list[str] = []
    tool_trace: list[dict[str, Any]] = []
    last_resp: dict[str, Any] = {}

    for step in range(1, max_steps + 1):
        step_prompt = base_context
        if scratchpad:
            step_prompt += "\n\nTool Results Collected So Far:\n" + "\n\n".join(scratchpad)
            if step == max_steps:
                step_prompt += (
                    "\n\nThis is your final step. Return ONLY {\"final_answer\": \"...\"} "
                    "summarizing what you verified from the tool outputs above."
                )

        resp = await router.complete(
            role=role,
            system_prompt=AGENT_TOOLS_PROMPT,
            prompt=step_prompt,
            temperature=0.1,
            max_tokens=1600,
            project_id=project["id"],
            require_private=require_private,
            preferred_provider=model_override if (model_override and model_override.startswith("provider:")) else None,
        )
        last_resp = resp
        parsed = _extract_json(resp["content"])

        if not isinstance(parsed, dict):
            # Model returned plain text directly
            return {
                "answer": resp["content"].replace("\u2014", "-"),
                "tool_trace": tool_trace,
                "llm": resp,
            }

        if "final_answer" in parsed:
            return {
                "answer": str(parsed["final_answer"]).replace("\u2014", "-").strip(),
                "tool_trace": tool_trace,
                "llm": resp,
            }

        tool_name = str(parsed.get("tool") or "").strip()
        args = parsed.get("args") if isinstance(parsed.get("args"), dict) else {}

        if tool_name == "list_files":
            subpath = str(args.get("subpath") or "")
            await _emit_tool_event(
                db, emit_cb, role.value, "listing_files",
                f"Listing files in {subpath or 'workspace root'}", project["id"],
            )
            out = tool_list_files(workspace_root, subpath=subpath)
        elif tool_name == "search_code":
            q = str(args.get("query") or "")
            sub = str(args.get("subpath") or "")
            await _emit_tool_event(
                db, emit_cb, role.value, "searching_code",
                f"Searching codebase for '{q}'", project["id"],
            )
            out = tool_search_code(workspace_root, query=q, subpath=sub)
        elif tool_name == "read_file":
            fpath = str(args.get("path") or "")
            s_line = int(args.get("start_line") or 1)
            e_line = int(args.get("end_line") or 140)
            await _emit_tool_event(
                db, emit_cb, role.value, "reading_file",
                f"Reading {fpath} (L{s_line}-L{e_line})", project["id"], file_path=fpath,
            )
            out = tool_read_file(workspace_root, path=fpath, start_line=s_line, end_line=e_line)
        elif tool_name == "read_logs":
            lpath = str(args.get("path") or "")
            tlines = int(args.get("tail_lines") or 120)
            await _emit_tool_event(
                db, emit_cb, "debugger", "reading_logs",
                f"Reading log trace: {lpath or 'discovering workspace logs'}", project["id"], file_path=lpath or None,
            )
            out = tool_read_logs(workspace_root, path=lpath, tail_lines=tlines)
        elif tool_name == "run_readonly_sql":
            sql = str(args.get("query") or "")
            repo_arg = str(args.get("repo") or "")
            await _emit_tool_event(
                db, emit_cb, "debugger", "querying_db",
                f"Running read-only SQL ({repo_arg or 'auto'}): {sql[:90]}", project["id"],
            )
            out = tool_run_readonly_sql(workspace_root, query=sql, repo=repo_arg)
        elif tool_name == "run_command":
            cmd = str(args.get("command") or "")
            cwd_sub = str(args.get("cwd_subpath") or "")
            await _emit_tool_event(
                db, emit_cb, "qa", "running_command",
                f"Running command in {cwd_sub or '.'}: {cmd[:90]}", project["id"],
            )
            out = tool_run_command(workspace_root, command=cmd, cwd_subpath=cwd_sub)
        elif tool_name == "list_github_prs":
            rname = str(args.get("repo") or "")
            await _emit_tool_event(
                db, emit_cb, "tech_lead", "listing_prs",
                f"Listing GitHub PRs in {rname or 'default repo'}", project["id"],
            )
            try:
                out = {"prs": list_github_prs(resolve_repo_path(workspace_root, rname))}
            except Exception as exc:
                out = {"error": str(exc)}
        elif tool_name == "get_pr_diff":
            rname = str(args.get("repo") or "")
            pr_num = int(args.get("pr_number") or 0)
            await _emit_tool_event(
                db, emit_cb, "tech_lead", "reading_pr_diff",
                f"Reading PR #{pr_num} diff ({rname or 'default repo'})", project["id"],
            )
            try:
                out = get_github_pr_diff(resolve_repo_path(workspace_root, rname), pr_num)
            except Exception as exc:
                out = {"error": str(exc)}
        elif tool_name == "list_github_issues":
            rname = str(args.get("repo") or "")
            await _emit_tool_event(
                db, emit_cb, "sse", "listing_issues",
                f"Listing GitHub issues/cards in {rname or 'default repo'}", project["id"],
            )
            try:
                out = {"issues": list_github_issues(resolve_repo_path(workspace_root, rname))}
            except Exception as exc:
                out = {"error": str(exc)}
        elif tool_name == "save_context":
            note = str(args.get("note") or "").strip()
            if note:
                db.append_project_context_note(project["id"], note)
                append_learned_skill(
                    cfg.resolved_skills_dir(),
                    title=project["name"],
                    lesson=note,
                    project_name=project["name"],
                    stack=project["primary_stack"],
                )
            out = {"saved": bool(note), "note": note}
        else:
            # Unknown format -> treat content as final answer
            return {
                "answer": resp["content"].replace("\u2014", "-"),
                "tool_trace": tool_trace,
                "llm": resp,
            }

        compact_out = json.dumps(out, ensure_ascii=False)[:3500]
        tool_trace.append({"step": step, "tool": tool_name, "args": args, "summary": compact_out[:240]})
        scratchpad.append(f"[Step {step} Tool: {tool_name}({json.dumps(args)})]\n{compact_out}")

    return {
        "answer": (last_resp.get("content") or "Completed tool inspection.").replace("\u2014", "-"),
        "tool_trace": tool_trace,
        "llm": last_resp,
    }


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
    attachments: Optional[list[dict[str, Any]]] = None,
    model_override: Optional[str] = None,
) -> dict[str, Any]:
    """
    Unified Agentic Project Chatbot:
    - Supports uploaded images, videos, audio, PDFs, documents, and code files (`attachments`).
    - mode="plan_workflow": AI designs custom dynamic workflow for ANY domain & asks confirmation.
    - mode="chat": Delegates natively to Pro CLI (`agy`/`claude`) when ON, or Free tool-loop when OFF.
    - mode="debug": Deterministic log compression + DB/env drift check + live codebase/DB diagnosis.
    - mode="assign_task": Direct task pipeline execution (no auto-commit).
    """
    project = db.get_project(project_id)
    if not project:
        raise ValueError(f"Project {project_id} not found")

    rt = router.get_runtime_settings()
    workspace_root = Path(project["path"] or rt["workspace_root"]).resolve()
    att_list = attachments or []
    att_context = _format_attachments_context(workspace_root, att_list)
    enriched_message = f"{message}\n\n{att_context}".strip() if att_context else message

    user_msg = db.add_chat_message(
        project_id=project_id,
        sender="user",
        role="human",
        mode=mode,
        content=message,
        metadata={"attachments": att_list} if att_list else {},
    )

    if mode == "plan_workflow":
        wf = await plan_dynamic_workflow(
            db=db,
            router=router,
            cfg=cfg,
            project_id=project_id,
            goal=enriched_message,
            require_private=require_private,
            chat_message_id=user_msg["id"],
            emit_cb=emit_cb,
        )
        stage_lines = "\n".join(
            f"{i}. [{s['model_tier'].upper()}] {s['name']} ({s['role_title']}) - {s['description'][:120]}"
            for i, s in enumerate(wf["stages"], start=1)
        )
        git_p = wf.get("git_plan") or {}
        reply_text = (
            f"Dynamic Workflow Plan #{wf['id']} Ready (Domain: {wf['domain']} | Engine: {wf['engine']})\n"
            f"{wf['summary']}\n\n"
            f"Planned Stages:\n{stage_lines}\n\n"
            + (
                f"Git Branch Plan: {git_p.get('feature_branch')} (repo: {git_p.get('target_repo') or '.'}, test: {git_p.get('test_branch')}, prod: {git_p.get('prod_branch')})\n"
                if git_p.get("enabled")
                else "Git Branch Plan: Non-git / workspace task\n"
            )
            + "Review the stages & options below, then click Confirm & Execute Workflow."
        ).replace("\u2014", "-")
        bot_msg = db.add_chat_message(
            project_id=project_id,
            sender="assistant",
            role="orchestrator",
            mode="plan_workflow",
            content=reply_text,
            metadata={
                "workflow_id": wf["id"],
                "workflow": wf,
                "awaiting_confirmation": True,
                "provider": (wf.get("options") or {}).get("plan_provider") or wf["engine"],
            },
        )
        return {"user_message": user_msg, "assistant_message": bot_msg, "workflow": wf}

    if mode == "assign_task":
        created = db.create_task(
            project_id=project_id,
            title=message[:120],
            description=message,
            acceptance_criteria="Follow project rules, pass all quality gates, include tests, leave uncommitted on branch.",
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
        gate_results = (run_res.get("gates") or {}).get("results") or []
        gate_lines = (
            ", ".join(
                f"{g['name']}={'PASS' if g['passed'] else 'FAIL'}" for g in gate_results
            )
            or "none"
        )
        qa_notes = (run_res.get("qa") or {}).get("notes", "")
        tl_notes = (run_res.get("tech_lead") or {}).get("review_notes", "")
        researched = run_res.get("researched_files") or []
        reply_text = (
            f"Task #{task_out['id']} finished pipeline with status: {task_out['status']}.\n"
            f"Source files researched ({len(researched)}): {', '.join(researched[:8]) or 'none'}\n"
            f"Files written (uncommitted): {', '.join(run_res['written_files']) or 'none'}\n"
            f"Quality Gates: {gate_lines}\n"
            f"QA: {qa_notes[:220]}\n"
            f"Tech Lead: {tl_notes[:220]}\n"
            f"VS Code Link: {task_out.get('vscode_uri') or project['vscode_uri']}"
        ).replace("\u2014", "-")
        bot_msg = db.add_chat_message(
            project_id=project_id,
            sender="assistant",
            role="tech_lead",
            mode="assign_task",
            content=reply_text,
            metadata={
                "task_id": task_out["id"],
                "written_files": run_res["written_files"],
                "rollback_available": bool(run_res["written_files"]),
                "pipeline": run_res,
            },
        )
        return {"user_message": user_msg, "assistant_message": bot_msg, "pipeline": run_res}

    if mode == "debug":
        # Run deterministic repo/DB drift + log compression first (0 LLM tokens), then agentic tool investigation
        triage = await triage_incident(
            db=db,
            router=router,
            symptom=message,
            raw_logs=raw_logs,
            environment="production",
            project_id=project_id,
            use_llm_diagnosis=False,
            create_task=True,
            require_private=require_private,
        )
        extra = (
            f"Detected Kind: {triage['detected_kind']}\n"
            f"Compressed Logs:\n{triage['log_compression']['compressed_text']}\n"
            f"Repo Health Findings: {json.dumps((triage.get('repo_health') or {}).get('findings', []))}"
        )
        agent_res = await _run_agentic_tool_chat(
            db=db,
            router=router,
            cfg=cfg,
            project=project,
            workspace_root=workspace_root,
            user_message=enriched_message,
            role=AgentRole.DEBUGGER,
            extra_context=extra,
            require_private=require_private,
            emit_cb=emit_cb,
            model_override=model_override,
        )
        triage["diagnosis"] = agent_res["answer"]
        bot_msg = db.add_chat_message(
            project_id=project_id,
            sender="assistant",
            role="debugger",
            mode="debug",
            content=agent_res["answer"],
            metadata={
                "provider": (agent_res.get("llm") or {}).get("provider"),
                "tool_trace": agent_res["tool_trace"],
                "triage": triage,
            },
        )
        return {"user_message": user_msg, "assistant_message": bot_msg, "triage": triage}

    # Standard mode="chat" with REAL codebase & read-only DB tools!
    health = inspect_repo_health(workspace_root)
    extra = f"Git Status: {health['git_status'] or 'clean'}"
    agent_res = await _run_agentic_tool_chat(
        db=db,
        router=router,
        cfg=cfg,
        project=project,
        workspace_root=workspace_root,
        user_message=enriched_message,
        role=AgentRole.TECH_LEAD,
        extra_context=extra,
        require_private=require_private,
        emit_cb=emit_cb,
        model_override=model_override,
    )
    llm_meta = agent_res.get("llm") or {}
    bot_msg = db.add_chat_message(
        project_id=project_id,
        sender="assistant",
        role="tech_lead",
        mode="chat",
        content=agent_res["answer"],
        metadata={
            "provider": llm_meta.get("provider"),
            "model": llm_meta.get("model"),
            "cost_usd": llm_meta.get("cost_usd", 0.0),
            "tool_trace": agent_res["tool_trace"],
            "media_files": agent_res.get("media_files") or [],
            "written_files": agent_res.get("written_files") or [],
        },
    )
    return {
        "user_message": user_msg,
        "assistant_message": bot_msg,
        "tool_trace": agent_res["tool_trace"],
        "llm": llm_meta,
    }
