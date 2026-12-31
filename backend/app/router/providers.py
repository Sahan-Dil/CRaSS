import asyncio
import importlib.util
import json
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import httpx

from app.config import Settings
from app.db.database import OfficeDB
from app.db.schemas import AgentRole


def _find_cli_binary(name: str) -> Optional[str]:
    """Finds `agy` or `claude` on PATH or standard Windows user install locations."""
    found = shutil.which(name)
    if found:
        return found
    low = name.lower()
    candidates: list[Path] = []
    if low in ("agy", "agy.exe"):
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            candidates.append(Path(local_app) / "agy" / "bin" / "agy.exe")
    elif low in ("claude", "claude.exe"):
        home = Path.home()
        candidates.append(home / ".local" / "bin" / "claude.exe")
    for c in candidates:
        if c.exists() and c.is_file():
            return str(c)
    return None


class RouterError(RuntimeError):
    """Base error for multi-provider routing failures."""


class BudgetExceededError(RouterError):
    """Raised when a task token limit or daily cloud spend limit is reached."""


class NoAvailableProviderError(RouterError):
    """Raised when every candidate provider in a role chain fails or is unconfigured."""


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    display_name: str
    kind: str  # openai_compat | gemini_native | antigravity_sdk | claude_code_cli | anthropic_api | ollama_local
    tier: str  # free | local | cheap_paid | flagship
    is_private: bool  # False for public free tiers that may log prompts
    base_url: str
    model: str
    api_key: str
    input_cost_per_1m: float = 0.0
    output_cost_per_1m: float = 0.0

    @property
    def is_paid(self) -> bool:
        return self.input_cost_per_1m > 0.0 or self.output_cost_per_1m > 0.0

    def is_configured(self) -> bool:
        if self.kind == "antigravity_sdk":
            if _find_cli_binary(self.base_url) is not None:
                return True
            try:
                return (
                    importlib.util.find_spec("google.antigravity") is not None
                    and bool(self.api_key)
                )
            except ModuleNotFoundError:
                return False
        if self.kind == "claude_code_cli":
            return _find_cli_binary(self.base_url) is not None
        if self.kind == "ollama_local":
            return bool(self.base_url)
        return bool(self.api_key)


