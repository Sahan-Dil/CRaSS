from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _clean_cell(val: str) -> str:
    return (val or "-").replace("\u2014", "-").replace("|", "/").replace("\n", " ").strip()


def _insert_table_row(doc: str, section_heading: str, row_md: str) -> str:
    idx = doc.find(section_heading)
    if idx == -1:
        return doc.rstrip() + f"\n\n{section_heading}\n\n{row_md}\n"

    next_section = doc.find("\n## ", idx + len(section_heading))
    section_end = next_section if next_section != -1 else len(doc)
    section_text = doc[idx:section_end].rstrip()

    # Replace placeholder italic row if present
    lines = section_text.splitlines()
    filtered = [
        ln
        for ln in lines
        if "*None yet*" not in ln and "*None documented yet*" not in ln
    ]
    filtered.append(row_md)
    updated_section = "\n".join(filtered) + "\n\n"
    return doc[:idx] + updated_section + doc[section_end:].lstrip("\n")


def update_project_handbook(
    project_path: Path,
    task_id: int,
    feature_title: str,
    short_summary: str,
    entry_files: list[str],
    dependencies: list[str] | None = None,
    migrations: list[dict[str, str]] | None = None,
    permissions: list[dict[str, str]] | None = None,
    handbook_rel: str = "docs/PROJECT_HANDBOOK.md",
) -> dict[str, Any]:
    """
    Updates the single common project handbook with ultra-short structured entries.
    Never runs git commit; leaves changes in the working tree for VS Code review.
    """
    handbook_path = project_path / handbook_rel
    handbook_path.parent.mkdir(parents=True, exist_ok=True)
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    if not handbook_path.exists():
        handbook_path.write_text(
            f"# Project Handbook - {project_path.name}\n\n"
            f"- **Last Updated:** {now_str}\n\n"
            "## 1. Features List & Dependencies\n\n"
            "| ID | Feature | Short Summary | Entry Files / Modules | Added Dependencies / Env Vars | Status |\n"
            "| :--- | :--- | :--- | :--- | :--- | :--- |\n\n"
            "## 2. Database Migrations & Schema Changes\n\n"
            "| Migration Script | New / Modified Tables | Key Columns / Indexes | Short Purpose | Task ID |\n"
            "| :--- | :--- | :--- | :--- | :--- |\n\n"
            "## 3. Screen-Wise Permissions & Access Matrix\n\n"
            "| Screen / Route | Permission Key | Used For (Action / Control) | Allowed Roles | Task ID |\n"
            "| :--- | :--- | :--- | :--- | :--- |\n",
            encoding="utf-8",
        )

    doc = handbook_path.read_text(encoding="utf-8", errors="replace").replace("\u2014", "-")

    # Update Last Updated stamp
    updated_lines = []
    for ln in doc.splitlines():
        if ln.startswith("- **Last Updated:**"):
            updated_lines.append(f"- **Last Updated:** {now_str}")
        else:
            updated_lines.append(ln)
    doc = "\n".join(updated_lines) + "\n"

    files_str = ", ".join(entry_files[:6]) if entry_files else "-"
    deps_str = ", ".join(dependencies[:6]) if dependencies else "None"
    feature_row = (
        f"| T-{task_id} | {_clean_cell(feature_title)} | {_clean_cell(short_summary)} "
        f"| {_clean_cell(files_str)} | {_clean_cell(deps_str)} | Ready |"
    )
    doc = _insert_table_row(doc, "## 1. Features List & Dependencies", feature_row)

    for mig in migrations or []:
        mig_row = (
            f"| {_clean_cell(mig.get('script', '-'))} "
            f"| {_clean_cell(mig.get('tables', '-'))} "
            f"| {_clean_cell(mig.get('columns', '-'))} "
            f"| {_clean_cell(mig.get('purpose', '-'))} "
            f"| T-{task_id} |"
        )
        doc = _insert_table_row(doc, "## 2. Database Migrations & Schema Changes", mig_row)

    for perm in permissions or []:
        perm_row = (
            f"| {_clean_cell(perm.get('screen', '-'))} "
            f"| {_clean_cell(perm.get('permission_key', '-'))} "
            f"| {_clean_cell(perm.get('used_for', '-'))} "
            f"| {_clean_cell(perm.get('roles', '-'))} "
            f"| T-{task_id} |"
        )
        doc = _insert_table_row(doc, "## 3. Screen-Wise Permissions & Access Matrix", perm_row)

    doc = doc.replace("\u2014", "-")
    handbook_path.write_text(doc, encoding="utf-8")
    return {
        "handbook_path": str(handbook_path.resolve()),
        "task_id": task_id,
        "updated_at": now_str,
    }
