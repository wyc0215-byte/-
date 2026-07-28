"""Explicit local evidence registrations; never arbitrary project-file access."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from ..models import ExternalContent


@dataclass(frozen=True)
class TrustedEvidence:
    evidence_id: str
    relative_path: Path


class TrustedLocalEvidenceRegistry:
    def __init__(self, root: Path, registrations: tuple[TrustedEvidence, ...]) -> None:
        self._root = root.resolve()
        self._registrations = {item.evidence_id: item for item in registrations}
        if len(self._registrations) != len(registrations):
            raise ValueError("duplicate evidence ID")
        for registration in registrations:
            if not registration.evidence_id or registration.relative_path.is_absolute():
                raise ValueError("evidence registration must be relative and non-empty")

    def read(self, evidence_id: str, *, item_budget_bytes: int = 256 * 1024) -> ExternalContent:
        try:
            registration = self._registrations[evidence_id]
        except KeyError as error:
            raise ValueError("unregistered evidence") from error
        path = (self._root / registration.relative_path).resolve()
        try:
            path.relative_to(self._root)
        except ValueError as error:
            raise ValueError("evidence outside trusted root") from error
        if not path.is_file() or path.is_symlink():
            raise ValueError("trusted evidence file unavailable")
        content = path.read_text(encoding="utf-8")
        if len(content.encode()) > item_budget_bytes:
            raise ValueError("evidence item budget exceeded")
        return ExternalContent(
            source_kind="trusted_local_evidence",
            source_id=evidence_id,
            uri=path.relative_to(self._root).as_posix(),
            trust_level="untrusted",
            received_at=datetime.now(UTC),
            content_hash=sha256(content.encode()).hexdigest(),
            content=content,
        )

    def read_many(
        self,
        evidence_ids: tuple[str, ...],
        *,
        item_budget_bytes: int,
        aggregate_budget_bytes: int,
    ) -> tuple[ExternalContent, ...]:
        items: list[ExternalContent] = []
        total = 0
        for evidence_id in evidence_ids:
            item = self.read(evidence_id, item_budget_bytes=item_budget_bytes)
            total += len((item.content or "").encode())
            if total > aggregate_budget_bytes:
                raise ValueError("evidence aggregate budget exceeded")
            items.append(item)
        return tuple(items)
