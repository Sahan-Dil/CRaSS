import os
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import main as app_main
from app.config import Settings
from app.db.database import OfficeDB
from app.router.providers import MultiProviderRouter, ProviderSpec, RouterError


@pytest.fixture()
def test_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "phase2_office.db"
    test_db = OfficeDB(db_file)
    test_cfg = Settings(
        _env_file=None,
        database_path=str(db_file),
        enable_google_one_pro=True,
        prefer_free_tier=True,
        nvidia_nim_api_key="nvapi-test",
        groq_api_key="gsk-test",
        deepseek_api_key="sk-ds-test",
        max_daily_cloud_cost_usd=1.00,
        max_task_cloud_tokens=50000,
    )
    test_router = MultiProviderRouter(test_db, test_cfg)
    monkeypatch.setattr(app_main, "db", test_db)
    monkeypatch.setattr(app_main, "router_instance", test_router)
    return TestClient(app_main.app), test_db, test_router


def test_google_one_pro_live_toggle_and_persistence(test_env) -> None:
    client, test_db, test_router = test_env

    # Default ON: tech_lead & debugger chains start with antigravity_pro
    r1 = client.get("/api/router/providers")
    assert r1.status_code == 200
    assert r1.json()["role_chains"]["tech_lead"][0] == "antigravity_pro"
    assert r1.json()["role_chains"]["debugger"][0] == "antigravity_pro"

    # Toggle OFF via API (simulates unsubscribing or conserving Pro quota)
    t = client.patch("/api/router/settings", json={"enable_google_one_pro": False})
    assert t.status_code == 200
    assert t.json()["enable_google_one_pro"] is False

    # Verify antigravity_pro is removed cleanly and nvidia_nim leads the free chain
    r2 = client.get("/api/router/providers")
    assert "antigravity_pro" not in r2.json()["role_chains"]["tech_lead"]
    assert r2.json()["role_chains"]["tech_lead"][0] == "nvidia_nim"

    # Verify toggle persists across fresh DB/router instances
    reopened_router = MultiProviderRouter(OfficeDB(test_db.db_path), test_router.cfg)
    assert reopened_router.get_runtime_settings()["enable_google_one_pro"] is False


def test_failover_on_rate_limit_and_daily_budget_guardrail(
    test_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, test_db, test_router = test_env
    # Disable Google One Pro so chain goes nvidia_nim -> groq/deepseek
    client.patch("/api/router/settings", json={"enable_google_one_pro": False})

    called: list[str] = []

    async def fake_invoke(
        spec: ProviderSpec,
        system_prompt: str,
        prompt: str,
        temperature: float,
        max_tokens: int,
    ) -> dict[str, Any]:
        called.append(spec.id)
        if spec.id == "nvidia_nim":
            raise RouterError("HTTP 429: rate limit exceeded")
        return {
            "content": f"Handled cleanly by {spec.id}",
            "prompt_tokens": 200,
            "completion_tokens": 100,
        }

    monkeypatch.setattr(test_router, "_invoke_provider", fake_invoke)

    # SE chain should fail over from nvidia_nim (429) -> groq_free ($0)
    res = client.post(
        "/api/router/complete",
        json={"role": "se", "prompt": "Write a NestJS DTO with class-validator"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["provider"] == "groq_free"
    assert body["cost_usd"] == 0.0
    assert called[:2] == ["nvidia_nim", "groq_free"]

    # Now enforce private mode + exhaust daily paid budget -> must block paid providers cleanly
    test_db.record_usage(
        role="se",
        provider="deepseek_fast",
        model="deepseek-chat",
        tier="cheap_paid",
        prompt_tokens=1000,
        completion_tokens=1000,
        cost_usd=1.50,  # Above $1.00 daily cap
    )
    # Also make ollama fail so no local fallback succeeds
    async def fail_ollama(spec: ProviderSpec, *args, **kwargs):
        raise RouterError("Ollama not running")

    monkeypatch.setattr(test_router, "_invoke_provider", fail_ollama)

    blocked = client.post(
        "/api/router/complete",
        json={"role": "se", "prompt": "Private client code", "require_private": True},
    )
    assert blocked.status_code == 429
    assert "budget" in blocked.json()["detail"].lower()


def test_log_compression_and_db_sync_live_triage(
    test_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _db, test_router = test_env

    # Create a mock NestJS + Prisma repo with out-of-sync schema.prisma & missing .env key
    repo = tmp_path / "live-nest-api"
    (repo / "prisma" / "migrations" / "20261201_init").mkdir(parents=True)
    mig_dir = repo / "prisma" / "migrations" / "20261201_init"
    (mig_dir / "migration.sql").write_text("CREATE TABLE users (id INT);", encoding="utf-8")
    schema_file = repo / "prisma" / "schema.prisma"
    schema_file.write_text("model User { id Int @id\n role String }\n", encoding="utf-8")
    # Force schema.prisma mtime to be newer than the latest migration directory
    future_ts = time.time() + 120
    os.utime(schema_file, (future_ts, future_ts))

    (repo / ".env.example").write_text("DATABASE_URL=\nJWT_SECRET=\nREDIS_URL=\n", encoding="utf-8")
    (repo / ".env").write_text("DATABASE_URL=postgres://secret\nJWT_SECRET=topsecret\n", encoding="utf-8")
    (repo / "package.json").write_text(
        '{"name":"live-nest-api","dependencies":{"@nestjs/core":"11.0.0","prisma":"6.0.0"}}',
        encoding="utf-8",
    )

    proj_res = client.post("/api/projects", json={"path": str(repo)})
    assert proj_res.status_code == 200
    project_id = proj_res.json()["id"]

    # Fake LLM diagnosis so test runs offline deterministically
    async def fake_invoke(spec: ProviderSpec, *args, **kwargs) -> dict[str, Any]:
        return {
            "content": "1. Root Cause: Missing DB migration for User.role column.\n2. Run npx prisma migrate deploy.",
            "prompt_tokens": 120,
            "completion_tokens": 60,
        }

    monkeypatch.setattr(test_router, "_invoke_provider", fake_invoke)

    noisy_log = (
        "\x1b[31mError: P2022 The column `users.role` does not exist in the current database.\x1b[0m\n"
        + ("    at process.processTicksAndRejections (node:internal/process/task_queues:95:5)\n" * 40)
        + "    at UsersService.findAll (src/users/users.service.ts:42:18)\n"
    )

    triage = client.post(
        "/api/debug/triage",
        json={
            "project_id": project_id,
            "symptom": "Production API returning 500 after deploy, DB didn't sync",
            "raw_logs": noisy_log,
            "environment": "production",
            "create_task": True,
        },
    )
    assert triage.status_code == 200
    data = triage.json()
    assert data["detected_kind"] == "db_sync"
    assert data["log_compression"]["reduction_pct"] > 50.0
    assert "src/users/users.service.ts:42:18" in data["log_compression"]["suspected_files"]
    assert "REDIS_URL" in data["repo_health"]["missing_env_keys"]
    # Ensure secret values from .env are NEVER leaked in the response!
    assert "topsecret" not in str(data)
    assert "npx prisma migrate status" in data["recommended_checks"]
    assert data["created_task"] is not None
    assert data["created_task"]["task_type"] == "db_sync"
    assert data["created_task"]["assigned_role"] == "debugger"
