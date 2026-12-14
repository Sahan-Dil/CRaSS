import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import main as app_main
from app.config import REPO_ROOT, Settings
from app.db.database import OfficeDB
from app.engine.tools import tool_run_readonly_sql
from app.router.providers import MultiProviderRouter, ProviderSpec


@pytest.fixture()
def agentic_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "phase5_office.db"
    skills_copy = tmp_path / "skills"
    skills_copy.mkdir()
    for f in (REPO_ROOT / "skills").glob("*.md"):
        (skills_copy / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")

    knowledge_dir = tmp_path / "knowledge"
    ws_root = tmp_path / "unified_workspace"
    (ws_root / "frontend" / "src" / "services").mkdir(parents=True)
    (ws_root / "backend" / "src" / "routes").mkdir(parents=True)
    (ws_root / "mobile" / "src" / "screens").mkdir(parents=True)

    (ws_root / "frontend" / "package.json").write_text(
        '{"name":"web","dependencies":{"next":"15.0.0","react":"19.0.0"}}', encoding="utf-8"
    )
    (ws_root / "frontend" / "src" / "services" / "centerService.ts").write_text(
        "export function searchCenters(list: string[], q: string) {\n"
        "  return list.filter(name => name.toLowerCase().includes(q.trim().toLowerCase()));\n"
        "}\n",
        encoding="utf-8",
    )
    (ws_root / "backend" / "package.json").write_text(
        '{"name":"api","dependencies":{"express":"5.0.0"}}', encoding="utf-8"
    )
    (ws_root / "backend" / "src" / "routes" / "v2Centers.ts").write_text(
        "// Fineract v2/centers route\nexport const route = '/v2/centers';\n",
        encoding="utf-8",
    )
    (ws_root / "mobile" / "package.json").write_text(
        '{"name":"mobile","dependencies":{"react-native":"0.77.0","expo":"52.0.0"}}', encoding="utf-8"
    )

    # Create a real local SQLite DB containing the exact double-space bug ('ALUTHPARA  NEW')
    sample_db = tmp_path / "fineract_mock.db"
    conn = sqlite3.connect(str(sample_db))
    conn.execute("CREATE TABLE m_group (id INTEGER PRIMARY KEY, name TEXT, level_id INTEGER)")
    conn.execute("INSERT INTO m_group (id, name, level_id) VALUES (101, 'ALUTHPARA  NEW', 2)")
    conn.commit()
    conn.close()

    # Put the DB URL directly in backend/.env (exactly how real repos configure their DB!)
    (ws_root / "backend" / ".env").write_text(
        f"DATABASE_URL=sqlite:///{sample_db.as_posix()}\n", encoding="utf-8"
    )

    test_db = OfficeDB(db_file)
    test_cfg = Settings(
        _env_file=None,
        database_path=str(db_file),
        projects_root=str(ws_root),
        skills_dir=str(skills_copy),
        knowledge_dir=str(knowledge_dir),
        enable_claude_code_pro=False,
        enable_google_one_pro=False,
        prefer_free_tier=True,
        nvidia_nim_api_key="nvapi-test",
    )
    test_router = MultiProviderRouter(test_db, test_cfg)
    monkeypatch.setattr(app_main, "db", test_db)
    monkeypatch.setattr(app_main, "router_instance", test_router)
    monkeypatch.setattr(app_main, "settings", test_cfg)
    return TestClient(app_main.app), test_db, test_router, ws_root, sample_db, knowledge_dir


def test_readonly_sql_blocks_writes_and_flags_double_spaces(agentic_env) -> None:
    _client, _db, _router, ws_root, _sample_db, _kdir = agentic_env

    # Destructive SQL MUST be blocked
    bad1 = tool_run_readonly_sql(ws_root, "DELETE FROM m_group")
    assert "error" in bad1
    bad2 = tool_run_readonly_sql(ws_root, "SELECT * FROM m_group; DROP TABLE m_group")
    assert "error" in bad2

    # Valid SELECT auto-discovers backend/.env DB config and flags the double-space anomaly!
    good = tool_run_readonly_sql(ws_root, "SELECT id, name FROM m_group WHERE name LIKE '%ALUTHPARA%'", repo="backend")
    assert good["repo"] == "backend"
    assert good["row_count"] == 1
    assert good["rows"][0]["name"] == "ALUTHPARA  NEW"
    assert len(good["whitespace_anomalies"]) == 1
    assert "ALUTHPARA  NEW" in good["whitespace_anomalies"][0]


def test_deep_workspace_indexer_and_default_master_project(agentic_env) -> None:
    client, test_db, _router, _ws, _sample_db, knowledge_dir = agentic_env

    # Scan & Learn Codebase indexes all 3 repos (backend, frontend, mobile) as ONE unified workspace
    idx = client.post("/api/workspace/index")
    assert idx.status_code == 200
    data = idx.json()
    assert data["repos_count"] == 3
    assert Path(data["knowledge_files"]["workspace_map"]).exists()
    assert Path(data["knowledge_files"]["modules_index"]).exists()

    # Create logical projects (Recordroom & Membership) sharing the same workspace
    r1 = client.post("/api/workspace/create-project", json={"name": "Recordroom", "description": "Physical file tracking"})
    r2 = client.post("/api/workspace/create-project", json={"name": "Membership", "description": "Member KYC & enrollment"})
    assert r1.status_code == 200
    assert r2.status_code == 200

    # Default Project stays pinned first and rolls up context across Recordroom & Membership
    ws = client.get("/api/workspace").json()
    default_proj = ws["registered_projects"][0]
    assert default_proj["is_default"] is True
    assert default_proj["name"] == "All Projects (Default)"
    summary = test_db.get_all_projects_context_summary()
    assert "Recordroom" in summary
    assert "Membership" in summary

    # Per-project root indexing works
    idx_p = client.post(f"/api/projects/{r1.json()['id']}/index")
    assert idx_p.status_code == 200
    assert idx_p.json()["repos_count"] == 3

    # Default project cannot be deleted; normal project deletes cleanly
    del_default = client.delete(f"/api/projects/{default_proj['id']}")
    assert del_default.status_code == 400
    del_ok = client.delete(f"/api/projects/{r2.json()['id']}")
    assert del_ok.status_code == 200
    assert del_ok.json()["deleted"] is True


def test_agentic_chatbot_uses_real_code_and_sql_tools(
    agentic_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _db, test_router, _ws, _sample_db, _kdir = agentic_env
    client.post("/api/workspace/index")
    default_proj = client.get("/api/workspace").json()["registered_projects"][0]

    # Simulate realistic multi-step tool loop: search_code -> read_file -> run_readonly_sql -> final_answer
    step_counter = {"n": 0}

    async def fake_invoke(spec: ProviderSpec, system_prompt: str, prompt: str, *args, **kwargs) -> dict[str, Any]:
        step_counter["n"] += 1
        n = step_counter["n"]
        if n == 1:
            content = json.dumps({"tool": "search_code", "args": {"query": "searchCenters"}})
        elif n == 2:
            content = json.dumps({"tool": "read_file", "args": {"path": "frontend/src/services/centerService.ts", "start_line": 1, "end_line": 20}})
        elif n == 3:
            content = json.dumps({"tool": "run_readonly_sql", "args": {"query": "SELECT id, name FROM m_group WHERE name LIKE '%ALUTHPARA%'"}})
        else:
            # Verify the prompt fed into step 4 ACTUALLY contains the real DB double-space anomaly!
            assert "ALUTHPARA  NEW" in prompt
            assert "whitespace_anomalies" in prompt
            content = json.dumps({
                "final_answer": "Found exact root cause: DB row id=101 stores 'ALUTHPARA  NEW' (two spaces), while frontend/src/services/centerService.ts:2 only trims outer spaces."
            })
        return {"content": content, "prompt_tokens": 150, "completion_tokens": 60}

    monkeypatch.setattr(test_router, "_invoke_provider", fake_invoke)

    res = client.post(
        f"/api/projects/{default_proj['id']}/chat",
        json={"message": "Why is ALUTHPARA NEW not showing in center search? Check code and DB.", "mode": "chat"},
    )
    assert res.status_code == 200
    body = res.json()
    assert "two spaces" in body["assistant_message"]["content"]
    assert len(body["tool_trace"]) == 3
    assert [t["tool"] for t in body["tool_trace"]] == ["search_code", "read_file", "run_readonly_sql"]


def test_real_source_context_collector_and_untracked_diff(agentic_env) -> None:
    from app.engine.pipeline import _collect_real_source_context
    from app.engine.worktree import get_worktree_diff
    import subprocess

    _client, _db, _router, ws_root, _sample_db, _kdir = agentic_env
    # Make backend a real Git repo and add a brand-new untracked file
    backend_dir = ws_root / "backend"
    subprocess.run(["git", "init", "-b", "main"], cwd=str(backend_dir), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(backend_dir), check=True)
    subprocess.run(["git", "config", "user.email", "t@crass.local"], cwd=str(backend_dir), check=True)
    subprocess.run(["git", "add", "package.json"], cwd=str(backend_dir), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(backend_dir), check=True, capture_output=True)
    (backend_dir / "src" / "new_script.ts").write_text("export const x = 42;\n", encoding="utf-8")

    # 1. Collector must automatically read real files mentioned in task text
    ctx, read_files = _collect_real_source_context(
        ws_root, "Inspect backend/src/routes/ and frontend/src/services/centerService.ts"
    )
    assert "backend/src/routes/v2Centers.ts" in read_files
    assert "frontend/src/services/centerService.ts" in read_files
    assert "/v2/centers" in ctx

    # 2. Multi-repo diff MUST include newly created untracked files!
    diff = get_worktree_diff(ws_root)
    assert "new_script.ts" in diff["diff"]
    assert "+export const x = 42;" in diff["diff"]
