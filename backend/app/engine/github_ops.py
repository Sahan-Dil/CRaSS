import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional

from app.config import Settings
from app.db.database import OfficeDB
from app.db.schemas import AgentRole
from app.engine.pipeline import _extract_json
from app.engine.skills import load_context_skills
from app.engine.worktree import _child_git_repos, is_git_repo
from app.router.providers import MultiProviderRouter

GITHUB_SLUG_RE = re.compile(r"github\.com[:/]([^/]+/[^/.]+?)(?:\.git)?$", re.IGNORECASE)


class GitHubOpsError(RuntimeError):
    """Raised when a Git or GitHub CLI operation fails."""


def _run_cmd(cwd: Path, args: list[str], timeout: int = 45) -> str:
    proc = subprocess.run(
        args,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "unknown error").strip()
        raise GitHubOpsError(f"{' '.join(args[:3])} failed: {err[:400]}")
    return (proc.stdout or "").strip()


def _ensure_gh() -> str:
    gh = shutil.which("gh")
    if not gh:
        raise GitHubOpsError("GitHub CLI ('gh') is not installed or not on PATH.")
    return gh


def _parse_github_slug(remote_url: str) -> str:
    m = GITHUB_SLUG_RE.search(remote_url or "")
    return m.group(1) if m else ""


def list_project_git_repos(project_path: Path) -> list[dict[str, Any]]:
    """Lists all Git repos inside a project root (works for both single-repo and multi-repo roots)."""
    root = project_path.resolve()
    candidates: list[Path] = []
    if is_git_repo(root):
        candidates.append(root)
    candidates.extend(_child_git_repos(root))

    repos: list[dict[str, Any]] = []
    seen: set[str] = set()
    for repo in candidates:
        key = str(repo.resolve()).lower()
        if key in seen:
            continue
        seen.add(key)
        rel_name = "." if repo.resolve() == root else repo.name
        branch = ""
        dirty_count = 0
        remote_url = ""
        try:
            branch = _run_cmd(repo, ["git", "rev-parse", "--abbrev-ref", "HEAD"])
        except Exception:
            branch = "unknown"
        try:
            st = _run_cmd(repo, ["git", "status", "--short"])
            dirty_count = len([ln for ln in st.splitlines() if ln.strip()])
        except Exception:
            dirty_count = 0
        try:
            remote_url = _run_cmd(repo, ["git", "remote", "get-url", "origin"])
        except Exception:
            remote_url = ""

        repos.append(
            {
                "name": rel_name,
                "path": str(repo.resolve()),
                "branch": branch,
                "dirty_files": dirty_count,
                "remote_url": remote_url,
                "github_repo": _parse_github_slug(remote_url),
            }
        )
    return repos


def resolve_repo_path(project_path: Path, repo_name: str = "") -> Path:
    repos = list_project_git_repos(project_path)
    if not repos:
        raise GitHubOpsError(f"No Git repositories found inside {project_path}")
    wanted = (repo_name or "").strip()
    if not wanted:
        return Path(repos[0]["path"])
    for r in repos:
        if r["name"].lower() == wanted.lower():
            return Path(r["path"])
    for r in repos:
        if wanted.lower() in r["name"].lower():
            return Path(r["path"])
    raise GitHubOpsError(f"Git repo '{wanted}' not found. Available: {[r['name'] for r in repos]}")


# ------------------------------------------------------------------------------
# GitHub Issues & Project Cards
# ------------------------------------------------------------------------------


def list_github_issues(repo_path: Path, state: str = "open", limit: int = 25) -> list[dict[str, Any]]:
    gh = _ensure_gh()
    out = _run_cmd(
        repo_path,
        [
            gh,
            "issue",
            "list",
            "--state",
            state,
            "--limit",
            str(limit),
            "--json",
            "number,title,state,labels,assignees,url,createdAt",
        ],
    )
    return json.loads(out) if out else []


def create_github_issue(
    repo_path: Path,
    title: str,
    body: str = "",
    labels: list[str] | None = None,
    project_board: str = "",
) -> dict[str, Any]:
    """Creates a GitHub Issue (and optionally links it to a GitHub Project board card)."""
    gh = _ensure_gh()
    clean_title = title.replace("\u2014", "-").strip()
    clean_body = body.replace("\u2014", "-").strip()
    args = [gh, "issue", "create", "--title", clean_title, "--body", clean_body or clean_title]
    for lbl in labels or []:
        if lbl.strip():
            args.extend(["--label", lbl.strip()])
    if project_board and project_board.strip():
        args.extend(["--project", project_board.strip()])

    url = _run_cmd(repo_path, args)
    num_match = re.search(r"/issues/(\d+)", url)
    return {
        "number": int(num_match.group(1)) if num_match else None,
        "title": clean_title,
        "url": url.strip(),
        "project_board": project_board.strip() or None,
    }


