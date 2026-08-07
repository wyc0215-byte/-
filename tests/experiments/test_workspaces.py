import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from personal_agent.experiments.errors import ExperimentContractError, ExperimentContractErrorCode
from personal_agent.experiments.models import (
    ExperimentBudget,
    ExperimentWorkspaceStatus,
    WorkspaceCleanupPolicy,
)
from personal_agent.experiments.workspaces import WorkspaceManager


def git(path: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-C", str(path), *arguments], check=True, capture_output=True, text=True
    ).stdout


def clean_repository(tmp_path: Path) -> tuple[Path, str]:
    repository = tmp_path / "source"
    repository.mkdir()
    git(repository, "init")
    git(repository, "config", "user.email", "test@example.invalid")
    git(repository, "config", "user.name", "Test")
    git(repository, "config", "core.autocrlf", "false")
    (repository / "tracked.txt").write_bytes(b"first\n")
    git(repository, "add", "tracked.txt")
    git(repository, "commit", "-m", "first")
    first = git(repository, "rev-parse", "HEAD").strip()
    (repository / "tracked.txt").write_bytes(b"second\n")
    git(repository, "add", "tracked.txt")
    git(repository, "commit", "-m", "second")
    return repository, first


def budget() -> ExperimentBudget:
    return ExperimentBudget(1, 1, 10_000, 5_000, 1_024, 2_048, 32_768, 1)


def manager(tmp_path: Path, source: Path) -> WorkspaceManager:
    experiments = tmp_path / "experiments"
    artifacts = tmp_path / "artifacts"
    temporary = tmp_path / "temporary"
    experiments.mkdir()
    return WorkspaceManager(
        main_worktree_root=source,
        experiment_root=experiments,
        artifact_root=artifacts,
        temp_root=temporary,
    )


def test_snapshot_uses_fixed_historical_commit_without_git_metadata(tmp_path: Path) -> None:
    source, first = clean_repository(tmp_path)
    item = manager(tmp_path, source)
    lease = item.create(
        experiment_id="experiment-1",
        candidate_id="candidate-1",
        owner="user-1",
        requested_revision=first,
        cleanup_policy=WorkspaceCleanupPolicy.REMOVE,
        budget=budget(),
    )
    workspace_path = tmp_path / "experiments" / lease.workspace.relative_path
    assert (workspace_path / "tracked.txt").read_bytes() == b"first\n"
    assert not (workspace_path / ".git").exists()
    assert lease.workspace.source_revision == first
    assert lease.workspace.lifecycle_status is ExperimentWorkspaceStatus.ACTIVE

    cleaned = item.cleanup(lease)
    assert cleaned.lifecycle_status is ExperimentWorkspaceStatus.CLEANED
    assert not workspace_path.exists()


@pytest.mark.parametrize("dirty", ["unstaged", "untracked"])
def test_dirty_source_is_rejected(tmp_path: Path, dirty: str) -> None:
    source, first = clean_repository(tmp_path)
    if dirty == "unstaged":
        (source / "tracked.txt").write_bytes(b"changed\n")
    else:
        (source / "untracked.txt").write_bytes(b"untracked\n")
    with pytest.raises(ExperimentContractError) as error:
        manager(tmp_path, source).create(
            experiment_id="experiment-1",
            candidate_id="candidate-1",
            owner="user-1",
            requested_revision=first,
            cleanup_policy=WorkspaceCleanupPolicy.REMOVE,
            budget=budget(),
        )
    assert error.value.reason_code is ExperimentContractErrorCode.WORKSPACE_SOURCE_DIRTY


def test_retain_emits_hashed_manifest_and_reclaim_cleans_only_registered_workspace(
    tmp_path: Path,
) -> None:
    source, first = clean_repository(tmp_path)
    item = manager(tmp_path, source)
    lease = item.create(
        experiment_id="experiment-1",
        candidate_id="candidate-1",
        owner="user-1",
        requested_revision=first,
        cleanup_policy=WorkspaceCleanupPolicy.RETAIN,
        budget=budget(),
    )
    workspace_id = lease.workspace.workspace_id
    artifact = item.retain(lease, until=datetime.now(UTC) + timedelta(seconds=1))
    assert artifact.kind.value == "workspace_snapshot"
    assert (tmp_path / "artifacts" / artifact.uri).exists()

    assert item.reclaim_expired(now=datetime.now(UTC) + timedelta(seconds=2)) == (workspace_id,)
