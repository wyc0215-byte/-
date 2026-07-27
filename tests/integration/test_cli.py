import asyncio
import secrets
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from pydantic import SecretStr
from typer.testing import CliRunner

from personal_agent.config import Settings
from personal_agent.domain.enums import ProgressStage, RiskLevel
from personal_agent.domain.models import (
    InboundMessage,
    OutboundMessage,
    ProgressEvent,
    RuntimeResult,
)
from personal_agent.domain.ports import ProgressReporter
from personal_agent.runtime.fake_runtime import FakeAgentRuntime


def _application(tmp_path: Path) -> object:
    from personal_agent.bootstrap import build_application

    settings = Settings(
        workspace_root=tmp_path,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'cli.db').as_posix()}",
        api_token=SecretStr(secrets.token_urlsafe(32)),
    )
    return asyncio.run(
        build_application(
            settings,
            runtime=FakeAgentRuntime(RuntimeResult(content="ok")),
        )
    )


def _factory(application: object) -> Callable[[], Awaitable[object]]:
    async def build() -> object:
        return application

    return build


def test_doctor_reports_readiness_without_secret_values(tmp_path: Path) -> None:
    from personal_agent.cli.main import create_cli

    application = _application(tmp_path)
    token = application.settings.api_token.get_secret_value()  # type: ignore[attr-defined]
    result = CliRunner().invoke(create_cli(_factory(application)), ["doctor"])

    assert result.exit_code == 0
    assert "database: ready" in result.stdout
    assert "workspace: ready" in result.stdout
    assert token not in result.stdout
    asyncio.run(application.close())  # type: ignore[attr-defined]


def test_doctor_accepts_enterprise_gateway_without_printing_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from personal_agent.cli.main import create_cli

    application = _application(tmp_path)
    gateway_url = "https://gateway.example"
    gateway_token = "private-gateway-token"
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", gateway_url)
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", gateway_token)

    result = CliRunner().invoke(create_cli(_factory(application)), ["doctor"])

    assert result.exit_code == 0
    assert "claude credentials: configured" in result.stdout
    assert gateway_url not in result.stdout
    assert gateway_token not in result.stdout
    asyncio.run(application.close())  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        (
            ProgressEvent("run-a", ProgressStage.PREPARING_CONTEXT),
            "准备上下文",
        ),
        (
            ProgressEvent("run-a", ProgressStage.CALLING_MODEL),
            "调用模型",
        ),
        (
            ProgressEvent(
                "run-a",
                ProgressStage.EXECUTING_TOOL,
                "read_text_file",
                RiskLevel.READ_ONLY,
            ),
            "执行只读工具：read_text_file",
        ),
        (
            ProgressEvent(
                "run-a",
                ProgressStage.EXECUTING_TOOL,
                "remember_fact",
                RiskLevel.REVERSIBLE_WRITE,
            ),
            "执行受控工具：remember_fact",
        ),
        (
            ProgressEvent("run-a", ProgressStage.SAVING_RESULT),
            "保存结果",
        ),
        (
            ProgressEvent("run-a", ProgressStage.COMPLETED),
            "已完成",
        ),
    ],
)
def test_progress_description(event: ProgressEvent, expected: str) -> None:
    from personal_agent.cli.progress import progress_description

    assert progress_description(event) == expected


def test_chat_reports_progress_and_prints_answer_once(tmp_path: Path) -> None:
    from personal_agent.cli.main import create_cli

    application = _application(tmp_path)
    events: list[ProgressEvent] = []

    @contextmanager
    def recording_progress() -> Iterator[ProgressReporter]:
        yield events.append

    result = CliRunner().invoke(
        create_cli(_factory(application), progress_factory=recording_progress),
        ["chat"],
        input="hello\nexit\n",
    )

    assert result.exit_code == 0
    assert [event.stage for event in events] == [
        ProgressStage.PREPARING_CONTEXT,
        ProgressStage.CALLING_MODEL,
        ProgressStage.SAVING_RESULT,
        ProgressStage.COMPLETED,
    ]
    assert result.stdout.count("ok") == 1
    asyncio.run(application.close())  # type: ignore[attr-defined]


def test_chat_handles_keyboard_interrupt_without_traceback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from personal_agent.cli.main import create_cli

    application = _application(tmp_path)

    async def cancelled_handle(
        message: InboundMessage,
        progress: ProgressReporter | None = None,
    ) -> OutboundMessage:
        del message, progress
        raise KeyboardInterrupt

    @contextmanager
    def recording_progress() -> Iterator[ProgressReporter]:
        yield lambda event: None

    monkeypatch.setattr(application.service, "handle", cancelled_handle)
    result = CliRunner().invoke(
        create_cli(_factory(application), progress_factory=recording_progress),
        ["chat"],
        input="hello\nexit\n",
    )

    assert result.exit_code == 0
    assert "请求已取消" in result.stdout
    assert "Traceback" not in result.stdout
    asyncio.run(application.close())  # type: ignore[attr-defined]


def test_cli_can_remember_list_and_confirm_forget(tmp_path: Path) -> None:
    from personal_agent.cli.main import create_cli

    application = _application(tmp_path)
    cli = create_cli(_factory(application))
    runner = CliRunner()

    remembered = runner.invoke(cli, ["memories", "remember", "name=Alice"])
    listed = runner.invoke(cli, ["memories", "list"])
    memory = asyncio.run(application.memory_service.list_active("local-user"))[0]  # type: ignore[attr-defined]
    forgotten = runner.invoke(
        cli,
        ["memories", "forget", memory.memory_id],
        input="y\n",
    )

    assert remembered.exit_code == 0
    assert listed.exit_code == 0
    assert "name=Alice" in listed.stdout
    assert forgotten.exit_code == 0
    assert asyncio.run(application.memory_service.list_active("local-user")) == []  # type: ignore[attr-defined]
    asyncio.run(application.close())  # type: ignore[attr-defined]
