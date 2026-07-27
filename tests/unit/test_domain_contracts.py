from dataclasses import FrozenInstanceError
from datetime import UTC, datetime
from typing import get_type_hints

import pytest


def test_domain_enums_match_v1_contract() -> None:
    from personal_agent.domain.enums import (
        ExecutionMode,
        MemoryStatus,
        PolicyDecision,
        RiskLevel,
        RunStatus,
    )

    assert [item.value for item in ExecutionMode] == ["direct", "react"]
    assert [item.value for item in RunStatus] == ["running", "completed", "failed"]
    assert [item.value for item in RiskLevel] == [
        "read_only",
        "reversible_write",
        "external_effect",
        "destructive",
    ]
    assert [item.value for item in PolicyDecision] == [
        "allow",
        "require_confirmation",
        "deny",
    ]
    assert [item.value for item in MemoryStatus] == ["active", "superseded", "deleted"]


def test_inbound_message_is_immutable() -> None:
    from personal_agent.domain.models import InboundMessage

    message = InboundMessage(
        user_id="user-a",
        session_id="session-a",
        content="hello",
        message_id="message-a",
        created_at=datetime.now(UTC),
    )

    with pytest.raises(FrozenInstanceError):
        message.content = "changed"  # type: ignore[misc]


def test_runtime_and_run_models_preserve_v1_fields() -> None:
    from personal_agent.domain.enums import ExecutionMode, RunStatus
    from personal_agent.domain.models import (
        ContextBundle,
        RunRecord,
        RuntimeRequest,
        RuntimeResult,
    )

    context = ContextBundle(
        user_profile=(),
        session_summary="{}",
        recent_messages=(),
        estimated_tokens=8,
    )
    request = RuntimeRequest(
        run_id="run-a",
        message_id="message-a",
        user_id="user-a",
        session_id="session-a",
        mode=ExecutionMode.DIRECT,
        user_content="hello",
        context=context,
    )
    result = RuntimeResult(content="hi")
    record = RunRecord(
        run_id=request.run_id,
        input_message_id=request.message_id,
        output_message_id=None,
        user_id=request.user_id,
        session_id=request.session_id,
        execution_mode=request.mode,
        skill_name=None,
        skill_version=None,
        skill_hash=None,
        status=RunStatus.RUNNING,
        error_code=None,
        created_at=datetime.now(UTC),
        completed_at=None,
    )

    assert request.context is context
    assert result.tool_events == ()
    assert record.execution_mode is ExecutionMode.DIRECT


def test_domain_error_exposes_stable_code() -> None:
    from personal_agent.domain.errors import DomainError, ErrorCode

    error = DomainError(ErrorCode.TOOL_DENIED, "tool is not allowed")

    assert error.code is ErrorCode.TOOL_DENIED
    assert str(error) == "tool is not allowed"


def test_progress_contract_is_provider_neutral_and_immutable() -> None:
    from personal_agent.domain.enums import ProgressStage, RiskLevel
    from personal_agent.domain.models import ProgressEvent

    assert [item.value for item in ProgressStage] == [
        "preparing_context",
        "calling_model",
        "executing_tool",
        "saving_result",
        "completed",
    ]
    event = ProgressEvent(
        run_id="run-a",
        stage=ProgressStage.EXECUTING_TOOL,
        tool_name="read_text_file",
        tool_risk=RiskLevel.READ_ONLY,
    )
    assert event.tool_name == "read_text_file"
    with pytest.raises(FrozenInstanceError):
        event.tool_name = "changed"  # type: ignore[misc]


def test_runtime_cancelled_is_a_stable_domain_error_code() -> None:
    from personal_agent.domain.errors import ErrorCode

    assert ErrorCode.RUNTIME_CANCELLED.value == "RUNTIME_CANCELLED"


def test_repository_ports_keep_user_scoped_signatures() -> None:
    from personal_agent.domain.ports import MemoryRepository, MessageRepository, RunRepository

    message_recent = get_type_hints(MessageRepository.recent)
    memory_list = get_type_hints(MemoryRepository.list_active)
    run_lookup = get_type_hints(RunRepository.find_by_input_message)

    assert "user_id" in message_recent
    assert "user_id" in memory_list
    assert "user_id" in run_lookup
