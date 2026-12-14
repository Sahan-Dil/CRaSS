import re
import subprocess
from pathlib import Path
from typing import Any, Optional

from app.db.database import OfficeDB
from app.db.schemas import AgentRole, TaskType
from app.router.compressor import compress_log
from app.router.providers import MultiProviderRouter

ENV_KEY_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=")


def _safe_git_output(repo_path: Path, args: list[str]) -> str:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(repo_path),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except Exception:
        return ""


def _read_env_keys(env_file: Path) -> set[str]:
    """Reads ONLY variable names from .env / .env.example - never reads or exposes secret values."""
    keys: set[str] = set()
    if not env_file.exists() or not env_file.is_file():
        return keys
    for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = ENV_KEY_RE.match(stripped)
        if match:
            keys.add(match.group(1))
    return keys


def inspect_repo_health(project_path: Path) -> dict[str, Any]:
    """
    Deterministic, zero-token repository inspection for live errors & DB sync drift:
    - Checks Prisma / TypeORM / Drizzle / Alembic migration folders and timestamp drift
    - Compares .env.example keys vs .env keys (key names only, zero secret exposure)
    - Captures git status and last 5 commits for regression context
    """
    findings: list[dict[str, str]] = []
    db_tools: list[str] = []
    migrations_count = 0

    if not project_path.exists() or not project_path.is_dir():
        return {
            "exists": False,
            "db_tools": [],
            "migrations_count": 0,
            "missing_env_keys": [],
            "git_status": "",
            "recent_commits": [],
            "findings": [{"severity": "error", "area": "repo", "detail": f"Directory not found: {project_path}"}],
        }

    # 1. Prisma schema & migration drift check
    prisma_schema = project_path / "prisma" / "schema.prisma"
    prisma_migrations = project_path / "prisma" / "migrations"
    if prisma_schema.exists():
        db_tools.append("Prisma")
        mig_dirs = (
            sorted([p for p in prisma_migrations.iterdir() if p.is_dir()])
            if prisma_migrations.exists()
            else []
        )
        migrations_count += len(mig_dirs)
        if not mig_dirs:
            findings.append(
                {
                    "severity": "warning",
                    "area": "db_sync",
                    "detail": "prisma/schema.prisma exists but prisma/migrations/ has no migrations yet.",
                }
            )
        else:
            newest_mig_mtime = max(p.stat().st_mtime for p in mig_dirs)
            if prisma_schema.stat().st_mtime > newest_mig_mtime + 2.0:
                findings.append(
                    {
                        "severity": "high",
                        "area": "db_sync",
                        "detail": (
                            f"prisma/schema.prisma was modified AFTER the latest migration "
                            f"({mig_dirs[-1].name}) - possible ungenerated/unapplied DB migration drift."
                        ),
                    }
                )

    # 2. Other migration folders (TypeORM / Drizzle / Alembic / SQL)
    for rel_dir, label in (
        ("drizzle", "Drizzle"),
        ("src/migrations", "TypeORM/Node Migrations"),
        ("migrations", "SQL/ORM Migrations"),
        ("alembic/versions", "Alembic"),
    ):
        cand = project_path / rel_dir
        if cand.exists() and cand.is_dir():
            db_tools.append(label)
            files = [p for p in cand.iterdir() if p.is_file() and not p.name.startswith(".")]
            migrations_count += len(files)

    # 3. Safe .env.example vs .env key diff (KEYS ONLY)
    example_keys = _read_env_keys(project_path / ".env.example")
    local_env_keys = _read_env_keys(project_path / ".env")
    missing_env_keys = sorted(example_keys - local_env_keys) if example_keys else []
    if missing_env_keys:
        findings.append(
            {
                "severity": "high",
                "area": "env_drift",
                "detail": f"Keys present in .env.example but missing in .env: {', '.join(missing_env_keys)}",
            }
        )

    # 4. Git status & recent commits
    git_status = _safe_git_output(project_path, ["status", "--short"])
    recent_log = _safe_git_output(project_path, ["log", "-n", "5", "--oneline"])
    recent_commits = [line for line in recent_log.splitlines() if line.strip()]
    if "schema.prisma" in git_status or "migration" in git_status.lower():
        findings.append(
            {
                "severity": "high",
                "area": "db_sync",
                "detail": "Uncommitted database schema or migration files detected in git status.",
            }
        )

    return {
        "exists": True,
        "db_tools": sorted(set(db_tools)),
        "migrations_count": migrations_count,
        "missing_env_keys": missing_env_keys,
        "git_status": git_status,
        "recent_commits": recent_commits,
        "findings": findings,
    }


def classify_issue(
    requested_kind: str,
    symptom: str,
    compressed_log: dict[str, Any],
    repo_health: Optional[dict[str, Any]],
) -> str:
    if requested_kind != "auto":
        return requested_kind
    text = symptom.lower()
    has_db_finding = bool(
        repo_health and any(f["area"] == "db_sync" for f in repo_health.get("findings", []))
    )
    if (
        compressed_log.get("db_sync_signals")
        or has_db_finding
        or any(k in text for k in ("db", "database", "migration", "schema", "table", "column", "prisma", "sync"))
    ):
        return "db_sync"
    if any(k in text for k in ("ci", "pipeline", "build", "lint", "docker", "deploy")):
        return "pipeline"
    return "live_error"