# ------------------------------------------------------------------------------
# Pull Requests: List, Create, Diff, AI Tech Lead Review, Post Review, Merge
# ------------------------------------------------------------------------------


def list_github_prs(repo_path: Path, state: str = "open", limit: int = 25) -> list[dict[str, Any]]:
    gh = _ensure_gh()
    out = _run_cmd(
        repo_path,
        [
            gh,
            "pr",
            "list",
            "--state",
            state,
            "--limit",
            str(limit),
            "--json",
            "number,title,state,headRefName,baseRefName,author,url,isDraft,mergeable,createdAt",
        ],
    )
    return json.loads(out) if out else []


def get_github_pr_diff(repo_path: Path, pr_number: int) -> dict[str, Any]:
    gh = _ensure_gh()
    meta_raw = _run_cmd(
        repo_path,
        [
            gh,
            "pr",
            "view",
            str(pr_number),
            "--json",
            "number,title,body,state,headRefName,baseRefName,author,url,files,additions,deletions",
        ],
    )
    meta = json.loads(meta_raw) if meta_raw else {}
    diff_text = _run_cmd(repo_path, [gh, "pr", "diff", str(pr_number)], timeout=60)
    return {
        "meta": meta,
        "diff": diff_text[:30000],
        "truncated": len(diff_text) > 30000,
    }


def create_github_pr(
    repo_path: Path,
    title: str,
    body: str = "",
    base_branch: str = "",
    draft: bool = False,
    push_branch_first: bool = True,
) -> dict[str, Any]:
    """Explicit owner-triggered PR creation from the repo's current branch."""
    gh = _ensure_gh()
    clean_title = title.replace("\u2014", "-").strip()
    clean_body = body.replace("\u2014", "-").strip()
    head_branch = _run_cmd(repo_path, ["git", "rev-parse", "--abbrev-ref", "HEAD"])
    if head_branch in ("main", "master") and (not base_branch or base_branch == head_branch):
        raise GitHubOpsError(
            f"Current branch is '{head_branch}'. Checkout a feature branch before creating a PR."
        )

    if push_branch_first:
        _run_cmd(repo_path, ["git", "push", "-u", "origin", head_branch], timeout=60)

    args = [gh, "pr", "create", "--title", clean_title, "--body", clean_body or clean_title]
    if base_branch.strip():
        args.extend(["--base", base_branch.strip()])
    if draft:
        args.append("--draft")

    url = _run_cmd(repo_path, args, timeout=60)
    num_match = re.search(r"/pull/(\d+)", url)
    return {
        "number": int(num_match.group(1)) if num_match else None,
        "title": clean_title,
        "head_branch": head_branch,
        "base_branch": base_branch.strip() or "default",
        "url": url.strip(),
        "draft": draft,
    }


def post_github_pr_review(
    repo_path: Path,
    pr_number: int,
    verdict: str,
    body: str,
) -> dict[str, Any]:
    """Explicitly posts a review comment / approval / change-request on a GitHub PR."""
    gh = _ensure_gh()
    clean_body = body.replace("\u2014", "-").strip()
    flag = "--comment"
    v_up = (verdict or "COMMENT").upper()
    if v_up == "APPROVE":
        flag = "--approve"
    elif v_up == "REQUEST_CHANGES":
        flag = "--request-changes"
    out = _run_cmd(repo_path, [gh, "pr", "review", str(pr_number), flag, "--body", clean_body])
    return {"pr_number": pr_number, "verdict": v_up, "output": out}


def merge_github_pr(
    repo_path: Path,
    pr_number: int,
    method: str = "squash",
    delete_branch: bool = False,
) -> dict[str, Any]:
    """Explicit owner-triggered PR merge via GitHub CLI."""
    gh = _ensure_gh()
    method_flag = {"squash": "--squash", "merge": "--merge", "rebase": "--rebase"}.get(
        (method or "squash").lower(), "--squash"
    )
    args = [gh, "pr", "merge", str(pr_number), method_flag]
    if delete_branch:
        args.append("--delete-branch")
    out = _run_cmd(repo_path, args, timeout=60)
    return {
        "merged": True,
        "pr_number": pr_number,
        "method": method_flag.lstrip("-"),
        "delete_branch": delete_branch,
        "output": out,
    }


