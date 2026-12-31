import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.engine.scanner import scaffold_project_docs, scan_project
from app.engine.worktree import is_git_repo

MEDIA_EXTENSIONS: dict[str, str] = {
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".gif": "image",
    ".svg": "image",
    ".mp4": "video",
    ".webm": "video",
    ".mov": "video",
    ".mp3": "audio",
    ".wav": "audio",
    ".ogg": "audio",
    ".m4a": "audio",
}


def slugify_folder_name(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", (name or "workspace").strip().lower()).strip("-")
    return cleaned[:48] or "workspace"


def extract_media_entries(workspace_root: Path, rel_paths: list[str]) -> list[dict[str, Any]]:
    """Filters workspace-relative file paths for renderable media (images, video, audio)."""
    root = workspace_root.resolve()
    media: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rp in rel_paths:
        norm = rp.replace("\\", "/").lstrip("/")
        if not norm or norm in seen:
            continue
        ext = Path(norm).suffix.lower()
        kind = MEDIA_EXTENSIONS.get(ext)
        if not kind:
            continue
        full = (root / norm).resolve()
        if not str(full).lower().startswith(str(root).lower()) or not full.is_file():
            continue
        seen.add(norm)
        media.append(
            {
                "rel_path": norm,
                "filename": full.name,
                "media_type": kind,
                "size_bytes": full.stat().st_size,
            }
        )
    return media


def allocate_managed_workspace(
    managed_root: Path,
    name: str,
    unique_suffix: bool = False,
) -> Path:
    """Creates a clean isolated folder under CRaSS/workspaces/ (no Git init)."""
    managed_root.mkdir(parents=True, exist_ok=True)
    slug = slugify_folder_name(name)
    if unique_suffix:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        candidate = managed_root / f"{slug}-{stamp}"
    else:
        candidate = managed_root / slug
    idx = 2
    while candidate.exists() and unique_suffix:
        candidate = managed_root / f"{slug}-{idx}"
        idx += 1
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate.resolve()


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
    """Lists all code repos/folders inside the unified workspace root."""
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
    description: str = "",
    scaffold_docs: bool = False,
    auto_create_folder: bool = False,
    managed_root: Optional[Path] = None,
) -> dict[str, Any]:
    """
    Creates a logical project or an auto-managed standalone project folder.
    - Explicit `project_path` -> attaches directly to that folder (e.g. D:/Projects/fused-mobile).
    - Blank `project_path` + `auto_create_folder=True` -> creates an isolated folder under
      `CRaSS/workspaces/<slug>` for creative/video/image/script projects (never runs git init).
    - Blank `project_path` + `auto_create_folder=False` -> shares `workspace_root` (backward compatible).
    """
    is_managed = False
    if project_path and project_path.strip():
        project_dir = Path(project_path.strip()).resolve()
    elif auto_create_folder and managed_root is not None:
        project_dir = allocate_managed_workspace(managed_root, name, unique_suffix=False)
        is_managed = True
    else:
        project_dir = workspace_root.resolve()

    project_dir.mkdir(parents=True, exist_ok=True)
    scan = scan_project(project_dir, templates_dir)

    if scaffold_docs:
        scaffold_project_docs(project_dir, name, scan, templates_dir, force=False)

    return {
        "name": name.strip() or project_dir.name,
        "path": str(project_dir),
        "description": description.strip(),
        "is_managed_workspace": is_managed,
        "scan": scan,
    }
