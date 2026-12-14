import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.engine.scanner import scan_project
from app.engine.tools import SKIP_DIRS


def _workspace_slug(workspace_root: Path) -> str:
    resolved = str(workspace_root.resolve()).lower()
    short_hash = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:8]
    raw = f"{workspace_root.name}".strip()
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw).strip("-").lower() or "workspace"
    return f"{slug}-{short_hash}"


def _discover_modules_in_repo(repo_dir: Path) -> dict[str, list[str]]:
    """Finds existing module/feature directories, services, screens, and routes."""
    modules: list[str] = []
    services: list[str] = []
    screens: list[str] = []
    db_files: list[str] = []

    module_parent_names = {
        "modules", "features", "domains", "routes", "controllers", "api", "v2",
    }
    service_parent_names = {"services", "hooks", "repositories", "stores"}
    screen_parent_names = {"screens", "pages", "app", "views", "components"}

    count = 0
    for p in sorted(repo_dir.rglob("*")):
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        count += 1
        if count > 4000:
            break
        rel = str(p.relative_to(repo_dir)).replace("\\", "/")
        parent_l = p.parent.name.lower()
        name_l = p.name.lower()

        if p.is_dir():
            if parent_l in module_parent_names and len(modules) < 40:
                modules.append(rel)
            elif parent_l in screen_parent_names and len(screens) < 40:
                screens.append(rel)
        else:
            if (
                parent_l in service_parent_names
                or "service" in name_l
                or "controller" in name_l
                or "route" in name_l
            ) and len(services) < 40:
                services.append(rel)
            if (
                name_l.endswith(".prisma")
                or name_l.endswith(".sql")
                or "migration" in rel.lower()
                or "entity" in name_l
                or "model" in name_l
                or "schema" in name_l
            ) and len(db_files) < 40:
                db_files.append(rel)

    return {
        "modules": sorted(set(modules))[:30],
        "services": sorted(set(services))[:30],
        "screens": sorted(set(screens))[:30],
        "db_files": sorted(set(db_files))[:30],
    }


