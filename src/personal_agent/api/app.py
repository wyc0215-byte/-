"""FastAPI application exposing the V1 local contract."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, FastAPI, Request, status
from fastapi.responses import JSONResponse

from personal_agent.api.dependencies import get_application, require_bearer
from personal_agent.api.schemas import MemoryCreate, MessageCreate, MessageResponse, UserAction
from personal_agent.bootstrap import Application, build_application
from personal_agent.domain.errors import DomainError, ErrorCode
from personal_agent.domain.models import InboundMessage, MemoryRecord

_ERROR_STATUS = {
    ErrorCode.INVALID_INPUT: status.HTTP_400_BAD_REQUEST,
    ErrorCode.UNAUTHORIZED: status.HTTP_401_UNAUTHORIZED,
    ErrorCode.SESSION_NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorCode.MEMORY_NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorCode.APPROVAL_NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorCode.APPROVAL_EXPIRED: status.HTTP_410_GONE,
    ErrorCode.PATH_OUTSIDE_WORKSPACE: status.HTTP_403_FORBIDDEN,
    ErrorCode.FILE_TOO_LARGE: status.HTTP_400_BAD_REQUEST,
    ErrorCode.UNSUPPORTED_FILE_TYPE: status.HTTP_400_BAD_REQUEST,
    ErrorCode.TOOL_DENIED: status.HTTP_403_FORBIDDEN,
    ErrorCode.RUNTIME_UNAVAILABLE: status.HTTP_503_SERVICE_UNAVAILABLE,
    ErrorCode.RUNTIME_TIMEOUT: status.HTTP_504_GATEWAY_TIMEOUT,
    ErrorCode.SUMMARY_INVALID: status.HTTP_500_INTERNAL_SERVER_ERROR,
    ErrorCode.DATABASE_ERROR: status.HTTP_500_INTERNAL_SERVER_ERROR,
}


def _memory_payload(memory: MemoryRecord) -> dict[str, object]:
    return {
        "memory_id": memory.memory_id,
        "key": memory.key,
        "value": memory.value,
        "status": memory.status.value,
        "source_message_id": memory.source_message_id,
    }


def create_app(application: Application | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(api: FastAPI) -> AsyncIterator[None]:
        owned = application is None
        selected = application or await build_application()
        api.state.application = selected
        try:
            yield
        finally:
            if owned:
                await selected.close()

    api = FastAPI(title="Personal Agent V1", lifespan=lifespan)
    if application is not None:
        api.state.application = application

    @api.exception_handler(DomainError)
    async def domain_error_handler(request: Request, error: DomainError) -> JSONResponse:
        return JSONResponse(
            status_code=_ERROR_STATUS[error.code],
            content={"detail": {"code": error.code.value, "message": str(error)}},
        )

    @api.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    router = APIRouter(prefix="/v1", dependencies=[Depends(require_bearer)])

    @router.post("/messages", response_model=MessageResponse)
    async def create_message(payload: MessageCreate, request: Request) -> MessageResponse:
        app_state = get_application(request)
        output = await app_state.service.handle(
            InboundMessage(
                user_id=payload.user_id,
                session_id=payload.session_id,
                content=payload.content,
                message_id=payload.message_id,
                created_at=datetime.now(UTC),
            )
        )
        return MessageResponse(
            run_id=output.run_id,
            session_id=output.session_id,
            content=output.content,
        )

    @router.get("/sessions/{session_id}/messages")
    async def list_messages(
        session_id: str,
        user_id: str,
        request: Request,
    ) -> dict[str, object]:
        app_state = get_application(request)
        messages = await app_state.messages.recent(user_id, session_id, 200)
        return {"messages": list(messages)}

    @router.get("/memories")
    async def list_memories(user_id: str, request: Request) -> dict[str, object]:
        app_state = get_application(request)
        memories = await app_state.memory_service.list_active(user_id)
        return {"memories": [_memory_payload(memory) for memory in memories]}

    @router.post("/memories", status_code=status.HTTP_201_CREATED)
    async def create_memory(payload: MemoryCreate, request: Request) -> dict[str, object]:
        app_state = get_application(request)
        message_id = uuid4().hex
        await app_state.service.handle(
            InboundMessage(
                user_id=payload.user_id,
                session_id="default",
                content=f"记住 {payload.key}={payload.value}",
                message_id=message_id,
                created_at=datetime.now(UTC),
            )
        )
        active = await app_state.memory_service.list_active(payload.user_id)
        memory = next(
            (item for item in active if item.key == payload.key.strip()),
            None,
        )
        if memory is None:
            raise DomainError(ErrorCode.DATABASE_ERROR, "memory write was not persisted")
        return {"memory": _memory_payload(memory)}

    @router.post("/memories/{memory_id}/forget-requests")
    async def request_forget(
        memory_id: str,
        payload: UserAction,
        request: Request,
    ) -> dict[str, object]:
        app_state = get_application(request)
        token = await app_state.memory_service.request_forget(payload.user_id, memory_id)
        return {"approval_token": token, "expires_in_seconds": 600}

    @router.post("/approvals/{approval_token}/confirm")
    async def confirm_approval(
        approval_token: str,
        payload: UserAction,
        request: Request,
    ) -> dict[str, object]:
        app_state = get_application(request)
        memory = await app_state.memory_service.confirm_forget(
            payload.user_id,
            approval_token,
        )
        return {"status": "deleted", "memory_id": memory.memory_id}

    @router.post("/approvals/{approval_token}/deny")
    async def deny_approval(
        approval_token: str,
        payload: UserAction,
        request: Request,
    ) -> dict[str, str]:
        app_state = get_application(request)
        await app_state.memory_service.deny_forget(payload.user_id, approval_token)
        return {"status": "denied"}

    api.include_router(router)
    return api


app = create_app()
