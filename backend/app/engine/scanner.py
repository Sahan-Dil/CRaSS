import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.engine.worktree import detect_default_branch

IGNORED_DIRS = {
    ".git",
    "node_modules",
    ".next",
    "dist",
    "build",
    ".venv",
    "venv",
    "__pycache__",
    ".crass-worktrees",
    ".expo",
    "android",
    "ios",
}


def _load_gate_template(templates_dir: Path, stack_key: str) -> dict[str, Any]:
    gate_file = templates_dir / "gates" / f"{stack_key}.json"
    if gate_file.exists():
        return json.loads(gate_file.read_text(encoding="utf-8"))
    return {"stack": stack_key, "display_name": stack_key, "gates": [], "conventions": []}


def _detect_js_package_manager(project_path: Path) -> str:
    if (project_path / "pnpm-lock.yaml").exists():
        return "pnpm"
    if (project_path / "yarn.lock").exists():
        return "yarn"
    if (project_path / "bun.lockb").exists() or (project_path / "bun.lock").exists():
        return "bun"
    return "npm"


def _run_prefix(pm: str) -> str:
    if pm == "yarn":
        return "yarn"
    if pm == "pnpm":
        return "pnpm run"
    if pm == "bun":
        return "bun run"
    return "npm run"


def scan_project(project_path: Path, templates_dir: Path) -> dict[str, Any]:
    """Scans a target project directory to detect stack, tools, package manager, and gates."""
    if not project_path.exists() or not project_path.is_dir():
        raise ValueError(f"Project directory does not exist: {project_path}")

    detected_tools: list[str] = []
    scripts: dict[str, str] = {}
    deps: dict[str, str] = {}
    package_manager = "unknown"
    primary_stack = "generic"

    pkg_json_path = project_path / "package.json"
    if pkg_json_path.exists():
        package_manager = _detect_js_package_manager(project_path)
        try:
            pkg = json.loads(pkg_json_path.read_text(encoding="utf-8"))
            scripts = pkg.get("scripts", {}) or {}
            deps.update(pkg.get("dependencies", {}) or {})
            deps.update(pkg.get("devDependencies", {}) or {})
        except Exception:
            pass

        if "react-native" in deps or "expo" in deps:
            primary_stack = "react-native"
            detected_tools.append("React Native")
            if "expo" in deps:
                detected_tools.append("Expo")
        elif "next" in deps:
            primary_stack = "nextjs-react"
            detected_tools.append("Next.js")
        elif "@nestjs/core" in deps:
            primary_stack = "node-nest-express"
            detected_tools.append("NestJS")
        elif "express" in deps or "fastify" in deps:
            primary_stack = "node-nest-express"
            detected_tools.append("Express" if "express" in deps else "Fastify")
        elif "react" in deps:
            primary_stack = "nextjs-react"
            detected_tools.append("React")

        for tool, label in (
            ("typescript", "TypeScript"),
            ("eslint", "ESLint"),
            ("prettier", "Prettier"),
            ("prisma", "Prisma"),
            ("typeorm", "TypeORM"),
            ("drizzle-orm", "Drizzle"),
            ("tailwindcss", "Tailwind CSS"),
            ("zod", "Zod"),
            ("jest", "Jest"),
            ("vitest", "Vitest"),
            ("@playwright/test", "Playwright"),
        ):
            if tool in deps and label not in detected_tools:
                detected_tools.append(label)

    # Python / ML detection (either primary or companion)
    has_python = any(
        (project_path / f).exists() for f in ("pyproject.toml", "requirements.txt", "setup.py")
    )
    if has_python:
        if primary_stack == "generic":
            primary_stack = "python-ml"
            package_manager = "uv" if (project_path / "uv.lock").exists() else "pip"
        detected_tools.append("Python")
        req_text = ""
        for f in ("requirements.txt", "pyproject.toml"):
            fp = project_path / f
            if fp.exists():
                req_text += fp.read_text(encoding="utf-8", errors="replace").lower()
        for kw, label in (
            ("fastapi", "FastAPI"),
            ("torch", "PyTorch"),
            ("scikit-learn", "scikit-learn"),
            ("pandas", "Pandas"),
            ("pytest", "Pytest"),
            ("ruff", "Ruff"),
        ):
            if kw in req_text and label not in detected_tools:
                detected_tools.append(label)

    # Resolve runnable quality gates from template + actual package.json scripts
    template = _load_gate_template(templates_dir, primary_stack)
    resolved_gates: list[dict[str, Any]] = []
    prefix = _run_prefix(package_manager)
    for g in template.get("gates", []):
        script_key = g.get("script_key")
        command = None
        if script_key and script_key in scripts:
            command = f"{prefix} {script_key}"
        elif g.get("fallback_command"):
            command = g["fallback_command"]
        if command:
            resolved_gates.append(
                {
                    "name": g["name"],
                    "command": command,
                    "required": bool(g.get("required", True)),
                }
            )

    top_dirs = sorted(
        [
            p.name
            for p in project_path.iterdir()
            if p.is_dir() and p.name not in IGNORED_DIRS and not p.name.startswith(".")
        ]
    )[:15]

    return {
        "primary_stack": primary_stack,
        "detected_tools": detected_tools or ["Generic"],
        "package_manager": package_manager,
        "gates": resolved_gates,
        "default_branch": detect_default_branch(project_path),
        "top_dirs": top_dirs,
    }


