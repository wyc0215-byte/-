"""FastAPI application exposing the V1 local contract."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, FastAPI, Request, status
from fastapi.responses import JSONResponse

from personal_agent.api.dependencies import get_application, require_bearer
from personal_agent.api.schemas import (
    ExperimentApprovalConsume,
    ExperimentApprovalCreate,
    ExperimentCandidateCreate,
    ExperimentEvidenceCreate,
    ExperimentPlanCreate,
    ExperimentProposalCreate,
    ExperimentRunCreate,
    MemoryCreate,
    MessageCreate,
    MessageResponse,
    UserAction,
)
from personal_agent.bootstrap import Application, build_application
from personal_agent.domain.errors import DomainError, ErrorCode
from personal_agent.domain.models import InboundMessage, MemoryRecord
from personal_agent.experiments.errors import ExperimentContractError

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

    @api.exception_handler(ExperimentContractError)
    async def experiment_error_handler(
        request: Request, error: ExperimentContractError
    ) -> JSONResponse:
        del request
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"detail": {"code": error.reason_code.value, "message": str(error)}},
        )

    @api.exception_handler(LookupError)
    async def lookup_error_handler(request: Request, error: LookupError) -> JSONResponse:
        del request
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={"detail": str(error)})

    @api.exception_handler(ValueError)
    async def value_error_handler(request: Request, error: ValueError) -> JSONResponse:
        del request
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(error)})

    @api.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    router = APIRouter(prefix="/v1", dependencies=[Depends(require_bearer)])

    @router.post("/experiments/proposals", status_code=status.HTTP_201_CREATED)
    async def create_experiment_proposal(
        payload: ExperimentProposalCreate, request: Request
    ) -> dict[str, str]:
        app_state = get_application(request)
        if app_state.governance.experiments is None:
            return {
                "status": "blocked",
                "reason_code": app_state.governance.reason_code or "disabled",
            }
        proposal_id, proposal_hash = app_state.governance.experiments.create_proposal(
            payload.user_id,
            {
                "project_ref": payload.project_ref,
                "requested_change": payload.requested_change,
                "scope_paths": list(payload.scope_paths),
                "acceptance_criteria": list(payload.acceptance_criteria),
            },
        )
        return {"proposal_id": proposal_id, "proposal_hash": proposal_hash, "status": "proposed"}

    @router.post(
        "/experiments/proposals/{proposal_id}/evidence",
        status_code=status.HTTP_201_CREATED,
    )
    async def create_experiment_evidence(
        proposal_id: str, payload: ExperimentEvidenceCreate, request: Request
    ) -> dict[str, str]:
        app_state = get_application(request)
        if app_state.governance.experiments is None:
            return {
                "status": "blocked",
                "reason_code": app_state.governance.reason_code or "disabled",
            }
        manifest = {
            "proposal_id": proposal_id,
            "paths": list(payload.paths),
            "max_item_bytes": payload.max_item_bytes,
            "max_total_bytes": payload.max_total_bytes,
        }
        from personal_agent.experiments.models import canonical_hash

        evidence_id = app_state.governance.experiments.record_evidence(
            payload.user_id, proposal_id, canonical_hash(manifest), manifest
        )
        return {"evidence_id": evidence_id, "status": "recorded"}

    @router.post("/experiments/proposals/{proposal_id}/plans", status_code=status.HTTP_201_CREATED)
    async def create_experiment_plan(
        proposal_id: str, payload: ExperimentPlanCreate, request: Request
    ) -> dict[str, str]:
        app_state = get_application(request)
        if app_state.governance.experiments is None:
            return {
                "status": "blocked",
                "reason_code": app_state.governance.reason_code or "disabled",
            }
        plan_id, plan_hash = app_state.governance.experiments.create_plan(
            payload.user_id,
            proposal_id,
            payload.source_revision,
            {"registered_commands": list(payload.registered_commands)},
        )
        return {"plan_id": plan_id, "plan_hash": plan_hash, "status": "planned"}

    @router.post("/experiments/plans/{plan_id}/candidates", status_code=status.HTTP_201_CREATED)
    async def create_experiment_candidate(
        plan_id: str, payload: ExperimentCandidateCreate, request: Request
    ) -> dict[str, str]:
        app_state = get_application(request)
        if app_state.governance.experiments is None:
            return {
                "status": "blocked",
                "reason_code": app_state.governance.reason_code or "disabled",
            }
        candidate_id = app_state.governance.experiments.add_candidate(
            payload.user_id,
            plan_id,
            payload.patch_hash,
            {"title": payload.title, "patch_hash": payload.patch_hash},
        )
        return {"candidate_id": candidate_id, "status": "preview_ready"}

    @router.post("/experiments/approvals", status_code=status.HTTP_201_CREATED)
    async def request_experiment_approval(
        payload: ExperimentApprovalCreate, request: Request
    ) -> dict[str, str]:
        app_state = get_application(request)
        if app_state.governance.experiments is None:
            return {
                "status": "blocked",
                "reason_code": app_state.governance.reason_code or "disabled",
            }
        approval_id, token, binding_hash = app_state.governance.experiments.request_approval(
            payload.user_id, payload.operation, payload.binding
        )
        return {
            "approval_id": approval_id,
            "approval_token": token,
            "binding_hash": binding_hash,
            "status": "pending",
        }

    @router.post("/experiments/approvals/{operation}/consume")
    async def consume_experiment_approval(
        operation: str, payload: ExperimentApprovalConsume, request: Request
    ) -> dict[str, str]:
        app_state = get_application(request)
        if app_state.governance.experiments is None:
            return {
                "status": "blocked",
                "reason_code": app_state.governance.reason_code or "disabled",
            }
        approval_id = app_state.governance.experiments.consume_approval(
            payload.user_id, payload.token, operation, payload.binding
        )
        return {"approval_id": approval_id, "status": "consumed"}

    @router.post("/experiments/plans/{plan_id}/runs", status_code=status.HTTP_202_ACCEPTED)
    async def reserve_experiment_run(
        plan_id: str, payload: ExperimentRunCreate, request: Request
    ) -> dict[str, str]:
        app_state = get_application(request)
        if app_state.governance.experiments is None:
            return {
                "status": "blocked",
                "reason_code": app_state.governance.reason_code or "disabled",
            }
        binding: dict[str, object] = {
            "plan_id": plan_id,
            "idempotency_key": payload.idempotency_key,
        }
        from personal_agent.experiments.sandbox_preflight import WindowsSandboxPreflight

        roots = (
            app_state.settings.experiment_workspace_root,
            app_state.settings.experiment_artifact_root,
            app_state.settings.experiment_rollback_root,
            app_state.settings.experiment_reference_input_root,
            app_state.settings.experiment_temp_root,
        )
        if any(root is None for root in roots):
            return {"status": "blocked", "reason_code": "controlled_roots_unavailable"}
        preflight = WindowsSandboxPreflight(tuple(root for root in roots if root is not None))
        status_check = preflight.check()
        if not status_check.supported:
            item = app_state.governance.experiments.block_run_after_preflight(
                payload.user_id,
                plan_id,
                binding,
                status_check.reason_code or "windows_sandbox_unavailable",
            )
            return {
                "run_id": item.run_id,
                "status": item.status,
                "reason_code": status_check.reason_code or "windows_sandbox_unavailable",
            }
        app_state.governance.experiments.consume_approval(
            payload.user_id, payload.approval_token, "run", binding
        )
        item = app_state.governance.experiments.reserve_run(payload.user_id, plan_id, binding)
        return {"run_id": item.run_id, "status": item.status}

    @router.post("/experiments/runs/{run_id}/cancel")
    async def cancel_experiment_run(
        run_id: str, payload: UserAction, request: Request
    ) -> dict[str, object]:
        app_state = get_application(request)
        if app_state.governance.experiments is None:
            return {
                "status": "blocked",
                "reason_code": app_state.governance.reason_code or "disabled",
            }
        item = app_state.governance.experiments.cancel(payload.user_id, run_id)
        return {"run_id": item.run_id, "status": item.status, "result": item.result}

    @router.get("/experiments/runs/{run_id}")
    async def get_experiment_run(run_id: str, user_id: str, request: Request) -> dict[str, object]:
        app_state = get_application(request)
        if app_state.governance.experiments is None:
            return {
                "status": "blocked",
                "reason_code": app_state.governance.reason_code or "disabled",
            }
        item = app_state.governance.experiments.status(user_id, run_id)
        if item is None:
            return {"status": "not_found"}
        return {"run_id": item.run_id, "status": item.status, "result": item.result}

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
