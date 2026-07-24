from datetime import UTC, datetime

import pytest

from personal_agent.domain.enums import MemoryStatus
from personal_agent.domain.errors import DomainError, ErrorCode
from personal_agent.domain.models import MemoryRecord


class FakeMemoryRepository:
    def __init__(self) -> None:
        self.active: dict[tuple[str, str], MemoryRecord] = {}
        self.write_count = 0
        self.delete_requests: list[tuple[str, str]] = []

    async def list_active(self, user_id: str) -> list[MemoryRecord]:
        return [
            record
            for (owner, _), record in self.active.items()
            if owner == user_id and record.status is MemoryStatus.ACTIVE
        ]

    async def upsert_explicit(
        self,
        *,
        user_id: str,
        key: str,
        value: str,
        source_message_id: str,
    ) -> MemoryRecord:
        self.write_count += 1
        record = MemoryRecord(
            memory_id=f"memory-{self.write_count}",
            user_id=user_id,
            key=key,
            value=value,
            source_message_id=source_message_id,
            confidence=1.0,
            importance=1.0,
            status=MemoryStatus.ACTIVE,
            valid_from=datetime.now(UTC),
        )
        self.active[(user_id, key)] = record
        return record

    async def request_delete(self, user_id: str, memory_id: str) -> str:
        self.delete_requests.append((user_id, memory_id))
        return "generated-one-time-token"

    async def confirm_delete(self, user_id: str, approval_token: str) -> MemoryRecord:
        raise NotImplementedError


@pytest.mark.asyncio
async def test_implicit_chat_does_not_write_memory() -> None:
    from personal_agent.application.memory_service import MemoryService

    repository = FakeMemoryRepository()
    service = MemoryService(repository)

    with pytest.raises(DomainError) as raised:
        await service.remember_explicit(
            user_id="user-a",
            key="drink",
            value="tea",
            source_message_id="message-a",
            user_content="I like tea",
        )

    assert raised.value.code is ErrorCode.TOOL_DENIED
    assert repository.write_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["password", "api_token", "验证码", "secret"])
async def test_sensitive_memory_key_is_rejected(key: str) -> None:
    from personal_agent.application.memory_service import MemoryService

    repository = FakeMemoryRepository()
    service = MemoryService(repository)

    with pytest.raises(DomainError) as raised:
        await service.remember_explicit(
            user_id="user-a",
            key=key,
            value="must-not-persist",
            source_message_id="message-a",
            user_content=f"请记住 {key}=must-not-persist",
        )

    assert raised.value.code is ErrorCode.INVALID_INPUT
    assert repository.write_count == 0


@pytest.mark.asyncio
async def test_explicit_memory_can_update_same_key() -> None:
    from personal_agent.application.memory_service import MemoryService

    repository = FakeMemoryRepository()
    service = MemoryService(repository)

    await service.remember_explicit(
        user_id="user-a",
        key="name",
        value="old",
        source_message_id="message-a",
        user_content="记住 name=old",
    )
    updated = await service.remember_explicit(
        user_id="user-a",
        key="name",
        value="new",
        source_message_id="message-b",
        user_content="以后称呼 name=new",
    )

    assert updated.value == "new"
    assert [item.value for item in await service.list_active("user-a")] == ["new"]


@pytest.mark.asyncio
async def test_forget_request_only_creates_approval() -> None:
    from personal_agent.application.memory_service import MemoryService

    repository = FakeMemoryRepository()
    service = MemoryService(repository)

    token = await service.request_forget("user-a", "memory-a")

    assert token == "generated-one-time-token"
    assert repository.delete_requests == [("user-a", "memory-a")]