async def review_github_pr_with_tech_lead(
    db: OfficeDB,
    router: MultiProviderRouter,
    cfg: Settings,
    project_id: int,
    repo_path: Path,
    pr_number: int,
    post_to_github: bool = False,
    require_private: bool = False,
) -> dict[str, Any]:
    """Fetches real PR diff from GitHub and runs a strict AI Tech Lead review."""
    project = db.get_project(project_id)
    if not project:
        raise ValueError(f"Project {project_id} not found")

    pr_data = get_github_pr_diff(repo_path, pr_number)
    meta = pr_data["meta"]
    agents_md = (
        (repo_path / "AGENTS.md").read_text(encoding="utf-8", errors="replace")[:2500]
        if (repo_path / "AGENTS.md").exists()
        else ""
    )
    skills_txt = load_context_skills(cfg.resolved_skills_dir(), project["primary_stack"])

    resp = await router.complete(
        role=AgentRole.TECH_LEAD,
        system_prompt=(
            "You are a Principal Tech Lead conducting a strict Pull Request code review. "
            "Check for: real bugs, security/auth/permission gaps, missing input validations, "
            "DB migration/sync hazards, lint/type issues, and missing tests. "
            "Never use em-dash characters. Return ONLY valid JSON:\n"
            '{"verdict": "APPROVE"|"REQUEST_CHANGES"|"COMMENT", '
            '"summary": "short executive summary", '
            '"critical_issues": ["..."], '
            '"improvements": ["..."], '
            '"checklist": {"security": true, "validations": true, "permissions": true, "tests": true, "migrations": true}}'
        ),
        prompt=(
            f"Repository: {repo_path.name}\n"
            f"PR #{pr_number}: {meta.get('title', '')}\n"
            f"Branch: {meta.get('headRefName', '')} -> {meta.get('baseRefName', '')}\n"
            f"Description:\n{str(meta.get('body') or '')[:1500]}\n\n"
            f"Repo AGENTS.md:\n{agents_md}\n\n"
            f"Shared CRaSS Skills:\n{skills_txt}\n\n"
            f"REAL PR DIFF:\n{pr_data['diff'][:18000]}"
        ),
        temperature=0.1,
        max_tokens=1600,
        project_id=project_id,
        require_private=require_private,
    )
    review = _extract_json(resp["content"]) or {
        "verdict": "COMMENT",
        "summary": resp["content"].replace("\u2014", "-")[:1000],
        "critical_issues": [],
        "improvements": [],
        "checklist": {},
    }

    markdown_body = _format_review_markdown(pr_number, review)
    posted = None
    if post_to_github:
        posted = post_github_pr_review(
            repo_path=repo_path,
            pr_number=pr_number,
            verdict=str(review.get("verdict") or "COMMENT"),
            body=markdown_body,
        )

    event = db.record_event(
        role="tech_lead",
        status="pr_reviewed",
        message=f"Reviewed PR #{pr_number} ({repo_path.name}): {review.get('verdict', 'COMMENT')}",
        project_id=project_id,
        model_tier=resp["tier"],
    )

    return {
        "pr_number": pr_number,
        "repo": repo_path.name,
        "pr_meta": meta,
        "review": review,
        "review_markdown": markdown_body,
        "posted_to_github": posted,
        "provider": resp["provider"],
        "cost_usd": resp["cost_usd"],
        "event": event,
    }


def _format_review_markdown(pr_number: int, review: dict[str, Any]) -> str:
    verdict = str(review.get("verdict") or "COMMENT").upper()
    summary = str(review.get("summary") or "").replace("\u2014", "-")
    critical = review.get("critical_issues") or []
    improvements = review.get("improvements") or []
    lines = [
        f"## CRaSS Tech Lead Review - PR #{pr_number} ({verdict})",
        "",
        summary,
    ]
    if critical:
        lines.append("\n### Critical Issues")
        for item in critical:
            lines.append(f"- {str(item).replace(chr(0x2014), '-')}")
    if improvements:
        lines.append("\n### Suggested Improvements")
        for item in improvements:
            lines.append(f"- {str(item).replace(chr(0x2014), '-')}")
    return "\n".join(lines).strip()


