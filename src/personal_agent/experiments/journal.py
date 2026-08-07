"""Atomic local JSON journal for experiment intent, attempts, and terminal replay."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .errors import ExperimentContractError, ExperimentContractErrorCode


@dataclass(frozen=True)
class JournalReservation:
    status: str
    attempt_id: str | None = None
    terminal: dict[str, object] | None = None


class ExperimentJournal:
    """A root-contained local journal with atomic full-record replacement."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve(strict=False)
        self._root.mkdir(parents=True, exist_ok=True)

    def reserve(self, fingerprint: str, intent: dict[str, object]) -> JournalReservation:
        path = self._path(fingerprint)
        if not path.exists():
            attempt_id = uuid4().hex
            record = {
                "schema_version": 1,
                "fingerprint": fingerprint,
                "intent": intent,
                "status": "running",
                "attempts": [{"attempt_id": attempt_id, "checkpoints": [], "started_at": _now()}],
                "terminal": None,
            }
            self._write(path, record)
            return JournalReservation("reserved", attempt_id)
        record = self._read(path)
        if record.get("fingerprint") != fingerprint:
            return JournalReservation("idempotency_conflict")
        terminal = record.get("terminal")
        if isinstance(terminal, dict):
            return JournalReservation("idempotent_replay", terminal=terminal)
        return JournalReservation("recovery_required")

    def checkpoint(
        self, fingerprint: str, attempt_id: str, name: str, data: dict[str, object]
    ) -> None:
        path = self._path(fingerprint)
        record = self._read(path)
        attempt = self._attempt(record, attempt_id)
        checkpoints = attempt["checkpoints"]
        assert isinstance(checkpoints, list)
        checkpoints.append({"name": name, "data": data, "at": _now()})
        self._write(path, record)

    def persist_terminal(
        self, fingerprint: str, attempt_id: str, terminal: dict[str, object]
    ) -> None:
        path = self._path(fingerprint)
        record = self._read(path)
        self._attempt(record, attempt_id)["finished_at"] = _now()
        record["status"] = "terminal"
        record["terminal"] = terminal
        self._write(path, record)

    def record(self, fingerprint: str) -> dict[str, object]:
        return self._read(self._path(fingerprint))

    def _path(self, fingerprint: str) -> Path:
        if len(fingerprint) != 64 or any(char not in "0123456789abcdef" for char in fingerprint):
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_HASH, "invalid journal fingerprint"
            )
        return self._root / f"{fingerprint}.json"

    @staticmethod
    def _attempt(record: dict[str, object], attempt_id: str) -> dict[str, object]:
        attempts = record.get("attempts")
        if not isinstance(attempts, list):
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_SCHEMA, "journal attempts invalid"
            )
        for attempt in attempts:
            if isinstance(attempt, dict) and attempt.get("attempt_id") == attempt_id:
                return attempt
        raise ExperimentContractError(
            ExperimentContractErrorCode.INVALID_SCHEMA, "journal attempt missing"
        )

    @staticmethod
    def _read(path: Path) -> dict[str, object]:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_SCHEMA, "journal record is unavailable"
            ) from error
        if not isinstance(value, dict):
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_SCHEMA, "journal record invalid"
            )
        return value

    @staticmethod
    def _write(path: Path, record: dict[str, object]) -> None:
        temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
        payload = json.dumps(record, sort_keys=True, separators=(",", ":"))
        try:
            with temporary.open("w", encoding="utf-8", newline="\n") as output:
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, path)
        except OSError as error:
            raise ExperimentContractError(
                ExperimentContractErrorCode.INVALID_SCHEMA, "journal persistence failed"
            ) from error
        finally:
            if temporary.exists():
                temporary.unlink()


def _now() -> str:
    return datetime.now(UTC).isoformat()
