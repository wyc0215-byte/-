from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta
from types import MappingProxyType

import pytest

from personal_agent.experiments.errors import ExperimentContractError, ExperimentContractErrorCode
from personal_agent.experiments.models import (
    ApprovalDecision,
    CandidateSpec,
    CommandCategory,
    CommandEvidence,
    ExperimentApprovalSnapshot,
    ExperimentBudget,
    ExperimentDecision,
    ExperimentRun,
    ExperimentRunStatus,
    ExperimentSpec,
    ModuleProposal,
    ModuleProposalStatus,
    canonical_hash,
    experiment_spec_from_dict,
    to_dict,
    validate_relative_project_path,
)

_HASH = "a" * 64
_NOW = datetime(2026, 8, 5, 9, 0, tzinfo=UTC)


def approval() -> ExperimentApprovalSnapshot:
    return ExperimentApprovalSnapshot(
        approval_id="approval-1",
        actor_id="user-1",
        request_hash=_HASH,
        policy_snapshot_hash=_HASH,
        scope_snapshot_hash=_HASH,
        expires_at=_NOW + timedelta(hours=1),
        decision=ApprovalDecision.APPROVED,
        reason="user approved the explicit request",
    )


def proposal() -> ModuleProposal:
    return ModuleProposal(
        proposal_id="proposal-1",
        project_ref="project-1",
        requested_change="Add an explicit experiment contract.",
        requested_by="user-1",
        scope_paths=("src/personal_agent/experiments",),
        acceptance_criteria=("Contract round trip succeeds.",),
        status=ModuleProposalStatus.APPROVED,
        created_at=_NOW,
    )


def spec() -> ExperimentSpec:
    item = proposal()
    candidate = CandidateSpec(
        candidate_id="candidate-1",
        experiment_id="experiment-1",
        module_proposal_id=item.proposal_id,
        title="Explicit candidate",
        patch_id="patch-1",
        command_plan_hash=_HASH,
        approval=approval(),
        created_at=_NOW,
    )
    return ExperimentSpec(
        experiment_id="experiment-1",
        project_ref=item.project_ref,
        source_revision="revision-1",
        module_proposal=item,
        candidates=(candidate,),
        budget=ExperimentBudget(
            max_candidates=1,
            max_rounds=1,
            total_timeout_ms=120_000,
            command_timeout_ms=60_000,
            max_output_bytes=1_024,
            max_artifact_bytes=2_048,
            max_disk_bytes=4_096,
            max_concurrency=1,
        ),
        approval=approval(),
        created_at=_NOW,
    )


def test_explicit_proposal_and_spec_round_trip_are_stable() -> None:
    item = spec()
    serialized = to_dict(item)

    assert isinstance(serialized, dict)
    assert experiment_spec_from_dict(serialized) == item
    assert canonical_hash(serialized) == canonical_hash(dict(reversed(list(serialized.items()))))


def test_proposal_is_frozen_and_paths_are_normalized() -> None:
    item = proposal()

    with pytest.raises(FrozenInstanceError):
        item.requested_change = "infer something else"  # type: ignore[misc]

    assert (
        validate_relative_project_path("src\\personal_agent\\experiments")
        == "src/personal_agent/experiments"
    )


@pytest.mark.parametrize(
    "path",
    [
        "/tmp/outside",
        "C:/outside",
        "\\\\host\\share",
        "../outside",
        "a/../b",
        ".",
        "a//b",
        "a\x00b",
    ],
)
def test_invalid_public_paths_fail_closed(path: str) -> None:
    with pytest.raises(ExperimentContractError) as error:
        validate_relative_project_path(path)

    assert error.value.reason_code is ExperimentContractErrorCode.INVALID_RELATIVE_PATH


def test_missing_user_request_is_rejected() -> None:
    with pytest.raises(ExperimentContractError) as error:
        ModuleProposal(
            proposal_id="proposal-1",
            project_ref="project-1",
            requested_change="",
            requested_by="user-1",
            scope_paths=(),
            acceptance_criteria=(),
            status=ModuleProposalStatus.PROPOSED,
            created_at=_NOW,
        )

    assert error.value.reason_code is ExperimentContractErrorCode.MISSING_REQUIRED_FIELD


def test_unknown_wire_status_and_unknown_fields_fail_closed() -> None:
    serialized = to_dict(proposal())
    assert isinstance(serialized, dict)
    serialized["status"] = "unknown"
    with pytest.raises(ExperimentContractError) as status_error:
        from personal_agent.experiments.models import module_proposal_from_dict

        module_proposal_from_dict(serialized)
    assert status_error.value.reason_code is ExperimentContractErrorCode.INVALID_ENUM_VALUE

    serialized = to_dict(proposal())
    assert isinstance(serialized, dict)
    serialized["unexpected"] = "value"
    with pytest.raises(ExperimentContractError) as field_error:
        from personal_agent.experiments.models import module_proposal_from_dict

        module_proposal_from_dict(serialized)
    assert field_error.value.reason_code is ExperimentContractErrorCode.UNKNOWN_FIELD


def test_terminal_states_remain_distinguishable() -> None:
    assert {item.value for item in ExperimentRunStatus} == {
        "passed",
        "failed",
        "cancelled",
        "timed_out",
    }
    assert {item.value for item in ExperimentDecision} == {
        "passed",
        "failed",
        "cancelled",
        "inconclusive",
    }


def test_run_deep_freezes_resource_usage_and_cancelled_requires_request() -> None:
    usage = {"cpu": {"ms": 10}, "peaks": [1, 2]}
    run = ExperimentRun(
        run_id="run-1",
        experiment_id="experiment-1",
        candidate_id=None,
        command=CommandEvidence(
            command_id="project.pytest",
            command_plan_hash=_HASH,
            argv_hash=_HASH,
            cwd_relative_path="workspace",
            category=CommandCategory.TEST,
        ),
        started_at=_NOW,
        finished_at=_NOW,
        timeout_ms=1_000,
        cancel_requested=False,
        exit_code=0,
        stdout_artifact_id=None,
        stderr_artifact_id=None,
        output_truncated=False,
        resource_usage=usage,
        status=ExperimentRunStatus.PASSED,
    )

    assert isinstance(run.resource_usage, MappingProxyType)
    assert run.resource_usage["peaks"] == (1, 2)
    with pytest.raises(TypeError):
        run.resource_usage["new"] = 1  # type: ignore[index]

    with pytest.raises(ExperimentContractError):
        ExperimentRun(**{**run.__dict__, "status": ExperimentRunStatus.CANCELLED})


def test_spec_rejects_candidate_for_another_proposal() -> None:
    item = spec()
    candidate = CandidateSpec(
        **{**item.candidates[0].__dict__, "module_proposal_id": "different-proposal"}
    )
    with pytest.raises(ExperimentContractError) as error:
        ExperimentSpec(**{**item.__dict__, "candidates": (candidate,)})

    assert error.value.reason_code is ExperimentContractErrorCode.INVALID_CROSS_REFERENCE
