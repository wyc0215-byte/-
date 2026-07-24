import secrets
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from personal_agent.config import Settings
from personal_agent.domain.models import RuntimeResult
from personal_agent.runtime.fake_runtime import FakeAgentRuntime


async def _harness(tmp_path: Path) -> tuple[Any, Any, str, FakeAgentRuntime]:
    from personal_agent.api.app import create_app
    from personal_agent.bootstrap import build_application

    token = secrets.token_urlsafe(32)
    settings = Settings(
        workspace_root=tmp_path,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'api.db').as_posix()}",
        api_token=SecretStr(token),
    )
    runtime = FakeAgentRuntime(RuntimeResult(content="ok"))
    application = await build_application(settings, runtime=runtime)
    return create_app(application), application, token, runtime


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_health_is_public_but_v1_requires_bearer(tmp_path: Path) -> None:
    api, application, _, _ = await _harness(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as client:
        health = await client.get("/health")
        unauthorized = await client.get("/v1/memories", params={"user_id": "user-a"})

    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert unauthorized.status_code == 401
    assert unauthorized.json()["detail"]["code"] == "UNAUTHORIZED"
    await application.close()


@pytest.mark.asyncio
async def test_message_endpoint_is_idempotent_and_session_messages_are_scoped(
    tmp_path: Path,
) -> None:
    api, application, token, runtime = await _harness(tmp_path)
    payload = {
        "user_id": "user-a",
        "session_id": "session-a",
        "message_id": "message-a",
        "content": "hello",
    }
    async with AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as client:
        first = await client.post("/v1/messages", json=payload, headers=_auth(token))
        second = await client.post("/v1/messages", json=payload, headers=_auth(token))
        own = await client.get(
            "/v1/sessions/session-a/messages",
            params={"user_id": "user-a"},
            headers=_auth(token),
        )
        other = await client.get(
            "/v1/sessions/session-a/messages",
            params={"user_id": "user-b"},
            headers=_auth(token),
        )

    assert first.status_code == 200
    assert second.json() == first.json()
    assert len(runtime.requests) == 1
    assert [item["role"] for item in own.json()["messages"]] == ["user", "assistant"]
    assert other.json()["messages"] == []
    await application.close()


@pytest.mark.asyncio
async def test_memory_api_uses_message_audit_chain_and_is_user_scoped(tmp_path: Path) -> None:
    api, application, token, _ = await _harness(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as client:
        created = await client.post(
            "/v1/memories",
            json={"user_id": "user-a", "key": "name", "value": "Alice"},
            headers=_auth(token),
        )
        own = await client.get(
            "/v1/memories",
            params={"user_id": "user-a"},
            headers=_auth(token),
        )
        other = await client.get(
            "/v1/memories",
            params={"user_id": "user-b"},
            headers=_auth(token),
        )

    assert created.status_code == 201
    assert [(item["key"], item["value"]) for item in own.json()["memories"]] == [
        ("name", "Alice")
    ]
    assert other.json()["memories"] == []
    messages = await application.messages.recent("user-a", "default", 10)
    assert messages[0]["content"] == "记住 name=Alice"
    await application.close()


@pytest.mark.asyncio
async def test_forget_requires_matching_one_time_confirmation(tmp_path: Path) -> None:
    api, application, token, _ = await _harness(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as client:
        await client.post(
            "/v1/memories",
            json={"user_id": "user-a", "key": "city", "value": "Shanghai"},
            headers=_auth(token),
        )
        memory_id = (await application.memory_service.list_active("user-a"))[0].memory_id
        requested = await client.post(
            f"/v1/memories/{memory_id}/forget-requests",
            json={"user_id": "user-a"},
            headers=_auth(token),
        )
        approval_token = requested.json()["approval_token"]
        wrong_user = await client.post(
            f"/v1/approvals/{approval_token}/confirm",
            json={"user_id": "user-b"},
            headers=_auth(token),
        )
        still_present = await application.memory_service.list_active("user-a")
        confirmed = await client.post(
            f"/v1/approvals/{approval_token}/confirm",
            json={"user_id": "user-a"},
            headers=_auth(token),
        )
        replay = await client.post(
            f"/v1/approvals/{approval_token}/confirm",
            json={"user_id": "user-a"},
            headers=_auth(token),
        )

    assert requested.status_code == 200
    assert wrong_user.status_code == 404
    assert still_present
    assert confirmed.status_code == 200
    assert await application.memory_service.list_active("user-a") == []
    assert replay.status_code == 404
    await application.close()


@pytest.mark.asyncio
async def test_denied_approval_cannot_be_confirmed(tmp_path: Path) -> None:
    api, application, token, _ = await _harness(tmp_path)
    memory = await application.memory_service.remember_explicit(
        user_id="user-a",
        key="city",
        value="Shanghai",
        source_message_id="message-a",
        user_content="记住 city=Shanghai",
    )
    async with AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as client:
        requested = await client.post(
            f"/v1/memories/{memory.memory_id}/forget-requests",
            json={"user_id": "user-a"},
            headers=_auth(token),
        )
        approval_token = requested.json()["approval_token"]
        denied = await client.post(
            f"/v1/approvals/{approval_token}/deny",
            json={"user_id": "user-a"},
            headers=_auth(token),
        )
        confirmed = await client.post(
            f"/v1/approvals/{approval_token}/confirm",
            json={"user_id": "user-a"},
            headers=_auth(token),
        )

    assert denied.status_code == 200
    assert confirmed.status_code == 404
    assert await application.memory_service.list_active("user-a")
    await application.close()
