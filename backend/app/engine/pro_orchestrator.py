import asyncio
import json
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from app.config import Settings
from app.db.database import OfficeDB
from app.router.providers import MultiProviderRouter, _find_cli_binary

EventEmitter = Callable[[dict[str, Any]], Awaitable[None]]

EFFORT_SUFFIX_RE = re.compile(r"-(none|low|medium|high|xhigh|max)$", re.IGNORECASE)

# Ordered preference lists per tier; dynamically filtered against live `agy models`
AGY_TIER_PREFS: dict[str, list[str]] = {
    "orchestrator": [
        "gemini-pro-orchestrator-neon",
        "gemini-4-neon-high",
        "gemini-4-neon-medium",
        "gemini-4-carbon-high",
        "gemini-4-hydrogen-medium",
    ],
    "high": [
        "gemini-4-neon-high",
        "gemini-4-carbon-high",
        "gemini-4-neon-medium",
        "gemini-4-hydrogen-high",
        "gemini-4-hydrogen-medium",
    ],
    "medium": [
        "gemini-4-neon-medium",
        "gemini-4-carbon-medium",
        "gemini-4-hydrogen-medium",
        "gemini-4-neon-low",
        "gemini-4-hydrogen-low",
    ],
    "fast": [
        "gemini-4-hydrogen-low",
        "gemini-4-hydrogen-medium",
        "gemini-4-neon-low",
        "gemini-4-carbon-low",
        "gemini-4-neon-medium",
    ],
}

CLAUDE_TIER_PREFS: dict[str, list[tuple[Optional[str], Optional[str]]]] = {
    "orchestrator": [("opus", "high"), ("sonnet", "high"), ("sonnet", None), (None, None)],
    "high": [("opus", "high"), ("sonnet", "high"), ("sonnet", None), (None, None)],
    "medium": [("sonnet", "medium"), ("sonnet", None), ("haiku", None), (None, None)],
    "fast": [("haiku", "low"), ("haiku", None), ("sonnet", "low"), (None, None)],
}

# In-memory cache of live `agy models` output (refreshes every 10 minutes)
_AGY_MODELS_CACHE: dict[str, Any] = {"ts": 0.0, "models": []}

# Active Pro CLI subprocess registry for instant Stop / Cancel from the UI
_ACTIVE_PROCS: dict[int, set[asyncio.subprocess.Process]] = {}
_CANCELLED_PROJECTS: set[int] = set()


class AgentCancelledError(RuntimeError):
    """Raised when the user clicks Stop to cancel a running agent."""


def _register_proc(project_id: Optional[int], proc: asyncio.subprocess.Process) -> None:
    if project_id is None:
        return
    _CANCELLED_PROJECTS.discard(project_id)
    _ACTIVE_PROCS.setdefault(project_id, set()).add(proc)


def _unregister_proc(project_id: Optional[int], proc: asyncio.subprocess.Process) -> None:
    if project_id is None:
        return
    bucket = _ACTIVE_PROCS.get(project_id)
    if bucket:
        bucket.discard(proc)
        if not bucket:
            _ACTIVE_PROCS.pop(project_id, None)


def cancel_active_runs(project_id: int) -> dict[str, Any]:
    """Immediately terminates all active `agy`/`claude` subprocesses for `project_id`."""
    _CANCELLED_PROJECTS.add(project_id)
    procs = list(_ACTIVE_PROCS.get(project_id) or [])
    killed = 0
    for p in procs:
        if p.returncode is None:
            try:
                p.kill()
                killed += 1
            except Exception:
                pass
    return {"project_id": project_id, "cancelled": True, "killed_processes": killed}


