import asyncio
import json
import tempfile
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from app.config import Settings
from app.db.database import OfficeDB
from app.router.providers import MultiProviderRouter, _find_cli_binary

EventEmitter = Callable[[dict[str, Any]], Awaitable[None]]

# Smart token-saving tier mapping for production Pro CLIs
AGY_TIER_MAP: dict[str, tuple[str, str]] = {
    "orchestrator": ("gemini-pro-orchestrator-neon", "high"),
    "high": ("gemini-4-neon-high", "high"),
    "medium": ("gemini-4-neon-medium", "medium"),
    "fast": ("gemini-4-hydrogen-medium", "low"),
}

CLAUDE_TIER_MAP: dict[str, tuple[str, str]] = {
    "orchestrator": ("opus", "high"),
    "high": ("opus", "high"),
    "medium": ("sonnet", "medium"),
    "fast": ("haiku", "low"),
}


def select_active_pro_engine(
    router: MultiProviderRouter,
    preferred: str = "auto",
) -> Optional[str]:
    """
    Returns 'claude' or 'agy' when a Pro subscription toggle is ON and the native CLI is installed.
    Returns None when neither Pro toggle is active (CRaSS falls back to its Free API/tool engine).
    """
    if preferred == "free":
        return None
    rt = router.get_runtime_settings()
    claude_ready = bool(rt.get("enable_claude_code_pro")) and _find_cli_binary(router.cfg.claude_code_cli) is not None
    agy_ready = bool(rt.get("enable_google_one_pro")) and _find_cli_binary(router.cfg.agy_cli) is not None

    if preferred == "claude" and claude_ready:
        return "claude"
    if preferred == "agy" and agy_ready:
        return "agy"
    if claude_ready:
        return "claude"
    if agy_ready:
        return "agy"
    return None


def _collect_child_dirs(workspace_root: Path, limit: int = 8) -> list[str]:
    """Collects top-level child directories (repos/modules) for --add-dir mounting."""
    out: list[str] = []
    if not workspace_root.exists() or not workspace_root.is_dir():
        return out
    for child in sorted(workspace_root.iterdir(), key=lambda p: p.name.lower()):
        if len(out) >= limit:
            break
        if child.is_dir() and not child.name.startswith(".") and child.name not in ("node_modules", ".venv", "venv"):
            out.append(str(child.resolve()))
    return out


async def _emit(
    db: OfficeDB,
    emit_cb: Optional[EventEmitter],
    role: str,
    status: str,
    message: str,
    project_id: Optional[int] = None,
    task_id: Optional[int] = None,
    model_tier: Optional[str] = None,
    file_path: Optional[str] = None,
) -> dict[str, Any]:
    ev = db.record_event(
        role=role,
        status=status,
        message=message.replace("\u2014", "-")[:400],
        project_id=project_id,
        task_id=task_id,
        file_path=file_path,
        model_tier=model_tier,
    )
    if emit_cb:
        await emit_cb({"type": "agent_event", "event": ev})
    return ev


def _extract_agy_tool_summary(step_update: dict[str, Any]) -> Optional[str]:
    """Extracts a concise human-readable activity summary from an agy stream-json step_update."""
    step_type = str(step_update.get("step_type") or "")
    state = str(step_update.get("state") or "")
    if step_type in ("user_input", "agent_response"):
        return None
    tool_name = (
        step_update.get("tool_name")
        or step_update.get("name")
        or step_type
    )
    if not tool_name:
        return None
    detail = ""
    for key in ("command", "path", "file_path", "query", "role", "title", "url"):
        val = step_update.get(key)
        if val:
            detail = f": {str(val)[:100]}"
            break
    return f"{tool_name} ({state.lower() or 'running'}){detail}"


def _extract_claude_tool_summaries(payload: dict[str, Any]) -> list[tuple[str, str]]:
    """Extracts tool_use / subagent activity summaries from a claude stream-json frame."""
    items: list[tuple[str, str]] = []
    msg = payload.get("message")
    if isinstance(msg, dict):
        content = msg.get("content")
        if isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    tname = str(block.get("name") or "tool")
                    inp = block.get("input") if isinstance(block.get("input"), dict) else {}
                    hint = ""
                    for k in ("command", "file_path", "path", "pattern", "description", "subagent_type", "prompt"):
                        if inp.get(k):
                            hint = f": {str(inp[k])[:100]}"
                            break
                    items.append((tname, f"{tname}{hint}"))
    return items


