"""Deterministic aggregation of baseline and candidate validation evidence."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from .models import CommandCategory, ExperimentDecision, ExperimentRun, ExperimentRunStatus


def summarize_runs(runs: Iterable[ExperimentRun]) -> dict[str, dict[str, object]]:
    """Return category evidence without ranking or selecting candidates."""
    grouped: dict[CommandCategory, list[ExperimentRun]] = defaultdict(list)
    for run in runs:
        grouped[run.command.category].append(run)
    summary: dict[str, dict[str, object]] = {}
    for category in CommandCategory:
        items = grouped[category]
        summary[category.value] = {
            "planned": len(items),
            "passed": sum(item.status is ExperimentRunStatus.PASSED for item in items),
            "failed": sum(item.status is ExperimentRunStatus.FAILED for item in items),
            "cancelled": sum(item.status is ExperimentRunStatus.CANCELLED for item in items),
            "timed_out": sum(item.status is ExperimentRunStatus.TIMED_OUT for item in items),
            "output_truncated": sum(item.output_truncated for item in items),
            "first_failure_run_id": next(
                (
                    item.run_id
                    for item in items
                    if item.status is not ExperimentRunStatus.PASSED or item.output_truncated
                ),
                None,
            ),
        }
    return summary


def decision_for(
    baseline: tuple[ExperimentRun, ...], candidate: tuple[ExperimentRun, ...]
) -> ExperimentDecision:
    if not baseline or not candidate:
        return ExperimentDecision.INCONCLUSIVE
    if any(run.status is ExperimentRunStatus.CANCELLED for run in (*baseline, *candidate)):
        return ExperimentDecision.CANCELLED
    if any(run.status is ExperimentRunStatus.TIMED_OUT for run in (*baseline, *candidate)):
        return ExperimentDecision.INCONCLUSIVE
    if any(
        run.status is not ExperimentRunStatus.PASSED or run.output_truncated for run in baseline
    ):
        return ExperimentDecision.INCONCLUSIVE
    if any(
        run.status is not ExperimentRunStatus.PASSED or run.output_truncated for run in candidate
    ):
        return ExperimentDecision.FAILED
    return ExperimentDecision.PASSED
