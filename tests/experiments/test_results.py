from datetime import UTC, datetime

from personal_agent.experiments.models import (
    CommandCategory,
    CommandEvidence,
    ExperimentRun,
    ExperimentRunStatus,
)
from personal_agent.experiments.results import decision_for, summarize_runs

_NOW = datetime(2026, 8, 5, tzinfo=UTC)
_HASH = "a" * 64


def run(category: CommandCategory, status: ExperimentRunStatus) -> ExperimentRun:
    return ExperimentRun(
        run_id=f"run-{category.value}",
        experiment_id="experiment-1",
        candidate_id="candidate-1",
        command=CommandEvidence("command", _HASH, _HASH, "workspace", category),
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


def test_summaries_separate_categories_and_candidate_failure() -> None:
    baseline = (run(CommandCategory.TEST, ExperimentRunStatus.PASSED),)
    candidate = (run(CommandCategory.TYPE_CHECK, ExperimentRunStatus.FAILED),)
    summary = summarize_runs(candidate)

    assert summary["type_check"]["failed"] == 1
    assert summary["test"]["planned"] == 0
    assert decision_for(baseline, candidate).value == "failed"


def test_baseline_failure_is_inconclusive_not_candidate_regression() -> None:
    baseline = (run(CommandCategory.TEST, ExperimentRunStatus.FAILED),)
    candidate = (run(CommandCategory.TEST, ExperimentRunStatus.PASSED),)
    assert decision_for(baseline, candidate).value == "inconclusive"


def test_timeout_is_publicly_inconclusive_but_retained_in_run_evidence() -> None:
    baseline = (run(CommandCategory.TEST, ExperimentRunStatus.PASSED),)
    candidate = (run(CommandCategory.TEST, ExperimentRunStatus.TIMED_OUT),)

    assert candidate[0].status is ExperimentRunStatus.TIMED_OUT
    assert decision_for(baseline, candidate).value == "inconclusive"
