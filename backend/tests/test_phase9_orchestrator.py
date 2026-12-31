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
        workspaces_dir=str(tmp_path / "managed_ws"),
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


def test_quick_chat_optional_folder_media_preview_and_safe_deletion(tmp_path: Path, monkeypatch):
    client, db = _setup_client(tmp_path, monkeypatch)

    # 1. Create a zero-setup Quick Chat (auto-managed scratch folder)
    qc_resp = client.post("/api/chats/new", json={"title": "Logo Brainstorm"})
    assert qc_resp.status_code == 200, qc_resp.text
    qc = qc_resp.json()
    assert qc["kind"] == "quick_chat"
    assert qc["is_managed_workspace"] is True
    qc_path = Path(qc["path"])
    assert qc_path.exists() and qc_path.is_dir()

    # 2. Simulate generated image inside Quick Chat folder & test sandboxed file serving + media listing
    img_file = qc_path / "logo.png"
    img_file.write_bytes(b"\x89PNG\r\n\x1a\nFAKEPNGDATA")
    media_resp = client.get(f"/api/projects/{qc['id']}/media")
    assert media_resp.status_code == 200
    media_list = media_resp.json()
    assert len(media_list) == 1
    assert media_list[0]["media_type"] == "image"
    assert media_list[0]["rel_path"] == "logo.png"

    file_resp = client.get(f"/api/projects/{qc['id']}/files/logo.png")
    assert file_resp.status_code == 200
    assert file_resp.content.startswith(b"\x89PNG")

    # Path traversal outside project folder must be blocked!
    traversal = client.get(f"/api/projects/{qc['id']}/files/../crass_p9.db")
    assert traversal.status_code in (400, 403, 404)

    # Clear chat history works cleanly without deleting the chat
    db.add_chat_message(qc["id"], "user", "make a logo")
    clr = client.delete(f"/api/projects/{qc['id']}/chat")
    assert clr.status_code == 200
    assert clr.json()["deleted_messages"] == 1
    assert db.list_chat_messages(qc["id"]) == []

    # Delete Quick Chat WITH delete_managed_files=true -> deletes managed scratch folder cleanly
    del_qc = client.delete(f"/api/projects/{qc['id']}?delete_managed_files=true")
    assert del_qc.status_code == 200
    assert del_qc.json()["removed_managed_folder"] is True
    assert not qc_path.exists()

    # 3. Create a creative Project WITHOUT specifying a root folder (auto_create_folder=true)
    auto_proj_resp = client.post(
        "/api/workspace/create-project",
        json={"name": "Product Launch Video", "auto_create_folder": True},
    )
    assert auto_proj_resp.status_code == 200, auto_proj_resp.text
    auto_proj = auto_proj_resp.json()
    assert auto_proj["is_managed_workspace"] is True
    assert Path(auto_proj["path"]).exists()

    # 4. External codebase project: even if delete_managed_files=true is passed, external files MUST NEVER be deleted!
    ext_dir = tmp_path / "external_codebase"
    ext_dir.mkdir(parents=True, exist_ok=True)
    keep_file = ext_dir / "important.ts"
    keep_file.write_text("export const safe = true;\n", encoding="utf-8")

    ext_proj_resp = client.post(
        "/api/workspace/create-project",
        json={"name": "ExternalCode", "path": str(ext_dir), "auto_create_folder": False},
    )
    assert ext_proj_resp.status_code == 200
    ext_proj = ext_proj_resp.json()
    assert ext_proj["is_managed_workspace"] is False

    del_ext = client.delete(f"/api/projects/{ext_proj['id']}?delete_managed_files=true")
    assert del_ext.status_code == 200
    assert del_ext.json()["removed_managed_folder"] is False
    assert keep_file.exists()


