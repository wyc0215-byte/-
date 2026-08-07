from datetime import UTC, datetime

import pytest

from personal_agent.experiments.errors import ExperimentContractError, ExperimentContractErrorCode
from personal_agent.experiments.models import CommandCategory
from personal_agent.experiments.provenance import (
    CommandProvenance,
    ExperimentProvenance,
    LicenseStatus,
    PatchProvenance,
    SourceSnapshot,
    SourceTrustLevel,
    UserInputProvenance,
    provenance_from_dict,
    provenance_hash,
    provenance_to_dict,
)

_HASH = "b" * 64
_NOW = datetime(2026, 8, 5, 9, 0, tzinfo=UTC)


def provenance() -> ExperimentProvenance:
    return ExperimentProvenance(
        proposal_id="proposal-1",
        experiment_id="experiment-1",
        candidate_id="candidate-1",
        user_input=UserInputProvenance(
            input_id="input-1",
            proposal_id="proposal-1",
            actor_id="user-1",
            normalized_input_hash=_HASH,
            recorded_at=_NOW,
        ),
        source_snapshots=(
            SourceSnapshot(
                source_snapshot_id="source-1",
                source_kind="github_file",
                source_uri="https://github.com/example/repo/blob/abc123/src/example.py",
                revision="abc123",
                relative_path="src/example.py",
                content_sha256=_HASH,
                trust_level=SourceTrustLevel.UNTRUSTED_REFERENCE,
                license_status=LicenseStatus.UNKNOWN,
                captured_at=_NOW,
            ),
        ),
        patch=PatchProvenance(
            patch_id="patch-1",
            experiment_id="experiment-1",
            candidate_id="candidate-1",
            base_revision="revision-1",
            content_hash=_HASH,
        ),
        commands=(
            CommandProvenance(
                command_id="project.pytest",
                command_plan_hash=_HASH,
                argv_hash=_HASH,
                cwd_relative_path="workspace",
                category=CommandCategory.TEST,
            ),
        ),
        created_at=_NOW,
    )


def test_provenance_round_trip_is_metadata_only_and_hashable() -> None:
    item = provenance()
    serialized = provenance_to_dict(item)

    assert provenance_from_dict(serialized) == item
    assert provenance_hash(item) == provenance_hash(provenance_from_dict(serialized))
    rendered = repr(serialized)
    assert "requested_change" not in rendered
    assert "approval_token" not in rendered
    assert "python -c" not in rendered
    source = serialized["source_snapshots"][0]
    assert source["trust_level"] == "untrusted_reference"
    assert source["license_status"] == "license_unknown"


def test_provenance_rejects_disconnected_evidence() -> None:
    item = provenance()
    wrong_patch = PatchProvenance(**{**item.patch.__dict__, "candidate_id": "candidate-2"})
    with pytest.raises(ExperimentContractError) as error:
        ExperimentProvenance(**{**item.__dict__, "patch": wrong_patch})

    assert error.value.reason_code is ExperimentContractErrorCode.INVALID_CROSS_REFERENCE


def test_provenance_requires_source_and_command_records() -> None:
    item = provenance()
    with pytest.raises(ExperimentContractError) as source_error:
        ExperimentProvenance(**{**item.__dict__, "source_snapshots": ()})
    assert source_error.value.reason_code is ExperimentContractErrorCode.INVALID_PROVENANCE

    with pytest.raises(ExperimentContractError) as command_error:
        ExperimentProvenance(**{**item.__dict__, "commands": ()})
    assert command_error.value.reason_code is ExperimentContractErrorCode.INVALID_PROVENANCE


def test_provenance_wire_format_rejects_unknown_fields_and_invalid_trust() -> None:
    serialized = provenance_to_dict(provenance())
    serialized["unexpected"] = "value"
    with pytest.raises(ExperimentContractError) as field_error:
        provenance_from_dict(serialized)
    assert field_error.value.reason_code is ExperimentContractErrorCode.UNKNOWN_FIELD

    serialized = provenance_to_dict(provenance())
    source = serialized["source_snapshots"][0]
    source["trust_level"] = "trusted_instruction"
    with pytest.raises(ExperimentContractError) as trust_error:
        provenance_from_dict(serialized)
    assert trust_error.value.reason_code is ExperimentContractErrorCode.INVALID_ENUM_VALUE


def test_source_snapshot_rejects_absolute_and_traversal_paths() -> None:
    item = provenance().source_snapshots[0]
    for path in ("/outside", "../outside", "C:/outside"):
        with pytest.raises(ExperimentContractError) as error:
            SourceSnapshot(**{**item.__dict__, "relative_path": path})
        assert error.value.reason_code is ExperimentContractErrorCode.INVALID_RELATIVE_PATH
