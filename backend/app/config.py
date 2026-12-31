from pathlib import Path
from typing import Literal
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    hardware_profile: Literal["LAPTOP_16GB", "BALANCED", "GPU_24GB"] = "LAPTOP_16GB"
    office_backend_port: int = 8100
    office_ui_port: int = 3100

    projects_root: str = "D:/Projects"
    database_path: str = str(REPO_ROOT / "data" / "office.db")
    templates_dir: str = str(REPO_ROOT / "templates")
    skills_dir: str = str(REPO_ROOT / "skills")
    knowledge_dir: str = str(REPO_ROOT / "knowledge")
    workspaces_dir: str = str(REPO_ROOT / "workspaces")

    # Live runtime toggles (initial defaults; overridden by SQLite office_settings)
    enable_claude_code_pro: bool = False
    enable_google_one_pro: bool = True
    prefer_free_tier: bool = True

    # Pro CLI settings (uses your local Google One Pro `agy` & Claude Pro `claude` logins)
    agy_cli: str = "agy"
    agy_pro_model: str = "gemini-4-neon-high"
    agy_fast_model: str = "gemini-4-neon-medium"
    claude_code_cli: str = "claude"
    claude_code_max_turns: int = 3
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-4-5"

    # Free permanent API pool
    nvidia_nim_api_key: str = ""
    nvidia_nim_model: str = "deepseek-ai/deepseek-v4-pro"

    gemini_api_key: str = ""
    gemini_strong_model: str = "gemini-3-flash-preview"
    gemini_free_model: str = "gemini-3.1-flash-lite"

    groq_api_key: str = ""
    groq_free_model: str = "llama-3.3-70b-versatile"

    openrouter_api_key: str = ""
    openrouter_strong_free_model: str = "nvidia/nemotron-3-ultra-550b-a55b:free"
    openrouter_free_model: str = "openrouter/free"
    openrouter_paid_model: str = "deepseek/deepseek-v4-pro"

    # Ultra-cheap paid APIs
    deepseek_api_key: str = ""
    deepseek_fast_model: str = "deepseek-chat"
    deepseek_pro_model: str = "deepseek-reasoner"

    openai_api_key: str = ""
    openai_fast_model: str = "gpt-4o-mini"
    openai_pro_model: str = "gpt-4o"

    # Optional Local Ollama
    ollama_base_url: str = "http://localhost:11434"
    ollama_local_model: str = "qwen2.5-coder:3b"
    ollama_num_ctx: int = 8192

    # Credit & Token Guardrails
    max_gate_retries: int = 3
    max_task_cloud_tokens: int = 150000
    max_daily_cloud_cost_usd: float = 2.00
    compress_logs_with_tier1: bool = True

    def resolved_db_path(self) -> Path:
        p = Path(self.database_path)
        if not p.is_absolute():
            p = (REPO_ROOT / p).resolve()
        return p

    def resolved_templates_dir(self) -> Path:
        p = Path(self.templates_dir)
        if not p.is_absolute():
            p = (REPO_ROOT / p).resolve()
        return p

    def resolved_skills_dir(self) -> Path:
        p = Path(self.skills_dir)
        if not p.is_absolute():
            p = (REPO_ROOT / p).resolve()
        return p

    def resolved_knowledge_dir(self) -> Path:
        p = Path(self.knowledge_dir)
        if not p.is_absolute():
            p = (REPO_ROOT / p).resolve()
        return p

    def resolved_workspaces_dir(self) -> Path:
        p = Path(self.workspaces_dir)
        if not p.is_absolute():
            p = (REPO_ROOT / p).resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p


settings = Settings()