def test_dynamic_self_healing_pro_orchestrator_and_workflow_resume(tmp_path: Path, monkeypatch):
    from app.engine import pro_orchestrator as po

    # 1. Verify effort-suffix conflict prevention and dynamic live model discovery
    assert po._model_encodes_effort("gemini-4-hydrogen-medium") is True
    assert po._model_encodes_effort("gemini-4-neon-low") is True
    assert po._model_encodes_effort("gemini-pro-orchestrator-neon") is False

    with patch.object(
        po,
        "discover_agy_models",
        return_value=["gemini-5-future-low", "gemini-5-future-high", "gemini-pro-orchestrator-neon"],
    ):
        chain_fast = po.resolve_agy_candidate_chain("agy", "fast")
        # Dynamically picked the future renamed model AND omitted --effort to prevent conflicts!
        assert chain_fast[0] == ("gemini-5-future-low", None)
        assert chain_fast[-1] == (None, None)

        chain_orch = po.resolve_agy_candidate_chain("agy", "orchestrator")
        assert chain_orch[0] == ("gemini-pro-orchestrator-neon", "high")

    # 2. Verify self-healing retry on model/effort conflict + stale session drop
    client, db = _setup_client(tmp_path, monkeypatch)
    work_dir = tmp_path / "heal_ws"
    work_dir.mkdir(parents=True, exist_ok=True)
    proj = _create_proj(db, name="HealTest", path=str(work_dir), stack="creative")

    call_log: list[tuple] = []

    async def flaky_agy_once(**kwargs):
        call_log.append((kwargs["model_name"], kwargs["effort"], kwargs["session_id"]))
        if len(call_log) == 1:
            raise RuntimeError("Antigravity agent error: invalid model selection: conflicts with --effort=low")
        return {
            "engine": "agy",
            "provider": "antigravity_pro",
            "model": kwargs["model_name"] or "default",
            "tier": "flagship",
            "content": "Recovered cleanly!",
            "session_id": "fresh-conv-2",
            "tool_trace": [],
            "prompt_tokens": 50,
            "completion_tokens": 10,
            "total_tokens": 60,
            "duration_sec": 0.4,
        }

    import asyncio

    with (
        patch.object(po, "_find_cli_binary", return_value="agy.exe"),
        patch.object(po, "discover_agy_models", return_value=["gemini-4-hydrogen-low", "gemini-4-neon-low"]),
        patch.object(po, "_run_agy_once", side_effect=flaky_agy_once),
    ):
        healed = asyncio.run(
            po._run_agy_with_healing(
                db=db,
                cfg=main_mod.settings,
                workspace_root=work_dir,
                prompt="Verify output",
                role_label="qa",
                model_tier="fast",
                mode="auto",
                project_id=proj["id"],
                task_id=None,
                session_id="old-stale-conv",
                emit_cb=None,
                timeout_sec=30.0,
            )
        )
    assert healed["content"] == "Recovered cleanly!"
    assert len(call_log) == 2
    assert call_log[0][2] == "old-stale-conv"
    assert call_log[1][2] is None  # stale session was automatically dropped on heal!

    # 3. Verify Workflow Resume skips already-completed stages & preserves generated media!
    (work_dir / "outputs").mkdir(parents=True, exist_ok=True)
    (work_dir / "outputs" / "art.png").write_bytes(b"\x89PNG\r\n\x1a\nART")

    wf = db.create_workflow(
        project_id=proj["id"],
        title="Artwork Pipeline",
        goal="Generate art",
        domain="photo_editing",
        engine="agy",
        stages=[
            {"id": "s1", "name": "Concept", "role_title": "Designer", "description": "Prompt", "model_tier": "medium", "status": "done", "duration_sec": 10.0, "output_preview": "Prompt saved"},
            {"id": "s2", "name": "Render", "role_title": "Artist", "description": "Render", "model_tier": "medium", "status": "done", "duration_sec": 20.0, "output_preview": "Saved outputs/art.png"},
            {"id": "s3", "name": "Visual QA", "role_title": "Reviewer", "description": "QA", "model_tier": "fast", "status": "failed", "duration_sec": 2.0, "output_preview": "failed"},
        ],
        git_plan={"enabled": False},
    )
    db.update_workflow(wf["id"], status="failed")

    invoked_stages: list[str] = []

    async def resume_agent(**kwargs):
        invoked_stages.append(kwargs["role_label"])
        return {
            "engine": "agy",
            "provider": "antigravity_pro",
            "model": "gemini-4-hydrogen-low",
            "tier": "flagship",
            "content": "QA passed on outputs/art.png!",
            "session_id": "conv-resumed",
            "tool_trace": [],
            "prompt_tokens": 30,
            "completion_tokens": 15,
            "total_tokens": 45,
            "duration_sec": 1.1,
        }

    with (
        patch("app.engine.workflow_engine.select_active_pro_engine", return_value="agy"),
        patch("app.engine.workflow_engine.run_native_pro_agent", side_effect=resume_agent),
    ):
        res_resp = client.post(
            f"/api/workflows/{wf['id']}/execute",
            json={"resume_failed": True, "create_branch": False, "auto_update_skills": True},
        )
    assert res_resp.status_code == 200, res_resp.text
    res_data = res_resp.json()
    assert res_data["workflow"]["status"] == "human_review"
    # Only Stage 3 ('reviewer') ran! Stages 1 & 2 were skipped cleanly!
    assert invoked_stages == ["reviewer"]
    assert any(m["rel_path"] == "outputs/art.png" for m in res_data["assistant_message"]["metadata"]["media_files"])


