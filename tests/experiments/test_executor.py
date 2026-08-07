import sys
from datetime import UTC, datetime
from pathlib import Path

from personal_agent.experiments.commands import CommandRegistry, CommandSpec
from personal_agent.experiments.executor import CancellationToken, CommandExecutor
from personal_agent.experiments.models import (
    CommandCategory,
    ExperimentBudget,
    ExperimentRunStatus,
    ExperimentWorkspace,
    ExperimentWorkspaceStatus,
)
from personal_agent.experiments.path_policy import ExperimentPathPolicy
from personal_agent.experiments.resource_limits import (
    DirectProcessIsolation,
    FailClosedNetworkIsolation,
    FakeNetworkIsolation,
)

_NOW = datetime(2026, 8, 5, tzinfo=UTC)


def setup(
    tmp_path: Path, network: object
) -> tuple[CommandExecutor, ExperimentWorkspace, CommandRegistry]:
    root = tmp_path / "experiments"
    workspace_path = root / "candidate"
    workspace_path.mkdir(parents=True)
    main = tmp_path / "main"
    main.mkdir()
    policy = ExperimentPathPolicy(root, main, ("workspace",), "policy-1")
    command_dir = workspace_path / "workspace"
    command_dir.mkdir()
    (command_dir / "test_sample.py").write_bytes(
        b"import sys\n\ndef test_output():\n    print('out')\n    print('err', file=sys.stderr)\n"
    )
    workspace = ExperimentWorkspace(
        "workspace-1",
        "experiment-1",
        "candidate-1",
        "revision-1",
        "candidate",
        "directory",
        "user-1",
        ExperimentWorkspaceStatus.ACTIVE,
        "remove",
        _NOW,
    )
    command = CommandSpec(
        "test.helper",
        "1",
        CommandCategory.TEST,
        Path(sys.executable),
        ("-m", "pytest", "-q"),
        (),
        "workspace",
        2_000,
        512,
        interpreter_exception=True,
    )
    registry = CommandRegistry((command,))
    executor = CommandExecutor(policy, tmp_path / "artifacts", network, DirectProcessIsolation())  # type: ignore[arg-type]
    return executor, workspace, registry


def budget() -> ExperimentBudget:
    return ExperimentBudget(1, 1, 2_000, 2_000, 512, 1_024, 2_048, 1)


def test_network_isolation_failure_prevents_spawn(tmp_path: Path) -> None:
    executor, workspace, registry = setup(tmp_path, FailClosedNetworkIsolation())
    resolved = registry.resolve("test.helper", "1", {}, budget())
    run, artifacts = executor.execute(resolved, workspace, CancellationToken())
    assert run.status is ExperimentRunStatus.FAILED
    assert artifacts == ()
    assert run.resource_usage["process_started"] is False


def test_executor_captures_bounded_stdout_and_stderr(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy")
    executor, workspace, registry = setup(tmp_path, FakeNetworkIsolation())
    resolved = registry.resolve("test.helper", "1", {}, budget())
    run, artifacts = executor.execute(resolved, workspace, CancellationToken())

    assert run.status is ExperimentRunStatus.PASSED
    assert len(artifacts) == 2
    assert {item.kind.value for item in artifacts} == {"stdout", "stderr"}
    assert all((tmp_path / "artifacts" / item.uri).exists() for item in artifacts)
    assert "secret" not in str(run.resource_usage)
    assert "proxy" not in str(run.resource_usage)