class MultiProviderRouter:
    """
    Unified, credit-safe multi-provider router with:
    - Independent live toggles for Claude Code Pro AND Google One Pro (Antigravity)
    - Seamless fallback to FREE (NVIDIA NIM, Gemini AI Studio, Groq, OpenRouter :free)
      and ULTRA-CHEAP PAID (DeepSeek, OpenRouter, OpenAI, Anthropic API) + optional Ollama
    - Daily USD cost caps and per-task cloud token ceilings persisted in SQLite
    """

    def __init__(self, db: OfficeDB, cfg: Settings):
        self.db = db
        self.cfg = cfg

    # ---- Runtime Toggle Settings (SQLite overrides .env defaults) ----

    def get_runtime_settings(self) -> dict[str, Any]:
        stored = self.db.get_all_settings()
        return {
            "enable_claude_code_pro": bool(
                stored.get("enable_claude_code_pro", self.cfg.enable_claude_code_pro)
            ),
            "enable_google_one_pro": bool(
                stored.get("enable_google_one_pro", self.cfg.enable_google_one_pro)
            ),
            "prefer_free_tier": bool(
                stored.get("prefer_free_tier", self.cfg.prefer_free_tier)
            ),
            "max_daily_cloud_cost_usd": float(
                stored.get("max_daily_cloud_cost_usd", self.cfg.max_daily_cloud_cost_usd)
            ),
            "max_task_cloud_tokens": int(
                stored.get("max_task_cloud_tokens", self.cfg.max_task_cloud_tokens)
            ),
            "compress_logs_with_tier1": bool(
                stored.get("compress_logs_with_tier1", self.cfg.compress_logs_with_tier1)
            ),
            "workspace_root": str(
                stored.get("workspace_root", self.cfg.projects_root)
            ),
        }

    def update_runtime_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        for key, value in updates.items():
            if value is not None:
                self.db.set_setting(key, value)
        return self.get_runtime_settings()

    # ---- Provider Catalog ----

    def catalog(self) -> dict[str, ProviderSpec]:
        c = self.cfg
        return {
            "claude_code_pro": ProviderSpec(
                id="claude_code_pro",
                display_name="Claude Code Pro (CLI Subscription)",
                kind="claude_code_cli",
                tier="flagship",
                is_private=True,
                base_url=c.claude_code_cli,
                model="claude-code-pro",
                api_key="",
                input_cost_per_1m=0.0,
                output_cost_per_1m=0.0,
            ),
            "antigravity_pro": ProviderSpec(
                id="antigravity_pro",
                display_name="Google One Pro (Antigravity Neon High)",
                kind="antigravity_sdk",
                tier="flagship",
                is_private=True,
                base_url=c.agy_cli,
                model=c.agy_pro_model,
                api_key=c.gemini_api_key,
                input_cost_per_1m=0.0,
                output_cost_per_1m=0.0,
            ),
            "antigravity_fast": ProviderSpec(
                id="antigravity_fast",
                display_name="Google One Pro (Antigravity Neon Medium)",
                kind="antigravity_sdk",
                tier="flagship",
                is_private=True,
                base_url=c.agy_cli,
                model=c.agy_fast_model,
                api_key=c.gemini_api_key,
                input_cost_per_1m=0.0,
                output_cost_per_1m=0.0,
            ),
            "anthropic_api": ProviderSpec(
                id="anthropic_api",
                display_name="Anthropic Claude API",
                kind="anthropic_api",
                tier="flagship",
                is_private=True,
                base_url="https://api.anthropic.com/v1/messages",
                model=c.anthropic_model,
                api_key=c.anthropic_api_key,
                input_cost_per_1m=3.00,
                output_cost_per_1m=15.00,
            ),
            "nvidia_nim": ProviderSpec(
                id="nvidia_nim",
                display_name="NVIDIA NIM (Free DeepSeek/Qwen)",
                kind="openai_compat",
                tier="free",
                is_private=False,
                base_url="https://integrate.api.nvidia.com/v1",
                model=c.nvidia_nim_model,
                api_key=c.nvidia_nim_api_key,
            ),
            "gemini_strong": ProviderSpec(
                id="gemini_strong",
                display_name="Google AI Studio (Free Gemini 3 Flash)",
                kind="gemini_native",
                tier="free",
                is_private=False,
                base_url="https://generativelanguage.googleapis.com/v1beta",
                model=c.gemini_strong_model,
                api_key=c.gemini_api_key,
            ),
            "gemini_free": ProviderSpec(
                id="gemini_free",
                display_name="Google AI Studio (Fast Flash-Lite)",
                kind="gemini_native",
                tier="free",
                is_private=False,
                base_url="https://generativelanguage.googleapis.com/v1beta",
                model=c.gemini_free_model,
                api_key=c.gemini_api_key,
            ),
            "groq_free": ProviderSpec(
                id="groq_free",
                display_name="Groq (Free Ultra-Fast 70B)",
                kind="openai_compat",
                tier="free",
                is_private=False,
                base_url="https://api.groq.com/openai/v1",
                model=c.groq_free_model,
                api_key=c.groq_api_key,
            ),
            "openrouter_strong_free": ProviderSpec(
                id="openrouter_strong_free",
                display_name="OpenRouter (Free 550B Coder)",
                kind="openai_compat",
                tier="free",
                is_private=False,
                base_url="https://openrouter.ai/api/v1",
                model=c.openrouter_strong_free_model,
                api_key=c.openrouter_api_key,
            ),
            "openrouter_free": ProviderSpec(
                id="openrouter_free",
                display_name="OpenRouter (:free Auto Pool)",
                kind="openai_compat",
                tier="free",
                is_private=False,
                base_url="https://openrouter.ai/api/v1",
                model=c.openrouter_free_model,
                api_key=c.openrouter_api_key,
            ),
            "deepseek_fast": ProviderSpec(
                id="deepseek_fast",
                display_name="DeepSeek Flash (Ultra-Cheap)",
                kind="openai_compat",
                tier="cheap_paid",
                is_private=True,
                base_url="https://api.deepseek.com/v1",
                model=c.deepseek_fast_model,
                api_key=c.deepseek_api_key,
                input_cost_per_1m=0.20,
                output_cost_per_1m=0.80,
            ),
            "deepseek_pro": ProviderSpec(
                id="deepseek_pro",
                display_name="DeepSeek Pro / Reasoner",
                kind="openai_compat",
                tier="cheap_paid",
                is_private=True,
                base_url="https://api.deepseek.com/v1",
                model=c.deepseek_pro_model,
                api_key=c.deepseek_api_key,
                input_cost_per_1m=0.70,
                output_cost_per_1m=2.20,
            ),
            "openrouter_paid": ProviderSpec(
                id="openrouter_paid",
                display_name="OpenRouter (Paid Multi-Model)",
                kind="openai_compat",
                tier="cheap_paid",
                is_private=True,
                base_url="https://openrouter.ai/api/v1",
                model=c.openrouter_paid_model,
                api_key=c.openrouter_api_key,
                input_cost_per_1m=0.75,
                output_cost_per_1m=2.40,
            ),
            "openai_fast": ProviderSpec(
                id="openai_fast",
                display_name="OpenAI Mini",
                kind="openai_compat",
                tier="cheap_paid",
                is_private=True,
                base_url="https://api.openai.com/v1",
                model=c.openai_fast_model,
                api_key=c.openai_api_key,
                input_cost_per_1m=0.15,
                output_cost_per_1m=0.60,
            ),
            "openai_pro": ProviderSpec(
                id="openai_pro",
                display_name="OpenAI Flagship",
                kind="openai_compat",
                tier="flagship",
                is_private=True,
                base_url="https://api.openai.com/v1",
                model=c.openai_pro_model,
                api_key=c.openai_api_key,
                input_cost_per_1m=2.50,
                output_cost_per_1m=10.00,
            ),
            "ollama_local": ProviderSpec(
                id="ollama_local",
                display_name="Ollama Local (Optional)",
                kind="ollama_local",
                tier="local",
                is_private=True,
                base_url=f"{c.ollama_base_url.rstrip('/')}/v1",
                model=c.ollama_local_model,
                api_key="ollama",
            ),
        }

    def get_role_chain(
        self,
        role: AgentRole | str,
        require_private: bool = False,
    ) -> list[ProviderSpec]:
        """Returns the ordered failover chain for a role honoring live Pro toggles."""
        role_val = role.value if isinstance(role, AgentRole) else str(role)
        rt = self.get_runtime_settings()
        cat = self.catalog()

        if role_val in ("tech_lead", "sse", "debugger"):
            order: list[str] = []
            if rt["enable_claude_code_pro"]:
                order.append("claude_code_pro")
            if rt["enable_google_one_pro"]:
                order.append("antigravity_pro")
            if rt["prefer_free_tier"] and not require_private:
                order.extend(["nvidia_nim", "gemini_strong", "openrouter_strong_free", "gemini_free", "openrouter_free"])
            order.extend([
                "deepseek_pro",
                "openrouter_paid",
                "anthropic_api",
                "openai_pro",
                "deepseek_fast",
                "ollama_local",
            ])
        elif role_val == "se":
            order = []
            if rt["enable_claude_code_pro"]:
                order.append("claude_code_pro")
            if rt["enable_google_one_pro"]:
                order.extend(["antigravity_pro", "antigravity_fast"])
            if rt["prefer_free_tier"] and not require_private:
                order.extend(["nvidia_nim", "gemini_strong", "openrouter_strong_free", "gemini_free", "openrouter_free", "groq_free"])
            order.extend(["deepseek_fast", "openai_fast", "openrouter_paid", "ollama_local"])
        elif role_val == "qa":
            order = []
            if rt["enable_claude_code_pro"]:
                order.append("claude_code_pro")
            if rt["enable_google_one_pro"]:
                order.extend(["antigravity_fast", "antigravity_pro"])
            if rt["prefer_free_tier"] and not require_private:
                order.extend(["nvidia_nim", "gemini_strong", "openrouter_strong_free", "gemini_free", "openrouter_free", "groq_free"])
            order.extend(["deepseek_fast", "openai_fast", "openrouter_paid", "ollama_local"])
        else:  # documenter / log compression / lightweight tasks
            order = []
            if not require_private:
                order.extend(["groq_free", "gemini_free", "openrouter_free", "nvidia_nim"])
            order.extend(["ollama_local", "deepseek_fast", "openai_fast"])

        seen: set[str] = set()
        chain: list[ProviderSpec] = []
        for pid in order:
            if pid in seen or pid not in cat:
                continue
            spec = cat[pid]
            if require_private and not spec.is_private:
                continue
            seen.add(pid)
            chain.append(spec)
        return chain

    def list_provider_status(self) -> dict[str, Any]:
        rt = self.get_runtime_settings()
        cat = self.catalog()
        daily = self.db.get_daily_usage_summary()
        providers = []
        for pid, spec in cat.items():
            enabled = True
            if pid == "claude_code_pro" and not rt["enable_claude_code_pro"]:
                enabled = False
            if pid in ("antigravity_pro", "antigravity_fast") and not rt["enable_google_one_pro"]:
                enabled = False
            providers.append(
                {
                    "id": spec.id,
                    "display_name": spec.display_name,
                    "tier": spec.tier,
                    "model": spec.model,
                    "is_paid": spec.is_paid,
                    "is_private": spec.is_private,
                    "configured": spec.is_configured(),
                    "enabled": enabled,
                }
            )
        return {
            "runtime_settings": rt,
            "daily_usage": daily,
            "providers": providers,
            "role_chains": {
                r: [s.id for s in self.get_role_chain(r)]
                for r in ("tech_lead", "sse", "debugger", "se", "qa", "documenter")
            },
        }

    # ---- Provider Invocation Adapters ----

    @staticmethod
    def _estimate_cost(spec: ProviderSpec, prompt_tokens: int, completion_tokens: int) -> float:
        return round(
            (prompt_tokens / 1_000_000.0) * spec.input_cost_per_1m
            + (completion_tokens / 1_000_000.0) * spec.output_cost_per_1m,
            6,
        )

    async def _invoke_provider(
        self,
        spec: ProviderSpec,
        system_prompt: str,
        prompt: str,
        temperature: float,
        max_tokens: int,
    ) -> dict[str, Any]:
        if spec.kind == "claude_code_cli":
            return await self._call_claude_code_cli(spec, system_prompt, prompt)
        if spec.kind == "antigravity_sdk":
            return await self._call_antigravity(spec, system_prompt, prompt)
        if spec.kind == "anthropic_api":
            return await self._call_anthropic_api(spec, system_prompt, prompt, temperature, max_tokens)
        if spec.kind == "gemini_native":
            return await self._call_gemini_native(spec, system_prompt, prompt, temperature, max_tokens)
        return await self._call_openai_compat(spec, system_prompt, prompt, temperature, max_tokens)

    async def _call_claude_code_cli(
        self, spec: ProviderSpec, system_prompt: str, prompt: str
    ) -> dict[str, Any]:
        """Headless Claude Code Pro CLI adapter (`claude -p ... --output-format json`)."""
        cli = _find_cli_binary(spec.base_url)
        if not cli:
            raise RouterError("Claude Code CLI ('claude') not found.")
        combined = f"System Instructions:\n{system_prompt}\n\nRequest:\n{prompt}"
        proc = await asyncio.create_subprocess_exec(
            cli,
            "-p",
            combined,
            "--output-format",
            "json",
            "--permission-mode",
            "dontAsk",
            "--max-turns",
            str(self.cfg.claude_code_max_turns),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=120.0)
        stdout = stdout_b.decode("utf-8", errors="replace").strip()
        stderr = stderr_b.decode("utf-8", errors="replace").strip()
        if proc.returncode != 0:
            raise RouterError(f"claude CLI failed (code {proc.returncode}): {stderr or stdout[:240]}")

        text = stdout
        try:
            parsed = json.loads(stdout)
            if isinstance(parsed, dict):
                if parsed.get("is_error"):
                    raise RouterError(f"claude CLI error: {parsed.get('result', 'unknown')}")
                text = str(parsed.get("result") or stdout).strip()
        except json.JSONDecodeError:
            pass

        return {
            "content": text,
            "prompt_tokens": max(1, len(combined) // 4),
            "completion_tokens": max(1, len(text) // 4),
        }

    async def _call_anthropic_api(
        self,
        spec: ProviderSpec,
        system_prompt: str,
        prompt: str,
        temperature: float,
        max_tokens: int,
    ) -> dict[str, Any]:
        headers = {
            "x-api-key": spec.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        body = {
            "model": spec.model,
            "system": system_prompt,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": [{"role": "user", "content": prompt}],
        }
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(spec.base_url, headers=headers, json=body)
            if resp.status_code >= 400:
                raise RouterError(f"HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
        blocks = data.get("content") or []
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
        usage = data.get("usage") or {}
        return {
            "content": text,
            "prompt_tokens": int(usage.get("input_tokens") or max(1, len(prompt) // 4)),
            "completion_tokens": int(usage.get("output_tokens") or max(1, len(text) // 4)),
        }

    async def _call_antigravity(
        self, spec: ProviderSpec, system_prompt: str, prompt: str
    ) -> dict[str, Any]:
        """
        Antigravity / Google One Pro adapter:
        1. Uses installed `agy` CLI (`agy -p ... --output-format json --model <neon>`)
           signed directly into your Google One Pro subscription.
        2. Fallback: `google-antigravity` Python SDK using strong free Gemini model (never flash-lite).
        """
        agy_cli = _find_cli_binary(spec.base_url)
        if agy_cli:
            combined = f"System Instructions:\n{system_prompt}\n\nRequest:\n{prompt}"
            proc = await asyncio.create_subprocess_exec(
                agy_cli,
                "-p",
                combined,
                "--output-format",
                "json",
                "--disable-slash-commands",
                "--model",
                spec.model,
                "--print-timeout",
                "120s",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=135.0)
            stdout = stdout_b.decode("utf-8", errors="replace").strip()
            stderr = stderr_b.decode("utf-8", errors="replace").strip()
            if proc.returncode == 0 and stdout:
                text = stdout
                in_tok = max(1, len(combined) // 4)
                out_tok = max(1, len(stdout) // 4)
                try:
                    # Parse last JSON object line in case CLI emitted progress notices
                    json_line = next(
                        (ln for ln in reversed(stdout.splitlines()) if ln.strip().startswith("{")),
                        stdout,
                    )
                    parsed = json.loads(json_line)
                    if isinstance(parsed, dict):
                        if parsed.get("status") not in (None, "SUCCESS"):
                            raise RouterError(f"agy status={parsed.get('status')}: {parsed.get('error', '')}")
                        text = str(parsed.get("response") or parsed.get("result") or stdout).strip()
                        usage = parsed.get("usage") or {}
                        if usage.get("input_tokens"):
                            in_tok = int(usage["input_tokens"])
                        if usage.get("output_tokens"):
                            out_tok = int(usage["output_tokens"])
                except json.JSONDecodeError:
                    pass
                return {
                    "content": text,
                    "prompt_tokens": in_tok,
                    "completion_tokens": out_tok,
                }
            if not spec.api_key:
                raise RouterError(f"agy CLI failed (code {proc.returncode}): {stderr or stdout[:220]}")

        try:
            has_sdk = importlib.util.find_spec("google.antigravity") is not None
        except ModuleNotFoundError:
            has_sdk = False
        if not has_sdk or not spec.api_key:
            raise RouterError(
                "Antigravity CLI ('agy') failed/unavailable and SDK fallback needs GEMINI_API_KEY."
            )

        from google.antigravity import Agent, LocalAgentConfig  # type: ignore

        config = LocalAgentConfig(
            system_instructions=system_prompt,
            api_key=spec.api_key,
            model=self.cfg.gemini_strong_model,
        )
        chunks: list[str] = []
        async with Agent(config) as agent:
            response = await agent.chat(prompt)
            async for token in response:
                chunks.append(str(token))
        text = "".join(chunks).strip()
        return {
            "content": text,
            "prompt_tokens": max(1, (len(system_prompt) + len(prompt)) // 4),
            "completion_tokens": max(1, len(text) // 4),
        }

    async def _call_gemini_native(
        self,
        spec: ProviderSpec,
        system_prompt: str,
        prompt: str,
        temperature: float,
        max_tokens: int,
    ) -> dict[str, Any]:
        url = f"{spec.base_url}/models/{spec.model}:generateContent?key={spec.api_key}"
        body = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
            },
        }
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(url, json=body)
            if resp.status_code >= 400:
                raise RouterError(f"HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()

        candidates = data.get("candidates") or []
        parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
        text = "".join(p.get("text", "") for p in parts).strip()
        usage = data.get("usageMetadata") or {}
        return {
            "content": text,
            "prompt_tokens": int(usage.get("promptTokenCount") or max(1, len(prompt) // 4)),
            "completion_tokens": int(usage.get("candidatesTokenCount") or max(1, len(text) // 4)),
        }

    async def _call_openai_compat(
        self,
        spec: ProviderSpec,
        system_prompt: str,
        prompt: str,
        temperature: float,
        max_tokens: int,
    ) -> dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        if spec.api_key:
            headers["Authorization"] = f"Bearer {spec.api_key}"
        if "openrouter.ai" in spec.base_url:
            headers["HTTP-Referer"] = "https://github.com/Sahan-Dil/CRaSS"
            headers["X-Title"] = "CRaSS Virtual AI Office"

        payload: dict[str, Any] = {
            "model": spec.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        timeout = 12.0 if spec.kind == "ollama_local" else 45.0
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                f"{spec.base_url.rstrip('/')}/chat/completions",
                headers=headers,
                json=payload,
            )
            if resp.status_code >= 400:
                raise RouterError(f"HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()

        choices = data.get("choices") or []
        text = (choices[0].get("message", {}).get("content") or "").strip() if choices else ""
        usage = data.get("usage") or {}
        return {
            "content": text,
            "prompt_tokens": int(usage.get("prompt_tokens") or max(1, len(prompt) // 4)),
            "completion_tokens": int(usage.get("completion_tokens") or max(1, len(text) // 4)),
        }

    # ---- Main Failover + Guardrail Completion Method ----

    async def complete(
        self,
        role: AgentRole | str,
        prompt: str,
        system_prompt: str = "You are a concise, accurate software engineering specialist.",
        temperature: float = 0.1,
        max_tokens: int = 2048,
        project_id: Optional[int] = None,
        task_id: Optional[int] = None,
        require_private: bool = False,
        preferred_provider: Optional[str] = None,
    ) -> dict[str, Any]:
        role_val = role.value if isinstance(role, AgentRole) else str(role)
        rt = self.get_runtime_settings()
        daily = self.db.get_daily_usage_summary()
        daily_cost = float(daily["total_cost_usd"])
        paid_budget_exhausted = daily_cost >= rt["max_daily_cloud_cost_usd"]

        task_cloud_exhausted = False
        if task_id is not None:
            task = self.db.get_task(task_id)
            if task and int(task["cloud_tokens"]) >= rt["max_task_cloud_tokens"]:
                task_cloud_exhausted = True

        chain = self.get_role_chain(role_val, require_private=require_private)
        if preferred_provider:
            pid = preferred_provider.removeprefix("provider:").strip()
            cat = self.catalog()
            if pid in cat and not (require_private and not cat[pid].is_private):
                chain = [cat[pid]] + [s for s in chain if s.id != pid]
        attempts: list[dict[str, Any]] = []

        for spec in chain:
            if not spec.is_configured():
                attempts.append({"provider": spec.id, "skipped": "not_configured"})
                continue

            if spec.tier != "local" and task_cloud_exhausted:
                attempts.append({"provider": spec.id, "skipped": "task_cloud_token_cap_reached"})
                continue

            if spec.is_paid and paid_budget_exhausted:
                attempts.append({"provider": spec.id, "skipped": "daily_paid_budget_reached"})
                continue

            t0 = time.perf_counter()
            try:
                res = await self._invoke_provider(spec, system_prompt, prompt, temperature, max_tokens)
                latency_ms = int((time.perf_counter() - t0) * 1000)
                cost = self._estimate_cost(spec, res["prompt_tokens"], res["completion_tokens"])
                self.db.record_usage(
                    role=role_val,
                    provider=spec.id,
                    model=spec.model,
                    tier=spec.tier,
                    prompt_tokens=res["prompt_tokens"],
                    completion_tokens=res["completion_tokens"],
                    cost_usd=cost,
                    latency_ms=latency_ms,
                    project_id=project_id,
                    task_id=task_id,
                )
                return {
                    "content": res["content"],
                    "provider": spec.id,
                    "model": spec.model,
                    "tier": spec.tier,
                    "prompt_tokens": res["prompt_tokens"],
                    "completion_tokens": res["completion_tokens"],
                    "cost_usd": cost,
                    "latency_ms": latency_ms,
                    "attempts": attempts,
                }
            except Exception as exc:
                attempts.append({"provider": spec.id, "error": str(exc)[:240]})
                continue

        if paid_budget_exhausted or task_cloud_exhausted:
            raise BudgetExceededError(
                f"Cloud budget/token cap reached and no free/local fallback succeeded. Attempts: {attempts}"
            )
        raise NoAvailableProviderError(
            f"No provider succeeded for role '{role_val}'. Enable a Pro toggle or add a free/paid API key in .env. Attempts: {attempts}"
        )
