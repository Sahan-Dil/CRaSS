import re
from typing import Any, Optional

from app.db.schemas import AgentRole
from app.router.providers import MultiProviderRouter

ANSI_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

NOISE_PATTERNS = (
    "node:internal/",
    "node_modules/.pnpm/",
    "node_modules/next/dist/compiled/",
    "node_modules/react-dom/cjs/",
    "at process.processTicksAndRejections",
    "webpack-internal:///(rsc)/./node_modules/",
)

ERROR_RE = re.compile(
    r"(error|exception|fatal|unhandled|traceback|typeerror|referenceerror|syntaxerror|"
    r"ts\d{4}:|econnrefused|enoent|http\s+5\d\d|failed|panic|assert)",
    re.IGNORECASE,
)

DB_SYNC_RE = re.compile(
    r"(p1001|p2021|p2022|p3006|p3009|p3018|prisma|typeorm|queryfailederror|drizzle|"
    r"alembic|relation\s+\".*\"\s+does\s+not\s+exist|column\s+\".*\"\s+does\s+not\s+exist|"
    r"unknown column|migration|schema\s+drift|target database is not up to date|"
    r"duplicate key value|foreign key constraint)",
    re.IGNORECASE,
)

FILE_REF_RE = re.compile(
    r"((?:[A-Za-z]:\\|/)?(?:[\w.\-]+[/\\])+[\w.\-]+\.(?:ts|tsx|js|jsx|mjs|cjs|py|prisma|sql|json)(?::\d+(?::\d+)?)?)"
)


def deterministic_compress_log(raw_log: str, max_output_lines: int = 60) -> dict[str, Any]:
    """
    Zero-token deterministic log compressor.
    Strips ANSI codes, filters framework noise, collapses duplicate lines,
    and highlights error lines, DB-sync signals, and suspected project files.
    """
    cleaned = ANSI_RE.sub("", raw_log or "")
    raw_lines = [line.rstrip() for line in cleaned.splitlines()]
    original_line_count = len(raw_lines)
    original_chars = len(cleaned)

    filtered: list[str] = []
    for line in raw_lines:
        stripped = line.strip()
        if not stripped:
            continue
        if any(noise in stripped for noise in NOISE_PATTERNS):
            continue
        filtered.append(stripped)

    # Deduplicate consecutive identical lines
    deduped: list[str] = []
    for line in filtered:
        if deduped and deduped[-1][0] == line:
            deduped[-1] = (line, deduped[-1][1] + 1)
        else:
            deduped.append((line, 1))

    formatted_lines = [
        f"{txt}  (x{cnt})" if cnt > 1 else txt for txt, cnt in deduped
    ]

    error_lines: list[str] = []
    db_sync_signals: list[str] = []
    suspected_files: list[str] = []

    for line in formatted_lines:
        if ERROR_RE.search(line) and len(error_lines) < 25:
            error_lines.append(line)
        if DB_SYNC_RE.search(line) and len(db_sync_signals) < 20:
            db_sync_signals.append(line)
        for match in FILE_REF_RE.findall(line):
            if "node_modules" not in match and match not in suspected_files and len(suspected_files) < 15:
                suspected_files.append(match)

    # Keep error lines + surrounding tail lines up to max_output_lines
    selected: list[str] = []
    for line in error_lines:
        if line not in selected:
            selected.append(line)
    for line in formatted_lines[-25:]:
        if line not in selected and len(selected) < max_output_lines:
            selected.append(line)
    if not selected:
        selected = formatted_lines[:max_output_lines]

    compressed_text = "\n".join(selected[:max_output_lines])
    compressed_chars = len(compressed_text)
    reduction_pct = (
        round((1.0 - (compressed_chars / original_chars)) * 100.0, 1)
        if original_chars > 0
        else 0.0
    )

    return {
        "original_lines": original_line_count,
        "compressed_lines": len(selected[:max_output_lines]),
        "original_chars": original_chars,
        "compressed_chars": compressed_chars,
        "reduction_pct": max(0.0, reduction_pct),
        "error_signals": error_lines,
        "db_sync_signals": db_sync_signals,
        "suspected_files": suspected_files,
        "compressed_text": compressed_text,
    }


async def compress_log(
    raw_log: str,
    router: Optional[MultiProviderRouter] = None,
    use_llm: bool = True,
    project_id: Optional[int] = None,
    task_id: Optional[int] = None,
    require_private: bool = False,
) -> dict[str, Any]:
    """Runs zero-token deterministic compression first, then optional Tier-1 free LLM summary."""
    result = deterministic_compress_log(raw_log)
    result["llm_summary"] = None
    result["llm_provider"] = None

    if use_llm and router is not None and result["compressed_text"]:
        rt = router.get_runtime_settings()
        if rt.get("compress_logs_with_tier1", True):
            try:
                resp = await router.complete(
                    role=AgentRole.DOCUMENTER,
                    system_prompt=(
                        "You are a senior incident log analyst. Summarize the error log in at most "
                        "5 short bullet points: Root Cause, Affected Files/Endpoints, DB/Migration Signal "
                        "(if any), and Immediate Fix Hint. Be ultra-concise."
                    ),
                    prompt=result["compressed_text"],
                    temperature=0.0,
                    max_tokens=400,
                    project_id=project_id,
                    task_id=task_id,
                    require_private=require_private,
                )
                result["llm_summary"] = resp["content"]
                result["llm_provider"] = resp["provider"]
            except Exception:
                # Deterministic compression already succeeded; never fail because Tier-1 LLM is offline.
                pass

    return result
