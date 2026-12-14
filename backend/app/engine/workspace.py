import re
from pathlib import Path
from typing import Any

from app.engine.scanner import scaffold_project_docs, scan_project
from app.engine.worktree import is_git_repo


def _slug_folder(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9 _-]+", "", name.strip()).strip()
    if not slug:
        raise ValueError("Project name must contain letters or numbers.")
    return slug


def _count_sub_repos(folder: Path) -> int:
    count = 0
    try:
        for child in folder.iterdir():
            if child.is_dir() and not child.name.startswith(".") and (child / ".git").exists():
                count += 1
    except Exception:
        pass
    return count


def discover_workspace_directories(workspace_root: Path) -> list[dict[str, Any]]:
    """Lists ALL subdirectories inside the selected workspace root folder."""
    if not workspace_root.exists() or not workspace_root.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    for child in sorted(workspace_root.iterdir(), key=lambda p: p.name.lower()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        entries.append(
            {
                "name": child.name,
                "path": str(child.resolve()),
                "is_git_repo": is_git_repo(child),
                "sub_repo_count": _count_sub_repos(child),
                "has_agents_md": (child / "AGENTS.md").exists(),
                "has_handbook": (child / "docs" / "PROJECT_HANDBOOK.md").exists(),
            }
        )
    return entries


def create_project_in_workspace(
    workspace_root: Path,
    name: str,
    templates_dir: Path,
    project_path: str | None = None,
    scaffold_docs: bool = False,
) -> dict[str, Any]:
    """
    Creates or registers a project pointing to a root folder (supports multiple repos & languages).
    STRICT RULE: NEVER initializes a Git repo and NEVER writes starter language boilerplate.
    """
    if project_path and project_path.strip():
        project_dir = Path(project_path.strip()).resolve()
    else:
        workspace_root.mkdir(parents=True, exist_ok=True)
        folder_name = _slug_folder(name)
        project_dir = (workspace_root / folder_name).resolve()

    project_dir.mkdir(parents=True, exist_ok=True)
    scan = scan_project(project_dir, templates_dir)

    if scaffold_docs:
        scaffold_project_docs(project_dir, name, scan, templates_dir, force=False)

    return {
        "name": name.strip() or project_dir.name,
        "path": str(project_dir),
        "scan": scan,
    }
