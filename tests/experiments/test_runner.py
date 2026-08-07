from datetime import UTC, datetime
from pathlib import Path

from personal_agent.experiments.idempotency import experiment_fingerprint
from personal_agent.experiments.journal import ExperimentJournal
from personal_agent.experiments.models import (
    CommandCategory,
    CommandEvidence,
    ExperimentRun,
    ExperimentRunStatus,
)
from personal_agent.experiments.runner import ExperimentRunner

_NOW = datetime(2026, 8, 5, tzinfo=UTC)
_HASH = "a" * 64


def material() -> dict[str, object]:
    return {
        "project_revision": _HASH,
        "module_proposal_hash": "b" * 64,
        "candidate_patch_hashes": {"candidate-1": "c" * 64, "candidate-2": "d" * 64},
        "approved_source_snapshot_hash": "e" * 64,
        "evaluation_plan_hash": "f" * 64,
        "command_registry_snapshot_hash": "0" * 64,
        "policy_snapshot_hash": "1" * 64,
        "scope_snapshot_hash": "2" * 64,
        "execution_approval_request_hash": "3" * 64,
    }


def run(candidate: str | None, status: ExperimentRunStatus) -> ExperimentRun:
    return ExperimentRun(
        run_id=f"run-{candidate or 'baseline'}",
        experiment_id="experiment-1",
        candidate_id=candidate,
        command=CommandEvidence("test", _HASH, _HASH, "workspace", CommandCategory.TEST),
        started_at=_NOW,
        finished_at=_NOW,
        timeout_ms=1_000,
        cancel_requested=status is ExperimentRunStatus.CANCELLED,
        exit_code=0 if status is ExperimentRunStatus.PASSED else 1,
        stdout_artifact_id=None,
        stderr_artifact_id=None,
        output_truncated=False,
        resource_usage={},
        status=status,
    )


class FakeExecutor:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def baseline(self) -> tuple[ExperimentRun, ...]:
        self.calls.append("baseline")
        return (run(None, ExperimentRunStatus.PASSED),)

    def candidate(self, candidate_id: str) -> tuple[ExperimentRun, ...]:
        self.calls.append(candidate_id)
        status = (
            ExperimentRunStatus.FAILED
            if candidate_id == "candidate-1"
            else ExperimentRunStatus.PASSED
        )
        return (run(candidate_id, status),)

    def cleanup(self) -> None:
        self.calls.append("cleanup")


def test_runner_persists_baseline_then_independent_candidates_and_replays(tmp_path: Path) -> None:
    executor = FakeExecutor()
    runner = ExperimentRunner(ExperimentJournal(tmp_path / "journal"))
    outcomes = runner.run(
        idempotency_material=material(),
        candidate_ids=("candidate-1", "candidate-2"),
        executor=executor,
        total_timeout_ms=5_000,
    )

    assert [item.decision.value for item in outcomes] == ["failed", "passed"]
    assert executor.calls == ["baseline", "candidate-1", "candidate-2", "cleanup"]

    replay = runner.run(
        idempotency_material=material(),
        candidate_ids=("candidate-1", "candidate-2"),
        executor=executor,
        total_timeout_ms=5_000,
    )
    assert [item.decision.value for item in replay] == ["failed", "passed"]
    assert executor.calls == ["baseline", "candidate-1", "candidate-2", "cleanup"]
    assert (
        ExperimentJournal(tmp_path / "journal").record(experiment_fingerprint(material()))["status"]
        == "terminal"
    )
