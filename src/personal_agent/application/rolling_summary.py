"""Deterministic V1 token estimation and structured rolling summaries."""

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

RECENT_TURNS_MIN = 8
_SUMMARY_KEYS = {"goal", "constraints", "decisions", "open_items", "entities", "narrative"}
_ENTITY_KEYS = {"people", "places", "dates", "amounts"}


def estimate_tokens(text: str) -> int:
    cjk = sum(1 for char in text if "\u3400" <= char <= "\u9fff")
    other = len(text) - cjk
    return cjk + math.ceil(other / 4) + 8


def _empty_summary() -> dict[str, Any]:
    return {
        "goal": "",
        "constraints": [],
        "decisions": [],
        "open_items": [],
        "entities": {"people": [], "places": [], "dates": [], "amounts": []},
        "narrative": "",
    }


def _parse_valid_summary(value: str) -> dict[str, Any] | None:
    try:
        parsed = json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(parsed, dict) or set(parsed) != _SUMMARY_KEYS:
        return None
    if not isinstance(parsed["goal"], str) or not isinstance(parsed["narrative"], str):
        return None
    if len(parsed["narrative"]) > 800:
        return None
    for key in ("constraints", "decisions", "open_items"):
        if not isinstance(parsed[key], list) or not all(
            isinstance(item, str) for item in parsed[key]
        ):
            return None
    entities = parsed["entities"]
    if not isinstance(entities, dict) or set(entities) != _ENTITY_KEYS:
        return None
    if any(
        not isinstance(entities[key], list)
        or not all(isinstance(item, str) for item in entities[key])
        for key in _ENTITY_KEYS
    ):
        return None
    return parsed


def _deduplicate(values: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(item.strip() for item in values if item.strip()))


def _after_marker(content: str, markers: Sequence[str]) -> str | None:
    for marker in markers:
        position = content.find(marker)
        if position < 0:
            continue
        value = content[position + len(marker) :].lstrip(" ：:")
        return value.strip() or content.strip()
    return None


def _build_summary(previous: str, messages: Sequence[dict[str, str]]) -> str:
    summary = _parse_valid_summary(previous) or _empty_summary()
    constraints = list(summary["constraints"])
    decisions = list(summary["decisions"])
    open_items = list(summary["open_items"])
    narrative_parts = [summary["narrative"]] if summary["narrative"] else []
    for message in messages:
        content = message.get("content", "").strip()
        if not content:
            continue
        goal = _after_marker(content, ("目标", "主要目标"))
        if goal:
            summary["goal"] = goal
        constraint = _after_marker(content, ("约束", "必须", "禁止", "不得", "不能", "不要"))
        if constraint:
            constraints.append(constraint)
        decision = _after_marker(content, ("决定", "已确认"))
        if decision:
            decisions.append(decision)
        open_item = _after_marker(content, ("未完成", "待办", "等待"))
        if open_item:
            open_items.append(open_item)
        narrative_parts.append(content)
    summary["constraints"] = _deduplicate(constraints)
    summary["decisions"] = _deduplicate(decisions)
    summary["open_items"] = _deduplicate(open_items)
    summary["narrative"] = "\n".join(narrative_parts)[-800:]
    return json.dumps(summary, ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class CompactionResult:
    summary_json: str
    recent_messages: tuple[dict[str, str], ...]
    summary_replaced: bool
    compacted_count: int


class RollingSummary:
    def __init__(self, recent_turns_min: int = RECENT_TURNS_MIN) -> None:
        self._recent_turns_min = recent_turns_min

    def compact(
        self,
        messages: Sequence[dict[str, str]],
        previous_summary: str,
        *,
        candidate_summary: str | None = None,
    ) -> CompactionResult:
        keep = min(len(messages), self._recent_turns_min)
        split_at = len(messages) - keep
        compacted = messages[:split_at]
        recent = tuple(messages[split_at:])
        candidate = (
            candidate_summary
            if candidate_summary is not None
            else _build_summary(previous_summary, compacted)
        )
        if _parse_valid_summary(candidate) is None:
            fallback = previous_summary if _parse_valid_summary(previous_summary) else ""
            return CompactionResult(
                summary_json=fallback,
                recent_messages=recent,
                summary_replaced=False,
                compacted_count=len(compacted),
            )
        return CompactionResult(
            summary_json=candidate,
            recent_messages=recent,
            summary_replaced=candidate != previous_summary,
            compacted_count=len(compacted),
        )
