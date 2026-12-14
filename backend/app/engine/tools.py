import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote, urlparse

SKIP_DIRS = {
    ".git",
    "node_modules",
    ".next",
    "dist",
    "build",
    "target",
    "out",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".crass-worktrees",
    ".expo",
    ".gradle",
    "coverage",
    ".idea",
}

TEXT_EXTS = {
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".json", ".py", ".java", ".kt",
    ".sql", ".prisma", ".graphql", ".gql", ".md", ".txt", ".yml", ".yaml",
    ".properties", ".xml", ".env.example", ".html", ".css", ".scss", ".sh", ".ps1",
}

FORBIDDEN_SQL_RE = re.compile(
    r"\b(insert|update|delete|drop|alter|truncate|create|replace|grant|revoke|merge|call|exec|execute|into\s+outfile|load_file)\b",
    re.IGNORECASE,
)

ALLOWED_SQL_START_RE = re.compile(
    r"^\s*(select|show|describe|desc|explain|pragma\s+table_info|pragma\s+table_list)\b",
    re.IGNORECASE,
)


def _resolve_inside_workspace(workspace_root: Path, rel_path: str = "") -> Path:
    root = workspace_root.resolve()
    cleaned = (rel_path or "").strip().lstrip("/\\")
    target = (root / cleaned).resolve() if cleaned else root
    if not str(target).lower().startswith(str(root).lower()):
        raise ValueError(f"Access denied outside workspace root: {rel_path}")
    return target


