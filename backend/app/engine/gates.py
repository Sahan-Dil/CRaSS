import subprocess
import time
from pathlib import Path
from typing import Any

from app.router.compressor import deterministic_compress_log


def run_quality_gates(
    worktree_path: Path,
    gates: list[dict[str, Any]],
    timeout_seconds: int = 120,
) -> dict[str, Any]:
    """
    Runs deterministic quality gates (lint, typecheck, test, build, syntax) inside
    a task worktree. Costs 0 LLM tokens and compresses failure output cleanly.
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
        if not command:
            continue

        t0 = time.perf_counter()
        try:
            proc = subprocess.run(
                command,
                cwd=str(worktree_path),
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
        compressed = deterministic_compress_log(raw_output, max_output_lines=30)

        results.append(
            {
                "name": name,
                "command": command,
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
