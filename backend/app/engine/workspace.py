import json
import re
import subprocess
from pathlib import Path
from typing import Any

from app.engine.scanner import scaffold_project_docs, scan_project
from app.engine.worktree import is_git_repo


def _slug_folder(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip()).strip("-")
    if not slug:
        raise ValueError("Project name must contain letters or numbers.")
    return slug


def discover_workspace_directories(workspace_root: Path) -> list[dict[str, Any]]:
    """Lists subdirectories inside the selected workspace root folder."""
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
                "has_agents_md": (child / "AGENTS.md").exists(),
                "has_handbook": (child / "docs" / "PROJECT_HANDBOOK.md").exists(),
            }
        )
    return entries


def _write_stack_starter(project_dir: Path, name: str, stack: str) -> None:
    """Creates minimal, clean starter boilerplate for new projects inside the workspace."""
    (project_dir / ".gitignore").write_text(
        "node_modules/\n.env\ndist/\nbuild/\n.next/\n.venv/\n__pycache__/\n.crass-worktrees/\n",
        encoding="utf-8",
    )
    (project_dir / ".env.example").write_text("APP_ENV=development\n", encoding="utf-8")

    if stack == "nextjs-react":
        (project_dir / "package.json").write_text(
            json.dumps(
                {
                    "name": name.lower(),
                    "version": "0.1.0",
                    "private": True,
                    "scripts": {
                        "dev": "next dev",
                        "build": "next build",
                        "lint": "next lint",
                        "typecheck": "tsc --noEmit",
                    },
                    "dependencies": {"next": "^15.0.0", "react": "^19.0.0", "react-dom": "^19.0.0"},
                    "devDependencies": {"typescript": "^5.6.0", "eslint": "^9.0.0"},
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        (project_dir / "src").mkdir(exist_ok=True)
        (project_dir / "src" / "README.md").write_text(
            f"# {name}\n\nNext.js / React workspace project managed by CRaSS.\n",
            encoding="utf-8",
        )
    elif stack == "node-nest-express":
        (project_dir / "package.json").write_text(
            json.dumps(
                {
                    "name": name.lower(),
                    "version": "0.1.0",
                    "private": True,
                    "scripts": {
                        "dev": "tsx watch src/index.ts",
                        "build": "tsc",
                        "lint": "eslint .",
                        "typecheck": "tsc --noEmit",
                        "test": "vitest run",
                    },
                    "dependencies": {"express": "^5.0.0", "zod": "^3.23.0"},
                    "devDependencies": {"typescript": "^5.6.0", "eslint": "^9.0.0"},
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        (project_dir / "src").mkdir(exist_ok=True)
        (project_dir / "src" / "index.ts").write_text(
            "export const health = () => ({ status: 'ok' });\n",
            encoding="utf-8",
        )
    elif stack == "react-native":
        (project_dir / "package.json").write_text(
            json.dumps(
                {
                    "name": name.lower(),
                    "version": "0.1.0",
                    "private": True,
                    "scripts": {
                        "start": "expo start",
                        "lint": "eslint .",
                        "typecheck": "tsc --noEmit",
                        "test": "jest",
                    },
                    "dependencies": {"expo": "^52.0.0", "react": "^19.0.0", "react-native": "^0.77.0"},
                    "devDependencies": {"typescript": "^5.6.0", "eslint": "^9.0.0"},
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        (project_dir / "src").mkdir(exist_ok=True)
        (project_dir / "src" / "App.tsx").write_text(
            "export default function App() { return null; }\n",
            encoding="utf-8",
        )
    elif stack == "python-ml":
        (project_dir / "requirements.txt").write_text(
            "fastapi>=0.115.0\nuvicorn>=0.32.0\npydantic>=2.9.0\npytest>=8.3.0\n",
            encoding="utf-8",
        )
        (project_dir / "src").mkdir(exist_ok=True)
        (project_dir / "src" / "main.py").write_text(
            "def health() -> dict[str, str]:\n    return {'status': 'ok'}\n",
            encoding="utf-8",
        )
    else:
        (project_dir / "README.md").write_text(
            f"# {name}\n\nProject managed by CRaSS Virtual Office.\n",
            encoding="utf-8",
        )


def create_project_in_workspace(
    workspace_root: Path,
    name: str,
    stack: str,
    templates_dir: Path,
    init_git: bool = True,
) -> dict[str, Any]:
    """Creates a brand-new project directory with local Git repo inside workspace_root."""
    workspace_root.mkdir(parents=True, exist_ok=True)
    folder_name = _slug_folder(name)
    project_dir = (workspace_root / folder_name).resolve()
    if project_dir.exists() and any(project_dir.iterdir()):
        raise ValueError(f"Project folder already exists and is not empty: {project_dir}")

    project_dir.mkdir(parents=True, exist_ok=True)
    _write_stack_starter(project_dir, folder_name, stack)
    scan = scan_project(project_dir, templates_dir)
    scaffold_project_docs(project_dir, name, scan, templates_dir, force=True)

    if init_git and not is_git_repo(project_dir):
        subprocess.run(["git", "init", "-b", "main"], cwd=str(project_dir), check=True, capture_output=True)
        # Ensure local repo has an initial commit so feature branches and VS Code diffs work immediately
        subprocess.run(["git", "add", "."], cwd=str(project_dir), check=True, capture_output=True)
        commit_proc = subprocess.run(
            ["git", "commit", "-m", "chore: initial project scaffold via CRaSS"],
            cwd=str(project_dir),
            capture_output=True,
            text=True,
        )
        if commit_proc.returncode != 0:
            subprocess.run(["git", "config", "user.name", "CRaSS Office"], cwd=str(project_dir), check=True)
            subprocess.run(["git", "config", "user.email", "office@crass.local"], cwd=str(project_dir), check=True)
            subprocess.run(
                ["git", "commit", "-m", "chore: initial project scaffold via CRaSS"],
                cwd=str(project_dir),
                check=True,
                capture_output=True,
            )

    return {
        "name": name,
        "path": str(project_dir),
        "scan": scan_project(project_dir, templates_dir),
    }
