"""Application-facing ports implemented by infrastructure adapters."""

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Protocol

from personal_agent.domain.models import (
    InboundMessage,
    MemoryRecord,
    OutboundMessage,
    ProgressEvent,
    RunRecord,
    RuntimeRequest,
    RuntimeResult,
)

ProgressReporter = Callable[[ProgressEvent], None]


class AgentRuntime(Protocol):
    async def run(
        self,
        request: RuntimeRequest,
        progress: ProgressReporter | None = None,
    ) -> RuntimeResult: ...


class MessageRepository(Protocol):
    async def append(self, message: InboundMessage | OutboundMessage) -> None: ...

    async def find(self, user_id: str, message_id: str) -> dict[str, str] | None: ...

    async def recent(
        self,
        user_id: str,
        session_id: str,
        limit: int,
        before_message_id: str | None = None,
    ) -> Sequence[dict[str, str]]: ...


class MemoryRepository(Protocol):
    async def list_active(self, user_id: str) -> Sequence[MemoryRecord]: ...

    async def upsert_explicit(
        self,
        *,
        user_id: str,
        key: str,
        value: str,
        source_message_id: str,
    ) -> MemoryRecord: ...

    async def request_delete(self, user_id: str, memory_id: str) -> str: ...

    async def confirm_delete(self, user_id: str, approval_token: str) -> MemoryRecord: ...

    async def deny_delete(self, user_id: str, approval_token: str) -> None: ...


class SummaryRepository(Protocol):
    async def get(self, user_id: str, session_id: str) -> str: ...

    async def replace(self, user_id: str, session_id: str, summary: str) -> None: ...


class RunRepository(Protocol):
    async def find_by_input_message(
        self,
        user_id: str,
        input_message_id: str,
    ) -> RunRecord | None: ...

    async def start(self, record: RunRecord) -> None: ...

    async def complete(
        self,
        run_id: str,
        output_message_id: str,
        completed_at: datetime,
    ) -> None: ...

    async def fail(self, run_id: str, error_code: str, completed_at: datetime) -> None: ...