async def run_native_pro_agent(
    db: OfficeDB,
    router: MultiProviderRouter,
    cfg: Settings,
    engine: str,
    workspace_root: Path,
    prompt: str,
    role_label: str = "orchestrator",
    model_tier: str = "medium",
    mode: str = "auto",  # "auto" (full tools) | "plan" (read-only analysis/planning)
    project_id: Optional[int] = None,
    task_id: Optional[int] = None,
    session_id: Optional[str] = None,
    dynamic_agents: Optional[dict[str, dict[str, str]]] = None,
    emit_cb: Optional[EventEmitter] = None,
    timeout_sec: float = 360.0,
) -> dict[str, Any]:
    """
    Delegates real work directly to the native production CLI (`agy` or `claude`)
    with full native tools, MCP servers, plugins, browser, terminal, and subagents,
    streaming live progress events to CRaSS UI via WebSocket.
    """
    root = workspace_root.resolve()
    t0 = time.perf_counter()
    clean_prompt = prompt.replace("\u2014", "-")

    if engine == "agy":
        return await _run_agy_stream(
            db=db,
            cfg=cfg,
            workspace_root=root,
            prompt=clean_prompt,
            role_label=role_label,
            model_tier=model_tier,
            mode=mode,
            project_id=project_id,
            task_id=task_id,
            session_id=session_id,
            emit_cb=emit_cb,
            timeout_sec=timeout_sec,
            t0=t0,
        )
    if engine == "claude":
        return await _run_claude_stream(
            db=db,
            cfg=cfg,
            workspace_root=root,
            prompt=clean_prompt,
            role_label=role_label,
            model_tier=model_tier,
            mode=mode,
            project_id=project_id,
            task_id=task_id,
            session_id=session_id,
            dynamic_agents=dynamic_agents,
            emit_cb=emit_cb,
            timeout_sec=timeout_sec,
            t0=t0,
        )
    raise RuntimeError(f"Unsupported Pro engine: {engine}")


