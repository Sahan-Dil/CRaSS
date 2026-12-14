import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import main as app_main
from app.config import REPO_ROOT, Settings
from app.db.database import OfficeDB
from app.router.providers import MultiProviderRouter, ProviderSpec


@pytest.fixture()
def office_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "phase3_office.db"
    skills_copy = tmp_path / "skills"
    skills_copy.mkdir()
    for f in (REPO_ROOT / "skills").glob("*.md"):
        (skills_copy / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")

    ws_root = tmp_path / "workspace"
    ws_root.mkdir()

    test_db = OfficeDB(db_file)
    test_cfg = Settings(
        _env_file=None,
        database_path=str(db_file),
        projects_root=str(ws_root),
        skills_dir=str(skills_copy),
        enable_claude_code_pro=False,
        enable_google_one_pro=False,
        prefer_free_tier=True,
        nvidia_nim_api_key="nvapi-test",
        groq_api_key="gsk-test",
        deepseek_api_key="sk-ds-test",
    )
    test_router = MultiProviderRouter(test_db, test_cfg)
    monkeypatch.setattr(app_main, "db", test_db)
    monkeypatch.setattr(app_main, "router_instance", test_router)
    monkeypatch.setattr(app_main, "settings", test_cfg)
    return TestClient(app_main.app), test_db, test_router, ws_root, skills_copy


def test_no_em_dash_anywhere_in_codebase() -> None:
    """Hard project rule: em-dash character (U+2014) must never appear anywhere in CRaSS."""
    skip = {".git", ".venv", "__pycache__", ".pytest_cache", "node_modules", "dist", ".runtime", "modernize"}
    offenders: list[str] = []
    for p in REPO_ROOT.rglob("*"):
        if not p.is_file() or any(s in p.parts for s in skip):
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except Exception:
            continue
        if "\u2014" in text:
            offenders.append(str(p.relative_to(REPO_ROOT)))
    assert offenders == [], f"Em-dash found in: {offenders}"


def test_claude_code_pro_and_google_one_pro_toggles(office_env) -> None:
    client, _db, _router, _ws, _skills = office_env

    # Enable Claude Code Pro while Google One Pro is OFF
    r = client.patch(
        "/api/router/settings",
        json={"enable_claude_code_pro": True, "enable_google_one_pro": False},
    )
    assert r.status_code == 200
    assert r.json()["enable_claude_code_pro"] is True

    prov = client.get("/api/router/providers").json()
    assert prov["role_chains"]["tech_lead"][0] == "claude_code_pro"
    assert "antigravity_pro" not in prov["role_chains"]["tech_lead"]

    # Turn both OFF -> falls back cleanly to free API pool
    client.patch(
        "/api/router/settings",
        json={"enable_claude_code_pro": False, "enable_google_one_pro": False},
    )
    prov2 = client.get("/api/router/providers").json()
    assert prov2["role_chains"]["tech_lead"][0] == "nvidia_nim"


def test_workspace_multi_project_creation_and_shared_skills(office_env) -> None:
    client, _db, _router, ws_root, _skills = office_env

    sel = client.post("/api/workspace/select", json={"workspace_root": str(ws_root)})
    assert sel.status_code == 200
    assert Path(sel.json()["workspace_root"]) == ws_root.resolve()

    # Pre-populate a multi-repo folder inside workspace root (Next.js + Python sub-repos)
    multi = ws_root / "ClientPlatform"
    (multi / "web").mkdir(parents=True)
    (multi / "web" / "package.json").write_text(
        '{"name":"web","dependencies":{"next":"15.0.0","react":"19.0.0"}}', encoding="utf-8"
    )
    (multi / "ml").mkdir(parents=True)
    (multi / "ml" / "requirements.txt").write_text("fastapi\ntorch\n", encoding="utf-8")

    # Create logical projects on the SAME workspace root (never runs git init or boilerplate)
    p1 = client.post(
        "/api/workspace/create-project",
        json={"name": "Recordroom", "description": "Document archival module"},
    )
    p2 = client.post(
        "/api/workspace/create-project",
        json={"name": "Membership", "description": "Member onboarding module"},
    )
    assert p1.status_code == 200
    assert p2.status_code == 200
    assert Path(p1.json()["path"]) == ws_root.resolve()
    assert Path(p2.json()["path"]) == ws_root.resolve()
    assert not (ws_root / ".git").exists()

    ws = client.get("/api/workspace").json()
    assert len(ws["directories"]) == 1  # ClientPlatform repo folder inside root
    # Includes pinned Default Master Project + Recordroom + Membership
    assert len(ws["registered_projects"]) == 3
    assert ws["registered_projects"][0]["is_default"] is True

    # Shared skills API
    skills = client.get("/api/skills").json()
    assert any(s["name"] == "core-rules" for s in skills)
    learned = client.post(
        "/api/skills/learn",
        json={
            "title": "Zod Strict DTOs",
            "lesson": "Always parse request body with zod strict mode.",
            "project_name": "ClientPlatform",
            "stack": "nextjs-react",
        },
    )
    assert learned.status_code == 200
    lp = client.get("/api/skills/learned-patterns").json()
    assert "Zod Strict DTOs" in lp["content"]


def test_full_pipeline_no_auto_commit_handbook_and_explicit_commit(
    office_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _db, test_router, ws_root, skills_copy = office_env

    # Create an existing local Git repo (simulating user's real repo inside workspace)
    repo_dir = ws_root / "PyService"
    repo_dir.mkdir(parents=True)
    (repo_dir / "requirements.txt").write_text("fastapi\npytest\n", encoding="utf-8")
    (repo_dir / "src").mkdir()
    (repo_dir / "src" / "main.py").write_text("def ok(): return True\n", encoding="utf-8")
    subprocess.run(["git", "init", "-b", "main"], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.email", "test@crass.local"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "add", "."], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo_dir), check=True, capture_output=True)

    proj = client.post(
        "/api/projects",
        json={"path": str(repo_dir), "scaffold_docs": True},
    ).json()

    # Mock multi-agent role outputs cleanly
    async def fake_invoke(
        spec: ProviderSpec,
        system_prompt: str,
        prompt: str,
        temperature: float,
        max_tokens: int,
    ) -> dict[str, Any]:
        if "Senior Software Engineer (SSE)" in system_prompt:
            content = json.dumps(
                {
                    "summary": "Add add_numbers helper and unit test",
                    "files_to_modify": ["src/math_utils.py"],
                    "test_files": ["test_math_utils.py"],
                    "steps": ["Create src/math_utils.py", "Create test_math_utils.py"],
                }
            )
        elif "writing production-ready code" in system_prompt:
            content = json.dumps(
                {
                    "files": [
                        {
                            "path": "src/math_utils.py",
                            "content": "def add_numbers(a: int, b: int) -> int:\n    return a + b\n",
                        },
                        {
                            "path": "test_math_utils.py",
                            "content": "from src.math_utils import add_numbers\n\ndef test_add():\n    assert add_numbers(2, 3) == 5\n",
                        },
                    ],
                    "short_summary": "Added math_utils.add_numbers with unit tests",
                    "dependencies": [],
                    "migrations": [
                        {
                            "script": "20261214_add_audit.sql",
                            "tables": "audit_logs",
                            "columns": "id, action, created_at",
                            "purpose": "Track calculation audit",
                        }
                    ],
                    "permissions": [
                        {
                            "screen": "/calculator",
                            "permission_key": "calc.execute",
                            "used_for": "Run calculation endpoint",
                            "roles": "admin, analyst",
                        }
                    ],
                }
            )
        elif "QA Engineer" in system_prompt:
            content = json.dumps({"verdict": "pass", "notes": "All checks verified", "missing_tests": []})
        else:  # Tech Lead
            content = json.dumps(
                {
                    "approved": True,
                    "review_notes": "Clean implementation following repo rules.",
                    "learned_skill": {
                        "title": "Pure Helper Functions",
                        "lesson": "Keep domain math isolated in pure typed modules for fast pytest runs.",
                    },
                }
            )
        return {"content": content, "prompt_tokens": 100, "completion_tokens": 80}

    monkeypatch.setattr(test_router, "_invoke_provider", fake_invoke)

    # Create task and run full pipeline
    task = client.post(
        "/api/tasks",
        json={
            "project_id": proj["id"],
            "title": "Add calculator helper",
            "description": "Add add_numbers helper and test",
            "acceptance_criteria": "Must compile cleanly and pass tests",
        },
    ).json()

    run_res = client.post(f"/api/tasks/{task['id']}/run", json={"run_gates": True})
    assert run_res.status_code == 200
    run_data = run_res.json()
    assert run_data["committed"] is False
    assert run_data["task"]["status"] == "human_review"
    assert "src/math_utils.py" in run_data["written_files"]
    assert run_data["gates"]["passed"] is True

    # Shared CRaSS skills must have been updated automatically inside main repo skills folder
    learned_text = (skills_copy / "learned-patterns.md").read_text(encoding="utf-8")
    assert "Pure Helper Functions" in learned_text

    # CRITICAL RULE: Worktree MUST have uncommitted changes (NO auto-commit!)
    wt_path = Path(run_data["task"]["worktree_path"])
    git_status = subprocess.run(
        ["git", "status", "--short"], cwd=str(wt_path), capture_output=True, text=True, check=True
    ).stdout.strip()
    assert "src/math_utils.py" in git_status

    # Approve -> updates PROJECT_HANDBOOK.md, STILL uncommitted!
    appr = client.post(f"/api/tasks/{task['id']}/approve", json={})
    assert appr.status_code == 200
    assert appr.json()["committed"] is False
    hb_content = (wt_path / "docs" / "PROJECT_HANDBOOK.md").read_text(encoding="utf-8")
    assert "Add calculator helper" in hb_content
    assert "20261214_add_audit.sql" in hb_content
    assert "calc.execute" in hb_content

    # Explicit user commit -> NOW commits cleanly on branch
    cm = client.post(
        f"/api/tasks/{task['id']}/commit",
        json={"message": "feat: add calculator helper and update handbook"},
    )
    assert cm.status_code == 200
    assert cm.json()["branch"].startswith("crass/task-")
    git_status_after = subprocess.run(
        ["git", "status", "--short"], cwd=str(wt_path), capture_output=True, text=True, check=True
    ).stdout.strip()
    assert git_status_after == ""


def test_project_context_chatbot_modes(office_env, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _db, test_router, _ws, _skills = office_env
    proj = client.post(
        "/api/workspace/create-project",
        json={"name": "Chat Target"},
    ).json()

    async def fake_invoke(spec: ProviderSpec, *args, **kwargs) -> dict[str, Any]:
        return {
            "content": "Based on AGENTS.md and Express stack, add a Zod middleware in src/index.ts.",
            "prompt_tokens": 90,
            "completion_tokens": 40,
        }

    monkeypatch.setattr(test_router, "_invoke_provider", fake_invoke)

    # Chat mode
    c1 = client.post(
        f"/api/projects/{proj['id']}/chat",
        json={"message": "How should I validate requests here?", "mode": "chat"},
    )
    assert c1.status_code == 200
    assert "Zod" in c1.json()["assistant_message"]["content"]

    # Debug mode right inside the project chatbot
    c2 = client.post(
        f"/api/projects/{proj['id']}/chat",
        json={
            "message": "DB migration failed in live",
            "mode": "debug",
            "raw_logs": "Error: P2022 column users.role does not exist",
        },
    )
    assert c2.status_code == 200
    assert c2.json()["triage"]["detected_kind"] == "db_sync"

    # Persistent project chat history
    hist = client.get(f"/api/projects/{proj['id']}/chat").json()
    assert len(hist) == 4


def test_built_frontend_spa_served_at_root(office_env) -> None:
    client, _db, _router, _ws, _skills = office_env
    res = client.get("/")
    assert res.status_code == 200
    assert "CRaSS" in res.text
