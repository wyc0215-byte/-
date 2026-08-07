"""CLI commands backed by the same application bootstrap as the API."""

import asyncio
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import uuid4

import typer
import uvicorn
from sqlalchemy import text

from personal_agent.api.app import create_app
from personal_agent.bootstrap import Application, build_application
from personal_agent.cli.progress import ProgressFactory, rich_progress_session
from personal_agent.config import claude_credentials_configured
from personal_agent.domain.errors import DomainError
from personal_agent.domain.models import InboundMessage

ApplicationFactory = Callable[[], Coroutine[Any, Any, Application]]


def _load(factory: ApplicationFactory) -> Application:
    return asyncio.run(factory())


def create_cli(
    application_factory: ApplicationFactory = build_application,
    *,
    progress_factory: ProgressFactory = rich_progress_session,
) -> typer.Typer:
    cli = typer.Typer(no_args_is_help=True)
    memories_cli = typer.Typer(no_args_is_help=True)
    experiments_cli = typer.Typer(no_args_is_help=True)
    cli.add_typer(memories_cli, name="memories")
    cli.add_typer(experiments_cli, name="experiments")

    @cli.command()
    def doctor() -> None:
        async def inspect() -> tuple[bool, bool, bool, str, str | None]:
            application = await application_factory()
            async with application.database.session_factory() as session:
                database_ready = (await session.scalar(text("SELECT 1"))) == 1
            workspace_ready = application.settings.workspace_root.is_dir()
            claude_ready = claude_credentials_configured()
            return (
                database_ready,
                workspace_ready,
                claude_ready,
                application.governance.status,
                application.governance.reason_code,
            )

        (
            database_ready,
            workspace_ready,
            claude_ready,
            governance_status,
            governance_reason,
        ) = asyncio.run(inspect())
        typer.echo(f"database: {'ready' if database_ready else 'not ready'}")
        typer.echo(f"workspace: {'ready' if workspace_ready else 'not ready'}")
        typer.echo(f"claude credentials: {'configured' if claude_ready else 'not configured'}")
        typer.echo(f"v2 governance: {governance_status}")
        if governance_reason is not None:
            typer.echo(f"v2 governance reason: {governance_reason}")
        if not database_ready or not workspace_ready:
            raise typer.Exit(code=1)

    @cli.command()
    def serve() -> None:
        application = _load(application_factory)
        uvicorn.run(
            create_app(application),
            host=application.settings.api_host,
            port=application.settings.api_port,
        )

    @cli.command()
    def chat(
        session: Annotated[str, typer.Option("--session")] = "default",
        user_id: Annotated[str, typer.Option("--user-id")] = "local-user",
    ) -> None:
        application = _load(application_factory)
        while True:
            content = typer.prompt("you")
            if content.strip().casefold() in {"/exit", "exit", "quit"}:
                return
            inbound = InboundMessage(
                user_id=user_id,
                session_id=session,
                content=content,
                message_id=uuid4().hex,
                created_at=datetime.now(UTC),
            )
            try:
                with progress_factory() as report:
                    output = asyncio.run(
                        application.service.handle(
                            inbound,
                            progress=report,
                        )
                    )
            except KeyboardInterrupt:
                typer.echo("请求已取消")
                continue
            except DomainError as error:
                typer.echo(f"请求失败 [{error.code.value}]: {error}", err=True)
                continue
            typer.echo(output.content)

    @experiments_cli.command("status")
    def experiment_status(
        run_id: str,
        user_id: Annotated[str, typer.Option("--user-id")] = "local-user",
    ) -> None:
        application = _load(application_factory)
        service = application.governance.experiments
        if service is None:
            typer.echo(
                f"blocked: {application.governance.reason_code or application.governance.status}"
            )
            raise typer.Exit(code=1)
        item = service.status(user_id, run_id)
        if item is None:
            typer.echo("not_found")
            raise typer.Exit(code=1)
        typer.echo(f"run_id: {item.run_id}")
        typer.echo(f"status: {item.status}")
        if item.result is not None:
            typer.echo(f"result: {item.result}")

    @experiments_cli.command("cancel")
    def cancel_experiment(
        run_id: str,
        user_id: Annotated[str, typer.Option("--user-id")] = "local-user",
    ) -> None:
        application = _load(application_factory)
        service = application.governance.experiments
        if service is None:
            typer.echo(
                f"blocked: {application.governance.reason_code or application.governance.status}"
            )
            raise typer.Exit(code=1)
        item = service.cancel(user_id, run_id)
        typer.echo(f"run_id: {item.run_id}")
        typer.echo(f"status: {item.status}")

    @memories_cli.command("list")
    def list_memories(
        user_id: Annotated[str, typer.Option("--user-id")] = "local-user",
    ) -> None:
        application = _load(application_factory)
        memories = asyncio.run(application.memory_service.list_active(user_id))
        for memory in memories:
            typer.echo(f"{memory.memory_id} {memory.key}={memory.value}")

    @memories_cli.command("remember")
    def remember(
        fact: str,
        user_id: Annotated[str, typer.Option("--user-id")] = "local-user",
        session: Annotated[str, typer.Option("--session")] = "default",
    ) -> None:
        if "=" not in fact:
            raise typer.BadParameter("fact must use key=value")
        application = _load(application_factory)
        inbound = InboundMessage(
            user_id=user_id,
            session_id=session,
            content=f"记住 {fact}",
            message_id=uuid4().hex,
            created_at=datetime.now(UTC),
        )
        try:
            with progress_factory() as report:
                output = asyncio.run(
                    application.service.handle(
                        inbound,
                        progress=report,
                    )
                )
        except KeyboardInterrupt:
            typer.echo("请求已取消")
            raise typer.Exit(code=130) from None
        except DomainError as error:
            typer.echo(f"请求失败 [{error.code.value}]: {error}", err=True)
            raise typer.Exit(code=1) from None
        typer.echo(output.content)

    @memories_cli.command("forget")
    def forget(
        memory_id: str,
        user_id: Annotated[str, typer.Option("--user-id")] = "local-user",
    ) -> None:
        application = _load(application_factory)
        token = asyncio.run(application.memory_service.request_forget(user_id, memory_id))
        if not typer.confirm("Confirm permanent memory deletion?"):
            asyncio.run(application.memory_service.deny_forget(user_id, token))
            typer.echo("cancelled")
            return
        asyncio.run(application.memory_service.confirm_forget(user_id, token))
        typer.echo("deleted")

    return cli


app = create_cli()