async def _run_agy_stream(
    db: OfficeDB,
    cfg: Settings,
    workspace_root: Path,
    prompt: str,
    role_label: str,
    model_tier: str,
    mode: str,
    project_id: Optional[int],
    task_id: Optional[int],
    session_id: Optional[str],
    emit_cb: Optional[EventEmitter],
    timeout_sec: float,
    t0: float,
) -> dict[str, Any]:
    cli = _find_cli_binary(cfg.agy_cli)
    if not cli:
        raise RuntimeError("Antigravity CLI ('agy') is not installed.")

    model_name, effort = AGY_TIER_MAP.get(model_tier, AGY_TIER_MAP["medium"])
    # Keep Windows command line safely under 18KB (agy reads workspace files natively)
    bounded_prompt = prompt[:16000]

    cmd: list[str] = [
        cli,
        "--model",
        model_name,
        "--effort",
        effort,
        "--output-format",
        "stream-json",
        "--mode",
        "plan" if mode == "plan" else "auto",
        "--print-timeout",
        f"{int(timeout_sec)}s",
    ]
    if mode != "plan":
        cmd.append("--dangerously-skip-permissions")
    if session_id:
        cmd.extend(["--conversation", session_id])
    for d in _collect_child_dirs(workspace_root, limit=6):
        cmd.extend(["--add-dir", d])
    cmd.append(f"--print={bounded_prompt}")

    await _emit(
        db, emit_cb, role_label, "pro_agent_started",
        f"Antigravity ({model_name}, mode={mode}) started in {workspace_root.name}",
        project_id=project_id, task_id=task_id, model_tier=f"agy:{model_name}",
    )

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(workspace_root),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    text_chunks: list[str] = []
    tool_trace: list[dict[str, Any]] = []
    final_response = ""
    conv_id = session_id
    in_tokens = 0
    out_tokens = 0
    stderr_lines: list[str] = []

    async def _drain_stderr() -> None:
        assert proc.stderr is not None
        while True:
            raw = await proc.stderr.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").strip()
            if line:
                stderr_lines.append(line)

    stderr_task = asyncio.create_task(_drain_stderr())

    try:
        assert proc.stdout is not None
        step_counter = 0
        while True:
            raw = await asyncio.wait_for(proc.stdout.readline(), timeout=timeout_sec)
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("{"):
                continue
            try:
                frame = json.loads(line)
            except json.JSONDecodeError:
                continue

            ev_type = frame.get("event")
            if frame.get("conversation_id"):
                conv_id = str(frame["conversation_id"])

            if ev_type == "step_update":
                su = frame.get("step_update") or {}
                delta = su.get("text_delta")
                if isinstance(delta, str) and delta:
                    text_chunks.append(delta)
                summary = _extract_agy_tool_summary(su)
                if summary:
                    step_counter += 1
                    tool_trace.append({"step": step_counter, "tool": str(su.get("step_type") or "tool"), "args": {"summary": summary}})
                    await _emit(
                        db, emit_cb, role_label, "tool_running",
                        f"[agy] {summary}",
                        project_id=project_id, task_id=task_id, model_tier=f"agy:{model_name}",
                    )
            elif ev_type == "result":
                res = frame.get("result") or {}
                if res.get("conversation_id"):
                    conv_id = str(res["conversation_id"])
                if res.get("response"):
                    final_response = str(res["response"]).strip()
                usage = res.get("usage") or {}
                in_tokens = int(usage.get("input_tokens") or in_tokens)
                out_tokens = int(usage.get("output_tokens") or out_tokens)
                if res.get("status") not in (None, "SUCCESS"):
                    err_msg = str(res.get("error") or res.get("status"))
                    raise RuntimeError(f"Antigravity agent error: {err_msg}")

        await asyncio.wait_for(proc.wait(), timeout=15.0)
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except Exception:
                pass
        await stderr_task

    if proc.returncode != 0 and not final_response and not text_chunks:
        err_tail = " | ".join(stderr_lines[-4:])[:350]
        raise RuntimeError(f"agy exited with code {proc.returncode}: {err_tail}")

    content = (final_response or "".join(text_chunks)).replace("\u2014", "-").strip()
    duration_sec = round(time.perf_counter() - t0, 2)
    in_tokens = in_tokens or max(1, len(bounded_prompt) // 4)
    out_tokens = out_tokens or max(1, len(content) // 4)

    db.record_usage(
        role=role_label,
        provider="antigravity_pro",
        model=model_name,
        tier="flagship",
        prompt_tokens=in_tokens,
        completion_tokens=out_tokens,
        cost_usd=0.0,
        latency_ms=int(duration_sec * 1000),
        project_id=project_id,
        task_id=task_id,
    )
    await _emit(
        db, emit_cb, role_label, "pro_agent_done",
        f"Antigravity ({model_name}) finished in {duration_sec}s ({len(tool_trace)} native step(s))",
        project_id=project_id, task_id=task_id, model_tier=f"agy:{model_name}",
    )

    return {
        "engine": "agy",
        "provider": "antigravity_pro",
        "model": model_name,
        "tier": "flagship",
        "content": content,
        "session_id": conv_id,
        "tool_trace": tool_trace,
        "prompt_tokens": in_tokens,
        "completion_tokens": out_tokens,
        "total_tokens": in_tokens + out_tokens,
        "duration_sec": duration_sec,
    }


async def _run_claude_stream(
    db: OfficeDB,
    cfg: Settings,
    workspace_root: Path,
    prompt: str,
    role_label: str,
    model_tier: str,
    mode: str,
    project_id: Optional[int],
    task_id: Optional[int],
    session_id: Optional[str],
    dynamic_agents: Optional[dict[str, dict[str, str]]],
    emit_cb: Optional[EventEmitter],
    timeout_sec: float,
    t0: float,
) -> dict[str, Any]:
    cli = _find_cli_binary(cfg.claude_code_cli)
    if not cli:
        raise RuntimeError("Claude Code CLI ('claude') is not installed.")

    model_name, effort = CLAUDE_TIER_MAP.get(model_tier, CLAUDE_TIER_MAP["medium"])
    perm_mode = "plan" if mode == "plan" else "bypassPermissions"

    agents_file: Optional[Path] = None
    cmd: list[str] = [
        cli,
        "-p",
        "--model",
        model_name,
        "--effort",
        effort,
        "--output-format",
        "stream-json",
        "--verbose",
        "--forward-subagent-text",
        "--permission-mode",
        perm_mode,
    ]
    if model_name == "opus":
        cmd.extend(["--fallback-model", "sonnet"])
    if session_id:
        cmd.extend(["--resume", session_id])
    for d in _collect_child_dirs(workspace_root, limit=6):
        cmd.extend(["--add-dir", d])

    if dynamic_agents:
        tf = tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False, encoding="utf-8"
        )
        json.dump(dynamic_agents, tf, indent=2)
        tf.close()
        agents_file = Path(tf.name)
        cmd.extend(["--agents", str(agents_file)])

    await _emit(
        db, emit_cb, role_label, "pro_agent_started",
        f"Claude Code ({model_name}, mode={perm_mode}) started in {workspace_root.name}",
        project_id=project_id, task_id=task_id, model_tier=f"claude:{model_name}",
    )

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(workspace_root),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        assert proc.stdin is not None
        proc.stdin.write(prompt.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

        text_chunks: list[str] = []
        tool_trace: list[dict[str, Any]] = []
        final_response = ""
        sess_id = session_id
        in_tokens = 0
        out_tokens = 0
        stderr_lines: list[str] = []

        async def _drain_stderr() -> None:
            assert proc.stderr is not None
            while True:
                raw = await proc.stderr.readline()
                if not raw:
                    break
                ln = raw.decode("utf-8", errors="replace").strip()
                if ln:
                    stderr_lines.append(ln)

        stderr_task = asyncio.create_task(_drain_stderr())

        try:
            assert proc.stdout is not None
            step_counter = 0
            while True:
                raw = await asyncio.wait_for(proc.stdout.readline(), timeout=timeout_sec)
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("{"):
                    continue
                try:
                    frame = json.loads(line)
                except json.JSONDecodeError:
                    continue

                if frame.get("session_id"):
                    sess_id = str(frame["session_id"])

                ftype = frame.get("type")
                if ftype == "assistant":
                    for tname, summary in _extract_claude_tool_summaries(frame):
                        step_counter += 1
                        tool_trace.append({"step": step_counter, "tool": tname, "args": {"summary": summary}})
                        await _emit(
                            db, emit_cb, role_label, "tool_running",
                            f"[claude] {summary}",
                            project_id=project_id, task_id=task_id, model_tier=f"claude:{model_name}",
                        )
                    msg = frame.get("message") or {}
                    for block in msg.get("content") or []:
                        if isinstance(block, dict) and block.get("type") == "text" and block.get("text"):
                            text_chunks.append(str(block["text"]))
                elif ftype == "result":
                    if frame.get("is_error"):
                        raise RuntimeError(f"Claude Code error: {frame.get('result', 'unknown')}")
                    if frame.get("result"):
                        final_response = str(frame["result"]).strip()
                    usage = frame.get("usage") or {}
                    in_tokens = int(usage.get("input_tokens") or in_tokens)
                    out_tokens = int(usage.get("output_tokens") or out_tokens)

            await asyncio.wait_for(proc.wait(), timeout=15.0)
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except Exception:
                    pass
            await stderr_task

        if proc.returncode != 0 and not final_response and not text_chunks:
            err_tail = " | ".join(stderr_lines[-4:])[:350]
            raise RuntimeError(f"claude exited with code {proc.returncode}: {err_tail}")
    finally:
        if agents_file and agents_file.exists():
            try:
                agents_file.unlink()
            except Exception:
                pass

    content = (final_response or "\n".join(text_chunks)).replace("\u2014", "-").strip()
    duration_sec = round(time.perf_counter() - t0, 2)
    in_tokens = in_tokens or max(1, len(prompt) // 4)
    out_tokens = out_tokens or max(1, len(content) // 4)

    db.record_usage(
        role=role_label,
        provider="claude_code_pro",
        model=model_name,
        tier="flagship",
        prompt_tokens=in_tokens,
        completion_tokens=out_tokens,
        cost_usd=0.0,
        latency_ms=int(duration_sec * 1000),
        project_id=project_id,
        task_id=task_id,
    )
    await _emit(
        db, emit_cb, role_label, "pro_agent_done",
        f"Claude Code ({model_name}) finished in {duration_sec}s ({len(tool_trace)} native step(s))",
        project_id=project_id, task_id=task_id, model_tier=f"claude:{model_name}",
    )

    return {
        "engine": "claude",
        "provider": "claude_code_pro",
        "model": model_name,
        "tier": "flagship",
        "content": content,
        "session_id": sess_id,
        "tool_trace": tool_trace,
        "prompt_tokens": in_tokens,
        "completion_tokens": out_tokens,
        "total_tokens": in_tokens + out_tokens,
        "duration_sec": duration_sec,
    }
