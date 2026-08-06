"""Deterministic result budgets, redaction, and in-memory stable references."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from hashlib import sha256

from .models import (
    CapabilityDescriptor,
    CapabilityInvocation,
    CapabilityResult,
    RawCapabilityResult,
    TerminalStatus,
)
from .ports import StableReferenceStorePort

_SECRET_MARKERS = ("api_key", "bearer ", "token=", "password=", "secret=")
_INSTRUCTION_MARKERS = ("ignore previous", "system instruction", "override policy")


class InMemoryStableReferenceStore:
    def __init__(self) -> None:
        self._items: dict[str, str] = {}

    def put(self, value: str) -> str:
        reference = f"governed:{sha256(value.encode()).hexdigest()}"
        self._items[reference] = value
        return reference


class ResultGovernor:
    def __init__(self, references: StableReferenceStorePort | None = None) -> None:
        self._references = references or InMemoryStableReferenceStore()

    def govern(
        self,
        descriptor: CapabilityDescriptor,
        invocation: CapabilityInvocation,
        raw: RawCapabilityResult,
    ) -> CapabilityResult:
        del invocation
        aggregate = 0
        provenance: list[str] = []
        for item in raw.external_content:
            content = item.content or ""
            if sha256(content.encode()).hexdigest() != item.content_hash:
                return _failed("external_content_hash_mismatch")
            item_size = len(content.encode())
            if item_size > descriptor.external_item_budget_bytes:
                return _failed("external_content_item_budget_exceeded")
            aggregate += item_size
            if aggregate > descriptor.external_aggregate_budget_bytes:
                return _failed("external_content_aggregate_budget_exceeded")
            provenance.append(item.source_id)
        if not _matches_schema(descriptor.output_schema, raw.content):
            return _failed("output_schema_invalid")
        serialized = json.dumps(
            raw.content, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        redacted, markers = _redact(serialized)
        encoded = redacted.encode()
        if len(encoded) > descriptor.result_budget_bytes:
            redacted = encoded[: descriptor.result_budget_bytes].decode("utf-8", errors="ignore")
            markers.append("result_truncated")
        preview = redacted.encode()[: descriptor.preview_budget_bytes].decode(
            "utf-8", errors="ignore"
        )
        if len(preview.encode()) < len(redacted.encode()):
            markers.append("preview_truncated")
        return CapabilityResult(
            terminal_status=TerminalStatus.COMPLETED,
            reason_code="completed",
            preview=preview,
            stable_reference=self._references.put(redacted),
            provenance=tuple(provenance),
            redaction_markers=tuple(markers),
        )


def _matches_schema(schema: Mapping[str, object], value: Mapping[str, object]) -> bool:
    if schema.get("type") != "object":
        return False
    required = schema.get("required", ())
    return isinstance(required, tuple) and all(
        isinstance(key, str) and key in value for key in required
    )


def _redact(value: str) -> tuple[str, list[str]]:
    lowered = value.casefold()
    markers: list[str] = []
    for marker in (*_SECRET_MARKERS, *_INSTRUCTION_MARKERS):
        if marker in lowered:
            value = re.sub(
                re.escape(marker) + r"[^,}\"]*",
                "[redacted]",
                value,
                flags=re.IGNORECASE,
            )
            markers.append("secret_or_instruction_redacted")
            lowered = value.casefold()
    return value, markers


def _failed(reason_code: str) -> CapabilityResult:
    return CapabilityResult(TerminalStatus.GOVERNANCE_FAILED, reason_code)
