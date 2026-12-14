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


def _parse_kv_file(fp: Path) -> dict[str, str]:
    kv: dict[str, str] = {}
    if not fp.exists() or not fp.is_file():
        return kv
    for line in fp.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        kv[k.strip()] = v.strip().strip('"').strip("'")
    return kv


def _extract_db_url_from_kv(kv: dict[str, str], base_dir: Path) -> Optional[str]:
    for key in ("DATABASE_URL", "DB_URL", "MYSQL_URL", "SQLITE_URL"):
        val = kv.get(key, "").strip()
        if val.startswith(("mysql://", "mariadb://", "mysql+pymysql://", "sqlite:///")):
            return val
        if val.startswith("file:"):
            rel = val.replace("file:", "", 1).lstrip("./")
            return f"sqlite:///{(base_dir / rel).resolve()}"

    # JDBC URL (e.g. Fineract / Spring Boot application.properties)
    for key in ("spring.datasource.url", "FINERACT_DEFAULT_TENANTDB_URL", "JDBC_URL"):
        jdbc = kv.get(key, "").strip()
        if jdbc.startswith("jdbc:mysql://") or jdbc.startswith("jdbc:mariadb://"):
            body = jdbc.split("://", 1)[1].split("?", 1)[0]
            user = kv.get("spring.datasource.username") or kv.get("DB_USER") or kv.get("MYSQL_USER") or "root"
            pwd = kv.get("spring.datasource.password") or kv.get("DB_PASSWORD") or kv.get("MYSQL_PASSWORD") or ""
            return f"mysql://{user}:{pwd}@{body}"

    # Split host/port/user/password/name vars (Node / Nest / Fineract .env)
    host = kv.get("DB_HOST") or kv.get("MYSQL_HOST") or kv.get("FINERACT_DEFAULT_TENANTDB_HOSTNAME")
    name = kv.get("DB_NAME") or kv.get("DB_DATABASE") or kv.get("MYSQL_DATABASE") or kv.get("FINERACT_DEFAULT_TENANTDB_NAME")
    if host and name:
        port = kv.get("DB_PORT") or kv.get("MYSQL_PORT") or kv.get("FINERACT_DEFAULT_TENANTDB_PORT") or "3306"
        user = kv.get("DB_USER") or kv.get("DB_USERNAME") or kv.get("MYSQL_USER") or kv.get("FINERACT_DEFAULT_TENANTDB_UID") or "root"
        pwd = kv.get("DB_PASSWORD") or kv.get("DB_PASS") or kv.get("MYSQL_PASSWORD") or kv.get("FINERACT_DEFAULT_TENANTDB_PWD") or ""
        return f"mysql://{user}:{pwd}@{host}:{port}/{name}"

    return None


def discover_repo_db_urls(workspace_root: Path) -> dict[str, str]:
    """
    Locally discovers DB connection URLs from repo .env / application.properties files
    inside the workspace root. Used ONLY inside local Python for read-only queries;
    credentials are NEVER returned to the LLM or UI.
    """
    found: dict[str, str] = {}
    root = workspace_root.resolve()
    candidates = [root]
    try:
        candidates.extend(
            sorted(
                [p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name not in SKIP_DIRS],
                key=lambda p: p.name.lower(),
            )
        )
    except Exception:
        pass

    env_rel_paths = (
        ".env",
        ".env.local",
        ".env.development",
        "src/main/resources/application.properties",
        "src/main/resources/application-local.properties",
        "fineract-provider/src/main/resources/application.properties",
    )
    for repo_dir in candidates:
        label = "." if repo_dir == root else repo_dir.name
        merged: dict[str, str] = {}
        for rel in env_rel_paths:
            merged.update(_parse_kv_file(repo_dir / rel))
        url = _extract_db_url_from_kv(merged, repo_dir)
        if url:
            found[label] = url
    return found


def tool_run_readonly_sql(
    workspace_root: Path,
    query: str,
    repo: str = "",
    max_rows: int = 30,
) -> dict[str, Any]:
    """
    Executes strictly read-only SQL by auto-discovering the repo's local .env / properties DB config.
    Never exposes credentials and automatically flags double-space / trailing-space anomalies.
    """
    try:
        validate_readonly_sql(query)
    except ValueError as exc:
        return {"error": str(exc)}

    discovered = discover_repo_db_urls(workspace_root)
    if not discovered:
        return {
            "error": (
                "No MySQL/MariaDB/SQLite DB config was auto-detected in workspace .env or application.properties files."
            )
        }

    chosen_repo = repo.strip()
    if chosen_repo and chosen_repo in discovered:
        db_url = discovered[chosen_repo]
    elif chosen_repo:
        # Case-insensitive partial match on repo folder name
        matched = next((k for k in discovered if chosen_repo.lower() in k.lower()), None)
        if matched:
            chosen_repo = matched
            db_url = discovered[matched]
        else:
            return {
                "error": f"No DB config found for repo '{chosen_repo}'. Available repos with DB config: {list(discovered.keys())}"
            }
    else:
        chosen_repo = next(iter(discovered.keys()))
        db_url = discovered[chosen_repo]

    url = db_url.strip()
    sql = query.strip().rstrip(";")

    # 1. SQLite support
    if url.startswith("sqlite:///") or url.endswith(".db") or url.endswith(".sqlite"):
        raw_path = url.replace("sqlite:///", "", 1) if url.startswith("sqlite:///") else url
        db_file = Path(raw_path)
        if not db_file.exists():
            return {"error": f"SQLite file not found for repo '{chosen_repo}'."}
        conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            cur = conn.execute(sql)
            cols = [d[0] for d in (cur.description or [])]
            rows = cur.fetchmany(max_rows)
            formatted = [dict(r) for r in rows]
        finally:
            conn.close()
        res = _format_sql_result(sql, cols, formatted)
        res["repo"] = chosen_repo
        return res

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
                try:
                    cur.execute("SET SESSION TRANSACTION READ ONLY")
                except Exception:
                    pass
                cur.execute(sql)
                rows = list(cur.fetchmany(max_rows))
                cols = [d[0] for d in (cur.description or [])]
        finally:
            conn.close()
        res = _format_sql_result(sql, cols, rows)
        res["repo"] = chosen_repo
        return res

    return {"error": f"Unsupported DB scheme in repo '{chosen_repo}'. Supported: mysql://, mariadb://, sqlite:///"}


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
