import json
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app import main as main_mod
from app.config import Settings
from app.db.database import OfficeDB
from app.engine.rollback import (
    capture_multi_repo_baseline,
    record_diff_snapshots_from_baseline,
)
from app.router.providers import MultiProviderRouter


def _init_git_repo(repo_dir: Path, initial_files: dict[str, str]) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@crass.local"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.name", "CRaSS Test"], cwd=str(repo_dir), check=True)
    for rel, text in initial_files.items():
        p = repo_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo_dir), check=True, capture_output=True)


def _setup_client(tmp_path: Path, monkeypatch) -> tuple[TestClient, OfficeDB]:
    db_file = tmp_path / "crass_p9.db"
    cfg = Settings(
        _env_file=None,
        database_path=str(db_file),
        projects_root=str(tmp_path / "ws"),
        knowledge_dir=str(tmp_path / "knowledge"),
        skills_dir=str(tmp_path / "skills"),
        enable_google_one_pro=False,
        enable_claude_code_pro=False,
        gemini_api_key="test-key",
    )
    (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
    (tmp_path / "skills").mkdir(parents=True, exist_ok=True)
    test_db = OfficeDB(db_file)
    test_router = MultiProviderRouter(test_db, cfg)
    monkeypatch.setattr(main_mod, "settings", cfg)
    monkeypatch.setattr(main_mod, "db", test_db)
    monkeypatch.setattr(main_mod, "router_instance", test_router)
    return TestClient(main_mod.app), test_db


def _create_proj(db: OfficeDB, name: str, path: str, stack: str = "workspace") -> dict:
    return db.upsert_project(
        name=name,
        path=path,
        primary_stack=stack,
        detected_tools=[],
        package_manager="unknown",
        gates=[],
        default_branch="main",
    )


def test_time_travel_chat_rewind_multi_repo_preserves_user_work(tmp_path: Path, monkeypatch):
    client, db = _setup_client(tmp_path, monkeypatch)

    ws = tmp_path / "ws"
    backend_repo = ws / "backend-repo"
    frontend_repo = ws / "frontend-repo"
    _init_git_repo(backend_repo, {"src/search.js": "export const query = (s) => s;\n"})
    _init_git_repo(frontend_repo, {"src/App.tsx": "export const App = () => null;\n"})

    # User's own pre-existing uncommitted work MUST survive rewind!
    user_wip = backend_repo / "user_wip.txt"
    user_wip.write_text("my personal draft do not touch\n", encoding="utf-8")

    proj = _create_proj(db, name="MultiRepoApp", path=str(ws), stack="multi-repo")

    # Turn 1 (should remain untouched after rewinding to Turn 2)
    m1_u = db.add_chat_message(proj["id"], "user", "Explain the search route", role="human", mode="chat")
    db.add_chat_message(proj["id"], "assistant", "Search is in src/search.js", role="tech_lead", mode="chat")

    # Turn 2 (user sends a workflow/task that edits BOTH repos natively on disk)
    m2_u = db.add_chat_message(
        proj["id"], "user", "Normalize whitespace in center search", role="human", mode="plan_workflow"
    )
    baseline = capture_multi_repo_baseline(ws)
    task = db.create_task(proj["id"], "Normalize search", "Normalize whitespace")

    # Simulate native `agy` / `claude` writing directly to disk across sibling repos
    (backend_repo / "src/search.js").write_text(
        "export const query = (s) => s.replace(/\\s+/g, ' ').trim();\n", encoding="utf-8"
    )
    new_fe_file = frontend_repo / "src/utils/norm.ts"
    new_fe_file.parent.mkdir(parents=True, exist_ok=True)
    new_fe_file.write_text("export const norm = (v: string) => v.trim();\n", encoding="utf-8")

    touched = record_diff_snapshots_from_baseline(db, proj["id"], task["id"], ws, baseline)
    assert "backend-repo/src/search.js" in touched
    assert "frontend-repo/src/utils/norm.ts" in touched
    assert "backend-repo/user_wip.txt" not in touched

    db.add_chat_message(
        proj["id"],
        "assistant",
        "Done editing both repos",
        role="orchestrator",
        mode="plan_workflow",
        metadata={"task_id": task["id"], "written_files": touched},
    )
    # Turn 3 (subsequent follow-up message that must ALSO be cleared!)
    db.add_chat_message(proj["id"], "user", "Oops wait revert that", role="human", mode="chat")
    db.add_chat_message(proj["id"], "assistant", "Sure", role="tech_lead", mode="chat")

    # Trigger Time-Travel Rewind to Turn 2
    resp = client.post(f"/api/projects/{proj['id']}/chat/{m2_u['id']}/rewind")
    assert resp.status_code == 200, resp.text
    body = resp.json()

    # Exact previous typed message & mode restored for composer!
    assert body["restored_message"] == "Normalize whitespace in center search"
    assert body["restored_mode"] == "plan_workflow"
    assert body["deleted_messages"] == 4  # m2_u + m2_bot + m3_u + m3_bot
    assert task["id"] in body["rolled_back_tasks"]
    assert "backend-repo/src/search.js" in body["restored_files"]
    assert "frontend-repo/src/utils/norm.ts" in body["deleted_files"]

    # Verify disk state across repos
    assert (backend_repo / "src/search.js").read_text(encoding="utf-8") == "export const query = (s) => s;\n"
    assert not new_fe_file.exists()
    assert user_wip.read_text(encoding="utf-8") == "my personal draft do not touch\n"

    # Verify only Turn 1 remains in chat history
    remaining = db.list_chat_messages(proj["id"])
    assert len(remaining) == 2
    assert remaining[0]["id"] == m1_u["id"]


def test_dynamic_workflow_any_domain_and_test_branch_deploy(tmp_path: Path, monkeypatch):
    client, db = _setup_client(tmp_path, monkeypatch)

    # 1. Non-git creative domain: Video Editing workflow!
    video_dir = tmp_path / "video-proj"
    video_dir.mkdir(parents=True, exist_ok=True)
    vproj = _create_proj(db, name="YouTube Promo Edit", path=str(video_dir), stack="workspace")

    video_plan_json = json.dumps(
        {
            "title": "Trim & Color Grade Promo Video",
            "domain": "video_editing",
            "summary": "Custom 2-stage FFmpeg video pipeline for trimming and audio normalization.",
            "stages": [
                {
                    "id": "cut_stage",
                    "name": "Trim Highlights",
                    "role_title": "FFmpeg Video Editor",
                    "description": "Cut scenes and assemble edit script.",
                    "depends_on": [],
                    "model_tier": "medium",
                    "tools_needed": ["ffmpeg"],
                    "estimated_minutes": 8,
                },
                {
                    "id": "audio_stage",
                    "name": "Normalize Audio",
                    "role_title": "Audio Engineer",
                    "description": "Normalize loudness to -14 LUFS.",
                    "depends_on": ["cut_stage"],
                    "model_tier": "fast",
                    "tools_needed": ["ffmpeg", "sox"],
                    "estimated_minutes": 4,
                },
            ],
            "git_plan": {"enabled": False},
            "github_card": {"recommended": False},
            "skills_to_update": ["ffmpeg-video-pipeline"],
        }
    )

    with patch.object(
        main_mod.router_instance,
        "complete",
        new=AsyncMock(
            return_value={
                "content": video_plan_json,
                "provider": "gemini_strong",
                "model": "gemini-3-flash-preview",
                "tier": "free",
                "cost_usd": 0.0,
            }
        ),
    ):
        plan_resp = client.post(
            f"/api/projects/{vproj['id']}/workflows/plan",
            json={"goal": "Edit promo.mp4 into a 60s highlight reel with balanced audio"},
        )
    assert plan_resp.status_code == 200, plan_resp.text
    wf = plan_resp.json()
    assert wf["domain"] == "video_editing"
    assert len(wf["stages"]) == 2
    assert wf["stages"][0]["role_title"] == "FFmpeg Video Editor"
    assert wf["git_plan"]["enabled"] is False

    # 2. Software Git repo workflow: Native Pro Orchestrator + Branch + Project Skill + Deploy to test branch
    code_repo = tmp_path / "code-app"
    _init_git_repo(code_repo, {"index.js": "console.log('v1');\n"})
    cproj = _create_proj(db, name="CoreApp", path=str(code_repo), stack="node")

    code_plan_json = json.dumps(
        {
            "title": "Add Health Endpoint",
            "domain": "software_feature",
            "summary": "Build and verify /health endpoint on a dedicated feature branch.",
            "stages": [
                {
                    "id": "impl",
                    "name": "Build Endpoint",
                    "role_title": "Backend Specialist",
                    "description": "Add health.js module.",
                    "depends_on": [],
                    "model_tier": "high",
                    "tools_needed": ["node", "git"],
                    "estimated_minutes": 5,
                }
            ],
            "git_plan": {
                "enabled": True,
                "target_repo": ".",
                "base_branch": "main",
                "feature_branch": "feat/health-endpoint",
                "test_branch": "test",
                "prod_branch": "main",
            },
            "github_card": {"recommended": False},
            "skills_to_update": ["coreapp-endpoints"],
        }
    )

    async def fake_pro_agent(**kwargs):
        # Simulate real Antigravity CLI creating a file directly on disk
        (Path(kwargs["workspace_root"]) / "health.js").write_text("export const ok = true;\n", encoding="utf-8")
        return {
            "engine": "agy",
            "provider": "antigravity_pro",
            "model": "gemini-4-neon-high",
            "tier": "flagship",
            "content": "Created health.js and verified syntax.",
            "session_id": "conv-123",
            "tool_trace": [{"step": 1, "tool": "write_to_file", "args": {"path": "health.js"}}],
            "prompt_tokens": 200,
            "completion_tokens": 50,
            "total_tokens": 250,
            "duration_sec": 1.2,
        }

    with (
        patch("app.engine.workflow_engine.select_active_pro_engine", return_value="agy"),
        patch("app.engine.workflow_engine.run_native_pro_agent", new=AsyncMock(return_value={
            "engine": "agy", "model": "gemini-4-neon-medium", "content": code_plan_json
        })),
    ):
        cplan = client.post(
            f"/api/projects/{cproj['id']}/workflows/plan",
            json={"goal": "Add health endpoint"},
        ).json()

    with (
        patch("app.engine.workflow_engine.select_active_pro_engine", return_value="agy"),
        patch("app.engine.workflow_engine.run_native_pro_agent", side_effect=fake_pro_agent),
    ):
        exec_resp = client.post(
            f"/api/workflows/{cplan['id']}/execute",
            json={
                "create_branch": True,
                "feature_branch": "feat/health-endpoint",
                "create_github_card": False,
                "auto_update_skills": True,
            },
        )
    assert exec_resp.status_code == 200, exec_resp.text
    exec_data = exec_resp.json()
    assert exec_data["workflow"]["status"] == "human_review"
    assert exec_data["workflow"]["engine"] == "agy"
    assert "health.js" in exec_data["written_files"]
    assert len(exec_data["updated_skills"]) == 1

    # Verify branch was created cleanly and work is uncommitted for review
    branch_now = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=str(code_repo),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert branch_now == "feat/health-endpoint"

    # Commit the reviewed change, then Deploy to `test` branch!
    subprocess.run(["git", "add", "."], cwd=str(code_repo), check=True)
    subprocess.run(["git", "commit", "-m", "feat: add health.js"], cwd=str(code_repo), check=True, capture_output=True)

    dep_resp = client.post(
        f"/api/workflows/{cplan['id']}/deploy-test",
        json={"test_branch": "test", "push": False},
    )
    assert dep_resp.status_code == 200, dep_resp.text
    dep_data = dep_resp.json()
    assert dep_data["deployed"] is True
    assert dep_data["test_branch"] == "test"
    assert dep_data["source_branch"] == "feat/health-endpoint"


def test_extensions_and_project_skills_endpoints(tmp_path: Path, monkeypatch):
    client, db = _setup_client(tmp_path, monkeypatch)
    proj = _create_proj(db, name="GameProto", path=str(tmp_path / "ws"), stack="workspace")

    ext_resp = client.get("/api/extensions")
    assert ext_resp.status_code == 200
    ext = ext_resp.json()
    tool_names = {t["name"] for t in ext["local_tools"]}
    assert {"git", "ffmpeg", "blender", "agy", "claude"}.issubset(tool_names)

    with patch.object(
        main_mod.router_instance,
        "complete",
        new=AsyncMock(
            return_value={
                "content": "# GameProto Skill\n- Use Godot 4 scenes and keep assets organized.\n",
                "provider": "gemini_strong",
                "model": "gemini-3-flash-preview",
                "tier": "free",
                "cost_usd": 0.0,
            }
        ),
    ):
        gen_resp = client.post(
            f"/api/projects/{proj['id']}/skills/generate",
            json={"topic": "Godot Scene Rules"},
        )
    assert gen_resp.status_code == 200, gen_resp.text
    assert gen_resp.json()["skill"]["filename"] == "godot-scene-rules.md"

    list_resp = client.get(f"/api/projects/{proj['id']}/skills")
    assert list_resp.status_code == 200
    names = [s["name"] for s in list_resp.json()["project_skills"]]
    assert "godot-scene-rules" in names
