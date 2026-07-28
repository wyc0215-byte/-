from datetime import UTC, datetime
from pathlib import Path

import pytest

from personal_agent.capabilities.diagnosis.capability import diagnosis_handler
from personal_agent.capabilities.diagnosis.evidence import (
    TrustedEvidence,
    TrustedLocalEvidenceRegistry,
)
from personal_agent.capabilities.models import (
    CapabilityDescriptor,
    CapabilityInvocation,
    ExecutionEnvironment,
    RiskLevel,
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
        registry.read_many(
            ("one", "two", "three"),
            item_budget_bytes=16,
            aggregate_budget_bytes=32,
        )


def test_evidence_item_budget_is_enforced_before_aggregate(tmp_path: Path) -> None:
    (tmp_path / "large.txt").write_text("x" * 128, encoding="utf-8")
    registry = TrustedLocalEvidenceRegistry(
        tmp_path, (TrustedEvidence("large", Path("large.txt")),)
    )
    with pytest.raises(ValueError, match="item"):
        registry.read_many(("large",), item_budget_bytes=64, aggregate_budget_bytes=256)


@pytest.mark.asyncio
async def test_diagnosis_handler_uses_descriptor_budgets_in_one_batch_read() -> None:
    class SpyRegistry:
        def __init__(self) -> None:
            self.calls: list[tuple[tuple[str, ...], int, int]] = []

        def read_many(
            self,
            evidence_ids: tuple[str, ...],
            *,
            item_budget_bytes: int,
            aggregate_budget_bytes: int,
        ) -> tuple[()]:
            self.calls.append((evidence_ids, item_budget_bytes, aggregate_budget_bytes))
            return ()

    descriptor = CapabilityDescriptor(
        "local.agent_diagnosis",
        "1.0.0",
        {"type": "object"},
        {"type": "object"},
        RiskLevel.READ_ONLY,
        "local:diagnosis:read",
        1.0,
        1024,
        128,
        32,
        64,
        produces_external_content=True,
    )
    invocation = CapabilityInvocation(
        "i",
        "r",
        "u",
        "local.agent_diagnosis",
        "1.0.0",
        0,
        {"evidence_ids": ("one", "two")},
        "key",
        ExecutionEnvironment.INTERACTIVE,
        True,
        ("local.agent_diagnosis",),
        "cancel",
        datetime.now(UTC),
    )
    registry = SpyRegistry()

    result = await diagnosis_handler(registry, descriptor)(invocation)

    assert registry.calls == [(("one", "two"), 32, 64)]
    assert result.content["evidence_ids"] == ()
