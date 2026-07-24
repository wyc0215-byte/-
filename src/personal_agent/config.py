"""Environment-backed application settings."""

from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Validated V1 settings with safe local defaults."""

    model_config = SettingsConfigDict(
        env_prefix="PERSONAL_AGENT_",
        case_sensitive=False,
        extra="ignore",
    )

    workspace_root: Path = Path.cwd()
    database_url: str = "sqlite+aiosqlite:///data/personal_agent.db"
    api_token: SecretStr | None = None
    claude_model: str = "claude-sonnet-4-5"
    api_host: Literal["127.0.0.1"] = "127.0.0.1"
    api_port: int = 8000
    app_context_limit: int = 32_000
    rolling_trigger: int = 24_000
    rolling_target: int = 16_000
    reserved_output: int = 4_000
    recent_turns_min: int = 8
    memory_limit: int = 20

    @field_validator("workspace_root")
    @classmethod
    def validate_workspace_root(cls, value: Path) -> Path:
        """Resolve the workspace and require an existing directory."""
        resolved = value.expanduser().resolve()
        if not resolved.is_dir():
            raise ValueError("workspace_root must be an existing directory")
        return resolved
