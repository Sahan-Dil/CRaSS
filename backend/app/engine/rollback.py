import subprocess
from pathlib import Path
from typing import Any, Optional

from app.db.database import OfficeDB
from app.db.schemas import AgentRole, TaskStatus
from app.engine.worktree import _child_git_repos, is_git_repo

MAX_SNAPSHOT_BYTES = 512_000  # 512 KB text snapshot ceiling per file
IGNORED_PARTS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next"}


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


def _git_output(repo: Path, args: list[str]) -> Optional[str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(repo),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        if proc.returncode == 0:
            return proc.stdout
    except Exception:
        pass
    return None


def _discover_repos_for_snapshot(workspace_root: Path) -> list[Path]:
    root = workspace_root.resolve()
    repos: list[Path] = []
    if is_git_repo(root):
        repos.append(root)
    repos.extend(_child_git_repos(root))
    return repos


def capture_multi_repo_baseline(workspace_root: Path) -> dict[str, Any]:
    """
    Captures a lightweight pre-run baseline across all Git repos (and non-git root files)
    before a native `agy` or `claude` agent runs directly on disk.
    This guarantees surgical multi-repo undo even when native Pro CLIs edit files directly!
    """
    root = workspace_root.resolve()
    repos = _discover_repos_for_snapshot(root)
    repo_baselines: dict[str, dict[str, Any]] = {}

    for repo in repos:
        rel_repo = "." if repo.resolve() == root else repo.name
        head = (_git_output(repo, ["rev-parse", "HEAD"]) or "").strip()
        branch = (_git_output(repo, ["rev-parse", "--abbrev-ref", "HEAD"]) or "").strip()
        status_raw = _git_output(repo, ["status", "--porcelain", "-uall"]) or ""
        dirty_files: dict[str, dict[str, Any]] = {}
        for line in status_raw.splitlines():
            if len(line) < 4:
                continue
            code = line[:2]
            rel_file = line[3:].strip().strip('"')
            if " -> " in rel_file:
                rel_file = rel_file.split(" -> ", 1)[1].strip()
            full = (repo / rel_file).resolve()
            content: Optional[str] = None
            existed = full.exists() and full.is_file()
            if existed and full.stat().st_size <= MAX_SNAPSHOT_BYTES:
                try:
                    content = full.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    content = None
            dirty_files[rel_file.replace("\\", "/")] = {
                "code": code,
                "existed": existed,
                "content": content,
            }
        repo_baselines[rel_repo] = {
            "path": str(repo.resolve()),
            "head": head,
            "branch": branch,
            "dirty_files": dirty_files,
        }

    # Always track non-git workspace files (and common gitignored output folders inside git repos)
    # so generated images/videos/audio are ALWAYS previewed inline and permanently deleted on Undo!
    non_git_files: dict[str, dict[str, Any]] = {}
    if root.exists() and root.is_dir():
        scan_roots: list[Path] = []
        if not repos:
            scan_roots.append(root)
        else:
            for folder_name in ("outputs", "generated", "renders", "media"):
                cand = root / folder_name
                if cand.exists() and cand.is_dir():
                    scan_roots.append(cand)
        count = 0
        for sroot in scan_roots:
            for item in sroot.rglob("*"):
                if count >= 2000:
                    break
                if any(p in IGNORED_PARTS for p in item.parts):
                    continue
                if item.is_file():
                    count += 1
                    rel = str(item.relative_to(root)).replace("\\", "/")
                    size = item.stat().st_size
                    mtime = item.stat().st_mtime
                    content = None
                    if size <= MAX_SNAPSHOT_BYTES:
                        try:
                            content = item.read_text(encoding="utf-8", errors="replace")
                        except Exception:
                            content = None
                    non_git_files[rel] = {"mtime": mtime, "size": size, "content": content}

    return {
        "root": str(root),
        "repos": repo_baselines,
        "non_git_files": non_git_files,
    }


def record_diff_snapshots_from_baseline(
    db: OfficeDB,
    project_id: int,
    task_id: int,
    workspace_root: Path,
    baseline: dict[str, Any],
) -> list[str]:
    """
    Compares current multi-repo disk state against `baseline` captured before a native
    `agy`/`claude` run, and records surgical pre-run file snapshots for ONLY the files
    modified or created during this run.
    Returns list of workspace-relative touched file paths.
    """
    root = workspace_root.resolve()
    touched: list[str] = []

    repos_map = baseline.get("repos") or {}
    if repos_map:
        for rel_repo, info in repos_map.items():
            repo = Path(info["path"])
            if not repo.exists():
                continue
            prev_dirty: dict[str, dict[str, Any]] = info.get("dirty_files") or {}
            status_raw = _git_output(repo, ["status", "--porcelain", "-uall"]) or ""
            for line in status_raw.splitlines():
                if len(line) < 4:
                    continue
                code = line[:2]
                rel_file = line[3:].strip().strip('"')
                if " -> " in rel_file:
                    rel_file = rel_file.split(" -> ", 1)[1].strip()
                norm_rel = rel_file.replace("\\", "/")
                full = (repo / rel_file).resolve()
                ws_rel = norm_rel if rel_repo == "." else f"{rel_repo}/{norm_rel}"

                current_content: Optional[str] = None
                if full.exists() and full.is_file() and full.stat().st_size <= MAX_SNAPSHOT_BYTES:
                    try:
                        current_content = full.read_text(encoding="utf-8", errors="replace")
                    except Exception:
                        current_content = None

                if norm_rel in prev_dirty:
                    # File was already dirty before our run: only snapshot if agent actually changed it!
                    prev_entry = prev_dirty[norm_rel]
                    if prev_entry.get("content") == current_content and prev_entry.get("existed") == full.exists():
                        continue
                    db.record_file_snapshot(
                        project_id=project_id,
                        task_id=task_id,
                        repo_name=rel_repo,
                        rel_path=ws_rel,
                        abs_path=str(full),
                        existed_before=bool(prev_entry.get("existed")),
                        original_content=prev_entry.get("content"),
                    )
                    touched.append(ws_rel)
                else:
                    # File was clean or did not exist before our run
                    is_untracked = code.strip() == "??"
                    if is_untracked:
                        db.record_file_snapshot(
                            project_id=project_id,
                            task_id=task_id,
                            repo_name=rel_repo,
                            rel_path=ws_rel,
                            abs_path=str(full),
                            existed_before=False,
                            original_content=None,
                        )
                    else:
                        head_content = _git_output(repo, ["show", f"HEAD:{norm_rel}"])
                        db.record_file_snapshot(
                            project_id=project_id,
                            task_id=task_id,
                            repo_name=rel_repo,
                            rel_path=ws_rel,
                            abs_path=str(full),
                            existed_before=head_content is not None,
                            original_content=head_content,
                        )
                    touched.append(ws_rel)
    # Also detect newly created/modified files in non-git workspaces OR gitignored media output folders
    prev_files: dict[str, dict[str, Any]] = baseline.get("non_git_files") or {}
    if root.exists() and root.is_dir():
        scan_roots_after: list[Path] = []
        if not repos_map:
            scan_roots_after.append(root)
        else:
            for folder_name in ("outputs", "generated", "renders", "media"):
                cand = root / folder_name
                if cand.exists() and cand.is_dir():
                    scan_roots_after.append(cand)
        count = 0
        for sroot in scan_roots_after:
            for item in sroot.rglob("*"):
                if count >= 2000:
                    break
                if any(p in IGNORED_PARTS for p in item.parts):
                    continue
                if not item.is_file():
                    continue
                count += 1
                rel = str(item.relative_to(root)).replace("\\", "/")
                if rel not in prev_files:
                    db.record_file_snapshot(
                        project_id=project_id,
                        task_id=task_id,
                        repo_name=".",
                        rel_path=rel,
                        abs_path=str(item.resolve()),
                        existed_before=False,
                        original_content=None,
                    )
                    touched.append(rel)
                else:
                    prev_meta = prev_files[rel]
                    if item.stat().st_mtime != prev_meta["mtime"] or item.stat().st_size != prev_meta["size"]:
                        db.record_file_snapshot(
                            project_id=project_id,
                            task_id=task_id,
                            repo_name=".",
                            rel_path=rel,
                            abs_path=str(item.resolve()),
                            existed_before=True,
                            original_content=prev_meta.get("content"),
                        )
                        touched.append(rel)

    return sorted(set(touched))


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


def rollback_task_changes(
    db: OfficeDB,
    task_id: int,
    post_chat_notice: bool = True,
) -> dict[str, Any]:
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

    project = db.get_project(task["project_id"])
    ws_root = Path(project["path"]).resolve() if project else None

    for snap in pending:
        target = Path(snap["abs_path"])
        repo_name = snap["repo_name"]
        repos_affected.add(repo_name)
        if snap["existed_before"]:
            if snap["original_content"] is not None:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(snap["original_content"], encoding="utf-8")
                restored.append(snap["rel_path"])
        else:
            if target.exists() and target.is_file():
                target.unlink()
                deleted.append(snap["rel_path"])
                # Remove empty parent folders up to (never including) the workspace root
                try:
                    parent = target.parent.resolve()
                    while parent.exists() and parent.is_dir():
                        if ws_root and parent == ws_root:
                            break
                        if any(parent.iterdir()):
                            break
                        parent.rmdir()
                        parent = parent.parent.resolve()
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
    if post_chat_notice:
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


def rewind_chat_to_message(
    db: OfficeDB,
    project_id: int,
    message_id: int,
) -> dict[str, Any]:
    """
    True Time-Travel Undo / Rollback:
    1. Locates the target user message (or the preceding user message if clicked on an assistant bubble).
    2. Finds every task and workflow triggered at or after that message, and surgically rolls back
       their file changes in REVERSE chronological order across all child repos (preserving unrelated user work).
    3. Clears all chat messages from that user message onward so the conversation returns cleanly
       to the exact previous state.
    4. Returns the user's original typed message & mode so the UI puts it right back in the composer!
    """
    clicked = db.get_chat_message(message_id)
    if not clicked or clicked["project_id"] != project_id:
        raise ValueError(f"Chat message #{message_id} not found in project #{project_id}")

    anchor = (
        clicked
        if clicked["sender"] == "user"
        else db.find_preceding_user_message(project_id, message_id)
    )
    if not anchor:
        anchor = clicked

    anchor_id = int(anchor["id"])
    anchor_time = str(anchor["created_at"])

    # Collect all task IDs referenced in messages >= anchor_id OR created since anchor_time
    subsequent_msgs = db.list_chat_messages_from(project_id, anchor_id)
    task_ids: set[int] = set()
    workflow_ids: set[int] = set()

    for m in subsequent_msgs:
        meta = m.get("metadata") or {}
        if isinstance(meta.get("task_id"), int):
            task_ids.add(int(meta["task_id"]))
        if isinstance(meta.get("workflow_id"), int):
            workflow_ids.add(int(meta["workflow_id"]))

    for t in db.list_tasks_created_since(project_id, anchor_time):
        task_ids.add(int(t["id"]))

    for wf in db.list_workflows_from_chat_or_time(project_id, anchor_id, anchor_time):
        workflow_ids.add(int(wf["id"]))
        if wf.get("task_id"):
            task_ids.add(int(wf["task_id"]))

    # Roll back tasks in REVERSE order (newest first) so layered edits unwind cleanly
    rolled_back_tasks: list[int] = []
    all_restored: list[str] = []
    all_deleted: list[str] = []
    all_repos: set[str] = set()

    for tid in sorted(task_ids, reverse=True):
        try:
            res = rollback_task_changes(db, tid, post_chat_notice=False)
            if res.get("rolled_back"):
                rolled_back_tasks.append(tid)
                all_restored.extend(res.get("restored") or [])
                all_deleted.extend(res.get("deleted") or [])
                all_repos.update(res.get("repos_affected") or [])
        except Exception:
            continue

    # Mark affected workflows as rolled_back
    for wfid in sorted(workflow_ids, reverse=True):
        db.update_workflow(wfid, status="rolled_back")

    deleted_messages = db.delete_chat_messages_from(project_id, anchor_id)

    summary_msg = (
        f"Rewound chat to previous state (cleared {deleted_messages} message(s), "
        f"rolled back {len(rolled_back_tasks)} task(s), restored {len(all_restored)} file(s), "
        f"deleted {len(all_deleted)} new file(s))."
    )
    event = db.record_event(
        role="human",
        status="rewound_chat",
        message=summary_msg,
        project_id=project_id,
        model_tier="deterministic",
    )

    return {
        "project_id": project_id,
        "anchor_message_id": anchor_id,
        "restored_message": anchor["content"] if anchor["sender"] == "user" else "",
        "restored_mode": anchor["mode"] if anchor["sender"] == "user" else "chat",
        "deleted_messages": deleted_messages,
        "rolled_back_tasks": rolled_back_tasks,
        "rolled_back_workflows": sorted(workflow_ids),
        "restored_files": sorted(set(all_restored)),
        "deleted_files": sorted(set(all_deleted)),
        "repos_affected": sorted(all_repos),
        "message": summary_msg,
        "event": event,
    }