def index_workspace_codebase(
    workspace_root: Path,
    templates_dir: Path,
    knowledge_dir: Path,
    skills_dir: Path,
) -> dict[str, Any]:
    """
    Deeply scans ONE Workspace Root containing multiple repos (backend, frontend, mobile, etc.)
    and writes persistent knowledge files so agents know all existing modules & architecture upfront.
    """
    root = workspace_root.resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Workspace root does not exist: {root}")

    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    slug = _workspace_slug(root)
    out_dir = knowledge_dir / slug
    out_dir.mkdir(parents=True, exist_ok=True)

    # Identify repos inside workspace root (either child repos OR the root itself if single repo)
    repo_dirs: list[Path] = []
    for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not child.is_dir() or child.name.startswith(".") or child.name in SKIP_DIRS:
            continue
        if (
            (child / ".git").exists()
            or (child / "package.json").exists()
            or (child / "requirements.txt").exists()
            or (child / "pom.xml").exists()
            or (child / "build.gradle").exists()
            or (child / "src").exists()
        ):
            repo_dirs.append(child)

    if not repo_dirs:
        repo_dirs = [root]

    repos_summary: list[dict[str, Any]] = []
    ws_map_lines = [
        f"# Workspace Architecture Map - {root.name}",
        "",
        f"- **Workspace Root:** `{root}`",
        f"- **Indexed At:** {now_str}",
        f"- **Repos / Codebases Inside This Workspace:** {len(repo_dirs)}",
        "",
    ]
    modules_lines = [
        f"# Existing Modules, Services & Screens Index - {root.name}",
        "",
        f"- **Updated:** {now_str}",
        "",
    ]
    db_lines = [
        f"# Database, Migrations & Models Index - {root.name}",
        "",
        f"- **Updated:** {now_str}",
        "",
    ]

    for rdir in repo_dirs[:25]:
        scan = scan_project(rdir, templates_dir)
        # Detect Java/Gradle/Fineract repos too without manual picker
        tools = list(scan["detected_tools"])
        if (rdir / "build.gradle").exists() or (rdir / "pom.xml").exists():
            if "Java/Gradle" not in tools:
                tools.append("Java/Gradle")
        if "fineract" in rdir.name.lower() and "Fineract" not in tools:
            tools.append("Fineract")

        disc = _discover_modules_in_repo(rdir)
        rel_name = rdir.name if rdir != root else "."
        repo_info = {
            "name": rel_name,
            "path": str(rdir.resolve()),
            "stack": scan["primary_stack"],
            "tools": tools,
            "modules_count": len(disc["modules"]),
            "services_count": len(disc["services"]),
            "screens_count": len(disc["screens"]),
            "db_files_count": len(disc["db_files"]),
        }
        repos_summary.append(repo_info)

        ws_map_lines.append(f"## Repo: `{rel_name}`")
        ws_map_lines.append(f"- **Stack / Tools:** {scan['primary_stack']} ({', '.join(tools)})")
        ws_map_lines.append(f"- **Top Folders:** {', '.join(scan.get('top_dirs', [])[:12]) or 'root'}")
        ws_map_lines.append("")

        modules_lines.append(f"## `{rel_name}`")
        if disc["modules"]:
            modules_lines.append("- **Modules / Routes:** " + ", ".join(f"`{m}`" for m in disc["modules"][:20]))
        if disc["services"]:
            modules_lines.append("- **Services / Controllers:** " + ", ".join(f"`{s}`" for s in disc["services"][:20]))
        if disc["screens"]:
            modules_lines.append("- **Screens / Views:** " + ", ".join(f"`{sc}`" for sc in disc["screens"][:20]))
        if not (disc["modules"] or disc["services"] or disc["screens"]):
            modules_lines.append("- *(No standard module folders detected at shallow scan; use `search_code` tool.)*")
        modules_lines.append("")

        if disc["db_files"]:
            db_lines.append(f"## `{rel_name}`")
            db_lines.append("- **Schema / Migrations / Models:** " + ", ".join(f"`{f}`" for f in disc["db_files"][:20]))
            db_lines.append("")

    ws_map_path = out_dir / "WORKSPACE_MAP.md"
    mod_idx_path = out_dir / "MODULES_INDEX.md"
    db_map_path = out_dir / "DB_SCHEMA_MAP.md"
    meta_path = out_dir / "index_meta.json"

    ws_map_path.write_text("\n".join(ws_map_lines).replace("\u2014", "-") + "\n", encoding="utf-8")
    mod_idx_path.write_text("\n".join(modules_lines).replace("\u2014", "-") + "\n", encoding="utf-8")
    db_map_path.write_text("\n".join(db_lines).replace("\u2014", "-") + "\n", encoding="utf-8")
    meta_path.write_text(
        json.dumps({"workspace_root": str(root), "indexed_at": now_str, "repos": repos_summary}, indent=2),
        encoding="utf-8",
    )

    # Also refresh a compact shared skill file in CRaSS/skills/workspace-context.md
    skills_dir.mkdir(parents=True, exist_ok=True)
    ws_skill_lines = [
        f"# Active Workspace Context ({root.name})",
        "",
        f"- Root: `{root}` (Indexed: {now_str})",
        "- All repos below belong to ONE unified workspace codebase:",
    ]
    for r in repos_summary:
        ws_skill_lines.append(
            f"  - `{r['name']}`: {', '.join(r['tools'])} "
            f"(modules={r['modules_count']}, services={r['services_count']}, screens={r['screens_count']}, db={r['db_files_count']})"
        )
    ws_skill_lines.append(
        "- Always use `search_code`, `read_file`, and `run_readonly_sql` to verify exact code and DB values instead of guessing."
    )
    (skills_dir / "workspace-context.md").write_text(
        "\n".join(ws_skill_lines).replace("\u2014", "-") + "\n", encoding="utf-8"
    )

    return {
        "workspace_root": str(root),
        "indexed_at": now_str,
        "repos_count": len(repos_summary),
        "repos": repos_summary,
        "knowledge_files": {
            "workspace_map": str(ws_map_path),
            "modules_index": str(mod_idx_path),
            "db_schema_map": str(db_map_path),
        },
    }


def load_workspace_knowledge(workspace_root: Path, knowledge_dir: Path, max_chars: int = 5000) -> str:
    """Loads compact persisted workspace knowledge files for the chatbot & agents."""
    slug = _workspace_slug(workspace_root.resolve())
    out_dir = knowledge_dir / slug
    if not out_dir.exists():
        return ""
    chunks: list[str] = []
    for fname in ("WORKSPACE_MAP.md", "MODULES_INDEX.md", "DB_SCHEMA_MAP.md"):
        fp = out_dir / fname
        if fp.exists():
            chunks.append(fp.read_text(encoding="utf-8", errors="replace").strip()[: max_chars // 3])
    return "\n\n---\n\n".join(chunks)[:max_chars]
