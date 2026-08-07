"""Immutable, content-addressed execution material for the experiment runner."""

from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import uuid4

from .errors import ExperimentContractError, ExperimentContractErrorCode
from .models import canonical_hash, validate_identifier, validate_sha256


class ExperimentPlanMaterialStore:
    """Writes immutable JSON records whose location derives only from trusted IDs and hashes."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve(strict=False)
        self._root.mkdir(parents=True, exist_ok=True)

    def put(self, experiment_id: str, material: dict[str, object]) -> str:
        validate_identifier(experiment_id, "experiment_id")
        digest = canonical_hash(material)
        path = self._root / experiment_id / f"{digest}.json"
        payload = json.dumps(material, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        if path.exists():
            if path.read_text(encoding="utf-8") != payload:
                raise ExperimentContractError(
                    ExperimentContractErrorCode.INVALID_SCHEMA, "material hash collision"
                )
            return digest
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
        try:
            with temporary.open("w", encoding="utf-8", newline="\n") as output:
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, path)
        finally:
            if temporary.exists():
                temporary.unlink()
        return digest

    def get(self, experiment_id: str, digest: str) -> dict[str, object]:
        validate_identifier(experiment_id, "experiment_id")
        validate_sha256(digest, "material hash")
        path = self._root / experiment_id / f"{digest}.json"
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_SCHEMA, "experiment material is unavailable"
            ) from error
        if not isinstance(result, dict) or canonical_hash(result) != digest:
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_SCHEMA, "experiment material hash mismatch"
            )
        return result
