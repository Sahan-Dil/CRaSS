import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    path TEXT NOT NULL,
    primary_stack TEXT NOT NULL DEFAULT 'workspace',
    detected_tools_json TEXT NOT NULL DEFAULT '[]',
    package_manager TEXT NOT NULL DEFAULT 'unknown',
    gates_json TEXT NOT NULL DEFAULT '[]',
    default_branch TEXT NOT NULL DEFAULT 'main',
    handbook_path TEXT NOT NULL DEFAULT 'docs/PROJECT_HANDBOOK.md',
    agents_md_path TEXT NOT NULL DEFAULT 'AGENTS.md',
    is_default INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'project',
    is_managed_workspace INTEGER NOT NULL DEFAULT 0,
    description TEXT NOT NULL DEFAULT '',
    context_notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    parent_task_id INTEGER NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    acceptance_criteria TEXT NOT NULL DEFAULT '',
    task_type TEXT NOT NULL DEFAULT 'feature',
    status TEXT NOT NULL DEFAULT 'backlog',
    assigned_role TEXT NOT NULL DEFAULT 'sse',
    priority INTEGER NOT NULL DEFAULT 2,
    branch_name TEXT NULL,
    worktree_path TEXT NULL,
    retry_count INTEGER NOT NULL DEFAULT 0,
    local_tokens INTEGER NOT NULL DEFAULT 0,
    cloud_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
    last_checkpoint_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    FOREIGN KEY (parent_task_id) REFERENCES tasks(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_project_status ON tasks(project_id, status);

CREATE TABLE IF NOT EXISTS agent_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NULL,
    task_id INTEGER NULL,
    role TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT NOT NULL,
    file_path TEXT NULL,
    model_tier TEXT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_created ON agent_events(created_at DESC);

CREATE TABLE IF NOT EXISTS lead_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    task_id INTEGER NULL,
    sender TEXT NOT NULL,
    content TEXT NOT NULL,
    action_taken TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS office_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS usage_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day_utc TEXT NOT NULL,
    project_id INTEGER NULL,
    task_id INTEGER NULL,
    role TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    tier TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_usage_day ON usage_ledger(day_utc);

CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    sender TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'assistant',
    mode TEXT NOT NULL DEFAULT 'chat',
    content TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_chat_project ON chat_messages(project_id, id);

CREATE TABLE IF NOT EXISTS file_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    repo_name TEXT NOT NULL DEFAULT '.',
    rel_path TEXT NOT NULL,
    abs_path TEXT NOT NULL,
    existed_before INTEGER NOT NULL DEFAULT 0,
    original_content TEXT NULL,
    rolled_back INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    rolled_back_at TEXT NULL,
    UNIQUE(task_id, abs_path),
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_snapshots_task ON file_snapshots(task_id);

CREATE TABLE IF NOT EXISTS workflows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    task_id INTEGER NULL,
    chat_message_id INTEGER NULL,
    title TEXT NOT NULL,
    goal TEXT NOT NULL,
    domain TEXT NOT NULL DEFAULT 'general',
    engine TEXT NOT NULL DEFAULT 'auto',
    status TEXT NOT NULL DEFAULT 'planned',
    stages_json TEXT NOT NULL DEFAULT '[]',
    git_plan_json TEXT NOT NULL DEFAULT '{}',
    github_card_json TEXT NOT NULL DEFAULT '{}',
    skills_plan_json TEXT NOT NULL DEFAULT '[]',
    options_json TEXT NOT NULL DEFAULT '{}',
    session_id TEXT NULL,
    total_duration_sec REAL NOT NULL DEFAULT 0.0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    summary TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_workflows_project ON workflows(project_id, id DESC);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def utc_today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def path_to_vscode_uri(path_str: str) -> str:
    normalized = str(Path(path_str).resolve()).replace("\\", "/")
    if not normalized.startswith("/"):
        normalized = "/" + normalized
    return f"vscode://file{normalized}"


class OfficeDB:
    """Thread-safe, restart-persistent SQLite WAL datastore for CRaSS Office."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)
            # Safe migration for existing Phase 1 DBs missing task_type column
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(tasks)").fetchall()
            }
            if "task_type" not in cols:
                conn.execute(
                    "ALTER TABLE tasks ADD COLUMN task_type TEXT NOT NULL DEFAULT 'feature'"
                )

            # Safe migration for projects table: add is_default, description, context_notes
            # and rebuild table if old UNIQUE constraint on path exists so multiple logical
            # projects (Default, Recordroom, Membership) can share the same Workspace Root.
            proj_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(projects)").fetchall()
            }
            proj_sql_row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='projects'"
            ).fetchone()
            has_unique_path = bool(proj_sql_row and "path TEXT NOT NULL UNIQUE" in (proj_sql_row["sql"] or ""))

            if has_unique_path:
                conn.execute("PRAGMA foreign_keys=OFF;")
                conn.execute(
                    """
                    CREATE TABLE projects_v2 (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL,
                        path TEXT NOT NULL,
                        primary_stack TEXT NOT NULL DEFAULT 'workspace',
                        detected_tools_json TEXT NOT NULL DEFAULT '[]',
                        package_manager TEXT NOT NULL DEFAULT 'unknown',
                        gates_json TEXT NOT NULL DEFAULT '[]',
                        default_branch TEXT NOT NULL DEFAULT 'main',
                        handbook_path TEXT NOT NULL DEFAULT 'docs/PROJECT_HANDBOOK.md',
                        agents_md_path TEXT NOT NULL DEFAULT 'AGENTS.md',
                        is_default INTEGER NOT NULL DEFAULT 0,
                        description TEXT NOT NULL DEFAULT '',
                        context_notes TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO projects_v2 (
                        id, name, path, primary_stack, detected_tools_json, package_manager,
                        gates_json, default_branch, handbook_path, agents_md_path,
                        is_default, description, context_notes, created_at, updated_at
                    )
                    SELECT
                        id, name, path, primary_stack, detected_tools_json, package_manager,
                        gates_json, default_branch, handbook_path, agents_md_path,
                        0, '', '', created_at, updated_at
                    FROM projects
                    """
                )
                conn.execute("DROP TABLE projects")
                conn.execute("ALTER TABLE projects_v2 RENAME TO projects")
                conn.execute("PRAGMA foreign_keys=ON;")
            else:
                if "is_default" not in proj_cols:
                    conn.execute("ALTER TABLE projects ADD COLUMN is_default INTEGER NOT NULL DEFAULT 0")
                if "description" not in proj_cols:
                    conn.execute("ALTER TABLE projects ADD COLUMN description TEXT NOT NULL DEFAULT ''")
                if "context_notes" not in proj_cols:
                    conn.execute("ALTER TABLE projects ADD COLUMN context_notes TEXT NOT NULL DEFAULT ''")
                if "kind" not in proj_cols:
                    conn.execute("ALTER TABLE projects ADD COLUMN kind TEXT NOT NULL DEFAULT 'project'")
                if "is_managed_workspace" not in proj_cols:
                    conn.execute(
                        "ALTER TABLE projects ADD COLUMN is_managed_workspace INTEGER NOT NULL DEFAULT 0"
                    )

    # ---- Runtime Settings (Persists Google One Pro toggle, caps, etc.) ----

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT value_json FROM office_settings WHERE key = ?", (key,)
            ).fetchone()
            return json.loads(row["value_json"]) if row else default

    def set_setting(self, key: str, value: Any) -> None:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO office_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                """,
                (key, json.dumps(value), now),
            )

    def get_all_settings(self) -> dict[str, Any]:
        with self.connect() as conn:
            rows = conn.execute("SELECT key, value_json FROM office_settings").fetchall()
            return {r["key"]: json.loads(r["value_json"]) for r in rows}

    # ---- Usage Ledger & Budget Guardrails ----

    def record_usage(
        self,
        role: str,
        provider: str,
        model: str,
        tier: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        latency_ms: int = 0,
        project_id: Optional[int] = None,
        task_id: Optional[int] = None,
    ) -> dict[str, Any]:
        now = utc_now()
        today = utc_today()
        total_tokens = prompt_tokens + completion_tokens
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO usage_ledger (
                    day_utc, project_id, task_id, role, provider, model, tier,
                    prompt_tokens, completion_tokens, cost_usd, latency_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    today,
                    project_id,
                    task_id,
                    role,
                    provider,
                    model,
                    tier,
                    prompt_tokens,
                    completion_tokens,
                    cost_usd,
                    latency_ms,
                    now,
                ),
            )
            if task_id is not None:
                if tier == "local":
                    conn.execute(
                        "UPDATE tasks SET local_tokens = local_tokens + ?, updated_at = ? WHERE id = ?",
                        (total_tokens, now, task_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE tasks
                        SET cloud_tokens = cloud_tokens + ?,
                            estimated_cost_usd = estimated_cost_usd + ?,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (total_tokens, cost_usd, now, task_id),
                    )
            row = conn.execute("SELECT * FROM usage_ledger WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def get_daily_usage_summary(self, day_utc: Optional[str] = None) -> dict[str, Any]:
        day = day_utc or utc_today()
        with self.connect() as conn:
            totals = conn.execute(
                """
                SELECT
                    COUNT(*) AS calls,
                    COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS total_tokens,
                    COALESCE(SUM(cost_usd), 0.0) AS total_cost_usd
                FROM usage_ledger
                WHERE day_utc = ?
                """,
                (day,),
            ).fetchone()
            by_provider = conn.execute(
                """
                SELECT
                    provider,
                    tier,
                    COUNT(*) AS calls,
                    COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS tokens,
                    COALESCE(SUM(cost_usd), 0.0) AS cost_usd
                FROM usage_ledger
                WHERE day_utc = ?
                GROUP BY provider, tier
                """,
                (day,),
            ).fetchall()
            return {
                "day_utc": day,
                "calls": totals["calls"],
                "total_tokens": totals["total_tokens"],
                "total_cost_usd": round(float(totals["total_cost_usd"]), 6),
                "by_provider": [dict(r) for r in by_provider],
            }

    # ---- Projects ----

    @staticmethod
    def _row_to_project(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "path": row["path"],
            "primary_stack": row["primary_stack"],
            "detected_tools": json.loads(row["detected_tools_json"]),
            "package_manager": row["package_manager"],
            "gates": json.loads(row["gates_json"]),
            "default_branch": row["default_branch"],
            "handbook_path": row["handbook_path"],
            "agents_md_path": row["agents_md_path"],
            "is_default": bool(row["is_default"]),
            "kind": row["kind"] if "kind" in row.keys() else "project",
            "is_managed_workspace": bool(row["is_managed_workspace"]) if "is_managed_workspace" in row.keys() else False,
            "description": row["description"],
            "context_notes": row["context_notes"],
            "vscode_uri": path_to_vscode_uri(row["path"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def upsert_project(
        self,
        name: str,
        path: str,
        primary_stack: str,
        detected_tools: list[str],
        package_manager: str,
        gates: list[dict[str, Any]],
        default_branch: str,
        is_default: bool = False,
        description: str = "",
        kind: str = "project",
        is_managed_workspace: bool = False,
    ) -> dict[str, Any]:
        now = utc_now()
        norm_path = str(Path(path).resolve())
        with self.connect() as conn:
            if is_default:
                existing = conn.execute(
                    "SELECT id FROM projects WHERE is_default = 1 LIMIT 1"
                ).fetchone()
            elif kind == "quick_chat":
                existing = None
            else:
                existing = conn.execute(
                    "SELECT id FROM projects WHERE LOWER(name) = LOWER(?) AND is_default = 0 AND kind = 'project'",
                    (name,),
                ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE projects
                    SET name=?, path=?, primary_stack=?, detected_tools_json=?, package_manager=?,
                        gates_json=?, default_branch=?, kind=?, is_managed_workspace=?,
                        description=CASE WHEN ? != '' THEN ? ELSE description END,
                        updated_at=?
                    WHERE id=?
                    """,
                    (
                        name,
                        norm_path,
                        primary_stack,
                        json.dumps(detected_tools),
                        package_manager,
                        json.dumps(gates),
                        default_branch,
                        kind,
                        1 if is_managed_workspace else 0,
                        description,
                        description,
                        now,
                        existing["id"],
                    ),
                )
                project_id = existing["id"]
            else:
                cur = conn.execute(
                    """
                    INSERT INTO projects (
                        name, path, primary_stack, detected_tools_json, package_manager,
                        gates_json, default_branch, is_default, kind, is_managed_workspace,
                        description, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        name,
                        norm_path,
                        primary_stack,
                        json.dumps(detected_tools),
                        package_manager,
                        json.dumps(gates),
                        default_branch,
                        1 if is_default else 0,
                        kind,
                        1 if is_managed_workspace else 0,
                        description,
                        now,
                        now,
                    ),
                )
                project_id = cur.lastrowid
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            return self._row_to_project(row)

    def ensure_default_project(
        self,
        workspace_root: str,
        primary_stack: str = "multi-repo",
        detected_tools: list[str] | None = None,
    ) -> dict[str, Any]:
        return self.upsert_project(
            name="All Projects (Default)",
            path=workspace_root,
            primary_stack=primary_stack,
            detected_tools=detected_tools or ["Unified Workspace"],
            package_manager="multi",
            gates=[],
            default_branch="main",
            is_default=True,
            description="Master context across all repos and logical projects in this workspace.",
        )

    def append_project_context_note(self, project_id: int, note: str) -> Optional[dict[str, Any]]:
        clean_note = note.replace("\u2014", "-").strip()
        if not clean_note:
            return self.get_project(project_id)
        now = utc_now()
        with self.connect() as conn:
            row = conn.execute("SELECT context_notes FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not row:
                return None
            existing = (row["context_notes"] or "").strip()
            updated = f"{existing}\n- {clean_note}".strip()
            conn.execute(
                "UPDATE projects SET context_notes = ?, updated_at = ? WHERE id = ?",
                (updated[-4000:], now, project_id),
            )
            new_row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            return self._row_to_project(new_row)

    def list_projects(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM projects ORDER BY is_default DESC, updated_at DESC"
            ).fetchall()
            return [self._row_to_project(r) for r in rows]

    def get_all_projects_context_summary(self) -> str:
        """Builds a compact master summary of ALL logical projects for the Default Project."""
        projects = self.list_projects()
        lines: list[str] = []
        for p in projects:
            if p["is_default"]:
                continue
            tasks = self.list_tasks(project_id=p["id"])[:5]
            task_str = ", ".join(f"#{t['id']} {t['title']} ({t['status']})" for t in tasks) or "no tasks yet"
            lines.append(f"### Logical Project: {p['name']}")
            if p["description"]:
                lines.append(f"- Scope: {p['description']}")
            lines.append(f"- Active Tasks: {task_str}")
            if p["context_notes"]:
                lines.append(f"- Saved Context:\n{p['context_notes'][:800]}")
        return "\n".join(lines).strip()

    def get_project(self, project_id: int) -> Optional[dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            return self._row_to_project(row) if row else None

    def delete_project(self, project_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
            return cur.rowcount > 0

    def rename_project(self, project_id: int, new_name: str) -> Optional[dict[str, Any]]:
        clean = new_name.replace("\u2014", "-").strip()
        if not clean:
            return self.get_project(project_id)
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                "UPDATE projects SET name = ?, updated_at = ? WHERE id = ?",
                (clean, now, project_id),
            )
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            return self._row_to_project(row) if row else None

    # ---- Tasks ----

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> dict[str, Any]:
        wt = row["worktree_path"]
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "parent_task_id": row["parent_task_id"],
            "title": row["title"],
            "description": row["description"],
            "acceptance_criteria": row["acceptance_criteria"],
            "task_type": row["task_type"],
            "status": row["status"],
            "assigned_role": row["assigned_role"],
            "priority": row["priority"],
            "branch_name": row["branch_name"],
            "worktree_path": wt,
            "vscode_uri": path_to_vscode_uri(wt) if wt else None,
            "retry_count": row["retry_count"],
            "local_tokens": row["local_tokens"],
            "cloud_tokens": row["cloud_tokens"],
            "estimated_cost_usd": row["estimated_cost_usd"],
            "last_checkpoint": json.loads(row["last_checkpoint_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def create_task(
        self,
        project_id: int,
        title: str,
        description: str = "",
        acceptance_criteria: str = "",
        task_type: str = "feature",
        priority: int = 2,
        assigned_role: str = "sse",
        parent_task_id: Optional[int] = None,
    ) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO tasks (
                    project_id, parent_task_id, title, description, acceptance_criteria,
                    task_type, status, assigned_role, priority, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'backlog', ?, ?, ?, ?)
                """,
                (
                    project_id,
                    parent_task_id,
                    title,
                    description,
                    acceptance_criteria,
                    task_type,
                    assigned_role,
                    priority,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (cur.lastrowid,)).fetchone()
            return self._row_to_task(row)

    def get_task(self, task_id: int) -> Optional[dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            return self._row_to_task(row) if row else None

    def list_tasks(
        self, project_id: Optional[int] = None, status: Optional[str] = None
    ) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if project_id is not None:
            clauses.append("project_id = ?")
            params.append(project_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM tasks {where} ORDER BY priority ASC, id ASC"
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_task(r) for r in rows]

    def update_task(self, task_id: int, **fields: Any) -> Optional[dict[str, Any]]:
        allowed = {
            "title",
            "description",
            "acceptance_criteria",
            "task_type",
            "status",
            "assigned_role",
            "priority",
            "branch_name",
            "worktree_path",
            "retry_count",
            "local_tokens",
            "cloud_tokens",
            "estimated_cost_usd",
            "last_checkpoint",
        }
        updates = []
        params: list[Any] = []
        for k, v in fields.items():
            if k not in allowed or v is None:
                continue
            if k == "last_checkpoint":
                updates.append("last_checkpoint_json = ?")
                params.append(json.dumps(v))
            else:
                updates.append(f"{k} = ?")
                params.append(v.value if hasattr(v, "value") else v)
        if not updates:
            return self.get_task(task_id)
        updates.append("updated_at = ?")
        params.append(utc_now())
        params.append(task_id)
        with self.connect() as conn:
            conn.execute(f"UPDATE tasks SET {', '.join(updates)} WHERE id = ?", params)
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            return self._row_to_task(row) if row else None

    # ---- Events & Lead Messages ----

    def record_event(
        self,
        role: str,
        status: str,
        message: str,
        project_id: Optional[int] = None,
        task_id: Optional[int] = None,
        file_path: Optional[str] = None,
        model_tier: Optional[str] = None,
    ) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO agent_events (
                    project_id, task_id, role, status, message, file_path, model_tier, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (project_id, task_id, role, status, message, file_path, model_tier, now),
            )
            row = conn.execute("SELECT * FROM agent_events WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def list_events(self, limit: int = 50, project_id: Optional[int] = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if project_id is not None:
                rows = conn.execute(
                    "SELECT * FROM agent_events WHERE project_id = ? ORDER BY id DESC LIMIT ?",
                    (project_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM agent_events ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
            return [dict(r) for r in rows]

    def add_lead_message(
        self, project_id: int, sender: str, content: str, task_id: Optional[int] = None, action_taken: str = ""
    ) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO lead_messages (project_id, task_id, sender, content, action_taken, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (project_id, task_id, sender, content, action_taken, now),
            )
            row = conn.execute("SELECT * FROM lead_messages WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def list_lead_messages(self, project_id: int, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM lead_messages WHERE project_id = ? ORDER BY id DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
            return [dict(r) for r in reversed(rows)]

    # ---- Project Chat History ----

    def add_chat_message(
        self,
        project_id: int,
        sender: str,
        content: str,
        role: str = "assistant",
        mode: str = "chat",
        metadata: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO chat_messages (project_id, sender, role, mode, content, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (project_id, sender, role, mode, content, json.dumps(metadata or {}), now),
            )
            row = conn.execute("SELECT * FROM chat_messages WHERE id = ?", (cur.lastrowid,)).fetchone()
            return self._row_to_chat(row)

    @staticmethod
    def _row_to_chat(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "sender": row["sender"],
            "role": row["role"],
            "mode": row["mode"],
            "content": row["content"],
            "metadata": json.loads(row["metadata_json"]),
            "created_at": row["created_at"],
        }

    def list_chat_messages(self, project_id: int, limit: int = 60) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_messages WHERE project_id = ? ORDER BY id DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
            return [self._row_to_chat(r) for r in reversed(rows)]

    def get_chat_message(self, message_id: int) -> Optional[dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM chat_messages WHERE id = ?", (message_id,)
            ).fetchone()
            return self._row_to_chat(row) if row else None

    def list_chat_messages_from(self, project_id: int, from_message_id: int) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_messages WHERE project_id = ? AND id >= ? ORDER BY id ASC",
                (project_id, from_message_id),
            ).fetchall()
            return [self._row_to_chat(r) for r in rows]

    def find_preceding_user_message(self, project_id: int, message_id: int) -> Optional[dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM chat_messages
                WHERE project_id = ? AND id <= ? AND sender = 'user'
                ORDER BY id DESC LIMIT 1
                """,
                (project_id, message_id),
            ).fetchone()
            return self._row_to_chat(row) if row else None

    def delete_chat_messages_from(self, project_id: int, from_message_id: int) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM chat_messages WHERE project_id = ? AND id >= ?",
                (project_id, from_message_id),
            )
            return int(cur.rowcount)

    def clear_project_chat(self, project_id: int) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM chat_messages WHERE project_id = ?",
                (project_id,),
            )
            return int(cur.rowcount)

    # ---- Dynamic Workflows ----

    @staticmethod
    def _row_to_workflow(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "task_id": row["task_id"],
            "chat_message_id": row["chat_message_id"],
            "title": row["title"],
            "goal": row["goal"],
            "domain": row["domain"],
            "engine": row["engine"],
            "status": row["status"],
            "stages": json.loads(row["stages_json"]),
            "git_plan": json.loads(row["git_plan_json"]),
            "github_card": json.loads(row["github_card_json"]),
            "skills_plan": json.loads(row["skills_plan_json"]),
            "options": json.loads(row["options_json"]),
            "session_id": row["session_id"],
            "total_duration_sec": row["total_duration_sec"],
            "total_tokens": row["total_tokens"],
            "summary": row["summary"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def create_workflow(
        self,
        project_id: int,
        title: str,
        goal: str,
        domain: str = "general",
        engine: str = "auto",
        stages: Optional[list[dict[str, Any]]] = None,
        git_plan: Optional[dict[str, Any]] = None,
        github_card: Optional[dict[str, Any]] = None,
        skills_plan: Optional[list[str]] = None,
        options: Optional[dict[str, Any]] = None,
        chat_message_id: Optional[int] = None,
        task_id: Optional[int] = None,
    ) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO workflows (
                    project_id, task_id, chat_message_id, title, goal, domain, engine,
                    status, stages_json, git_plan_json, github_card_json, skills_plan_json,
                    options_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'planned', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    task_id,
                    chat_message_id,
                    title,
                    goal,
                    domain,
                    engine,
                    json.dumps(stages or []),
                    json.dumps(git_plan or {}),
                    json.dumps(github_card or {}),
                    json.dumps(skills_plan or []),
                    json.dumps(options or {}),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM workflows WHERE id = ?", (cur.lastrowid,)).fetchone()
            return self._row_to_workflow(row)

    def get_workflow(self, workflow_id: int) -> Optional[dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM workflows WHERE id = ?", (workflow_id,)).fetchone()
            return self._row_to_workflow(row) if row else None

    def list_workflows(self, project_id: int, limit: int = 25) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM workflows WHERE project_id = ? ORDER BY id DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
            return [self._row_to_workflow(r) for r in rows]

    def update_workflow(self, workflow_id: int, **fields: Any) -> Optional[dict[str, Any]]:
        json_map = {
            "stages": "stages_json",
            "git_plan": "git_plan_json",
            "github_card": "github_card_json",
            "skills_plan": "skills_plan_json",
            "options": "options_json",
        }
        scalar_allowed = {
            "task_id",
            "chat_message_id",
            "title",
            "goal",
            "domain",
            "engine",
            "status",
            "session_id",
            "total_duration_sec",
            "total_tokens",
            "summary",
        }
        updates: list[str] = []
        params: list[Any] = []
        for k, v in fields.items():
            if v is None:
                continue
            if k in json_map:
                updates.append(f"{json_map[k]} = ?")
                params.append(json.dumps(v))
            elif k in scalar_allowed:
                updates.append(f"{k} = ?")
                params.append(v)
        if not updates:
            return self.get_workflow(workflow_id)
        updates.append("updated_at = ?")
        params.append(utc_now())
        params.append(workflow_id)
        with self.connect() as conn:
            conn.execute(f"UPDATE workflows SET {', '.join(updates)} WHERE id = ?", params)
            row = conn.execute("SELECT * FROM workflows WHERE id = ?", (workflow_id,)).fetchone()
            return self._row_to_workflow(row) if row else None

    def list_tasks_created_since(self, project_id: int, iso_timestamp: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE project_id = ? AND created_at >= ? ORDER BY id DESC",
                (project_id, iso_timestamp),
            ).fetchall()
            return [self._row_to_task(r) for r in rows]

    def list_workflows_from_chat_or_time(
        self, project_id: int, from_message_id: int, iso_timestamp: str
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM workflows
                WHERE project_id = ? AND (chat_message_id >= ? OR created_at >= ?)
                ORDER BY id DESC
                """,
                (project_id, from_message_id, iso_timestamp),
            ).fetchall()
            return [self._row_to_workflow(r) for r in rows]

    # ---- Surgical File Snapshots for Safe Multi-Repo Undo / Rollback ----

    def record_file_snapshot(
        self,
        project_id: int,
        task_id: int,
        repo_name: str,
        rel_path: str,
        abs_path: str,
        existed_before: bool,
        original_content: Optional[str],
    ) -> None:
        """
        Records a file's original pre-task state the FIRST time a task touches it.
        If the same task edits the same file multiple times (e.g. gate retries),
        the original pre-task snapshot is preserved untouched!
        """
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO file_snapshots (
                    project_id, task_id, repo_name, rel_path, abs_path,
                    existed_before, original_content, rolled_back, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    project_id,
                    task_id,
                    repo_name,
                    rel_path,
                    abs_path,
                    1 if existed_before else 0,
                    original_content,
                    now,
                ),
            )

    def list_task_snapshots(self, task_id: int) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM file_snapshots WHERE task_id = ? ORDER BY id ASC",
                (task_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_task_snapshots_rolled_back(self, task_id: int) -> None:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                "UPDATE file_snapshots SET rolled_back = 1, rolled_back_at = ? WHERE task_id = ?",
                (now, task_id),
            )
