"""Materialize verified references only in a separate controlled input root."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from .errors import ExperimentContractError, ExperimentContractErrorCode
from .github_reference import GitHubFilePayload
from .models import ArtifactKind, ArtifactReference, canonical_hash, validate_relative_project_path


@dataclass(frozen=True)
class MaterializedReferenceSet:
    manifest_hash: str
    relative_path: str
    artifacts: tuple[ArtifactReference, ...]


class CandidateMaterializer:
    def __init__(self, root: Path, *, blocked_roots: tuple[Path, ...]) -> None:
        self._root = root.resolve(strict=False)
        if any(_overlaps(self._root, item.resolve(strict=False)) for item in blocked_roots):
            raise ExperimentContractError(
                ExperimentContractErrorCode.REFERENCE_INPUT_ROOT_INVALID,
                "reference root overlaps protected root",
            )
        self._root.mkdir(parents=True, exist_ok=True)

    def materialize(
        self,
        snapshot_hash: str,
        files: tuple[GitHubFilePayload, ...],
        *,
        experiment_id: str,
        candidate_id: str,
    ) -> MaterializedReferenceSet:
        manifest_hash = canonical_hash(
            {
                "snapshot": snapshot_hash,
                "files": [(item.path, sha256(item.bytes).hexdigest()) for item in files],
            }
        )
        root = self._root / manifest_hash
        artifacts: list[ArtifactReference] = []
        for payload in files:
            relative = validate_relative_project_path(payload.path, "reference path")
            target = root / "files" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and target.read_bytes() != payload.bytes:
                raise ExperimentContractError(
                    ExperimentContractErrorCode.REFERENCE_CONTENT_HASH_MISMATCH,
                    "reference collision",
                )
            if not target.exists():
                temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
                with temporary.open("wb") as output:
                    output.write(payload.bytes)
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(temporary, target)
            artifacts.append(
                ArtifactReference(
                    f"reference-{sha256(relative.encode()).hexdigest()[:16]}",
                    ArtifactKind.REFERENCE_SNAPSHOT,
                    target.relative_to(self._root).as_posix(),
                    "text/plain",
                    len(payload.bytes),
                    sha256(payload.bytes).hexdigest(),
                    "candidate_materializer",
                    experiment_id,
                    candidate_id,
                    "reference",
                    datetime.now(UTC),
                )
            )
        return MaterializedReferenceSet(manifest_hash, manifest_hash, tuple(artifacts))


def _overlaps(left: Path, right: Path) -> bool:
    try:
        left.relative_to(right)
        return True
    except ValueError:
        try:
            right.relative_to(left)
            return True
        except ValueError:
            return False
