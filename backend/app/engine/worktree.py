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
    """
    Returns True ONLY if `repo_path` itself is a Git repository root (or Git worktree root,
    which has a `.git` file). Never climbs up into a parent Git repository like CRaSS!
    """
    try:
        resolved = repo_path.resolve()
        if not resolved.exists() or not resolved.is_dir():
            return False
        return (resolved / ".git").exists()
    except Exception:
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


def _child_git_repos(root: Path) -> list[Path]:
    repos: list[Path] = []
    if not root.exists() or not root.is_dir():
        return repos
    for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if child.is_dir() and not child.name.startswith(".") and is_git_repo(child):
            repos.append(child)
    return repos


def _render_untracked_diffs(repo: Path, status_text: str, prefix: str = "") -> str:
    """Renders newly created untracked (??) files as unified + diffs so UI Diff viewer shows them."""
    chunks: list[str] = []
    for line in status_text.splitlines():
        if not line.startswith("?? "):
            continue
        rel = line[3:].strip().strip('"')
        fp = repo / rel
        if not fp.exists() or not fp.is_file():
            continue
        if fp.name.startswith(".env") and fp.name != ".env.example":
            continue
        try:
            if fp.stat().st_size > 20_000:
                continue
            content = fp.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        display_rel = f"{prefix}{rel}"
        added = "\n".join(f"+{ln}" for ln in content.splitlines())
        chunks.append(f"diff --git a/{display_rel} b/{display_rel}\nnew file\n--- /dev/null\n+++ b/{display_rel}\n{added}")
    return "\n\n".join(chunks)


def get_worktree_diff(worktree_path: Path) -> dict[str, Any]:
    if not worktree_path.exists():
        raise WorktreeError(f"Worktree does not exist: {worktree_path}")

    if is_git_repo(worktree_path):
        status = _run_git(worktree_path, ["status", "--short", "-uall"])
        diff_stat = _run_git(worktree_path, ["diff", "--stat"])
        diff_text = _run_git(worktree_path, ["diff"])
        untracked = _render_untracked_diffs(worktree_path, status)
        combined = "\n\n".join(p for p in (diff_text, untracked) if p)
        return {
            "status": status,
            "diff_stat": diff_stat,
            "diff": combined[:50000],
        }

    # Multi-repo workspace root: aggregate tracked AND untracked diffs across all child Git repos
    statuses: list[str] = []
    stats: list[str] = []
    diffs: list[str] = []
    for repo in _child_git_repos(worktree_path):
        st = _run_git(repo, ["status", "--short", "-uall"])
        if not st:
            continue
        statuses.append(f"[{repo.name}]\n{st}")
        ds = _run_git(repo, ["diff", "--stat"])
        if ds:
            stats.append(f"[{repo.name}]\n{ds}")
        df = _run_git(repo, ["diff"])
        ut = _render_untracked_diffs(repo, st, prefix=f"{repo.name}/")
        part = "\n\n".join(p for p in (df, ut) if p)
        if part:
            diffs.append(f"=== {repo.name} ===\n{part}")

    return {
        "status": "\n".join(statuses),
        "diff_stat": "\n".join(stats),
        "diff": "\n\n".join(diffs)[:50000],
    }


def remove_task_worktree(repo_path: Path, worktree_path: Path, force: bool = True) -> None:
    if not worktree_path.exists() or worktree_path.resolve() == repo_path.resolve():
        return
    args = ["worktree", "remove"]
    if force:
        args.append("--force")
    args.append(str(worktree_path))
    _run_git(repo_path, args)


def commit_worktree_changes(worktree_path: Path, message: str) -> dict[str, str]:
    """
    Explicitly stages and commits changes inside a task worktree or dirty child repos
    of a multi-repo workspace root.
    CRITICAL RULE: Must ONLY be called when the user explicitly requests a commit.
    """
    if not worktree_path.exists():
        raise WorktreeError(f"Worktree does not exist: {worktree_path}")
    clean_msg = message.replace("\u2014", "-").strip()
    if not clean_msg:
        raise WorktreeError("Commit message cannot be empty.")

    if is_git_repo(worktree_path):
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

    # Multi-repo workspace root: commit dirty child repos
    committed_repos: list[str] = []
    for repo in _child_git_repos(worktree_path):
        st = _run_git(repo, ["status", "--short"])
        if not st:
            continue
        _run_git(repo, ["add", "-A"])
        _run_git(repo, ["commit", "-m", clean_msg])
        h = _run_git(repo, ["rev-parse", "--short", "HEAD"])
        br = _run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"])
        committed_repos.append(f"{repo.name}@{br}:{h}")

    if not committed_repos:
        raise WorktreeError("No uncommitted changes found in any child repo.")

    return {
        "branch": ", ".join(committed_repos),
        "commit_hash": committed_repos[0].split(":")[-1],
        "message": clean_msg,
    }
