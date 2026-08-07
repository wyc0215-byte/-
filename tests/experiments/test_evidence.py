from datetime import UTC, datetime
from pathlib import Path

import pytest

from personal_agent.experiments.errors import ExperimentContractError
from personal_agent.experiments.evidence import ProjectEvidenceReader, ProjectEvidenceRequest
from personal_agent.experiments.models import ModuleProposal, ModuleProposalStatus


def proposal() -> ModuleProposal:
    return ModuleProposal(
        "proposal-1",
        "project",
        "read evidence",
        "user",
        ("src",),
        (),
        ModuleProposalStatus.APPROVED,
        datetime(2026, 8, 5, tzinfo=UTC),
    )


def test_reader_reads_only_explicit_scoped_evidence(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "module.py").write_bytes(b"value = 1\n")
    snapshot = ProjectEvidenceReader(tmp_path).read(
        proposal(), ProjectEvidenceRequest("proposal-1", ("src/module.py",), 1024, 1024)
    )
    assert snapshot.records[0].relative_path == "src/module.py"


def test_reader_rejects_scope_expansion(tmp_path: Path) -> None:
    (tmp_path / "other.py").write_bytes(b"value = 1\n")
    with pytest.raises(ExperimentContractError):
        ProjectEvidenceReader(tmp_path).read(
            proposal(), ProjectEvidenceRequest("proposal-1", ("other.py",), 1024, 1024)
        )
