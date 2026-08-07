from pathlib import Path

import pytest

from personal_agent.experiments.errors import ExperimentContractError
from personal_agent.experiments.models import WorkspaceCleanupPolicy

from .test_workspaces import budget, clean_repository, manager


def test_candidates_have_independent_source_and_temp_paths(tmp_path: Path) -> None:
    source, revision = clean_repository(tmp_path)
    item = manager(tmp_path, source)
    first = item.create(
        experiment_id="experiment-1",
        candidate_id="candidate-1",
        owner="user-1",
        requested_revision=revision,
        cleanup_policy=WorkspaceCleanupPolicy.REMOVE,
        budget=budget(),
    )
    second = item.create(
        experiment_id="experiment-1",
        candidate_id="candidate-2",
        owner="user-1",
        requested_revision=revision,
        cleanup_policy=WorkspaceCleanupPolicy.REMOVE,
        budget=budget(),
    )
    first_path = tmp_path / "experiments" / first.workspace.relative_path
    second_path = tmp_path / "experiments" / second.workspace.relative_path
    (first_path / "candidate-only.txt").write_bytes(b"A")

    assert first_path != second_path
    assert not (second_path / "candidate-only.txt").exists()
    assert first.temp_root != second.temp_root
    assert not (source / "candidate-only.txt").exists()

    item.cleanup(first)
    item.cleanup(second)


def test_active_workspace_cannot_receive_second_lease(tmp_path: Path) -> None:
    source, revision = clean_repository(tmp_path)
    item = manager(tmp_path, source)
    lease = item.create(
        experiment_id="experiment-1",
        candidate_id="candidate-1",
        owner="user-1",
        requested_revision=revision,
        cleanup_policy=WorkspaceCleanupPolicy.REMOVE,
        budget=budget(),
    )
    with pytest.raises(ExperimentContractError):
        item.acquire(lease.workspace.workspace_id)
    item.cleanup(lease)