def test_uploads_file_browser_rename_stop_and_models_api(tmp_path: Path, monkeypatch):
    client, db = _setup_client(tmp_path, monkeypatch)

    qc = client.post("/api/chats/new", json={"title": "Design Review"}).json()

    # 1. Rename Quick Chat
    ren = client.patch(f"/api/projects/{qc['id']}", json={"name": "Sigiri Apsara 2050"})
    assert ren.status_code == 200
    assert ren.json()["name"] == "Sigiri Apsara 2050"

    # 2. Multipart Upload (image + text code file)
    up_img = client.post(
        f"/api/projects/{qc['id']}/upload",
        files={"file": ("reference.png", b"\x89PNG\r\n\x1a\nIMGDATA", "image/png")},
    )
    assert up_img.status_code == 200, up_img.text
    img_att = up_img.json()
    assert img_att["media_type"] == "image"
    assert img_att["rel_path"].startswith("_uploads/")

    up_txt = client.post(
        f"/api/projects/{qc['id']}/upload",
        files={"file": ("notes.md", b"# Prompt Notes\nUse warm golden light.\n", "text/markdown")},
    )
    assert up_txt.status_code == 200
    txt_att = up_txt.json()

    # 3. File Tree & Text Artifact Preview
    tree = client.get(f"/api/projects/{qc['id']}/tree").json()
    rels = [f["rel_path"] for f in tree["files"]]
    assert img_att["rel_path"] in rels
    assert txt_att["rel_path"] in rels

    txt_preview = client.get(
        f"/api/projects/{qc['id']}/file-text", params={"path": txt_att["rel_path"]}
    )
    assert txt_preview.status_code == 200
    assert "warm golden light" in txt_preview.json()["content"]

    # 4. Safe Delete of uploaded artifact
    del_f = client.delete(f"/api/projects/{qc['id']}/files/{txt_att['rel_path']}")
    assert del_f.status_code == 200
    assert del_f.json()["deleted"] is True

    # 5. Stop / Cancel Agent endpoint
    stop_res = client.post(f"/api/projects/{qc['id']}/stop")
    assert stop_res.status_code == 200
    assert stop_res.json()["cancelled"] is True

    # 6. Live Pro/Free Models & Quota endpoint dynamically respects toggles!
    models_res = client.get("/api/pro/models")
    assert models_res.status_code == 200
    mdata = models_res.json()
    # Both Pro toggles are OFF in test fixture -> agy/claude models & quota MUST be hidden, Free pool shown!
    assert mdata["agy_enabled"] is False
    assert mdata["agy_models"] == []
    assert mdata["agy_quota"] == ""
    assert mdata["claude_enabled"] is False
    assert mdata["claude_models"] == []
    free_ids = {f["provider_id"] for f in mdata["free_models"]}
    assert "gemini_strong" in free_ids
    assert "Free Pool" in mdata["active_mode_label"]


