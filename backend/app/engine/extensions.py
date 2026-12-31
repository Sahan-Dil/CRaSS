import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional

from app.config import Settings
from app.db.database import OfficeDB
from app.router.providers import MultiProviderRouter, _find_cli_binary

# Local tools across software, media (video/audio/photo), game dev, and DevOps domains
DOMAIN_TOOLS: list[tuple[str, str, str]] = [
    ("agy", "AI Runtime", "Antigravity CLI (Google One Pro)"),
    ("claude", "AI Runtime", "Claude Code CLI (Claude Pro)"),
    ("git", "Dev / Git", "Git version control"),
    ("gh", "Dev / Git", "GitHub CLI (Issues, Cards, PRs)"),
    ("node", "Software", "Node.js runtime"),
    ("python", "Software / ML", "Python runtime"),
    ("docker", "DevOps", "Docker containers"),
    ("ffmpeg", "Video / Audio", "FFmpeg video & audio editor/transcoder"),
    ("ffprobe", "Video / Audio", "FFprobe media inspector"),
    ("magick", "Photo / Design", "ImageMagick image processing"),
    ("blender", "3D / Video / Game", "Blender 3D & video pipeline"),
    ("sox", "Audio", "SoX audio processing"),
    ("yt-dlp", "Media / Research", "Media download & extraction"),
    ("godot", "Game Dev", "Godot Game Engine"),
    ("unity", "Game Dev", "Unity Editor CLI"),
    ("code", "IDE", "VS Code"),
]


