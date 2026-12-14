import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import main as app_main
from app.config import REPO_ROOT, Settings
from app.db.database import OfficeDB
from app.engine.tools import (
    tool_edit_file,
    tool_read_logs,
    tool_run_command,
    tool_write_file,
)
from app.router.providers import MultiProviderRouter, ProviderSpec


@pytest.fixture()
def exec_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "phase6_office.db"
    skills_copy = tmp_path / "skills"
    skills_copy.mkdir()
    for f in (REPO_ROOT / "skills").glob("*.md"):
        (skills_copy / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")

    ws_root = tmp_path / "real_workspace"
    (ws_root / "backend" / "logs").mkdir(parents=True)
    (ws_root / "backend" / "scripts").mkdir(parents=True)
    (ws_root / "backend" / "tests").mkdir(parents=True)
    (ws_root / "backend" / "requirements.txt").write_text("pytest\n", encoding="utf-8")
    (ws_root / "backend" / "logs" / "app-error.log").write_text(
        "INFO booting server\n"
        "Error: P2022 column centers.name has double space mismatch at backend/src/centers.py:19\n"
        "TypeError: Cannot normalize empty center name\n",
        encoding="utf-8",
    )

    sample_db = tmp_path / "live_centers.db"
    conn = sqlite3.connect(str(sample_db))
    conn.execute("CREATE TABLE centers (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO centers (id, name) VALUES (1, 'ALUTHPARA  NEW')")
    conn.commit()
    conn.close()
    (ws_root / "backend" / ".env").write_text(
        f"DATABASE_URL=sqlite:///{sample_db.as_posix()}\n", encoding="utf-8"
    )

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


def test_real_log_reader_surgical_editor_and_command_safety(exec_env) -> None:
    _client, _db, _router, ws_root = exec_env

    # 1. Discover & read real .log files
    discovered = tool_read_logs(ws_root)
    assert any("app-error.log" in x["path"] for x in discovered["discovered_logs"])

    log_out = tool_read_logs(ws_root, path="backend/logs/app-error.log")
    assert len(log_out["db_sync_signals"]) >= 1
    assert "backend/src/centers.py:19" in log_out["suspected_files"]

    # 2. Write & surgically edit a real script (and block .env edits)
    blocked_env = tool_write_file(ws_root, "backend/.env", "HACKED=1")
    assert "error" in blocked_env

    w = tool_write_file(ws_root, "backend/scripts/normalize.py", "def norm(s: str) -> str:\n    return s.strip()\n")
    assert w["written"] is True

    e = tool_edit_file(
        ws_root,
        "backend/scripts/normalize.py",
        "return s.strip()",
        "return ' '.join(s.split())",
    )
    assert e["edited"] is True
    assert "' '.join(s.split())" in (ws_root / "backend" / "scripts" / "normalize.py").read_text(encoding="utf-8")

    # 3. Safe command runner executes real script AND blocks git commit/push
    blocked_git = tool_run_command(ws_root, "git commit -m 'sneaky'")
    assert "error" in blocked_git
    blocked_push = tool_run_command(ws_root, "git push origin main")
    assert "error" in blocked_push

    py_exe = f'"{sys.executable}"'
    real_run = tool_run_command(
        ws_root,
        f"{py_exe} -c \"from scripts.normalize import norm; print(norm('ALUTHPARA  NEW'))\"",
        cwd_subpath="backend",
    )
    assert real_run["passed"] is True
    assert "ALUTHPARA NEW" in real_run["output"]


def test_multi_step_se_tool_loop_writes_runs_script_and_reworks_on_lead_feedback(
    exec_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _db, test_router, ws_root = exec_env
    proj = client.post(
        "/api/workspace/create-project",
        json={"name": "Centers Live", "path": str(ws_root)},
    ).json()

    task = client.post(
        "/api/tasks",
        json={
            "project_id": proj["id"],
            "title": "Normalize center search and add verification script",
            "description": "Read backend/logs/app-error.log, check DB, write script and pytest, and run them.",
        },
    ).json()

    se_step = {"n": 0}
    py_exe = f'"{sys.executable}"'

    async def fake_invoke(
        spec: ProviderSpec,
        system_prompt: str,
        prompt: str,
        temperature: float,
        max_tokens: int,
    ) -> dict[str, Any]:
        if "Principal Senior Software Engineer (SSE)" in system_prompt:
            content = json.dumps(
                {
                    "summary": "Check logs & DB, write center normalizer script + unit test, and run it.",
                    "files_to_modify": ["backend/scripts/center_norm.py", "backend/tests/test_center_norm.py"],
                    "steps": ["Inspect log and DB", "Write script and test", "Run script"],
                }
            )
        elif "executing REAL work" in system_prompt:
            se_step["n"] += 1
            n = se_step["n"]
            if "OWNER FEEDBACK TO FIX" in prompt:
                # Rework phase triggered by owner feedback: surgical edit to also uppercase
                if n == 100 or "Rework Done" not in prompt:
                    se_step["n"] = 101
                    content = json.dumps(
                        {
                            "tool": "edit_file",
                            "args": {
                                "path": "backend/scripts/center_norm.py",
                                "target_text": "return ' '.join(name.split())",
                                "replacement_text": "return ' '.join(name.split()).upper()",
                            },
                        }
                    )
                else:
                    content = json.dumps({"finish": {"short_summary": "Updated normalizer to uppercase per owner feedback"}})
            elif n == 1:
                content = json.dumps({"tool": "read_logs", "args": {"path": "backend/logs/app-error.log"}})
            elif n == 2:
                content = json.dumps({"tool": "run_readonly_sql", "args": {"query": "SELECT id, name FROM centers", "repo": "backend"}})
            elif n == 3:
                content = json.dumps(
                    {
                        "tool": "write_file",
                        "args": {
                            "path": "backend/scripts/center_norm.py",
                            "content": "def normalize_center(name: str) -> str:\n    return ' '.join(name.split())\n\nif __name__ == '__main__':\n    print(normalize_center('ALUTHPARA  NEW'))\n",
                        },
                    }
                )
            elif n == 4:
                content = json.dumps(
                    {
                        "tool": "write_file",
                        "args": {
                            "path": "backend/tests/test_center_norm.py",
                            "content": "import sys\nfrom pathlib import Path\nsys.path.insert(0, str(Path(__file__).resolve().parents[1]))\nfrom scripts.center_norm import normalize_center\n\ndef test_normalize():\n    assert normalize_center('ALUTHPARA  NEW') == 'ALUTHPARA NEW'\n",
                        },
                    }
                )
            elif n == 5:
                content = json.dumps(
                    {
                        "tool": "run_command",
                        "args": {"command": f"{py_exe} scripts/center_norm.py", "cwd_subpath": "backend"},
                    }
                )
            else:
                content = json.dumps(
                    {
                        "finish": {
                            "short_summary": "Created and executed center_norm.py with passing pytest.",
                            "dependencies": [],
                            "migrations": [],
                            "permissions": [],
                        }
                    }
                )
        elif "strict QA Engineer" in system_prompt:
            content = json.dumps({"verdict": "pass", "notes": "Real script ran and pytest gate passed."})
        else:
            content = json.dumps({"approved": True, "review_notes": "Verified real execution.", "learned_skill": None})
        return {"content": content, "prompt_tokens": 120, "completion_tokens": 90}

    monkeypatch.setattr(test_router, "_invoke_provider", fake_invoke)

    # Run full real multi-step pipeline
    res = client.post(f"/api/tasks/{task['id']}/run", json={"run_gates": True})
    assert res.status_code == 200
    data = res.json()
    assert data["task"]["status"] == "human_review"
    assert data["gates"]["passed"] is True
    assert any(g["name"] == "backend:pytest" and g["passed"] for g in data["gates"]["results"])
    tools_called = [t["tool"] for t in data["execution_trace"]]
    assert tools_called == ["read_logs", "run_readonly_sql", "write_file", "write_file", "run_command"]

    # Now trigger 1-click Tech Lead Auto-Fix rework from owner feedback
    se_step["n"] = 100
    rework_res = client.post(
        f"/api/projects/{proj['id']}/lead-feedback",
        json={
            "task_id": task["id"],
            "content": "Also convert normalized center name to uppercase.",
            "auto_rework": True,
        },
    )
    assert rework_res.status_code == 200
    rework_data = rework_res.json()["rework"]
    assert rework_data["task"]["status"] == "human_review"
    assert ".upper()" in (ws_root / "backend" / "scripts" / "center_norm.py").read_text(encoding="utf-8")