async def triage_incident(
    db: OfficeDB,
    router: MultiProviderRouter,
    symptom: str,
    raw_logs: str = "",
    environment: str = "production",
    issue_kind: str = "auto",
    project_id: Optional[int] = None,
    project_path: Optional[str] = None,
    use_llm_diagnosis: bool = True,
    create_task: bool = False,
    require_private: bool = False,
) -> dict[str, Any]:
    """
    End-to-end Live Incident & DB-Sync Debugger Triage:
    1. Compresses raw logs (zero-token filter + optional Tier-1 summary)
    2. Inspects target repository for DB migration drift, missing env keys, and recent commits
    3. Routes compact evidence to the Debugger role (Google One Pro if ON, else free/cheap pool)
    4. Optionally creates a persistent tracked `db_sync` or `incident_debug` task in SQLite
    """
    resolved_path: Optional[Path] = None
    if project_id is not None:
        proj = db.get_project(project_id)
        if proj:
            resolved_path = Path(proj["path"])
    elif project_path:
        resolved_path = Path(project_path)

    compressed = await compress_log(
        raw_logs,
        router=router if use_llm_diagnosis else None,
        use_llm=use_llm_diagnosis,
        project_id=project_id,
        require_private=require_private,
    )
    repo_health = inspect_repo_health(resolved_path) if resolved_path else None
    detected_kind = classify_issue(issue_kind, symptom, compressed, repo_health)

    # Deterministic quick checks / recommended commands
    recommended_checks: list[str] = []
    if detected_kind == "db_sync":
        if repo_health and "Prisma" in repo_health.get("db_tools", []):
            recommended_checks.extend(
                [
                    "npx prisma migrate status",
                    "npx prisma validate",
                    "npx prisma generate",
                ]
            )
        if repo_health and "Alembic" in repo_health.get("db_tools", []):
            recommended_checks.extend(["alembic current", "alembic heads"])
        if repo_health and repo_health.get("missing_env_keys"):
            recommended_checks.append(
                f"Sync missing .env keys: {', '.join(repo_health['missing_env_keys'])}"
            )
    if not recommended_checks:
        recommended_checks.append("Reproduce locally with matching env keys and inspect suspected files.")

    diagnosis: Optional[str] = None
    diagnosis_meta: Optional[dict[str, Any]] = None

    if use_llm_diagnosis:
        evidence_lines = [
            f"Environment: {environment}",
            f"Issue Type: {detected_kind}",
            f"Symptom: {symptom}",
        ]
        if repo_health:
            evidence_lines.append(f"DB Tools: {', '.join(repo_health['db_tools']) or 'None'}")
            if repo_health["findings"]:
                evidence_lines.append(
                    "Deterministic Findings:\n"
                    + "\n".join(f"- [{f['severity']}] ({f['area']}) {f['detail']}" for f in repo_health["findings"])
                )
            if repo_health["recent_commits"]:
                evidence_lines.append("Recent Commits:\n" + "\n".join(repo_health["recent_commits"]))
        if compressed["compressed_text"]:
            evidence_lines.append("Compressed Error Log:\n" + compressed["compressed_text"])

        try:
            resp = await router.complete(
                role=AgentRole.DEBUGGER,
                system_prompt=(
                    "You are a Principal Production Debugger & DB Reliability Engineer. "
                    "Given a live symptom, repo/DB drift findings, and compressed logs, respond concisely with:\n"
                    "1. Likely Root Cause\n"
                    "2. Verification Commands (safe read-only checks first)\n"
                    "3. Safe Fix Plan (code and/or DB sync steps - never destructive without backup)\n"
                    "4. Regression Test to Add"
                ),
                prompt="\n\n".join(evidence_lines),
                temperature=0.1,
                max_tokens=1200,
                project_id=project_id,
                require_private=require_private,
            )
            diagnosis = resp["content"]
            diagnosis_meta = {
                "provider": resp["provider"],
                "model": resp["model"],
                "tier": resp["tier"],
                "cost_usd": resp["cost_usd"],
                "latency_ms": resp["latency_ms"],
            }
        except Exception as exc:
            diagnosis = f"LLM diagnosis skipped/unavailable ({exc}). Review deterministic findings & checks."

    created_task: Optional[dict[str, Any]] = None
    if create_task and project_id is not None:
        task_type = TaskType.DB_SYNC if detected_kind == "db_sync" else TaskType.INCIDENT_DEBUG
        task_desc = f"[{environment.upper()}] {symptom}\n\n"
        if repo_health and repo_health["findings"]:
            task_desc += "Findings:\n" + "\n".join(
                f"- {f['detail']}" for f in repo_health["findings"]
            ) + "\n\n"
        if diagnosis:
            task_desc += f"Triage Diagnosis:\n{diagnosis[:3000]}"
        created_task = db.create_task(
            project_id=project_id,
            title=f"[{detected_kind.upper()}] {symptom[:140]}",
            description=task_desc.strip(),
            acceptance_criteria="Root cause fixed, lint/build/tests pass, and regression test added.",
            task_type=task_type.value,
            priority=1,
            assigned_role=AgentRole.DEBUGGER.value,
        )

    event = db.record_event(
        role=AgentRole.DEBUGGER.value,
        status="triaged",
        message=f"Triaged {detected_kind} in {environment}: {symptom[:100]}",
        project_id=project_id,
        task_id=created_task["id"] if created_task else None,
        model_tier=diagnosis_meta["tier"] if diagnosis_meta else "deterministic",
    )

    return {
        "detected_kind": detected_kind,
        "environment": environment,
        "log_compression": compressed,
        "repo_health": repo_health,
        "recommended_checks": recommended_checks,
        "diagnosis": diagnosis,
        "diagnosis_meta": diagnosis_meta,
        "created_task": created_task,
        "event": event,
    }
