import json

import pytest

from personal_agent.domain.models import InboundMessage, MemoryRecord


def _message(index: int, content: str) -> dict[str, str]:
    return {
        "message_id": f"message-{index:02d}",
        "role": "user" if index % 2 == 0 else "assistant",
        "content": content,
    }


def test_estimate_tokens_uses_v1_formula() -> None:
    from personal_agent.application.rolling_summary import estimate_tokens

    assert estimate_tokens("中文abcd") == 11


def test_invalid_candidate_does_not_replace_previous_summary() -> None:
    from personal_agent.application.rolling_summary import RollingSummary

    previous = json.dumps(
        {
            "goal": "ship V1",
            "constraints": [],
            "decisions": [],
            "open_items": [],
            "entities": {"people": [], "places": [], "dates": [], "amounts": []},
            "narrative": "safe",
        }
    )
    result = RollingSummary().compact(
        [_message(index, f"old {index}") for index in range(12)],
        previous,
        candidate_summary='{"goal":"missing required fields"}',
    )

    assert result.summary_json == previous
    assert result.summary_replaced is False
    assert len(result.recent_messages) == 8


def test_compaction_keeps_recent_eight_turns_and_structured_constraints() -> None:
    from personal_agent.application.rolling_summary import RollingSummary

    messages = [
        _message(0, "目标：完成个人助手 V1"),
        _message(1, "约束：禁止访问工作目录之外"),
        _message(2, "决定：只使用 SQLite"),
        _message(3, "未完成：实现 API"),
        *[_message(index, f"recent {index}") for index in range(4, 14)],
    ]

    result = RollingSummary().compact(messages, "")
    summary = json.loads(result.summary_json)

    assert result.recent_messages == tuple(messages[-8:])
    assert summary["goal"] == "完成个人助手 V1"
    assert "禁止访问工作目录之外" in summary["constraints"]
    assert "只使用 SQLite" in summary["decisions"]
    assert "实现 API" in summary["open_items"]


class FakeMessageRepository:
    def __init__(self, messages: list[dict[str, str]]) -> None:
        self.messages = messages

    async def append(self, message: InboundMessage) -> None:
        raise NotImplementedError

    async def recent(
        self,
        user_id: str,
        session_id: str,
        limit: int,
        before_message_id: str | None = None,
    ) -> list[dict[str, str]]:
        candidates = self.messages
        if before_message_id is not None:
            candidates = [
                item for item in candidates if item["message_id"] != before_message_id
            ]
        return candidates[-limit:]


class FakeSummaryRepository:
    def __init__(self) -> None:
        self.value = ""
        self.replacements = 0

    async def get(self, user_id: str, session_id: str) -> str:
        return self.value

    async def replace(self, user_id: str, session_id: str, summary: str) -> None:
        self.value = summary
        self.replacements += 1


class FakeProfileRepository:
    async def list_active(self, user_id: str) -> list[MemoryRecord]:
        return []


@pytest.mark.asyncio
async def test_context_rolls_without_deleting_raw_messages_or_repeating_current() -> None:
    from personal_agent.application.context import ContextAssembler
    from personal_agent.application.rolling_summary import RollingSummary

    messages = [
        _message(0, "目标：完成 V1 " + "x" * 200),
        _message(1, "约束：不得删除原始消息 " + "x" * 200),
        *[_message(index, "x" * 200) for index in range(2, 12)],
        {
            "message_id": "current",
            "role": "user",
            "content": "current request",
        },
    ]
    message_repository = FakeMessageRepository(messages)
    summary_repository = FakeSummaryRepository()
    raw_count = len(message_repository.messages)
    assembler = ContextAssembler(
        messages=message_repository,
        memories=FakeProfileRepository(),
        summaries=summary_repository,
        rolling=RollingSummary(),
        rolling_trigger=100,
        recent_turns_min=8,
        memory_limit=20,
    )

    context = await assembler.build(
        user_id="user-a",
        session_id="session-a",
        current_message_id="current",
    )

    assert summary_repository.replacements == 1
    assert len(message_repository.messages) == raw_count
    assert all(item["message_id"] != "current" for item in context.recent_messages)
    structured = json.loads(context.session_summary)
    assert structured["goal"].startswith("完成 V1")
    assert structured["constraints"]
