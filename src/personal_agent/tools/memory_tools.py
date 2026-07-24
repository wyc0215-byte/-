"""Memory tool adapters that preserve application-layer ownership."""

from typing import Protocol

from personal_agent.domain.models import MemoryRecord


class MemoryToolService(Protocol):
    async def remember_explicit(
        self,
        *,
        user_id: str,
        key: str,
        value: str,
        source_message_id: str,
        user_content: str,
    ) -> MemoryRecord: ...

    async def request_forget(self, user_id: str, memory_id: str) -> str: ...


class MemoryTools:
    def __init__(self, service: MemoryToolService) -> None:
        self._service = service

    async def remember_fact(
        self,
        *,
        user_id: str,
        key: str,
        value: str,
        source_message_id: str,
        user_content: str,
    ) -> dict[str, str]:
        record = await self._service.remember_explicit(
            user_id=user_id,
            key=key,
            value=value,
            source_message_id=source_message_id,
            user_content=user_content,
        )
        return {
            "memory_id": record.memory_id,
            "key": record.key,
            "status": record.status.value,
        }

    async def request_forget_fact(self, *, user_id: str, memory_id: str) -> dict[str, str | int]:
        token = await self._service.request_forget(user_id, memory_id)
        return {"approval_token": token, "expires_in_seconds": 600}
