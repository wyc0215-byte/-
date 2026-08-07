import sys
from pathlib import Path

import pytest

from personal_agent.experiments.commands import (
    CommandRegistry,
    CommandSpec,
    PlaceholderKind,
    PlaceholderSpec,
)
from personal_agent.experiments.errors import ExperimentContractError, ExperimentContractErrorCode
from personal_agent.experiments.models import CommandCategory, ExperimentBudget


def budget() -> ExperimentBudget:
    return ExperimentBudget(1, 1, 5_000, 2_000, 1_024, 2_048, 4_096, 1)


def spec() -> CommandSpec:
    return CommandSpec(
        command_id="test.helper",
        version="1",
        category=CommandCategory.TEST,
        executable=Path(sys.executable),
        argv_template=("-m", "pytest", "{target}"),
        placeholders=(PlaceholderSpec("target", PlaceholderKind.RELATIVE_PATH),),
        cwd_relative_path="workspace",
        timeout_ms=1_000,
        max_output_bytes=512,
        interpreter_exception=True,
    )


def test_registry_resolves_only_exact_registered_command() -> None:
    registry = CommandRegistry((spec(),))
    resolved = registry.resolve("test.helper", "1", {"target": "tests/unit"}, budget())

    assert resolved.argv == ("-m", "pytest", "tests/unit")
    assert resolved.evidence.command_id == "test.helper"
    assert len(resolved.command_plan_hash) == 64

    with pytest.raises(ExperimentContractError) as error:
        registry.resolve("unknown", "1", {}, budget())
    assert error.value.reason_code is ExperimentContractErrorCode.COMMAND_UNREGISTERED


@pytest.mark.parametrize("value", ["-q", "../outside", "C:/outside", "tests/{evil}"])
def test_registry_rejects_untrusted_placeholder_arguments(value: str) -> None:
    registry = CommandRegistry((spec(),))
    with pytest.raises(ExperimentContractError):
        registry.resolve("test.helper", "1", {"target": value}, budget())


def test_registry_rejects_unapproved_interpreter_and_script_wrappers(tmp_path: Path) -> None:
    wrapper = tmp_path / "run.cmd"
    wrapper.write_text("echo unsafe", encoding="utf-8")
    with pytest.raises(ExperimentContractError):
        CommandSpec("bad", "1", CommandCategory.TEST, wrapper, ("ignored",), (), "workspace", 1, 1)

    with pytest.raises(ExperimentContractError):
        CommandSpec(
            "bad-python",
            "1",
            CommandCategory.TEST,
            Path(sys.executable),
            ("-c", "pass"),
            (),
            "workspace",
            1,
            1,
        )
