"""Immutable, registry-derived command plans for isolated experiments."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .commands import CommandRegistry, ResolvedCommand
from .errors import ExperimentContractError, ExperimentContractErrorCode
from .models import ExperimentBudget, canonical_hash, validate_identifier


@dataclass(frozen=True)
class PlannedCommand:
    """A declarative request that can only name a pre-registered command."""

    command_id: str
    version: str
    arguments: Mapping[str, str]

    def __post_init__(self) -> None:
        validate_identifier(self.command_id, "command_id")
        validate_identifier(self.version, "version")
        if not isinstance(self.arguments, Mapping) or not all(
            isinstance(key, str) and isinstance(value, str) for key, value in self.arguments.items()
        ):
            raise ExperimentContractError(
                ExperimentContractErrorCode.COMMAND_ARGUMENT_INVALID,
                "planned command arguments must be string mappings",
            )


@dataclass(frozen=True)
class ExecutionPlan:
    """A frozen plan resolved from a trusted command registry snapshot."""

    commands: tuple[ResolvedCommand, ...]
    registry_snapshot_hash: str
    effective_budget: ExperimentBudget
    plan_hash: str

    @classmethod
    def build(
        cls,
        registry: CommandRegistry,
        commands: tuple[PlannedCommand, ...],
        budget: ExperimentBudget,
    ) -> ExecutionPlan:
        if not commands:
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_SCHEMA,
                "execution plan requires registered commands",
            )
        resolved = tuple(
            registry.resolve(item.command_id, item.version, item.arguments, budget)
            for item in commands
        )
        snapshot_hashes = {item.registry_snapshot_hash for item in resolved}
        if snapshot_hashes != {registry.snapshot_hash}:
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_SCHEMA, "command registry snapshot changed"
            )
        plan_hash = canonical_hash(
            {
                "registry_snapshot_hash": registry.snapshot_hash,
                "budget": {
                    "max_candidates": budget.max_candidates,
                    "max_rounds": budget.max_rounds,
                    "total_timeout_ms": budget.total_timeout_ms,
                    "command_timeout_ms": budget.command_timeout_ms,
                    "max_output_bytes": budget.max_output_bytes,
                    "max_artifact_bytes": budget.max_artifact_bytes,
                    "max_disk_bytes": budget.max_disk_bytes,
                    "max_concurrency": budget.max_concurrency,
                },
                "commands": [
                    {
                        "command_id": item.spec.command_id,
                        "version": item.spec.version,
                        "plan_hash": item.command_plan_hash,
                    }
                    for item in resolved
                ],
            }
        )
        return cls(resolved, registry.snapshot_hash, budget, plan_hash)
