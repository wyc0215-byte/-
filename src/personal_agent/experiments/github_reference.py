"""Two-stage approved, exact-path GitHub reference reads."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Protocol

from .errors import ExperimentContractError, ExperimentContractErrorCode
from .models import canonical_hash, validate_relative_project_path
from .provenance import LicenseStatus, SourceSnapshot, SourceTrustLevel


@dataclass(frozen=True)
class GitHubRepository:
    owner: str
    repository: str

    def __post_init__(self) -> None:
        if not self.owner or not self.repository or "/" in self.owner or "/" in self.repository:
            raise ExperimentContractError(
                ExperimentContractErrorCode.REFERENCE_REPOSITORY_INVALID, "invalid repository"
            )


@dataclass(frozen=True)
class ReferenceResolutionRequest:
    actor_id: str
    proposal_id: str
    repository: GitHubRepository
    requested_revision: str
    purpose: str

    @property
    def request_hash(self) -> str:
        return canonical_hash(
            {
                "actor": self.actor_id,
                "proposal": self.proposal_id,
                "repo": f"{self.repository.owner}/{self.repository.repository}",
                "revision": self.requested_revision,
                "purpose": self.purpose,
            }
        )


@dataclass(frozen=True)
class ResolvedReferenceRevision:
    request: ReferenceResolutionRequest
    commit_sha: str
    resolved_at: datetime


@dataclass(frozen=True)
class GitHubFilePayload:
    path: str
    bytes: bytes
    blob_sha: str


class GitHubProvider(Protocol):
    def resolve_revision(self, repository: GitHubRepository, revision: str) -> str: ...

    def fetch_file(
        self, repository: GitHubRepository, commit_sha: str, path: str
    ) -> GitHubFilePayload: ...


class FakeGitHubProvider:
    def __init__(
        self,
        revisions: dict[tuple[str, str], str],
        files: dict[tuple[str, str, str], GitHubFilePayload],
    ) -> None:
        self.revisions = revisions
        self.files = files
        self.calls: list[str] = []

    def resolve_revision(self, repository: GitHubRepository, revision: str) -> str:
        self.calls.append("resolve")
        return self.revisions[(f"{repository.owner}/{repository.repository}", revision)]

    def fetch_file(
        self, repository: GitHubRepository, commit_sha: str, path: str
    ) -> GitHubFilePayload:
        self.calls.append(path)
        return self.files[(f"{repository.owner}/{repository.repository}", commit_sha, path)]


class GitHubReferenceAdapter:
    """Provider calls only after caller supplies a matching approved request hash."""

    def __init__(self, provider: GitHubProvider) -> None:
        self._provider = provider

    def resolve(
        self, request: ReferenceResolutionRequest, approval_request_hash: str
    ) -> ResolvedReferenceRevision:
        if request.request_hash != approval_request_hash:
            raise ExperimentContractError(
                ExperimentContractErrorCode.REFERENCE_APPROVAL_BINDING_MISMATCH,
                "resolution approval mismatch",
            )
        commit = self._provider.resolve_revision(request.repository, request.requested_revision)
        if len(commit) != 40 or any(char not in "0123456789abcdef" for char in commit):
            raise ExperimentContractError(
                ExperimentContractErrorCode.REFERENCE_REVISION_INVALID,
                "revision is not an immutable sha",
            )
        return ResolvedReferenceRevision(request, commit, datetime.now(UTC))

    def fetch_exact_paths(
        self,
        resolved: ResolvedReferenceRevision,
        paths: tuple[str, ...],
        approval_request_hash: str,
        *,
        max_total_bytes: int,
    ) -> tuple[SourceSnapshot, ...]:
        normalized = tuple(
            sorted(validate_relative_project_path(path, "reference path") for path in paths)
        )
        fetch_hash = canonical_hash(
            {
                "resolution": resolved.request.request_hash,
                "commit": resolved.commit_sha,
                "paths": list(normalized),
                "budget": max_total_bytes,
            }
        )
        if fetch_hash != approval_request_hash:
            raise ExperimentContractError(
                ExperimentContractErrorCode.REFERENCE_APPROVAL_BINDING_MISMATCH,
                "fetch approval mismatch",
            )
        total = 0
        snapshots: list[SourceSnapshot] = []
        for path in normalized:
            payload = self._provider.fetch_file(
                resolved.request.repository, resolved.commit_sha, path
            )
            if payload.path != path:
                raise ExperimentContractError(
                    ExperimentContractErrorCode.REFERENCE_PATH_NOT_APPROVED,
                    "provider path mismatch",
                )
            total += len(payload.bytes)
            if total > max_total_bytes:
                raise ExperimentContractError(
                    ExperimentContractErrorCode.REFERENCE_HTTP_RESPONSE_LIMIT_EXCEEDED,
                    "reference budget exceeded",
                )
            try:
                payload.bytes.decode("utf-8")
            except UnicodeDecodeError as error:
                raise ExperimentContractError(
                    ExperimentContractErrorCode.EVIDENCE_UNSUPPORTED_FILE_TYPE,
                    "reference is not utf-8",
                ) from error
            snapshots.append(
                SourceSnapshot(
                    f"github:{path}",
                    "github_file",
                    f"https://github.com/{resolved.request.repository.owner}/{resolved.request.repository.repository}/blob/{resolved.commit_sha}/{path}",
                    resolved.commit_sha,
                    path,
                    sha256(payload.bytes).hexdigest(),
                    SourceTrustLevel.UNTRUSTED_REFERENCE,
                    LicenseStatus.UNKNOWN,
                    datetime.now(UTC),
                )
            )
        return tuple(snapshots)
