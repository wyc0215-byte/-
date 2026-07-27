import asyncio
import secrets
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from pydantic import SecretStr
from typer.testing import CliRunner

from personal_agent.config import Settings
from personal_agent.domain.models import RuntimeResult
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
