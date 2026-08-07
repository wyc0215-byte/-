from pathlib import Path

import pytest

from personal_agent.experiments.candidate_materializer import CandidateMaterializer
from personal_agent.experiments.errors import ExperimentContractError
from personal_agent.experiments.github_reference import GitHubFilePayload


def test_materializer_writes_only_separate_reference_root(tmp_path: Path) -> None:
    source = tmp_path / "source"
    workspace = tmp_path / "workspace"
    reference_root = tmp_path / "references"
    source.mkdir()
    workspace.mkdir()
    materialized = CandidateMaterializer(
        reference_root, blocked_roots=(source, workspace)
    ).materialize(
        "a" * 64,
        (GitHubFilePayload("example.py", b"value = 1\n", "blob"),),
        experiment_id="experiment-1",
        candidate_id="candidate-1",
    )
    assert (reference_root / materialized.relative_path / "files" / "example.py").exists()
    assert not (workspace / "example.py").exists()


def test_materializer_rejects_overlapping_root(tmp_path: Path) -> None:
    root = tmp_path / "source"
    root.mkdir()
    with pytest.raises(ExperimentContractError):
        CandidateMaterializer(root, blocked_roots=(root,))
