"""Explicit-only long-term memory admission."""

import re
from collections.abc import Sequence

from personal_agent.domain.errors import DomainError, ErrorCode
from personal_agent.domain.models import MemoryRecord
from personal_agent.domain.ports import MemoryRepository

_EXPLICIT_INTENT_MARKERS = (
    "记住",
    "请保存",
    "以后称呼",
    "remember",
    "save this",
)
_SENSITIVE_KEY_MARKERS = (
    "password",
    "passwd",
    "passcode",
    "api_key",
    "apikey",
    "token",
    "secret",
    "credential",
    "验证码",
    "密码",
    "密钥",
    "令牌",
)
_SENSITIVE_VALUE_PATTERN = re.compile(
    r"(?i)(?:sk-ant-|bearer\s+|(?:password|passwd|api[_ -]?key|token|secret)\s*[:=])"
)


def has_explicit_memory_intent(content: str) -> bool:
    normalized = content.casefold()
    return any(marker in normalized for marker in _EXPLICIT_INTENT_MARKERS)


def _is_sensitive(key: str, value: str) -> bool:
    normalized_key = key.casefold().replace("-", "_").replace(" ", "_")
    return any(marker in normalized_key for marker in _SENSITIVE_KEY_MARKERS) or bool(
        _SENSITIVE_VALUE_PATTERN.search(value)
    )


class MemoryService:
    """Apply V1 admission rules before using the memory repository."""

    def __init__(self, repository: MemoryRepository) -> None:
        self._repository = repository

    async def remember_explicit(
        self,
        *,
        user_id: str,
        key: str,
        value: str,
        source_message_id: str,
        user_content: str,
    ) -> MemoryRecord:
        if not has_explicit_memory_intent(user_content):
            raise DomainError(ErrorCode.TOOL_DENIED, "explicit memory intent is required")
        normalized_key = key.strip()
        normalized_value = value.strip()
        if not normalized_key or not normalized_value:
            raise DomainError(ErrorCode.INVALID_INPUT, "memory key and value are required")
        if len(normalized_key) > 128 or len(normalized_value) > 4096:
            raise DomainError(ErrorCode.INVALID_INPUT, "memory key or value is too long")
        if _is_sensitive(normalized_key, normalized_value):
            raise DomainError(ErrorCode.INVALID_INPUT, "sensitive values cannot be remembered")
        return await self._repository.upsert_explicit(
            user_id=user_id,
            key=normalized_key,
            value=normalized_value,
            source_message_id=source_message_id,
        )

    async def list_active(self, user_id: str) -> Sequence[MemoryRecord]:
        return await self._repository.list_active(user_id)

    async def request_forget(self, user_id: str, memory_id: str) -> str:
        return await self._repository.request_delete(user_id, memory_id)

    async def confirm_forget(self, user_id: str, approval_token: str) -> MemoryRecord:
        return await self._repository.confirm_delete(user_id, approval_token)

    async def deny_forget(self, user_id: str, approval_token: str) -> None:
        await self._repository.deny_delete(user_id, approval_token)
