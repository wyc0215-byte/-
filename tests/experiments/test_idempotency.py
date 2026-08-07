from pathlib import Path

from personal_agent.experiments.idempotency import experiment_fingerprint
from personal_agent.experiments.journal import ExperimentJournal


def material() -> dict[str, object]:
    return {
        "project_revision": "a" * 64,
        "module_proposal_hash": "b" * 64,
        "candidate_patch_hashes": {"candidate-1": "c" * 64},
        "approved_source_snapshot_hash": "d" * 64,
        "evaluation_plan_hash": "e" * 64,
        "command_registry_snapshot_hash": "f" * 64,
        "policy_snapshot_hash": "0" * 64,
        "scope_snapshot_hash": "1" * 64,
        "execution_approval_request_hash": "2" * 64,
    }


def test_journal_reserves_persists_and_replays(tmp_path: Path) -> None:
    fingerprint = experiment_fingerprint(material())
    journal = ExperimentJournal(tmp_path / "journal")
    reservation = journal.reserve(fingerprint, {"spec_hash": "a" * 64})
    assert reservation.status == "reserved"
    assert reservation.attempt_id is not None
    journal.checkpoint(fingerprint, reservation.attempt_id, "intent", {"workspace": "w-1"})
    journal.persist_terminal(fingerprint, reservation.attempt_id, {"outcomes": []})

    replay = ExperimentJournal(tmp_path / "journal").reserve(fingerprint, {"spec_hash": "a" * 64})
    assert replay.status == "idempotent_replay"
    assert replay.terminal == {"outcomes": []}


def test_nonterminal_reservation_requires_recovery(tmp_path: Path) -> None:
    fingerprint = experiment_fingerprint(material())
    journal = ExperimentJournal(tmp_path / "journal")
    journal.reserve(fingerprint, {})
    assert journal.reserve(fingerprint, {}).status == "recovery_required"
