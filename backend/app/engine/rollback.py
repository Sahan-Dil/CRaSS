from pathlib import Path
from typing import Any

from app.db.database import OfficeDB
from app.db.schemas import AgentRole, TaskStatus


def _detect_repo_label(workspace_root: Path, target_file: Path) -> str:
    root = workspace_root.resolve()
    try:
        rel = target_file.resolve().relative_to(root)
    except ValueError:
        return "."
    parts = rel.parts
    if len(parts) > 1 and (root / parts[0]).is_dir():
        return parts[0]
    return "."


def snapshot_before_write(
    db: OfficeDB,
    project_id: int,
    task_id: int,
    workspace_root: Path,
    rel_path: str,
) -> None:
    """
    Captures exact pre-edit state of a file before CRaSS creates or modifies it.
    Preserves any existing user uncommitted work so rollback restores byte-for-byte.
    """
    root = workspace_root.resolve()
    cleaned = rel_path.strip().lstrip("/\\")
    if not cleaned or ".." in Path(cleaned).parts:
        return
    target = (root / cleaned).resolve()
    if not str(target).lower().startswith(str(root).lower()):
        return

    existed = target.exists() and target.is_file()
    original_content = (
        target.read_text(encoding="utf-8", errors="replace") if existed else None
    )
    repo_label = _detect_repo_label(root, target)
    db.record_file_snapshot(
        project_id=project_id,
        task_id=task_id,
        repo_name=repo_label,
        rel_path=cleaned.replace("\\", "/"),
        abs_path=str(target),
        existed_before=existed,
        original_content=original_content,
    )


def rollback_task_changes(db: OfficeDB, task_id: int) -> dict[str, Any]:
    """
    Surgically undoes ONLY the files created or modified by `task_id` across all
    touched child repos inside a multi-repo workspace.
    - Existing files modified by the task -> restored to exact pre-task content.
    - Brand-new files created by the task -> deleted safely.
    - Untouched files / user's own uncommitted edits elsewhere -> 100% untouched!
    """
    task = db.get_task(task_id)
    if not task:
        raise ValueError(f"Task #{task_id} not found")

    snapshots = db.list_task_snapshots(task_id)
    if not snapshots:
        return {
            "task_id": task_id,
            "rolled_back": False,
            "already_rolled_back": False,
            "message": "No file snapshots recorded for this task.",
            "restored": [],
            "deleted": [],
            "repos_affected": [],
        }

    pending = [s for s in snapshots if not s["rolled_back"]]
    if not pending:
        return {
            "task_id": task_id,
            "rolled_back": False,
            "already_rolled_back": True,
            "message": f"Task #{task_id} was already rolled back.",
            "restored": [],
            "deleted": [],
            "repos_affected": sorted({s["repo_name"] for s in snapshots}),
        }

    restored: list[str] = []
    deleted: list[str] = []
    repos_affected: set[str] = set()

    for snap in pending:
        target = Path(snap["abs_path"])
        repo_name = snap["repo_name"]
        repos_affected.add(repo_name)
        if snap["existed_before"]:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(snap["original_content"] or "", encoding="utf-8")
            restored.append(snap["rel_path"])
        else:
            if target.exists() and target.is_file():
                target.unlink()
                deleted.append(snap["rel_path"])
                # Remove empty parent folder ONLY if it became empty inside the repo
                try:
                    parent = target.parent
                    if parent.exists() and parent.is_dir() and not any(parent.iterdir()):
                        parent.rmdir()
                except Exception:
                    pass

    db.mark_task_snapshots_rolled_back(task_id)
    cp = dict(task.get("last_checkpoint") or {})
    cp["rolled_back"] = True
    cp["rollback_summary"] = {
        "restored": restored,
        "deleted": deleted,
        "repos_affected": sorted(repos_affected),
    }
    db.update_task(
        task_id,
        status=TaskStatus.BACKLOG,
        assigned_role=AgentRole.HUMAN,
        last_checkpoint=cp,
    )

    summary_msg = (
        f"Rolled back Task #{task_id} across {sorted(repos_affected)}: "
        f"restored {len(restored)} file(s), deleted {len(deleted)} new file(s)."
    )
    event = db.record_event(
        role="human",
        status="rolled_back",
        message=summary_msg,
        project_id=task["project_id"],
        task_id=task_id,
        model_tier="deterministic",
    )
    db.add_chat_message(
        project_id=task["project_id"],
        sender="assistant",
        role="tech_lead",
        mode="chat",
        content=(
            f"Undo / Rollback Complete for Task #{task_id}\n"
            f"Repos touched: {', '.join(sorted(repos_affected)) or '.'}\n"
            f"Restored existing files: {', '.join(restored) or 'none'}\n"
            f"Deleted new files: {', '.join(deleted) or 'none'}\n"
            "All other uncommitted work in your workspace was left untouched."
        ),
        metadata={"rolled_back_task_id": task_id},
    )

    return {
        "task_id": task_id,
        "rolled_back": True,
        "already_rolled_back": False,
        "message": summary_msg,
        "restored": restored,
        "deleted": deleted,
        "repos_affected": sorted(repos_affected),
        "event": event,
    }
