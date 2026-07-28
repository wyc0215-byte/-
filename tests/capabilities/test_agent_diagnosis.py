from pathlib import Path

import pytest

from personal_agent.capabilities.diagnosis.evidence import (
    TrustedEvidence,
    TrustedLocalEvidenceRegistry,
)


def test_evidence_registry_reads_only_explicit_registered_files(tmp_path: Path) -> None:
    (tmp_path / "trace.txt").write_text("trace", encoding="utf-8")
    (tmp_path / "other.txt").write_text("other", encoding="utf-8")
    registry = TrustedLocalEvidenceRegistry(
        tmp_path, (TrustedEvidence("trace", Path("trace.txt")),)
    )
    item = registry.read("trace")
    assert item.source_id == "trace"
    assert item.trust_level == "untrusted"
    with pytest.raises(ValueError, match="unregistered"):
        registry.read("other")


def test_evidence_aggregate_budget_is_enforced(tmp_path: Path) -> None:
    for name in ("one", "two", "three"):
        (tmp_path / f"{name}.txt").write_text("x" * 16, encoding="utf-8")
    registry = TrustedLocalEvidenceRegistry(
        tmp_path,
        tuple(TrustedEvidence(name, Path(f"{name}.txt")) for name in ("one", "two", "three")),
    )
    with pytest.raises(ValueError, match="aggregate"):
        registry.read_many(("one", "two", "three"), aggregate_budget_bytes=32)
