"""Environment-backed application settings."""

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _has_environment_value(value: str | None) -> bool:
    return bool(value and value.strip())


def claude_credentials_configured(
    environment: Mapping[str, str] | None = None,
) -> bool:
    """Return whether a complete direct or enterprise credential mode is set."""
    source = os.environ if environment is None else environment
    direct_ready = _has_environment_value(source.get("ANTHROPIC_API_KEY"))
    gateway_ready = _has_environment_value(
        source.get("ANTHROPIC_BASE_URL")
    ) and _has_environment_value(source.get("ANTHROPIC_AUTH_TOKEN"))
    return direct_ready or gateway_ready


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
