"""Environment-backed application settings."""

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator, model_validator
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
    """Validated settings; V2 governance is opt-in and fail-closed."""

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

    v2_governance_enabled: bool = False
    experiment_workspace_root: Path | None = None
    experiment_artifact_root: Path | None = None
    experiment_rollback_root: Path | None = None
    experiment_reference_input_root: Path | None = None
    experiment_temp_root: Path | None = None
    experiment_retention_days: int = 7
    experiment_default_result_budget_bytes: int = 4 * 1024 * 1024
    experiment_sandbox_backend: Literal["disabled", "windows_broker"] = "disabled"
    experiment_sandbox_broker_endpoint: str | None = None
    experiment_sandbox_broker_protocol_version: str = "1.0.0"
    experiment_sandbox_broker_binary_sha256: str | None = None
    experiment_sandbox_policy_version: str | None = None
    experiment_sandbox_require_signed_broker: bool = True

    @field_validator("workspace_root")
    @classmethod
    def validate_workspace_root(cls, value: Path) -> Path:
        """Resolve the workspace and require an existing directory."""
        resolved = value.expanduser().resolve()
        if not resolved.is_dir():
            raise ValueError("workspace_root must be an existing directory")
        return resolved

    @model_validator(mode="after")
    def validate_governance_roots(self) -> "Settings":
        """Require non-overlapping controlled roots only when V2 is enabled."""
        if self.experiment_retention_days < 1:
            raise ValueError("experiment_retention_days must be positive")
        if self.experiment_default_result_budget_bytes < 1:
            raise ValueError("experiment_default_result_budget_bytes must be positive")
        if not self.v2_governance_enabled:
            return self
        if self.experiment_sandbox_backend == "windows_broker":
            if (
                not self.experiment_sandbox_broker_endpoint
                or not self.experiment_sandbox_broker_binary_sha256
                or not self.experiment_sandbox_policy_version
            ):
                raise ValueError(
                    "windows_broker requires endpoint, binary hash, and policy version"
                )
            broker_hash = self.experiment_sandbox_broker_binary_sha256
            if len(broker_hash) != 64 or any(
                char not in "0123456789abcdef" for char in broker_hash
            ):
                raise ValueError(
                    "experiment_sandbox_broker_binary_sha256 must be lowercase SHA-256"
                )
        configured = {
            "experiment_workspace_root": self.experiment_workspace_root,
            "experiment_artifact_root": self.experiment_artifact_root,
            "experiment_rollback_root": self.experiment_rollback_root,
            "experiment_reference_input_root": self.experiment_reference_input_root,
            "experiment_temp_root": self.experiment_temp_root,
        }
        if any(path is None for path in configured.values()):
            raise ValueError("all controlled experiment roots are required when V2 is enabled")
        resolved: dict[str, Path] = {}
        for name, path in configured.items():
            assert path is not None
            candidate = path.expanduser().resolve()
            if candidate == self.workspace_root or self.workspace_root in candidate.parents:
                raise ValueError(f"{name} must be outside workspace_root")
            resolved[name] = candidate
            setattr(self, name, candidate)
        roots = tuple(resolved.values())
        if any(
            left == right or left in right.parents or right in left.parents
            for index, left in enumerate(roots)
            for right in roots[index + 1 :]
        ):
            raise ValueError("controlled experiment roots must not overlap")
        return self
