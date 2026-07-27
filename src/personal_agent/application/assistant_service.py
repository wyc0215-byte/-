"""Single V1 orchestration entry point for every message."""

import asyncio
import re
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import uuid4

from personal_agent.application.context import ContextAssembler
from personal_agent.application.memory_service import MemoryService
from personal_agent.application.router import RequestRouter
from personal_agent.domain.enums import ProgressStage, RunStatus
from personal_agent.domain.errors import DomainError, ErrorCode
from personal_agent.domain.models import (
    InboundMessage,
    OutboundMessage,
    ProgressEvent,
    RunRecord,
    RuntimeRequest,
    RuntimeResult,
)
from personal_agent.domain.ports import (
    AgentRuntime,
    MessageRepository,
    ProgressReporter,
    RunRepository,
)
from personal_agent.skills.registry import StaticSkillRegistry

Clock = Callable[[], datetime]
IdFactory = Callable[[], str]
_EXPLICIT_FACT = re.compile(
    r"^\s*(?:请)?(?:记住|保存)\s*[：:\s]\s*([^=：:]+?)\s*=\s*(.+?)\s*$"
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid4().hex


def _parse_explicit_fact(content: str) -> tuple[str, str] | None:
    matched = _EXPLICIT_FACT.fullmatch(content)
    if matched is None:
        return None
    return matched.group(1).strip(), matched.group(2).strip()


class AssistantService:
    def __init__(
        self,
        *,
        runtime: AgentRuntime,
        messages: MessageRepository,
        runs: RunRepository,
        context: ContextAssembler,
        router: RequestRouter,
        skills: StaticSkillRegistry,
        memory_service: MemoryService,
        clock: Clock = _utc_now,
        id_factory: IdFactory = _new_id,
    ) -> None:
        self._runtime = runtime
        self._messages = messages
        self._runs = runs
        self._context = context
        self._router = router
        self._skills = skills
        self._memory_service = memory_service
        self._clock = clock
        self._id_factory = id_factory

    async def handle(
        self,
        message: InboundMessage,
        progress: ProgressReporter | None = None,
    ) -> OutboundMessage:
        self._validate(message)
        existing = await self._runs.find_by_input_message(message.user_id, message.message_id)
        if existing is not None:
            return await self._replay(existing)

        await self._messages.append(message)
        decision = self._router.route(message.content)
        skill = (
            self._skills.resolve(decision.skill_name, message.content)
            if decision.skill_name is not None
            else None
        )
        run_id = self._id_factory()
        started_at = self._clock()
        await self._runs.start(
            RunRecord(
                run_id=run_id,
                input_message_id=message.message_id,
                output_message_id=None,
                user_id=message.user_id,
                session_id=message.session_id,
                execution_mode=decision.mode,
                skill_name=skill.name if skill else None,
                skill_version=skill.version if skill else None,
                skill_hash=skill.content_hash if skill else None,
                status=RunStatus.RUNNING,
                error_code=None,
                created_at=started_at,
                completed_at=None,
            )
        )
        self._report(
            progress,
            ProgressEvent(run_id=run_id, stage=ProgressStage.PREPARING_CONTEXT),
        )
        try:
            context = await self._context.build(
                user_id=message.user_id,
                session_id=message.session_id,
                current_message_id=message.message_id,
            )
            self._report(
                progress,
                ProgressEvent(run_id=run_id, stage=ProgressStage.CALLING_MODEL),
            )
            result = await self._runtime.run(
                RuntimeRequest(
                    run_id=run_id,
                    message_id=message.message_id,
                    user_id=message.user_id,
                    session_id=message.session_id,
                    mode=decision.mode,
                    user_content=message.content,
                    context=context,
                    skill_name=skill.name if skill else None,
                    skill_version=skill.version if skill else None,
                    skill_instructions=skill.instructions if skill else None,
                ),
                progress=progress,
            )
            self._report(
                progress,
                ProgressEvent(run_id=run_id, stage=ProgressStage.SAVING_RESULT),
            )
            await self._store_explicit_fact_if_needed(message, result)
            output = OutboundMessage(
                message_id=self._id_factory(),
                run_id=run_id,
                user_id=message.user_id,
                session_id=message.session_id,
                content=result.content,
                created_at=self._clock(),
            )
            await self._messages.append(output)
            await self._runs.complete(run_id, output.message_id, output.created_at)
            self._report(
                progress,
                ProgressEvent(run_id=run_id, stage=ProgressStage.COMPLETED),
            )
            return output
        except asyncio.CancelledError:
            await self._runs.fail(
                run_id,
                ErrorCode.RUNTIME_CANCELLED.value,
                self._clock(),
            )
            raise
        except DomainError as error:
            await self._runs.fail(run_id, error.code.value, self._clock())
            raise
        except Exception as error:
            await self._runs.fail(run_id, ErrorCode.RUNTIME_UNAVAILABLE.value, self._clock())
            raise DomainError(
                ErrorCode.RUNTIME_UNAVAILABLE,
                "assistant runtime failed",
            ) from error

    async def _store_explicit_fact_if_needed(
        self,
        message: InboundMessage,
        result: RuntimeResult,
    ) -> None:
        fact = _parse_explicit_fact(message.content)
        if fact is None:
            return
        if any(
            str(event.get("name", "")).endswith("__remember_fact")
            for event in result.tool_events
        ):
            return
        key, value = fact
        await self._memory_service.remember_explicit(
            user_id=message.user_id,
            key=key,
            value=value,
            source_message_id=message.message_id,
            user_content=message.content,
        )

    async def _replay(self, record: RunRecord) -> OutboundMessage:
        if record.status is RunStatus.COMPLETED and record.output_message_id is not None:
            stored = await self._messages.find(record.user_id, record.output_message_id)
            if stored is None:
                raise DomainError(ErrorCode.DATABASE_ERROR, "completed output is missing")
            return OutboundMessage(
                message_id=record.output_message_id,
                run_id=record.run_id,
                user_id=record.user_id,
                session_id=record.session_id,
                content=stored["content"],
                created_at=datetime.fromisoformat(stored["created_at"]),
            )
        if record.status is RunStatus.FAILED:
            try:
                code = ErrorCode(record.error_code or ErrorCode.RUNTIME_UNAVAILABLE)
            except ValueError:
                code = ErrorCode.RUNTIME_UNAVAILABLE
            raise DomainError(code, "message was already processed and failed")
        raise DomainError(ErrorCode.DATABASE_ERROR, "message is already processing")

    @staticmethod
    def _validate(message: InboundMessage) -> None:
        if not all(
            value.strip()
            for value in (
                message.user_id,
                message.session_id,
                message.message_id,
                message.content,
            )
        ):
            raise DomainError(ErrorCode.INVALID_INPUT, "message fields must not be empty")
        if len(message.content) > 64_000:
            raise DomainError(ErrorCode.INVALID_INPUT, "message is too large")

    @staticmethod
    def _report(
        progress: ProgressReporter | None,
        event: ProgressEvent,
    ) -> None:
        if progress is not None:
            progress(event)
