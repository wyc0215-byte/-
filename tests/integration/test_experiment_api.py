import asyncio
import secrets
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from personal_agent.config import Settings
from personal_agent.domain.models import RuntimeResult
from personal_agent.runtime.fake_runtime import FakeAgentRuntime


def _upgrade(url: str) -> None:
    root = Path(__file__).resolve().parents[2]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")


async def _harness(tmp_path: Path) -> tuple[object, object, str]:
    from personal_agent.api.app import create_app
    from personal_agent.bootstrap import build_application

    token = secrets.token_urlsafe(32)
    database_url = f"sqlite+aiosqlite:///{(tmp_path / 'experiments.db').as_posix()}"
    await asyncio.to_thread(_upgrade, database_url)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    controlled_root = tmp_path / "controlled"
    settings = Settings(
        workspace_root=workspace,
        database_url=database_url,
        api_token=SecretStr(token),
        v2_governance_enabled=True,
        experiment_workspace_root=controlled_root / "experiment-workspaces",
        experiment_artifact_root=controlled_root / "experiment-artifacts",
        experiment_rollback_root=controlled_root / "experiment-rollbacks",
        experiment_reference_input_root=controlled_root / "experiment-references",
        experiment_temp_root=controlled_root / "experiment-temp",
    )
    application = await build_application(
        settings, runtime=FakeAgentRuntime(RuntimeResult(content="ok"))
    )
    return create_app(application), application, token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_experiment_run_blocks_before_consuming_approval(tmp_path: Path) -> None:
    api, application, token = await _harness(tmp_path)
    proposal = {
        "user_id": "user-a",
        "project_ref": "local-project",
        "requested_change": "add validation",
        "scope_paths": ["src"],
        "acceptance_criteria": ["tests pass"],
    }
    async with AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as client:
        created = await client.post(
            "/v1/experiments/proposals", json=proposal, headers=_auth(token)
        )
        proposal_id = created.json()["proposal_id"]
        planned = await client.post(
            f"/v1/experiments/proposals/{proposal_id}/plans",
            json={
                "user_id": "user-a",
                "source_revision": "a" * 40,
                "registered_commands": ["project.pytest"],
            },
            headers=_auth(token),
        )
        plan_id = planned.json()["plan_id"]
        binding = {"plan_id": plan_id, "idempotency_key": "a" * 16}
        approval = await client.post(
            "/v1/experiments/approvals",
            json={"user_id": "user-a", "operation": "run", "binding": binding},
            headers=_auth(token),
        )
        blocked = await client.post(
            f"/v1/experiments/plans/{plan_id}/runs",
            json={
                "user_id": "user-a",
                "idempotency_key": "a" * 16,
                "approval_token": approval.json()["approval_token"],
            },
            headers=_auth(token),
        )
        consumed = await client.post(
            "/v1/experiments/approvals/run/consume",
            json={
                "user_id": "user-a",
                "token": approval.json()["approval_token"],
                "binding": binding,
            },
            headers=_auth(token),
        )

    assert created.status_code == 201
    assert planned.status_code == 201
    assert blocked.status_code == 202
    assert blocked.json()["status"] == "blocked"
    assert blocked.json()["reason_code"] == "windows_sandbox_principal_unavailable"
    assert consumed.status_code == 200
    await application.close()


@pytest.mark.asyncio
async def test_experiment_schemas_reject_raw_execution_controls(tmp_path: Path) -> None:
    api, application, token = await _harness(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as client:
        response = await client.post(
            "/v1/experiments/proposals",
            json={
                "user_id": "user-a",
                "project_ref": "local-project",
                "requested_change": "add validation",
                "scope_paths": ["src"],
                "acceptance_criteria": ["tests pass"],
                "shell": "cmd.exe /c whoami",
            },
            headers=_auth(token),
        )

    assert response.status_code == 422
    await application.close()
