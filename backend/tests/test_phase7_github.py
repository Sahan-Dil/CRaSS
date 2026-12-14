import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import main as app_main
from app.config import REPO_ROOT, Settings
from app.db.database import OfficeDB
from app.engine import github_ops
from app.router.providers import MultiProviderRouter, ProviderSpec


@pytest.fixture()
def git_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "phase7_git.db"
    skills_copy = tmp_path / "skills"
    skills_copy.mkdir()
    for f in (REPO_ROOT / "skills").glob("*.md"):
        (skills_copy / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")

    ws_root = tmp_path / "multi_git_ws"
    backend_repo = ws_root / "fused-backend"
    backend_repo.mkdir(parents=True)
    (backend_repo / "README.md").write_text("# fused-backend\n", encoding="utf-8")
    subprocess.run(["git", "init", "-b", "feat/center-fix"], cwd=str(backend_repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(backend_repo), check=True)
    subprocess.run(["git", "config", "user.email", "t@crass.local"], cwd=str(backend_repo), check=True)
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/Sahan-Dil/fused-backend.git"], cwd=str(backend_repo), check=True)
    subprocess.run(["git", "add", "."], cwd=str(backend_repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(backend_repo), check=True, capture_output=True)

    test_db = OfficeDB(db_file)
    test_cfg = Settings(
        _env_file=None,
        database_path=str(db_file),
        projects_root=str(ws_root),
        skills_dir=str(skills_copy),
        knowledge_dir=str(tmp_path / "knowledge"),
        enable_claude_code_pro=False,
        enable_google_one_pro=False,
        prefer_free_tier=True,
        nvidia_nim_api_key="nvapi-test",
    )
    test_router = MultiProviderRouter(test_db, test_cfg)
    monkeypatch.setattr(app_main, "db", test_db)
    monkeypatch.setattr(app_main, "router_instance", test_router)
    monkeypatch.setattr(app_main, "settings", test_cfg)
    return TestClient(app_main.app), test_db, test_router, ws_root


def test_github_repos_cards_prs_ai_review_and_merge(
    git_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _db, test_router, ws_root = git_env
    proj = client.post(
        "/api/workspace/create-project",
        json={"name": "Fused Multi-Repo", "path": str(ws_root)},
    ).json()

    # 1. Discover child Git repos inside multi-repo root
    repos_res = client.get(f"/api/projects/{proj['id']}/git/repos")
    assert repos_res.status_code == 200
    repos = repos_res.json()
    assert len(repos) == 1
    assert repos[0]["name"] == "fused-backend"
    assert repos[0]["branch"] == "feat/center-fix"
    assert repos[0]["github_repo"] == "Sahan-Dil/fused-backend"

    # Mock `gh` CLI commands cleanly (keeps tests deterministic and offline)
    gh_calls: list[list[str]] = []
    monkeypatch.setattr(github_ops, "_ensure_gh", lambda: "gh")

    def fake_run_cmd(cwd: Path, args: list[str], timeout: int = 45) -> str:
        gh_calls.append(args)
        if args[:2] == ["git", "rev-parse"]:
            return "feat/center-fix"
        if args[:2] == ["git", "push"]:
            return "pushed"
        if args[:3] == ["gh", "issue", "create"]:
            return "https://github.com/Sahan-Dil/fused-backend/issues/42"
        if args[:3] == ["gh", "issue", "list"]:
            return json.dumps([{"number": 42, "title": "Fix double space in center search", "state": "OPEN", "url": "https://github.com/Sahan-Dil/fused-backend/issues/42", "labels": [{"name": "bug"}]}])
        if args[:3] == ["gh", "pr", "create"]:
            return "https://github.com/Sahan-Dil/fused-backend/pull/15"
        if args[:3] == ["gh", "pr", "list"]:
            return json.dumps([{"number": 15, "title": "Normalize center names", "state": "OPEN", "headRefName": "feat/center-fix", "baseRefName": "main", "url": "https://github.com/Sahan-Dil/fused-backend/pull/15"}])
        if args[:3] == ["gh", "pr", "view"]:
            return json.dumps({"number": 15, "title": "Normalize center names", "body": "Collapses multiple spaces", "headRefName": "feat/center-fix", "baseRefName": "main"})
        if args[:3] == ["gh", "pr", "diff"]:
            return "diff --git a/src/center.ts b/src/center.ts\n+export const norm = (s: string) => s.trim().replace(/\\s+/g, ' ');"
        if args[:3] == ["gh", "pr", "review"]:
            return "Review posted"
        if args[:3] == ["gh", "pr", "merge"]:
            return "Merged PR #15"
        return ""

    monkeypatch.setattr(github_ops, "_run_cmd", fake_run_cmd)

    async def fake_llm(spec: ProviderSpec, *args, **kwargs) -> dict[str, Any]:
        return {
            "content": json.dumps({
                "verdict": "APPROVE",
                "summary": "Clean whitespace normalization fix with zero security issues.",
                "critical_issues": [],
                "improvements": ["Add edge-case test for tabs."],
                "checklist": {"security": True, "validations": True, "permissions": True, "tests": True, "migrations": True},
            }),
            "prompt_tokens": 180,
            "completion_tokens": 70,
        }

    monkeypatch.setattr(test_router, "_invoke_provider", fake_llm)

    # 2. Create GitHub Card / Issue
    iss = client.post(
        f"/api/projects/{proj['id']}/git/issues",
        json={
            "repo": "fused-backend",
            "title": "Fix double space in center search",
            "body": "ALUTHPARA  NEW fails search",
            "labels": ["bug"],
            "project_board": "Sprint Board",
        },
    )
    assert iss.status_code == 200
    assert iss.json()["number"] == 42

    # 3. Create PR
    pr = client.post(
        f"/api/projects/{proj['id']}/git/prs",
        json={
            "repo": "fused-backend",
            "title": "Normalize center names",
            "body": "Fixes #42",
            "base_branch": "main",
        },
    )
    assert pr.status_code == 200
    assert pr.json()["number"] == 15

    # 4. Run AI Tech Lead PR Review & Post to GitHub
    rev = client.post(
        f"/api/projects/{proj['id']}/git/prs/15/review",
        json={"repo": "fused-backend", "post_to_github": True},
    )
    assert rev.status_code == 200
    assert rev.json()["review"]["verdict"] == "APPROVE"
    assert rev.json()["posted_to_github"]["verdict"] == "APPROVE"

    # 5. Owner-confirmed PR Merge
    mg = client.post(
        f"/api/projects/{proj['id']}/git/prs/15/merge",
        json={"repo": "fused-backend", "method": "squash", "delete_branch": False},
    )
    assert mg.status_code == 200
    assert mg.json()["merged"] is True
    assert mg.json()["method"] == "squash"
