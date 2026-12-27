from pathlib import Path
from typing import Literal
from pydantic import BaseModel, Field, SecretStr, model_validator

from agent.helper.env import getenv_ensure_type as env


class Settings(BaseModel):
    provider: Literal["ollama", "local", "api", "demo"] = "ollama"
    base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3.5:9b-q8_0"
    api_key: SecretStr = SecretStr("")
    json_mode: bool = True
    temperature: float = Field(0.1, ge=0, le=2)
    max_tokens: int = Field(1024, ge=64, le=8192)
    ollama_think: bool = False
    ollama_context: int = Field(8192, ge=1024, le=131072)
    max_prompt_bytes: int = Field(20000, ge=1024, le=1000000)
    llm_timeout: float = Field(120, gt=0, le=600)
    llm_retries: int = Field(1, ge=0, le=5)
    tool_timeout: float = Field(5, gt=0, le=60)
    tool_retries: int = Field(2, ge=0, le=5)
    max_steps: int = Field(10, ge=1, le=100)
    run_timeout: float = Field(600, gt=0, le=3600)
    approval_ttl: float = Field(86400, gt=0, le=604800)
    database_path: Path = Path("data/ops_agent.sqlite")
    log_level: str = "INFO"

    @model_validator(mode="after")
    def valid_provider(self) -> "Settings":
        if not self.base_url.startswith(("http://", "https://")) or not self.model.strip():
            raise ValueError("Configure a valid LLM_BASE_URL and LLM_MODEL")
        if self.provider == "api" and not self.api_key.get_secret_value():
            raise ValueError("LLM_API_KEY is required for api mode")
        if self.provider == "ollama" and self.max_tokens >= self.ollama_context:
            raise ValueError("LLM_MAX_TOKENS must be less than LLM_OLLAMA_CONTEXT")
        return self


def load_settings() -> Settings:
    provider = env("LLM_PROVIDER", str, "ollama")
    default_url = "http://127.0.0.1:11434" if provider == "ollama" else "http://127.0.0.1:11434/v1"
    return Settings(
        provider=provider,
        base_url=env("LLM_BASE_URL", str, default_url).rstrip("/"),
        model=env("LLM_MODEL", str, "qwen3.5:9b-q8_0"),
        api_key=SecretStr(env("LLM_API_KEY", str, "")),
        json_mode=env("LLM_JSON_MODE", bool, True),
        temperature=env("LLM_TEMPERATURE", float, 0.1),
        max_tokens=env("LLM_MAX_TOKENS", int, 1024),
        ollama_think=env("LLM_OLLAMA_THINK", bool, False),
        ollama_context=env("LLM_OLLAMA_CONTEXT", int, 8192),
        max_prompt_bytes=env("AGENT_MAX_PROMPT_BYTES", int, 20000),
        llm_timeout=env("LLM_TIMEOUT_SECONDS", float, 120.0),
        llm_retries=env("LLM_MAX_RETRIES", int, 1),
        tool_timeout=env("TOOL_TIMEOUT_SECONDS", float, 5.0),
        tool_retries=env("TOOL_MAX_RETRIES", int, 2),
        max_steps=env("AGENT_MAX_STEPS", int, 10),
        run_timeout=env("AGENT_TIMEOUT_SECONDS", float, 600.0),
        approval_ttl=env("APPROVAL_TTL_SECONDS", float, 86400.0),
        database_path=Path(env("DATABASE_PATH", str, "data/ops_agent.sqlite")),
        log_level=env("LOG_LEVEL", str, "INFO"),
    )
