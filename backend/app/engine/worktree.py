import re
import subprocess
from pathlib import Path
from typing import Any


class WorktreeError(RuntimeError):
    """Raised when a Git worktree operation fails."""


def _run_git(repo_path: Path, args: list[str]) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo_path),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise WorktreeError(
            f"git {' '.join(args)} failed (code {proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"
        )
    return proc.stdout.strip()


def is_git_repo(repo_path: Path) -> bool:
    try:
        out = _run_git(repo_path, ["rev-parse", "--is-inside-work-tree"])
        return out.lower() == "true"
    except WorktreeError:
        return False


def detect_default_branch(repo_path: Path) -> str:
    if not is_git_repo(repo_path):
        return "main"
    try:
        ref = _run_git(repo_path, ["symbolic-ref", "--short", "HEAD"])
        if ref:
            return ref
    except WorktreeError:
        pass
    for candidate in ("main", "master", "develop"):
        try:
            _run_git(repo_path, ["rev-parse", "--verify", candidate])
            return candidate
        except WorktreeError:
            continue
    return "main"


def slugify(text: str, max_len: int = 36) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return (slug or "task")[:max_len].strip("-")


def create_task_worktree(
    repo_path: Path,
    task_id: int,
    title: str,
    base_branch: str | None = None,
) -> dict[str, str]:
    """Creates an isolated Git worktree for a task under <repo>/.crass-worktrees/."""
    if not is_git_repo(repo_path):
        raise WorktreeError(f"Path is not a Git repository: {repo_path}")

    base = base_branch or detect_default_branch(repo_path)
    slug = slugify(title)
    branch_name = f"crass/task-{task_id}-{slug}"
    worktrees_root = repo_path / ".crass-worktrees"
    worktrees_root.mkdir(parents=True, exist_ok=True)

    # Keep .crass-worktrees ignored locally via .git/info/exclude so repo stays clean
    exclude_file = repo_path / ".git" / "info" / "exclude"
    if exclude_file.exists():
        existing = exclude_file.read_text(encoding="utf-8", errors="replace")
        if ".crass-worktrees/" not in existing:
            with exclude_file.open("a", encoding="utf-8") as f:
                f.write("\n.crass-worktrees/\n")

    wt_path = worktrees_root / f"task-{task_id}-{slug}"
    if wt_path.exists():
        return {"branch_name": branch_name, "worktree_path": str(wt_path.resolve())}

    # Check if branch already exists
    branch_exists = True
    try:
        _run_git(repo_path, ["rev-parse", "--verify", branch_name])
    except WorktreeError:
        branch_exists = False

    if branch_exists:
        _run_git(repo_path, ["worktree", "add", str(wt_path), branch_name])
    else:
        _run_git(repo_path, ["worktree", "add", "-b", branch_name, str(wt_path), base])

    return {"branch_name": branch_name, "worktree_path": str(wt_path.resolve())}


def get_worktree_diff(worktree_path: Path) -> dict[str, Any]:
    if not worktree_path.exists():
        raise WorktreeError(f"Worktree does not exist: {worktree_path}")
    status = _run_git(worktree_path, ["status", "--short"])
    diff_stat = _run_git(worktree_path, ["diff", "--stat"])
    diff_text = _run_git(worktree_path, ["diff"])
    return {
        "status": status,
        "diff_stat": diff_stat,
        "diff": diff_text[:50000],
    }


def remove_task_worktree(repo_path: Path, worktree_path: Path, force: bool = True) -> None:
    if not worktree_path.exists():
        return
    args = ["worktree", "remove"]
    if force:
        args.append("--force")
    args.append(str(worktree_path))
    _run_git(repo_path, args)


def commit_worktree_changes(worktree_path: Path, message: str) -> dict[str, str]:
    """
    Explicitly stages and commits changes inside a task worktree.
    CRITICAL RULE: Must ONLY be called when the user explicitly requests a commit.
    """
    if not worktree_path.exists():
        raise WorktreeError(f"Worktree does not exist: {worktree_path}")
    clean_msg = message.replace("\u2014", "-").strip()
    if not clean_msg:
        raise WorktreeError("Commit message cannot be empty.")

    status = _run_git(worktree_path, ["status", "--short"])
    if not status:
        raise WorktreeError("No uncommitted changes to commit in this branch.")

    _run_git(worktree_path, ["add", "-A"])
    _run_git(worktree_path, ["commit", "-m", clean_msg])
    commit_hash = _run_git(worktree_path, ["rev-parse", "--short", "HEAD"])
    branch = _run_git(worktree_path, ["rev-parse", "--abbrev-ref", "HEAD"])
    return {
        "branch": branch,
        "commit_hash": commit_hash,
        "message": clean_msg,
    }