def test_quick_chat_nested_inside_parent_git_repo_previews_and_deletes_images_on_undo(
    tmp_path: Path, monkeypatch
):
    from app.engine.worktree import is_git_repo

    # Simulate CRaSS itself: a parent Git repo with `workspaces/` in .gitignore and dirty parent code!
    parent_repo = tmp_path / "parent_crass_repo"
    _init_git_repo(
        parent_repo,
        {".gitignore": "workspaces/\n", "backend/app.py": "v = 1\n"},
    )
    # Dirty parent repo file that must NEVER leak into Quick Chat!
    (parent_repo / "backend/app.py").write_text("v = 2\n", encoding="utf-8")

    managed_root = parent_repo / "workspaces"
    db_file = tmp_path / "nested_test.db"
    cfg = Settings(
        _env_file=None,
        database_path=str(db_file),
        projects_root=str(tmp_path / "ws"),
        knowledge_dir=str(tmp_path / "knowledge"),
        skills_dir=str(tmp_path / "skills"),
        workspaces_dir=str(managed_root),
        enable_google_one_pro=False,
        enable_claude_code_pro=False,
        gemini_api_key="test-key",
    )
    (tmp_path / "skills").mkdir(parents=True, exist_ok=True)
    test_db = OfficeDB(db_file)
    test_router = MultiProviderRouter(test_db, cfg)
    monkeypatch.setattr(main_mod, "settings", cfg)
    monkeypatch.setattr(main_mod, "db", test_db)
    monkeypatch.setattr(main_mod, "router_instance", test_router)
    client = TestClient(main_mod.app)

    # Create Quick Chat inside parent_repo/workspaces/...
    qc = client.post("/api/chats/new", json={"title": "Apsara Art"}).json()
    qc_dir = Path(qc["path"])
    assert qc_dir.exists()
    # CRITICAL: Nested managed folder must NEVER be mistaken for parent Git repo!
    assert is_git_repo(qc_dir) is False

    # User sends prompt -> creates workflow -> executes and generates 2 PNG images in outputs/
    user_msg = test_db.add_chat_message(
        qc["id"], "user", "generate sigiri apsara 2050 art", role="human", mode="plan_workflow"
    )
    wf = test_db.create_workflow(
        project_id=qc["id"],
        chat_message_id=user_msg["id"],
        title="Apsara Art Gen",
        goal="generate sigiri apsara 2050 art",
        domain="photo_editing",
        engine="agy",
        stages=[
            {
                "id": "gen",
                "name": "Generate Art",
                "role_title": "AI Artist",
                "description": "Generate 2 renders",
                "model_tier": "medium",
                "status": "pending",
                "duration_sec": 0.0,
                "output_preview": "",
            }
        ],
        git_plan={"enabled": False},
    )

    async def fake_art_agent(**kwargs):
        out_dir = Path(kwargs["workspace_root"]) / "outputs"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "apsara_main.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"A" * 5000)
        (out_dir / "apsara_alt.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"B" * 5000)
        return {
            "engine": "agy",
            "provider": "antigravity_pro",
            "model": "gemini-4-neon-medium",
            "tier": "flagship",
            "content": "Generated outputs/apsara_main.png and outputs/apsara_alt.png",
            "session_id": "conv-art-1",
            "tool_trace": [],
            "prompt_tokens": 100,
            "completion_tokens": 40,
            "total_tokens": 140,
            "duration_sec": 1.5,
        }

    with (
        patch("app.engine.workflow_engine.select_active_pro_engine", return_value="agy"),
        patch("app.engine.workflow_engine.run_native_pro_agent", side_effect=fake_art_agent),
    ):
        exec_res = client.post(
            f"/api/workflows/{wf['id']}/execute",
            json={"create_branch": False, "auto_update_skills": False},
        )
    assert exec_res.status_code == 200, exec_res.text
    data = exec_res.json()

    # 1. Written files must ONLY be the generated images (ZERO parent repo backend/app.py leak!)
    assert sorted(data["written_files"]) == ["outputs/apsara_alt.png", "outputs/apsara_main.png"]

    # 2. Both images must be attached to assistant_message.metadata.media_files for inline chat display!
    media_rels = sorted(m["rel_path"] for m in data["assistant_message"]["metadata"]["media_files"])
    assert media_rels == ["outputs/apsara_alt.png", "outputs/apsara_main.png"]
    assert (qc_dir / "outputs" / "apsara_main.png").exists()
    assert (qc_dir / "outputs" / "apsara_alt.png").exists()

    # 3. Undo & Rewind MUST permanently delete BOTH generated images & empty outputs/ folder!
    rw = client.post(f"/api/projects/{qc['id']}/chat/{user_msg['id']}/rewind")
    assert rw.status_code == 200, rw.text
    rw_body = rw.json()
    assert sorted(rw_body["deleted_files"]) == ["outputs/apsara_alt.png", "outputs/apsara_main.png"]
    assert not (qc_dir / "outputs" / "apsara_main.png").exists()
    assert not (qc_dir / "outputs" / "apsara_alt.png").exists()
    assert not (qc_dir / "outputs").exists()
    # And parent repo dirty file is still completely untouched!
    assert (parent_repo / "backend/app.py").read_text(encoding="utf-8") == "v = 2\n"




