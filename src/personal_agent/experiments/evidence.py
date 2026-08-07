"""Explicit, scoped, read-only local project evidence."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from .errors import ExperimentContractError, ExperimentContractErrorCode
from .models import ModuleProposal, canonical_hash, validate_relative_project_path
from .provenance import LicenseStatus, SourceSnapshot, SourceTrustLevel


@dataclass(frozen=True)
class ProjectEvidenceRequest:
    proposal_id: str
    paths: tuple[str, ...]
    max_item_bytes: int
    max_total_bytes: int


@dataclass(frozen=True)
class ProjectEvidenceSnapshot:
    proposal_id: str
    records: tuple[SourceSnapshot, ...]
    manifest_hash: str


class ProjectEvidenceReader:
    def __init__(
        self,
        root: Path,
        *,
        allowed_extensions: tuple[str, ...] = (
            ".py",
            ".toml",
            ".json",
            ".md",
            ".txt",
            ".yaml",
            ".yml",
        ),
    ) -> None:
        self._root = root.resolve(strict=True)
        self._extensions = allowed_extensions

    def read(
        self, proposal: ModuleProposal | None, request: ProjectEvidenceRequest
    ) -> ProjectEvidenceSnapshot:
        if proposal is None or proposal.proposal_id != request.proposal_id:
            raise ExperimentContractError(
                ExperimentContractErrorCode.EVIDENCE_PROPOSAL_REQUIRED, "explicit proposal required"
            )
        if not request.paths or len(set(request.paths)) != len(request.paths):
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_SCHEMA, "evidence paths must be unique"
            )
        total = 0
        records: list[SourceSnapshot] = []
        for item in request.paths:
            relative = validate_relative_project_path(item, "evidence path")
            if not any(
                relative == scope or relative.startswith(f"{scope}/")
                for scope in proposal.scope_paths
            ):
                raise ExperimentContractError(
                    ExperimentContractErrorCode.EVIDENCE_PATH_OUTSIDE_SCOPE,
                    "evidence is outside proposal scope",
                )
            path = self._root / relative
            if path.is_symlink() or not path.exists() or not path.is_file():
                raise ExperimentContractError(
                    ExperimentContractErrorCode.EVIDENCE_PATH_UNAVAILABLE,
                    "evidence file unavailable",
                )
            resolved = path.resolve(strict=True)
            try:
                resolved.relative_to(self._root)
            except ValueError as error:
                raise ExperimentContractError(
                    ExperimentContractErrorCode.EVIDENCE_PATH_OUTSIDE_SCOPE, "evidence escapes root"
                ) from error
            if path.suffix.casefold() not in self._extensions:
                raise ExperimentContractError(
                    ExperimentContractErrorCode.EVIDENCE_UNSUPPORTED_FILE_TYPE,
                    "evidence type forbidden",
                )
            data = path.read_bytes()
            if len(data) > request.max_item_bytes or b"\x00" in data:
                raise ExperimentContractError(
                    ExperimentContractErrorCode.EVIDENCE_BUDGET_EXCEEDED, "evidence item forbidden"
                )
            try:
                data.decode("utf-8")
            except UnicodeDecodeError as error:
                raise ExperimentContractError(
                    ExperimentContractErrorCode.EVIDENCE_UNSUPPORTED_FILE_TYPE,
                    "evidence is not utf-8",
                ) from error
            total += len(data)
            if total > request.max_total_bytes:
                raise ExperimentContractError(
                    ExperimentContractErrorCode.EVIDENCE_BUDGET_EXCEEDED,
                    "evidence total exceeds budget",
                )
            records.append(
                SourceSnapshot(
                    f"project:{relative}",
                    "project_evidence",
                    f"project://{relative}",
                    "local",
                    relative,
                    sha256(data).hexdigest(),
                    SourceTrustLevel.LOCAL_PROJECT,
                    LicenseStatus.UNKNOWN,
                    datetime.now(UTC),
                )
            )
        payload = {
            "proposal_id": proposal.proposal_id,
            "records": [item.content_sha256 for item in records],
        }
        return ProjectEvidenceSnapshot(
            proposal.proposal_id, tuple(records), canonical_hash(payload)
        )