def scaffold_project_docs(
    project_path: Path,
    project_name: str,
    scan_result: dict[str, Any],
    templates_dir: Path,
    force: bool = False,
) -> dict[str, str]:
    """Non-destructively scaffolds AGENTS.md and docs/PROJECT_HANDBOOK.md in a target project."""
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    gates_md = "\n".join(
        f"- **{g['name']}** (`{'required' if g['required'] else 'optional'}`): `{g['command']}`"
        for g in scan_result.get("gates", [])
    ) or "- Configure project lint/test/build commands in CRaSS."
    gate_summary = ", ".join(f"`{g['command']}`" for g in scan_result.get("gates", [])) or "None detected"
    key_dirs_md = "\n".join(f"  - `{d}/`" for d in scan_result.get("top_dirs", [])) or "  - *(root)*"

    replacements = {
        "{{PROJECT_NAME}}": project_name,
        "{{GENERATED_AT}}": now_str,
        "{{PRIMARY_STACK}}": scan_result["primary_stack"],
        "{{DETECTED_TOOLS}}": ", ".join(scan_result["detected_tools"]),
        "{{PACKAGE_MANAGER}}": scan_result["package_manager"],
        "{{PROJECT_PATH}}": str(project_path.resolve()),
        "{{KEY_DIRECTORIES}}": key_dirs_md,
        "{{QUALITY_GATES}}": gates_md,
        "{{GATE_SUMMARY}}": gate_summary,
    }

    created: dict[str, str] = {}

    agents_target = project_path / "AGENTS.md"
    if force or not agents_target.exists():
        tmpl = (templates_dir / "AGENTS.md.tmpl").read_text(encoding="utf-8")
        for k, v in replacements.items():
            tmpl = tmpl.replace(k, v)
        agents_target.write_text(tmpl, encoding="utf-8")
        created["agents_md"] = str(agents_target)

    handbook_target = project_path / "docs" / "PROJECT_HANDBOOK.md"
    if force or not handbook_target.exists():
        handbook_target.parent.mkdir(parents=True, exist_ok=True)
        tmpl = (templates_dir / "PROJECT_HANDBOOK.md.tmpl").read_text(encoding="utf-8")
        for k, v in replacements.items():
            tmpl = tmpl.replace(k, v)
        handbook_target.write_text(tmpl, encoding="utf-8")
        created["handbook"] = str(handbook_target)

    return created
