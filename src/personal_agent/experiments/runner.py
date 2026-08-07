"""Sequential baseline/candidate experiment orchestration over trusted dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic
from typing import Protocol

from .idempotency import experiment_fingerprint
from .journal import ExperimentJournal
from .models import ExperimentDecision, ExperimentRun
from .results import decision_for, summarize_runs


class EvaluationExecutor(Protocol):
    def baseline(self) -> tuple[ExperimentRun, ...]: ...

    def candidate(self, candidate_id: str) -> tuple[ExperimentRun, ...]: ...

    def cleanup(self) -> None: ...


@dataclass(frozen=True)
class CandidateOutcome:
    candidate_id: str
    baseline_runs: tuple[ExperimentRun, ...]
    candidate_runs: tuple[ExperimentRun, ...]
    decision: ExperimentDecision
    summaries: dict[str, dict[str, object]]


class ExperimentRunner:
    """Persists intent before executing immutable baseline/candidate evidence."""

    def __init__(self, journal: ExperimentJournal) -> None:
        self._journal = journal

    def run(
        self,
        *,
        idempotency_material: dict[str, object],
        candidate_ids: tuple[str, ...],
        executor: EvaluationExecutor,
        total_timeout_ms: int,
    ) -> tuple[CandidateOutcome, ...]:
        fingerprint = experiment_fingerprint(idempotency_material)
        reservation = self._journal.reserve(fingerprint, {"candidate_ids": list(candidate_ids)})
        if reservation.status == "idempotent_replay":
            terminal = reservation.terminal or {}
            stored_outcomes = terminal.get("outcomes", [])
            if not isinstance(stored_outcomes, list):
                raise ValueError("journal terminal outcomes invalid")
            return tuple(_outcome_from_dict(item) for item in stored_outcomes)
        if reservation.status != "reserved" or reservation.attempt_id is None:
            raise RuntimeError(reservation.status)
        started = monotonic()
        baseline = executor.baseline()
        self._journal.checkpoint(
            fingerprint, reservation.attempt_id, "baseline_complete", {"runs": len(baseline)}
        )
        outcomes: list[CandidateOutcome] = []
        try:
            for candidate_id in candidate_ids:
                if (monotonic() - started) * 1000 >= total_timeout_ms:
                    outcomes.append(
                        _outcome(candidate_id, baseline, (), ExperimentDecision.INCONCLUSIVE)
                    )
                    break
                candidate = executor.candidate(candidate_id)
                outcome = _outcome(
                    candidate_id, baseline, candidate, decision_for(baseline, candidate)
                )
                outcomes.append(outcome)
                self._journal.checkpoint(
                    fingerprint,
                    reservation.attempt_id,
                    "candidate_validation_complete",
                    {"candidate_id": candidate_id, "decision": outcome.decision.value},
                )
        finally:
            executor.cleanup()
        terminal = {
            "outcomes": [_outcome_to_dict(item) for item in outcomes],
            "finished_at": datetime.now(UTC).isoformat(),
        }
        self._journal.persist_terminal(fingerprint, reservation.attempt_id, terminal)
        return tuple(outcomes)


def _outcome(
    candidate_id: str,
    baseline: tuple[ExperimentRun, ...],
    candidate: tuple[ExperimentRun, ...],
    decision: ExperimentDecision,
) -> CandidateOutcome:
    return CandidateOutcome(candidate_id, baseline, candidate, decision, summarize_runs(candidate))


def _outcome_to_dict(value: CandidateOutcome) -> dict[str, object]:
    return {
        "candidate_id": value.candidate_id,
        "decision": value.decision.value,
        "summaries": value.summaries,
    }


def _outcome_from_dict(value: object) -> CandidateOutcome:
    if not isinstance(value, dict):
        raise ValueError("journal terminal outcome invalid")
    candidate_id = value.get("candidate_id")
    decision = value.get("decision")
    summaries = value.get("summaries")
    if (
        not isinstance(candidate_id, str)
        or not isinstance(decision, str)
        or not isinstance(summaries, dict)
    ):
        raise ValueError("journal terminal outcome invalid")
    return CandidateOutcome(candidate_id, (), (), ExperimentDecision(decision), summaries)
