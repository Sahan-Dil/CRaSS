import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main as app_main
from app.db.database import OfficeDB


def _init_sample_git_repo(repo_dir: Path, stack: str = "nextjs") -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    if stack == "nextjs":
        (repo_dir / "package.json").write_text(
            json.dumps(
                {
                    "name": "sample-next-app",
                    "scripts": {
                        "lint": "next lint",
                        "typecheck": "tsc --noEmit",
                        "build": "next build",
                    },
                    "dependencies": {"next": "15.0.0", "react": "19.0.0", "zod": "3.23.0"},
                    "devDependencies": {"typescript": "5.6.0", "eslint": "9.0.0"},
                }
            ),
            encoding="utf-8",
        )
        (repo_dir / "src").mkdir()
        (repo_dir / "src" / "index.ts").write_text("export const ok = true;\n", encoding="utf-8")
    elif stack == "python":
        (repo_dir / "requirements.txt").write_text("fastapi\npytest\ntorch\n", encoding="utf-8")
        (repo_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")

    subprocess.run(["git", "init", "-b", "main"], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@crass.local"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.name", "CRaSS Test"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "add", "."], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo_dir), check=True, capture_output=True)


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_office.db"
    monkeypatch.setattr(app_main, "db", OfficeDB(db_file))
    return TestClient(app_main.app)


def test_health_and_system_status(client: TestClient) -> None:
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["phase"] >= 1

    s = client.get("/api/system/status")
    assert s.status_code == 200
    assert s.json()["tools"]["git"] is True


def test_project_onboarding_task_persistence_and_worktree(client: TestClient, tmp_path: Path) -> None:
    sample_repo = tmp_path / "my-next-app"
    _init_sample_git_repo(sample_repo, stack="nextjs")

    # Register & scaffold AGENTS.md + PROJECT_HANDBOOK.md
    res = client.post(
        "/api/projects",
        json={"path": str(sample_repo), "scaffold_docs": True},
    )
    assert res.status_code == 200
    project = res.json()
    assert project["primary_stack"] == "nextjs-react"
    assert "Next.js" in project["detected_tools"]
    assert project["vscode_uri"].startswith("vscode://file/")
    assert (sample_repo / "AGENTS.md").exists()
    assert (sample_repo / "docs" / "PROJECT_HANDBOOK.md").exists()

    # Create task with isolated git worktree
    task_res = client.post(
        "/api/tasks",
        json={
            "project_id": project["id"],
            "title": "Add User Roles Matrix Screen",
            "description": "Implement screen-wise permission management.",
            "create_worktree": True,
        },
    )
    assert task_res.status_code == 200
    task = task_res.json()
    assert task["worktree_path"] is not None
    assert Path(task["worktree_path"]).exists()
    assert task["branch_name"].startswith("crass/task-")

    # Edit inside isolated worktree and verify diff works without touching main
    wt_file = Path(task["worktree_path"]) / "src" / "index.ts"
    wt_file.write_text("export const ok = true;\nexport const role = 'admin';\n", encoding="utf-8")
    diff_res = client.get(f"/api/tasks/{task['id']}/diff")
    assert diff_res.status_code == 200
    assert "role = 'admin'" in diff_res.json()["diff"]
    assert "role" not in (sample_repo / "src" / "index.ts").read_text(encoding="utf-8")

    # Simulate Tech Lead feedback -> task transitions to changes_requested
    fb = client.post(
        f"/api/projects/{project['id']}/lead-feedback",
        json={"task_id": task["id"], "content": "Add Zod validation to role payload"},
    )
    assert fb.status_code == 200
    updated_task = client.get(f"/api/tasks/{task['id']}").json()
    assert updated_task["status"] == "changes_requested"
    assert updated_task["assigned_role"] == "tech_lead"

    # Simulate restart by re-opening SQLite file directly and confirming zero lost tasks
    reopened = OfficeDB(app_main.get_db().db_path)
    persisted = reopened.get_task(task["id"])
    assert persisted is not None
    assert persisted["title"] == "Add User Roles Matrix Screen"
    assert persisted["status"] == "changes_requested"

    # Cleanup worktree cleanly
    rm = client.delete(f"/api/tasks/{task['id']}/worktree")
    assert rm.status_code == 200
    assert not Path(task["worktree_path"]).exists()