def _slugify(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", (value or "project").strip().lower()).strip("-")
    return cleaned[:48] or "project"


def _run_cli_capture(args: list[str], timeout: int = 12) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        return proc.returncode == 0, out
    except Exception as exc:
        return False, str(exc)


def detect_local_domain_tools() -> list[dict[str, Any]]:
    """Detects installed CLI engines across dev, video, photo, audio, game dev, and AI."""
    results: list[dict[str, Any]] = []
    for cmd_name, category, description in DOMAIN_TOOLS:
        if cmd_name in ("agy", "claude"):
            found = _find_cli_binary(cmd_name)
        else:
            found = shutil.which(cmd_name)
        results.append(
            {
                "name": cmd_name,
                "category": category,
                "description": description,
                "installed": found is not None,
                "path": found,
            }
        )
    return results


def list_cli_mcp_and_plugins(cfg: Settings) -> dict[str, Any]:
    """Reads configured MCP servers and plugins from both `agy` and `claude` CLIs."""
    agy_cli = _find_cli_binary(cfg.agy_cli)
    claude_cli = _find_cli_binary(cfg.claude_code_cli)

    agy_mcp_raw = ""
    agy_plugins_raw = ""
    if agy_cli:
        _, agy_mcp_raw = _run_cli_capture([agy_cli, "mcp", "list"])
        _, agy_plugins_raw = _run_cli_capture([agy_cli, "plugin", "list"])

    claude_mcp_raw = ""
    claude_plugins_raw = ""
    if claude_cli:
        _, claude_mcp_raw = _run_cli_capture([claude_cli, "mcp", "list"])
        _, claude_plugins_raw = _run_cli_capture([claude_cli, "plugin", "list"])

    return {
        "agy": {
            "installed": agy_cli is not None,
            "path": agy_cli,
            "mcp_raw": agy_mcp_raw.replace("\u2014", "-"),
            "plugins_raw": agy_plugins_raw.replace("\u2014", "-"),
        },
        "claude": {
            "installed": claude_cli is not None,
            "path": claude_cli,
            "mcp_raw": claude_mcp_raw.replace("\u2014", "-"),
            "plugins_raw": claude_plugins_raw.replace("\u2014", "-"),
        },
    }


def add_cli_mcp_server(
    cfg: Settings,
    target_cli: str,
    name: str,
    command_or_url: str,
    args: Optional[list[str]] = None,
    transport: str = "stdio",
) -> dict[str, Any]:
    """Connects an MCP server/extension into `agy` or `claude` CLI."""
    safe_name = _slugify(name)
    cli = _find_cli_binary(cfg.agy_cli if target_cli == "agy" else cfg.claude_code_cli)
    if not cli:
        raise RuntimeError(f"CLI '{target_cli}' is not installed on this machine.")

    cmd = [cli, "mcp", "add"]
    if transport in ("http", "sse"):
        cmd.extend(["--transport", transport, safe_name, command_or_url])
    else:
        cmd.extend([safe_name, "--", command_or_url, *(args or [])])

    ok, out = _run_cli_capture(cmd, timeout=20)
    if not ok:
        raise RuntimeError(f"{target_cli} mcp add failed: {out[:300]}")
    return {"added": True, "cli": target_cli, "name": safe_name, "output": out.replace("\u2014", "-")}


def remove_cli_mcp_server(cfg: Settings, target_cli: str, name: str) -> dict[str, Any]:
    cli = _find_cli_binary(cfg.agy_cli if target_cli == "agy" else cfg.claude_code_cli)
    if not cli:
        raise RuntimeError(f"CLI '{target_cli}' is not installed.")
    ok, out = _run_cli_capture([cli, "mcp", "remove", name], timeout=20)
    if not ok:
        raise RuntimeError(f"{target_cli} mcp remove failed: {out[:300]}")
    return {"removed": True, "cli": target_cli, "name": name, "output": out.replace("\u2014", "-")}


def get_extensions_overview(cfg: Settings) -> dict[str, Any]:
    """Returns full capabilities snapshot: local domain tools + agy/claude MCPs & plugins."""
    return {
        "local_tools": detect_local_domain_tools(),
        "cli_extensions": list_cli_mcp_and_plugins(cfg),
    }


# ------------------------------------------------------------------------------
# Project-Wise AI Skill Files (stored cleanly inside CRaSS/knowledge/<slug>/skills/)
# ------------------------------------------------------------------------------


def project_skills_dir(cfg: Settings, project: dict[str, Any]) -> Path:
    slug = f"{project['id']}-{_slugify(project['name'])}"
    d = cfg.resolved_knowledge_dir() / slug / "skills"
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_project_skills(cfg: Settings, project: dict[str, Any]) -> list[dict[str, Any]]:
    sdir = project_skills_dir(cfg, project)
    items: list[dict[str, Any]] = []
    for f in sorted(sdir.glob("*.md"), key=lambda p: p.name.lower()):
        text = f.read_text(encoding="utf-8", errors="replace")
        items.append(
            {
                "name": f.stem,
                "filename": f.name,
                "path": str(f.resolve()),
                "size_bytes": f.stat().st_size,
                "preview": text[:280].replace("\u2014", "-"),
                "scope": "project",
            }
        )
    return items


def save_project_skill_file(
    cfg: Settings,
    project: dict[str, Any],
    skill_name: str,
    markdown_content: str,
) -> dict[str, Any]:
    sdir = project_skills_dir(cfg, project)
    fname = f"{_slugify(skill_name)}.md"
    target = sdir / fname
    clean = markdown_content.replace("\u2014", "-").strip() + "\n"
    target.write_text(clean, encoding="utf-8")
    return {
        "name": target.stem,
        "filename": target.name,
        "path": str(target.resolve()),
        "size_bytes": target.stat().st_size,
    }


def load_project_skills_context(cfg: Settings, project: dict[str, Any], max_chars: int = 4500) -> str:
    sdir = project_skills_dir(cfg, project)
    chunks: list[str] = []
    total = 0
    for f in sorted(sdir.glob("*.md"), key=lambda p: p.name.lower()):
        txt = f.read_text(encoding="utf-8", errors="replace").replace("\u2014", "-")
        block = f"### Project Skill: {f.stem}\n{txt[:1400]}\n"
        if total + len(block) > max_chars:
            break
        chunks.append(block)
        total += len(block)
    return "\n".join(chunks)


async def generate_project_skills_with_ai(
    db: OfficeDB,
    router: MultiProviderRouter,
    cfg: Settings,
    project: dict[str, Any],
    topic: str = "",
    require_private: bool = False,
) -> dict[str, Any]:
    """
    Uses AI to inspect the project's workspace & history and create/update a concise
    project-specific Skill markdown file inside CRaSS/knowledge/<project>/skills/.
    """
    ws_root = Path(project["path"]).resolve()
    top_entries: list[str] = []
    if ws_root.exists() and ws_root.is_dir():
        top_entries = [p.name for p in sorted(ws_root.iterdir(), key=lambda x: x.name.lower())[:30]]

    skill_title = topic.strip() or f"{project['name']} Architecture & Workflows"
    prompt = (
        f"Create a concise, practical AI Skill markdown guide for project '{project['name']}'.\n"
        f"Workspace Root: {ws_root}\n"
        f"Description: {project.get('description') or 'General project'}\n"
        f"Stack / Tools: {project.get('primary_stack')} / {project.get('detected_tools')}\n"
        f"Top-level folders/files: {top_entries}\n"
        f"Saved Context Notes: {project.get('context_notes') or 'none'}\n"
        f"Focus Topic: {skill_title}\n\n"
        "Format as clean Markdown (no em-dash characters; use regular hyphens '-'):\n"
        "1. Scope & Key Directories\n"
        "2. Rules, Conventions & Pitfalls\n"
        "3. Recommended Workflows & Commands\n"
        "4. Verification Checklist\n"
    )
    resp = await router.complete(
        role="tech_lead",
        system_prompt="You are a senior systems architect authoring concise reusable AI skill files. Never use em-dash.",
        prompt=prompt,
        temperature=0.15,
        max_tokens=1400,
        project_id=project["id"],
        require_private=require_private,
    )
    saved = save_project_skill_file(
        cfg=cfg,
        project=project,
        skill_name=topic.strip() or f"{project['name']}-playbook",
        markdown_content=resp["content"],
    )
    return {
        "skill": saved,
        "provider": resp["provider"],
        "model": resp["model"],
        "content": resp["content"].replace("\u2014", "-"),
    }