# ------------------------------------------------------------------------------
# Branching, Live Issue Status/Time Updates, and Test-Branch Deployment
# ------------------------------------------------------------------------------


def sanitize_branch_name(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9/_-]+", "-", (name or "").strip()).strip("-/")
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    return cleaned[:72] or "feat/crass-task"


def checkout_or_create_branch(
    repo_path: Path,
    branch_name: str,
    base_branch: str = "",
) -> dict[str, Any]:
    """
    Safely switches to an existing branch or creates a new branch from the current HEAD
    (or specified base_branch if clean). Never discards uncommitted work.
    """
    safe_branch = sanitize_branch_name(branch_name)
    current = _run_cmd(repo_path, ["git", "rev-parse", "--abbrev-ref", "HEAD"])
    if current == safe_branch:
        return {"branch": safe_branch, "created": False, "previous_branch": current}

    # Check if local branch already exists
    exists = True
    try:
        _run_cmd(repo_path, ["git", "show-ref", "--verify", f"refs/heads/{safe_branch}"])
    except GitHubOpsError:
        exists = False

    if exists:
        _run_cmd(repo_path, ["git", "checkout", safe_branch])
        return {"branch": safe_branch, "created": False, "previous_branch": current}

    if base_branch.strip() and base_branch.strip() != current:
        # Only branch from explicit base_branch if ref exists
        try:
            _run_cmd(repo_path, ["git", "rev-parse", "--verify", base_branch.strip()])
            _run_cmd(repo_path, ["git", "checkout", "-b", safe_branch, base_branch.strip()])
            return {"branch": safe_branch, "created": True, "previous_branch": current}
        except GitHubOpsError:
            pass

    _run_cmd(repo_path, ["git", "checkout", "-b", safe_branch])
    return {"branch": safe_branch, "created": True, "previous_branch": current}


def comment_github_issue(repo_path: Path, issue_number: int, body: str) -> dict[str, Any]:
    """Posts a live progress / time-tracking comment on an existing GitHub issue/card."""
    gh = _ensure_gh()
    clean_body = body.replace("\u2014", "-").strip()
    out = _run_cmd(repo_path, [gh, "issue", "comment", str(issue_number), "--body", clean_body])
    return {"issue_number": issue_number, "commented": True, "output": out}


def deploy_to_test_branch(
    repo_path: Path,
    feature_branch: str,
    test_branch: str = "test",
    push: bool = False,
) -> dict[str, Any]:
    """
    Merges the committed feature_branch into `test_branch` (creating `test_branch` if missing),
    optionally pushes `test_branch` to origin, and returns back to `feature_branch`.
    Refuses if working tree has uncommitted changes to prevent accidental data loss.
    """
    status = _run_cmd(repo_path, ["git", "status", "--porcelain"])
    if status.strip():
        raise GitHubOpsError(
            "Working tree has uncommitted changes. Commit your reviewed changes before deploying to the test branch."
        )

    src_branch = feature_branch.strip() or _run_cmd(repo_path, ["git", "rev-parse", "--abbrev-ref", "HEAD"])
    target_branch = sanitize_branch_name(test_branch or "test")

    # Ensure target test branch exists
    has_target = True
    try:
        _run_cmd(repo_path, ["git", "show-ref", "--verify", f"refs/heads/{target_branch}"])
    except GitHubOpsError:
        has_target = False

    if has_target:
        _run_cmd(repo_path, ["git", "checkout", target_branch])
    else:
        _run_cmd(repo_path, ["git", "checkout", "-b", target_branch])

    try:
        merge_out = _run_cmd(
            repo_path,
            ["git", "merge", "--no-ff", src_branch, "-m", f"deploy({target_branch}): merge {src_branch}"],
            timeout=60,
        )
        pushed = False
        if push:
            _run_cmd(repo_path, ["git", "push", "-u", "origin", target_branch], timeout=60)
            pushed = True
    finally:
        # Always return cleanly to the developer's feature branch
        try:
            _run_cmd(repo_path, ["git", "checkout", src_branch])
        except Exception:
            pass

    return {
        "deployed": True,
        "source_branch": src_branch,
        "test_branch": target_branch,
        "pushed": pushed,
        "output": merge_out[:400],
    }