def get_live_models_and_quota(
    cfg: Settings, router: Optional[MultiProviderRouter] = None
) -> dict[str, Any]:
    """
    Dynamically returns ONLY the models & quota matching the currently ENABLED toggles
    (Google One Pro, Claude Code Pro, and configured Free/Local pool providers).
    """
    rt = (
        router.get_runtime_settings()
        if router is not None
        else {
            "enable_google_one_pro": cfg.enable_google_one_pro,
            "enable_claude_code_pro": cfg.enable_claude_code_pro,
            "prefer_free_tier": cfg.prefer_free_tier,
        }
    )
    agy_enabled = bool(rt.get("enable_google_one_pro"))
    claude_enabled = bool(rt.get("enable_claude_code_pro"))
    free_enabled = bool(rt.get("prefer_free_tier", True))

    agy_cli = _find_cli_binary(cfg.agy_cli)
    claude_cli = _find_cli_binary(cfg.claude_code_cli)

    agy_models = discover_agy_models(agy_cli) if (agy_enabled and agy_cli) else []
    quota_raw = ""
    if agy_enabled and agy_cli:
        try:
            proc = subprocess.run(
                [agy_cli, "usage"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
            )
            quota_raw = (proc.stdout or proc.stderr or "").replace("\u2014", "-").strip()[:1200]
        except Exception:
            quota_raw = ""

    claude_models = ["opus", "sonnet", "haiku"] if (claude_enabled and claude_cli) else []

    free_models: list[dict[str, str]] = []
    if router is not None:
        for spec in router.catalog().values():
            if spec.tier in ("free", "local") and spec.is_configured():
                if spec.tier == "free" and not free_enabled:
                    continue
                free_models.append(
                    {
                        "id": f"provider:{spec.id}",
                        "provider_id": spec.id,
                        "display_name": spec.display_name,
                        "model": spec.model,
                        "tier": spec.tier,
                    }
                )

    if claude_enabled and claude_cli and agy_enabled and agy_cli:
        active_label = "Pro Hybrid (Claude + Antigravity)"
    elif claude_enabled and claude_cli:
        active_label = "Claude Code Pro"
    elif agy_enabled and agy_cli:
        active_label = "Google One Pro (Antigravity)"
    elif free_models:
        active_label = f"Free Pool ($0 - {len(free_models)} ready)"
    else:
        active_label = "No Active Provider"

    return {
        "agy_installed": agy_cli is not None,
        "agy_enabled": agy_enabled and agy_cli is not None,
        "agy_models": agy_models,
        "agy_quota": quota_raw,
        "claude_installed": claude_cli is not None,
        "claude_enabled": claude_enabled and claude_cli is not None,
        "claude_models": claude_models,
        "prefer_free_tier": free_enabled,
        "free_models": free_models,
        "active_mode_label": active_label,
    }


def _model_encodes_effort(model_name: Optional[str]) -> bool:
    """Returns True if the model slug already includes an effort suffix like -low/-medium/-high."""
    if not model_name:
        return False
    return bool(EFFORT_SUFFIX_RE.search(model_name.strip()))


def _default_effort_for_tier(model_tier: str) -> str:
    return {
        "orchestrator": "high",
        "high": "high",
        "medium": "medium",
        "fast": "low",
    }.get(model_tier, "medium")


def discover_agy_models(cli_path: str, force_refresh: bool = False) -> list[str]:
    """
    Dynamically queries `agy models` so CRaSS always uses real live model slugs
    even when models are renamed, added, or retired in the future.
    """
    now = time.time()
    if not force_refresh and _AGY_MODELS_CACHE["models"] and (now - _AGY_MODELS_CACHE["ts"]) < 600:
        return list(_AGY_MODELS_CACHE["models"])

    discovered: list[str] = []
    try:
        proc = subprocess.run(
            [cli_path, "models"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=12,
        )
        raw = proc.stdout or ""
        for line in raw.splitlines():
            stripped = line.strip()
            if not stripped or stripped.lower().startswith("fetching"):
                continue
            token = stripped.split()[0].strip()
            if token and re.match(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{2,}$", token):
                if token not in discovered:
                    discovered.append(token)
    except Exception:
        pass

    if discovered:
        _AGY_MODELS_CACHE["models"] = discovered
        _AGY_MODELS_CACHE["ts"] = now
    return discovered


def resolve_agy_candidate_chain(
    cli_path: str,
    model_tier: str,
    force_refresh: bool = False,
) -> list[tuple[Optional[str], Optional[str]]]:
    """
    Builds a self-healing list of (model_name, effort) candidates for `agy`:
    - Dynamically intersects preferred tier models with live `agy models`.
    - Never passes a conflicting `--effort` flag when the model slug already encodes effort.
    - Always appends `(None, None)` at the end so `agy` can fall back to its own CLI default model!
    """
    live = discover_agy_models(cli_path, force_refresh=force_refresh)
    prefs = AGY_TIER_PREFS.get(model_tier, AGY_TIER_PREFS["medium"])
    ordered_models: list[str] = []

    if live:
        live_set = set(live)
        for m in prefs:
            if m in live_set and m not in ordered_models:
                ordered_models.append(m)
        # If Google renamed all preferred slugs, dynamically pick matching tier keywords from live list
        tier_keywords = {
            "fast": ("low", "hydrogen", "flash", "lite", "mini"),
            "medium": ("medium", "neon", "carbon", "sonnet"),
            "high": ("high", "neon", "orchestrator", "opus"),
            "orchestrator": ("orchestrator", "high", "neon"),
        }.get(model_tier, ("medium",))
        for m in live:
            if m not in ordered_models and any(k in m.lower() for k in tier_keywords):
                ordered_models.append(m)
        for m in live:
            if m not in ordered_models:
                ordered_models.append(m)
    else:
        ordered_models = list(prefs)

    chain: list[tuple[Optional[str], Optional[str]]] = []
    tier_eff = _default_effort_for_tier(model_tier)
    for m in ordered_models[:5]:
        # Crucial: omit --effort when model slug already encodes effort (prevents conflict errors!)
        eff = None if _model_encodes_effort(m) else tier_eff
        chain.append((m, eff))
    # Final guaranteed fallback: let `agy` pick its own default model with no --model/--effort flags
    chain.append((None, None))
    return chain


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


def list_enabled_pro_engines(router: MultiProviderRouter, preferred: str = "auto") -> list[str]:
    """Returns ordered list of all currently enabled & installed Pro CLI engines for cross-engine failover."""
    primary = select_active_pro_engine(router, preferred=preferred)
    if not primary:
        return []
    engines = [primary]
    rt = router.get_runtime_settings()
    other = "agy" if primary == "claude" else "claude"
    if other == "agy" and rt.get("enable_google_one_pro") and _find_cli_binary(router.cfg.agy_cli):
        engines.append("agy")
    elif other == "claude" and rt.get("enable_claude_code_pro") and _find_cli_binary(router.cfg.claude_code_cli):
        engines.append("claude")
    return engines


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


def _classify_cli_error(error_text: str) -> str:
    """Classifies CLI runtime errors so CRaSS can dynamically self-heal the exact failure mode."""
    low = (error_text or "").lower()
    if any(k in low for k in ("invalid model", "conflicts with", "unknown model", "model not found", "unsupported model", "invalid effort")):
        return "model_or_flag_conflict"
    if any(k in low for k in ("conversation", "session", "resume", "not found")) and any(k in low for k in ("id", "resume", "conversation", "session")):
        return "stale_session"
    if any(k in low for k in ("quota", "rate limit", "429", "capacity", "overloaded", "resource_exhausted", "limit reached")):
        return "quota_or_capacity"
    if any(k in low for k in ("auth", "login", "unauthorized", "401", "sign in", "credential")):
        return "auth_required"
    return "runtime_error"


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
    model_override: Optional[str] = None,
) -> dict[str, Any]:
    """
    Delegates real work directly to the native production CLI (`agy` or `claude`)
    with dynamic model discovery, conflict-free flags, and automatic self-healing retries
    (handling model/effort conflicts, stale sessions, rate-limits, and cross-engine failover).
    """
    root = workspace_root.resolve()
    clean_prompt = prompt.replace("\u2014", "-")
    if project_id is not None:
        _CANCELLED_PROJECTS.discard(project_id)

    engines_to_try = [engine]
    for alt in list_enabled_pro_engines(router, preferred=engine):
        if alt not in engines_to_try:
            engines_to_try.append(alt)

    errors: list[str] = []
    for eng in engines_to_try:
        try:
            if eng == "agy":
                return await _run_agy_with_healing(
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
                    model_override=model_override,
                )
            if eng == "claude":
                return await _run_claude_with_healing(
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
                    model_override=model_override,
                )
        except AgentCancelledError:
            raise
        except Exception as exc:
            if project_id is not None and project_id in _CANCELLED_PROJECTS:
                raise AgentCancelledError("Stopped by user.") from exc
            errors.append(f"{eng}: {exc}")
            if len(engines_to_try) > 1 and eng != engines_to_try[-1]:
                await _emit(
                    db, emit_cb, role_label, "auto_healing_failover",
                    f"Engine '{eng}' failed ({str(exc)[:140]}). Failing over to next enabled Pro CLI...",
                    project_id=project_id, task_id=task_id, model_tier="auto-heal",
                )
            continue

    raise RuntimeError(" | ".join(errors) or f"Unsupported Pro engine: {engine}")


async def _run_agy_with_healing(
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
    model_override: Optional[str] = None,
) -> dict[str, Any]:
    cli = _find_cli_binary(cfg.agy_cli)
    if not cli:
        raise RuntimeError("Antigravity CLI ('agy') is not installed.")

    candidates = resolve_agy_candidate_chain(cli, model_tier)
    if model_override and model_override.strip():
        ov = model_override.strip()
        ov_eff = None if _model_encodes_effort(ov) else _default_effort_for_tier(model_tier)
        candidates = [(ov, ov_eff)] + [c for c in candidates if c[0] != ov]
    active_session = session_id
    last_err: Optional[Exception] = None

    for attempt_idx, (model_name, effort) in enumerate(candidates, start=1):
        if project_id is not None and project_id in _CANCELLED_PROJECTS:
            raise AgentCancelledError("Stopped by user.")
        try:
            return await _run_agy_once(
                db=db,
                cli=cli,
                workspace_root=workspace_root,
                prompt=prompt,
                role_label=role_label,
                model_name=model_name,
                effort=effort,
                mode=mode,
                project_id=project_id,
                task_id=task_id,
                session_id=active_session,
                emit_cb=emit_cb,
                timeout_sec=timeout_sec,
            )
        except AgentCancelledError:
            raise
        except Exception as exc:
            if project_id is not None and project_id in _CANCELLED_PROJECTS:
                raise AgentCancelledError("Stopped by user.") from exc
            last_err = exc
            err_kind = _classify_cli_error(str(exc))
            if err_kind == "auth_required":
                raise
            # If resuming a conversation failed or model switched, drop stale session and retry!
            if active_session and err_kind in ("stale_session", "model_or_flag_conflict", "runtime_error"):
                active_session = None
            # Refresh live model cache on first model conflict in case models changed
            if attempt_idx == 1 and err_kind == "model_or_flag_conflict":
                discover_agy_models(cli, force_refresh=True)
            if attempt_idx < len(candidates):
                next_model = candidates[attempt_idx][0] or "CLI default"
                await _emit(
                    db, emit_cb, role_label, "auto_healing_retry",
                    f"Auto-healing agy ({err_kind}): retrying with {next_model} (attempt {attempt_idx + 1}/{len(candidates)})",
                    project_id=project_id, task_id=task_id, model_tier="auto-heal",
                )
                continue
            break

    raise RuntimeError(str(last_err) if last_err else "Antigravity CLI failed across all fallback models.")


async def _run_agy_once(
    db: OfficeDB,
    cli: str,
    workspace_root: Path,
    prompt: str,
    role_label: str,
    model_name: Optional[str],
    effort: Optional[str],
    mode: str,
    project_id: Optional[int],
    task_id: Optional[int],
    session_id: Optional[str],
    emit_cb: Optional[EventEmitter],
    timeout_sec: float,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    bounded_prompt = prompt[:16000]
    display_model = model_name or "agy-default"

    cmd: list[str] = [cli]
    if model_name:
        cmd.extend(["--model", model_name])
    # Never pass --effort if model slug already encodes effort level!
    if effort and not _model_encodes_effort(model_name):
        cmd.extend(["--effort", effort])
    cmd.extend([
        "--output-format",
        "stream-json",
        "--mode",
        "plan" if mode == "plan" else "auto",
        "--print-timeout",
        f"{int(timeout_sec)}s",
    ])
    if mode != "plan":
        cmd.append("--dangerously-skip-permissions")
    if session_id:
        cmd.extend(["--conversation", session_id])
    for d in _collect_child_dirs(workspace_root, limit=6):
        cmd.extend(["--add-dir", d])
    cmd.append(f"--print={bounded_prompt}")

    await _emit(
        db, emit_cb, role_label, "pro_agent_started",
        f"Antigravity ({display_model}, mode={mode}) started in {workspace_root.name}",
        project_id=project_id, task_id=task_id, model_tier=f"agy:{display_model}",
    )

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(workspace_root),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _register_proc(project_id, proc)

    text_chunks: list[str] = []
    tool_trace: list[dict[str, Any]] = []
    final_response = ""
    conv_id = session_id
    actual_model = display_model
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

            if ev_type == "init":
                init_obj = frame.get("init") or {}
                if init_obj.get("model"):
                    actual_model = str(init_obj["model"])
            elif ev_type == "step_update":
                su = frame.get("step_update") or {}
                delta = su.get("text_delta")
                if isinstance(delta, str) and delta:
                    text_chunks.append(delta)
                    if emit_cb and project_id is not None:
                        await emit_cb(
                            {
                                "type": "stream_chunk",
                                "project_id": project_id,
                                "role": role_label,
                                "model": actual_model,
                                "delta": delta.replace("\u2014", "-"),
                            }
                        )
                summary = _extract_agy_tool_summary(su)
                if summary:
                    step_counter += 1
                    tool_trace.append({"step": step_counter, "tool": str(su.get("step_type") or "tool"), "args": {"summary": summary}})
                    await _emit(
                        db, emit_cb, role_label, "tool_running",
                        f"[agy] {summary}",
                        project_id=project_id, task_id=task_id, model_tier=f"agy:{actual_model}",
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
        _unregister_proc(project_id, proc)
        if proc.returncode is None:
            try:
                proc.kill()
            except Exception:
                pass
        await stderr_task

    if project_id is not None and project_id in _CANCELLED_PROJECTS:
        raise AgentCancelledError("Stopped by user.")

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
        model=actual_model,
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
        f"Antigravity ({actual_model}) finished in {duration_sec}s ({len(tool_trace)} native step(s))",
        project_id=project_id, task_id=task_id, model_tier=f"agy:{actual_model}",
    )

    return {
        "engine": "agy",
        "provider": "antigravity_pro",
        "model": actual_model,
        "tier": "flagship",
        "content": content,
        "session_id": conv_id,
        "tool_trace": tool_trace,
        "prompt_tokens": in_tokens,
        "completion_tokens": out_tokens,
        "total_tokens": in_tokens + out_tokens,
        "duration_sec": duration_sec,
    }


async def _run_claude_with_healing(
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
    model_override: Optional[str] = None,
) -> dict[str, Any]:
    cli = _find_cli_binary(cfg.claude_code_cli)
    if not cli:
        raise RuntimeError("Claude Code CLI ('claude') is not installed.")

    candidates = list(CLAUDE_TIER_PREFS.get(model_tier, CLAUDE_TIER_PREFS["medium"]))
    if model_override and model_override.strip() in ("opus", "sonnet", "haiku"):
        ov = model_override.strip()
        candidates = [(ov, _default_effort_for_tier(model_tier)), (ov, None)] + [c for c in candidates if c[0] != ov]
    active_session = session_id
    last_err: Optional[Exception] = None

    for attempt_idx, (model_name, effort) in enumerate(candidates, start=1):
        if project_id is not None and project_id in _CANCELLED_PROJECTS:
            raise AgentCancelledError("Stopped by user.")
        try:
            return await _run_claude_once(
                db=db,
                cli=cli,
                workspace_root=workspace_root,
                prompt=prompt,
                role_label=role_label,
                model_name=model_name,
                effort=effort,
                mode=mode,
                project_id=project_id,
                task_id=task_id,
                session_id=active_session,
                dynamic_agents=dynamic_agents,
                emit_cb=emit_cb,
                timeout_sec=timeout_sec,
            )
        except AgentCancelledError:
            raise
        except Exception as exc:
            if project_id is not None and project_id in _CANCELLED_PROJECTS:
                raise AgentCancelledError("Stopped by user.") from exc
            last_err = exc
            err_kind = _classify_cli_error(str(exc))
            if err_kind == "auth_required":
                raise
            if active_session and err_kind in ("stale_session", "model_or_flag_conflict", "runtime_error"):
                active_session = None
            if attempt_idx < len(candidates):
                next_model = candidates[attempt_idx][0] or "CLI default"
                await _emit(
                    db, emit_cb, role_label, "auto_healing_retry",
                    f"Auto-healing claude ({err_kind}): retrying with {next_model} (attempt {attempt_idx + 1}/{len(candidates)})",
                    project_id=project_id, task_id=task_id, model_tier="auto-heal",
                )
                continue
            break

    raise RuntimeError(str(last_err) if last_err else "Claude Code CLI failed across all fallback models.")


async def _run_claude_once(
    db: OfficeDB,
    cli: str,
    workspace_root: Path,
    prompt: str,
    role_label: str,
    model_name: Optional[str],
    effort: Optional[str],
    mode: str,
    project_id: Optional[int],
    task_id: Optional[int],
    session_id: Optional[str],
    dynamic_agents: Optional[dict[str, dict[str, str]]],
    emit_cb: Optional[EventEmitter],
    timeout_sec: float,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    perm_mode = "plan" if mode == "plan" else "bypassPermissions"
    display_model = model_name or "claude-default"

    agents_file: Optional[Path] = None
    cmd: list[str] = [cli, "-p"]
    if model_name:
        cmd.extend(["--model", model_name])
    if effort:
        cmd.extend(["--effort", effort])
    cmd.extend([
        "--output-format",
        "stream-json",
        "--verbose",
        "--forward-subagent-text",
        "--permission-mode",
        perm_mode,
    ])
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
        f"Claude Code ({display_model}, mode={perm_mode}) started in {workspace_root.name}",
        project_id=project_id, task_id=task_id, model_tier=f"claude:{display_model}",
    )

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(workspace_root),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _register_proc(project_id, proc)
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
                            project_id=project_id, task_id=task_id, model_tier=f"claude:{display_model}",
                        )
                    msg = frame.get("message") or {}
                    for block in msg.get("content") or []:
                        if isinstance(block, dict) and block.get("type") == "text" and block.get("text"):
                            txt = str(block["text"])
                            text_chunks.append(txt)
                            if emit_cb and project_id is not None:
                                await emit_cb(
                                    {
                                        "type": "stream_chunk",
                                        "project_id": project_id,
                                        "role": role_label,
                                        "model": display_model,
                                        "delta": txt.replace("\u2014", "-"),
                                    }
                                )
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
            _unregister_proc(project_id, proc)
            if proc.returncode is None:
                try:
                    proc.kill()
                except Exception:
                    pass
            await stderr_task

        if project_id is not None and project_id in _CANCELLED_PROJECTS:
            raise AgentCancelledError("Stopped by user.")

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
        model=display_model,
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
        f"Claude Code ({display_model}) finished in {duration_sec}s ({len(tool_trace)} native step(s))",
        project_id=project_id, task_id=task_id, model_tier=f"claude:{display_model}",
    )

    return {
        "engine": "claude",
        "provider": "claude_code_pro",
        "model": display_model,
        "tier": "flagship",
        "content": content,
        "session_id": sess_id,
        "tool_trace": tool_trace,
        "prompt_tokens": in_tokens,
        "completion_tokens": out_tokens,
        "total_tokens": in_tokens + out_tokens,
        "duration_sec": duration_sec,
    }
