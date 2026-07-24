"""Assemble user-scoped runtime context within the V1 budget."""

from personal_agent.application.rolling_summary import RollingSummary, estimate_tokens
from personal_agent.domain.models import ContextBundle, MemoryRecord
from personal_agent.domain.ports import MemoryRepository, MessageRepository, SummaryRepository


class ContextAssembler:
    def __init__(
        self,
        *,
        messages: MessageRepository,
        memories: MemoryRepository,
        summaries: SummaryRepository,
        rolling: RollingSummary,
        rolling_trigger: int = 24_000,
        recent_turns_min: int = 8,
        memory_limit: int = 20,
    ) -> None:
        self._messages = messages
        self._memories = memories
        self._summaries = summaries
        self._rolling = rolling
        self._rolling_trigger = rolling_trigger
        self._recent_turns_min = recent_turns_min
        self._memory_limit = memory_limit

    async def build(
        self,
        *,
        user_id: str,
        session_id: str,
        current_message_id: str,
    ) -> ContextBundle:
        memories = tuple((await self._memories.list_active(user_id))[: self._memory_limit])
        summary = await self._summaries.get(user_id, session_id)
        recent = tuple(
            await self._messages.recent(
                user_id,
                session_id,
                limit=1000,
                before_message_id=current_message_id,
            )
        )
        estimated = self._estimate(memories, summary, recent)
        if estimated > self._rolling_trigger and len(recent) > self._recent_turns_min:
            result = self._rolling.compact(recent, summary)
            if result.summary_replaced:
                await self._summaries.replace(user_id, session_id, result.summary_json)
                summary = result.summary_json
            recent = result.recent_messages
            estimated = self._estimate(memories, summary, recent)
        return ContextBundle(
            user_profile=memories,
            session_summary=summary,
            recent_messages=recent,
            estimated_tokens=estimated,
        )

    @staticmethod
    def _estimate(
        memories: tuple[MemoryRecord, ...],
        summary: str,
        recent: tuple[dict[str, str], ...],
    ) -> int:
        total = estimate_tokens(summary)
        total += sum(estimate_tokens(f"{item.key}={item.value}") for item in memories)
        total += sum(
            estimate_tokens(f"{message['role']}:{message['content']}") for message in recent
        )
        return total
