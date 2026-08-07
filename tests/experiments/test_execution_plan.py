import sys
from pathlib import Path

import pytest

from personal_agent.experiments.commands import CommandRegistry, CommandSpec
from personal_agent.experiments.errors import ExperimentContractError
from personal_agent.experiments.execution_plan import ExecutionPlan, PlannedCommand
from personal_agent.experiments.models import CommandCategory, ExperimentBudget


def budget() -> ExperimentBudget:
    return ExperimentBudget(1, 1, 5_000, 2_000, 1_024, 2_048, 4_096, 1)


def registry() -> CommandRegistry:
    return CommandRegistry(
        (
            CommandSpec(
                "project.pytest",
                "1",
                CommandCategory.TEST,
                Path(sys.executable),
                ("-m", "pytest", "-q"),
                (),
                "workspace",
                1_000,
                512,
                interpreter_exception=True,
            ),
        )
    )


def test_execution_plan_is_derived_only_from_registered_commands() -> None:
    item = ExecutionPlan.build(
        registry(), (PlannedCommand("project.pytest", "1", {}),), budget()
    )

    assert len(item.plan_hash) == 64
    assert item.commands[0].spec.command_id == "project.pytest"


def test_execution_plan_rejects_unregistered_command() -> None:
    with pytest.raises(ExperimentContractError):
        ExecutionPlan.build(registry(), (PlannedCommand("shell", "1", {}),), budget())
