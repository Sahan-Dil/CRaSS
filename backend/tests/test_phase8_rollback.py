import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import main as app_main
from app.config import REPO_ROOT, Settings
from app.db.database import OfficeDB
from app.router.providers import MultiProviderRouter, ProviderSpec


@pytest.fixture()
def rollback_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "phase8_rollback.db"
    skills_copy = tmp_path / "skills"
    skills_copy.mkdir()
    for f in (REPO_ROOT / "skills").glob("*.md"):
        (skills_copy / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")

    ws_root = tmp_path / "multi_repo_ws"
    (ws_root / "fused-backend" / "src").mkdir(parents=True)
    (ws_root / "fused-frontend" / "src").mkdir(parents=True)

    # Pre-existing files containing the user's OWN uncommitted work
    (ws_root / "fused-backend" / "src" / "service.py").write_text(
        "# USER OWN UNCOMMITTED WORK\nVALUE = 'original_user_work'\n",
        encoding="utf-8",
    )
    (ws_root / "fused-frontend" / "src" / "keep_me.ts").write_text(
        "export const untouchedUserWork = true;\n",
        encoding="utf-8",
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


def test_surgical_multi_repo_rollback_preserves_user_work(
    rollback_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _db, test_router, ws_root = rollback_env
    proj = client.post(
        "/api/workspace/create-project",
        json={"name": "Fused Rollback Test", "path": str(ws_root)},
    ).json()

    step = {"n": 0}

    async def fake_invoke(
        spec: ProviderSpec, system_prompt: str, *args, **kwargs
    ) -> dict[str, Any]:
        if "Principal Senior Software Engineer (SSE)" in system_prompt:
            content = json.dumps({"summary": "Modify backend + add scripts across 2 repos", "steps": []})
        elif "executing REAL work" in system_prompt:
            step["n"] += 1
            if step["n"] == 1:
                content = json.dumps({
                    "tool": "edit_file",
                    "args": {
                        "path": "fused-backend/src/service.py",
                        "target_text": "VALUE = 'original_user_work'",
                        "replacement_text": "VALUE = 'changed_by_ai_task'",
                    },
                })
            elif step["n"] == 2:
                content = json.dumps({
                    "tool": "write_file",
                    "args": {
                        "path": "fused-backend/scripts/temp_ai.py",
                        "content": "print('ai script')\n",
                    },
                })
            elif step["n"] == 3:
                content = json.dumps({
                    "tool": "write_file",
                    "args": {
                        "path": "fused-frontend/src/ai_widget.tsx",
                        "content": "export const Widget = () => null;\n",
                    },
                })
            else:
                content = json.dumps({"finish": {"short_summary": "Edited backend and added frontend widget"}})
        elif "strict QA Engineer" in system_prompt:
            content = json.dumps({"verdict": "pass", "notes": "ok"})
        else:
            content = json.dumps({"approved": True, "review_notes": "ok", "learned_skill": None})
        return {"content": content, "prompt_tokens": 100, "completion_tokens": 60}

    monkeypatch.setattr(test_router, "_invoke_provider", fake_invoke)

    # Trigger via Chat assign_task so we also test chat metadata rollback_available
    chat_res = client.post(
        f"/api/projects/{proj['id']}/chat",
        json={"message": "Update backend service and add frontend widget", "mode": "assign_task"},
    )
    assert chat_res.status_code == 200
    bot_msg = chat_res.json()["assistant_message"]
    task_id = bot_msg["metadata"]["task_id"]
    assert bot_msg["metadata"]["rollback_available"] is True

    # Verify AI changes were applied across BOTH repos
    assert "changed_by_ai_task" in (ws_root / "fused-backend" / "src" / "service.py").read_text(encoding="utf-8")
    assert (ws_root / "fused-backend" / "scripts" / "temp_ai.py").exists()
    assert (ws_root / "fused-frontend" / "src" / "ai_widget.tsx").exists()

    # Check snapshots recorded cleanly across both child repos
    snaps = client.get(f"/api/tasks/{task_id}/snapshots").json()
    assert len(snaps) == 3
    assert {s["repo_name"] for s in snaps} == {"fused-backend", "fused-frontend"}

    # Execute surgical Undo / Rollback
    rb = client.post(f"/api/tasks/{task_id}/rollback")
    assert rb.status_code == 200
    rb_data = rb.json()
    assert rb_data["rolled_back"] is True
    assert set(rb_data["repos_affected"]) == {"fused-backend", "fused-frontend"}
    assert "fused-backend/src/service.py" in rb_data["restored"]
    assert set(rb_data["deleted"]) == {
        "fused-backend/scripts/temp_ai.py",
        "fused-frontend/src/ai_widget.tsx",
    }

    # Verify byte-for-byte restoration of user's pre-existing file & deletion of ONLY AI-created files
    assert (ws_root / "fused-backend" / "src" / "service.py").read_text(encoding="utf-8") == (
        "# USER OWN UNCOMMITTED WORK\nVALUE = 'original_user_work'\n"
    )
    assert not (ws_root / "fused-backend" / "scripts" / "temp_ai.py").exists()
    assert not (ws_root / "fused-frontend" / "src" / "ai_widget.tsx").exists()
    # Unrelated user file in fused-frontend MUST remain 100% untouched!
    assert (ws_root / "fused-frontend" / "src" / "keep_me.ts").read_text(encoding="utf-8") == (
        "export const untouchedUserWork = true;\n"
    )

    # Idempotency: rolling back again is a safe no-op
    rb2 = client.post(f"/api/tasks/{task_id}/rollback").json()
    assert rb2["rolled_back"] is False
    assert rb2["already_rolled_back"] is True