def tool_list_files(
    workspace_root: Path,
    subpath: str = "",
    max_depth: int = 2,
    max_entries: int = 80,
) -> dict[str, Any]:
    target = _resolve_inside_workspace(workspace_root, subpath)
    if not target.exists():
        return {"error": f"Path not found: {subpath}"}
    if target.is_file():
        return {"files": [str(target.relative_to(workspace_root.resolve())).replace("\\", "/")]}

    entries: list[str] = []
    root_res = workspace_root.resolve()

    def walk(curr: Path, depth: int) -> None:
        if depth > max_depth or len(entries) >= max_entries:
            return
        try:
            children = sorted(curr.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except Exception:
            return
        for child in children:
            if len(entries) >= max_entries:
                break
            if child.name in SKIP_DIRS:
                continue
            rel = str(child.relative_to(root_res)).replace("\\", "/")
            if child.is_dir():
                entries.append(f"{rel}/")
                walk(child, depth + 1)
            else:
                entries.append(rel)

    walk(target, 1)
    return {"root": subpath or ".", "count": len(entries), "entries": entries}


def tool_search_code(
    workspace_root: Path,
    query: str,
    subpath: str = "",
    max_results: int = 25,
) -> dict[str, Any]:
    """Fast, pure-Python case-insensitive code search across all repos in the workspace."""
    if not query or not query.strip():
        return {"error": "Search query cannot be empty."}
    target = _resolve_inside_workspace(workspace_root, subpath)
    if not target.exists():
        return {"error": f"Path not found: {subpath}"}

    root_res = workspace_root.resolve()
    try:
        pattern = re.compile(query, re.IGNORECASE)
    except re.error:
        pattern = re.compile(re.escape(query), re.IGNORECASE)

    matches: list[dict[str, Any]] = []
    scanned_files = 0

    for dirpath, dirnames, filenames in os.walk(target):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fname in filenames:
            fpath = Path(dirpath) / fname
            ext = fpath.suffix.lower()
            if ext not in TEXT_EXTS and fname not in ("Dockerfile", "Makefile", ".env.example"):
                continue
            try:
                if fpath.stat().st_size > 512_000:
                    continue
                scanned_files += 1
                lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
            except Exception:
                continue
            for idx, line in enumerate(lines, start=1):
                if pattern.search(line):
                    rel = str(fpath.relative_to(root_res)).replace("\\", "/")
                    matches.append(
                        {"file": rel, "line": idx, "snippet": line.strip()[:220]}
                    )
                    if len(matches) >= max_results:
                        return {
                            "query": query,
                            "scanned_files": scanned_files,
                            "truncated": True,
                            "matches": matches,
                        }

    return {
        "query": query,
        "scanned_files": scanned_files,
        "truncated": False,
        "matches": matches,
    }


def tool_read_file(
    workspace_root: Path,
    path: str,
    start_line: int = 1,
    end_line: int = 140,
) -> dict[str, Any]:
    """Reads bounded lines from a file inside the workspace root (blocks .env secret files)."""
    target = _resolve_inside_workspace(workspace_root, path)
    if target.name.startswith(".env") and target.name != ".env.example":
        return {"error": "Reading .env secret files directly is blocked for security."}
    if not target.exists() or not target.is_file():
        return {"error": f"File not found: {path}"}

    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    total = len(lines)
    s = max(1, int(start_line))
    e = min(total, max(s, int(end_line)))
    # Cap window to 220 lines per read to protect context budget
    if e - s > 220:
        e = s + 220
    numbered = "\n".join(f"{i}: {lines[i - 1]}" for i in range(s, e + 1))
    return {
        "path": str(target.relative_to(workspace_root.resolve())).replace("\\", "/"),
        "start_line": s,
        "end_line": e,
        "total_lines": total,
        "content": numbered,
    }


def validate_readonly_sql(sql: str) -> None:
    cleaned = (sql or "").strip().rstrip(";").strip()
    if not cleaned:
        raise ValueError("SQL query is empty.")
    if ";" in cleaned:
        raise ValueError("Multiple stacked SQL statements are blocked.")
    if not ALLOWED_SQL_START_RE.match(cleaned):
        raise ValueError("Only read-only SELECT / SHOW / DESCRIBE / EXPLAIN queries are allowed.")
    if FORBIDDEN_SQL_RE.search(cleaned):
        raise ValueError("Write/DDL SQL keywords are strictly blocked in read-only mode.")


def tool_run_readonly_sql(
    db_url: str,
    query: str,
    max_rows: int = 30,
) -> dict[str, Any]:
    """
    Executes strictly read-only SQL against a configured SQLite or MySQL/MariaDB database.
    Preserves exact string representations (using repr-like markers for double spaces)
    so subtle whitespace bugs like 'ALUTHPARA  NEW' are immediately visible!
    """
    if not db_url or not db_url.strip():
        return {
            "error": (
                "No read-only database URL configured yet. Set it in Sidebar -> Read-Only DB URL "
                "(e.g. mysql://user:pass@localhost:3306/fineract_default or sqlite:///path/to.db)."
            )
        }
    try:
        validate_readonly_sql(query)
    except ValueError as exc:
        return {"error": str(exc)}

    url = db_url.strip()
    sql = query.strip().rstrip(";")

    # 1. SQLite support
    if url.startswith("sqlite:///") or url.endswith(".db") or url.endswith(".sqlite"):
        raw_path = url.replace("sqlite:///", "", 1) if url.startswith("sqlite:///") else url
        db_file = Path(raw_path)
        if not db_file.exists():
            return {"error": f"SQLite file not found: {db_file}"}
        conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            cur = conn.execute(sql)
            cols = [d[0] for d in (cur.description or [])]
            rows = cur.fetchmany(max_rows)
            formatted = [dict(r) for r in rows]
        finally:
            conn.close()
        return _format_sql_result(sql, cols, formatted)

    # 2. MySQL / MariaDB support (e.g. Fineract / NestJS / Prisma MySQL)
    if url.startswith("mysql://") or url.startswith("mariadb://") or url.startswith("mysql+pymysql://"):
        import pymysql  # type: ignore

        norm = url.replace("mysql+pymysql://", "mysql://").replace("mariadb://", "mysql://")
        parsed = urlparse(norm)
        conn = pymysql.connect(
            host=parsed.hostname or "localhost",
            port=parsed.port or 3306,
            user=unquote(parsed.username or "root"),
            password=unquote(parsed.password or ""),
            database=(parsed.path or "").lstrip("/"),
            connect_timeout=8,
            read_timeout=15,
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=True,
        )
        try:
            with conn.cursor() as cur:
                # Enforce session read-only safety at DB level too
                try:
                    cur.execute("SET SESSION TRANSACTION READ ONLY")
                except Exception:
                    pass
                cur.execute(sql)
                rows = list(cur.fetchmany(max_rows))
                cols = [d[0] for d in (cur.description or [])]
        finally:
            conn.close()
        return _format_sql_result(sql, cols, rows)

    return {"error": f"Unsupported DB URL scheme. Supported: mysql://, mariadb://, sqlite:///"}


def _format_sql_result(sql: str, cols: list[str], rows: list[dict[str, Any]]) -> dict[str, Any]:
    whitespace_notes: list[str] = []
    safe_rows: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        clean_row: dict[str, Any] = {}
        for k, v in row.items():
            if isinstance(v, str):
                clean_row[k] = v
                if "  " in v or v != v.strip():
                    whitespace_notes.append(
                        f"Row {idx} column '{k}' has unusual whitespace: {repr(v)} (len={len(v)})"
                    )
            else:
                clean_row[k] = str(v) if v is not None and not isinstance(v, (int, float, bool)) else v
        safe_rows.append(clean_row)
    return {
        "query": sql,
        "columns": cols,
        "row_count": len(safe_rows),
        "rows": safe_rows,
        "whitespace_anomalies": whitespace_notes,
    }
