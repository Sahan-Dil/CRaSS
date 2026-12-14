import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from app.router.compressor import deterministic_compress_log


def _quote(path_str: str) -> str:
    if " " in path_str:
        return f'"{path_str}"'
    return path_str


def _find_enclosing_repo(workspace_root: Path, rel_file: str) -> tuple[Path, str]:
    """Finds the nearest child repo (package.json / pyproject.toml / .git) containing rel_file."""
    root = workspace_root.resolve()
    full = (root / rel_file).resolve()
    curr = full.parent
    while curr != root and str(curr).lower().startswith(str(root).lower()):
        if any(
            (curr / marker).exists()
            for marker in ("package.json", "pyproject.toml", "requirements.txt", ".git")
        ):
            return curr, str(full.relative_to(curr)).replace("\\", "/")
        curr = curr.parent
    return root, rel_file.replace("\\", "/")


def _build_repo_gates(repo_dir: Path, rel_files: list[str]) -> list[dict[str, Any]]:
    """Builds real, targeted quality gates for the touched files inside a specific repo."""
    gates: list[dict[str, Any]] = []
    pkg_file = repo_dir / "package.json"

    if pkg_file.exists():
        try:
            pkg = json.loads(pkg_file.read_text(encoding="utf-8"))
        except Exception:
            pkg = {}
        scripts = pkg.get("scripts") or {}
        deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}

        ts_js_files = [f for f in rel_files if f.endswith((".ts", ".tsx", ".js", ".jsx"))]
        test_files = [
            f
            for f in rel_files
            if any(k in f.lower() for k in (".test.", ".spec.", "__tests__/"))
            and f.endswith((".ts", ".tsx", ".js", ".jsx"))
        ]

        # 1. TypeScript typecheck
        if "typescript" in deps or (repo_dir / "tsconfig.json").exists():
            if "typecheck" in scripts:
                gates.append({"name": f"{repo_dir.name}:typecheck", "command": "npm run typecheck", "required": True})
            elif ts_js_files:
                gates.append({"name": f"{repo_dir.name}:tsc", "command": "npx tsc --noEmit", "required": True})

        # 2. Targeted ESLint on ONLY the newly created / edited files
        if "eslint" in deps and ts_js_files:
            files_arg = " ".join(_quote(f) for f in ts_js_files)
            gates.append(
                {
                    "name": f"{repo_dir.name}:eslint",
                    "command": f"npx eslint {files_arg}",
                    "required": True,
                }
            )

        # 3. Targeted Unit Test execution on newly created / edited test files
        if test_files:
            files_arg = " ".join(_quote(f) for f in test_files)
            if "jest" in deps:
                gates.append(
                    {
                        "name": f"{repo_dir.name}:jest",
                        "command": f"npx jest {files_arg} --runInBand --no-coverage",
                        "required": True,
                    }
                )
            elif "vitest" in deps:
                gates.append(
                    {
                        "name": f"{repo_dir.name}:vitest",
                        "command": f"npx vitest run {files_arg}",
                        "required": True,
                    }
                )

    py_files = [f for f in rel_files if f.endswith(".py")]
    if py_files:
        py_exe = _quote(sys.executable)
        files_arg = " ".join(_quote(f) for f in py_files)
        gates.append(
            {
                "name": f"{repo_dir.name}:py-syntax",
                "command": f"{py_exe} -m py_compile {files_arg}",
                "required": True,
            }
        )
        py_tests = [
            f for f in py_files if Path(f).name.startswith("test_") or Path(f).name.endswith("_test.py")
        ]
        if py_tests:
            t_arg = " ".join(_quote(f) for f in py_tests)
            gates.append(
                {
                    "name": f"{repo_dir.name}:pytest",
                    "command": f"{py_exe} -m pytest -q {t_arg}",
                    "required": True,
                }
            )

    return gates


def run_quality_gates(
    worktree_path: Path,
    gates: list[dict[str, Any]],
    timeout_seconds: int = 120,
) -> dict[str, Any]:
    """
    Runs deterministic quality gates inside a repo directory.
    Costs 0 LLM tokens and compresses failure output cleanly.
    """
    if not worktree_path.exists():
        return {
            "passed": False,
            "results": [],
            "failed_summary": f"Worktree does not exist: {worktree_path}",
        }

    results: list[dict[str, Any]] = []
    all_required_passed = True
    failed_chunks: list[str] = []

    for gate in gates:
        name = str(gate.get("name", "gate"))
        command = str(gate.get("command", "")).strip()
        required = bool(gate.get("required", True))
        cwd = Path(gate["cwd"]) if gate.get("cwd") else worktree_path
        if not command:
            continue

        t0 = time.perf_counter()
        try:
            proc = subprocess.run(
                command,
                cwd=str(cwd),
                shell=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds,
            )
            exit_code = proc.returncode
            raw_output = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        except subprocess.TimeoutExpired:
            exit_code = 124
            raw_output = f"Gate '{name}' timed out after {timeout_seconds}s"
        except Exception as exc:
            exit_code = 1
            raw_output = f"Gate '{name}' execution error: {exc}"

        duration_ms = int((time.perf_counter() - t0) * 1000)
        passed = exit_code == 0
        compressed = deterministic_compress_log(raw_output, max_output_lines=35)

        results.append(
            {
                "name": name,
                "command": command,
                "cwd": str(cwd),
                "required": required,
                "passed": passed,
                "exit_code": exit_code,
                "duration_ms": duration_ms,
                "output_summary": compressed["compressed_text"],
            }
        )

        if not passed and required:
            all_required_passed = False
            failed_chunks.append(
                f"[GATE FAILED: {name} ({command}) exit={exit_code}]\n{compressed['compressed_text']}"
            )

    return {
        "passed": all_required_passed,
        "results": results,
        "failed_summary": "\n\n".join(failed_chunks),
    }


def run_multi_repo_quality_gates(
    workspace_root: Path,
    written_files: list[str],
    project_gates: list[dict[str, Any]] | None = None,
    timeout_seconds: int = 120,
) -> dict[str, Any]:
    """
    Runs real quality gates inside whichever child repo(s) SE actually modified.
    Falls back to project_gates if no targeted child-repo gates were inferred.
    """
    grouped: dict[Path, list[str]] = {}
    for rf in written_files:
        repo_dir, rel_in_repo = _find_enclosing_repo(workspace_root, rf)
        grouped.setdefault(repo_dir, []).append(rel_in_repo)

    resolved_gates: list[dict[str, Any]] = []
    for repo_dir, rel_files in grouped.items():
        for g in _build_repo_gates(repo_dir, rel_files):
            g["cwd"] = str(repo_dir)
            resolved_gates.append(g)

    if not resolved_gates and project_gates:
        resolved_gates = list(project_gates)

    if not resolved_gates:
        return {"passed": True, "results": [], "failed_summary": ""}

    return run_quality_gates(workspace_root, resolved_gates, timeout_seconds=timeout_seconds)
