# CLI Application Progress Events Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add provider-neutral application progress events so the CLI shows a dynamic stage and elapsed time, prints the final answer once, and safely records `Ctrl+C` cancellation.

**Architecture:** Define immutable progress contracts in the domain layer, emit orchestration stages from `AssistantService`, and emit approved Tool stages from `ClaudeAgentRuntime` without exposing SDK types. Render events only in the CLI through an injectable Rich progress session; the API continues to call the same service without a reporter.

**Tech Stack:** Python 3.12, Claude Agent SDK, Typer, Rich, asyncio, SQLAlchemy, pytest, Ruff, mypy

## Global Constraints

- Python remains `>=3.12,<3.13` in the `agent` virtual environment.
- Current scope remains V1; no Scheduler, P&E, Replan, Task Memory, multi-Agent, streaming API, Web UI, or message channel is added.
- Claude Agent SDK imports remain confined to `src/personal_agent/runtime/claude_runtime.py`.
- Progress output never contains prompts, Tool arguments, Tool output, file contents, memory values, API keys, Bearer tokens, or environment-variable values.
- The final answer remains non-streaming and is printed exactly once.
- There is no application-imposed hard timeout.
- `Ctrl+C` marks an existing Run terminally failed with `RUNTIME_CANCELLED`.
- Unit and integration tests never call a real model.
- Existing user changes to `AGENT.md` and `AGENTS.md` remain untouched.

---

### Task 1: Define provider-neutral progress contracts

**Files:**
- Modify: `src/personal_agent/domain/enums.py`
- Modify: `src/personal_agent/domain/errors.py`
- Modify: `src/personal_agent/domain/models.py`
- Modify: `src/personal_agent/domain/ports.py`
- Modify: `src/personal_agent/runtime/fake_runtime.py`
- Test: `tests/unit/test_domain_contracts.py`

**Interfaces:**
- Consumes: existing `RiskLevel`, `RuntimeRequest`, and `RuntimeResult`.
- Produces: `ProgressStage`, `ProgressEvent`, `ProgressReporter`, and the optional `progress` argument on `AgentRuntime.run()`.

- [ ] **Step 1: Write failing domain contract tests**

Extend `tests/unit/test_domain_contracts.py`:

```python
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
```

- [ ] **Step 2: Run domain tests and verify RED**

Run:

```powershell
.\agent\Scripts\python.exe -m pytest tests\unit\test_domain_contracts.py -v
```

Expected: FAIL because `ProgressStage`, `ProgressEvent`, and
`RUNTIME_CANCELLED` do not exist.

- [ ] **Step 3: Implement the minimal domain contracts**

Add to `src/personal_agent/domain/enums.py`:

```python
class ProgressStage(StrEnum):
    PREPARING_CONTEXT = "preparing_context"
    CALLING_MODEL = "calling_model"
    EXECUTING_TOOL = "executing_tool"
    SAVING_RESULT = "saving_result"
    COMPLETED = "completed"
```

Add to `src/personal_agent/domain/errors.py`:

```python
RUNTIME_CANCELLED = "RUNTIME_CANCELLED"
```

Add to `src/personal_agent/domain/models.py`:

```python
@dataclass(frozen=True)
class ProgressEvent:
    run_id: str
    stage: ProgressStage
    tool_name: str | None = None
    tool_risk: RiskLevel | None = None
```

Import `ProgressStage` and `RiskLevel` from `domain.enums`.

Update `src/personal_agent/domain/ports.py`:

```python
from collections.abc import Callable, Sequence
from personal_agent.domain.models import ProgressEvent

ProgressReporter = Callable[[ProgressEvent], None]


class AgentRuntime(Protocol):
    async def run(
        self,
        request: RuntimeRequest,
        progress: ProgressReporter | None = None,
    ) -> RuntimeResult: ...
```

Update `FakeAgentRuntime.run()` to accept the same optional reporter without
emitting synthetic stages:

```python
async def run(
    self,
    request: RuntimeRequest,
    progress: ProgressReporter | None = None,
) -> RuntimeResult:
    del progress
    self.requests.append(request)
    return self._result
```

- [ ] **Step 4: Run domain tests and verify GREEN**

Run:

```powershell
.\agent\Scripts\python.exe -m pytest tests\unit\test_domain_contracts.py -v
.\agent\Scripts\python.exe -m ruff check src\personal_agent\domain src\personal_agent\runtime\fake_runtime.py tests\unit\test_domain_contracts.py
.\agent\Scripts\python.exe -m mypy src
```

Expected: domain tests PASS, Ruff reports no errors, and mypy reports no issues.

- [ ] **Step 5: Commit Task 1**

```powershell
git add src/personal_agent/domain src/personal_agent/runtime/fake_runtime.py tests/unit/test_domain_contracts.py
git commit -m "feat: define application progress events"
```

### Task 2: Emit orchestration stages and audit cancellation

**Files:**
- Modify: `src/personal_agent/application/assistant_service.py`
- Modify: `tests/integration/test_assistant_service.py`

**Interfaces:**
- Consumes: `ProgressEvent`, `ProgressReporter`, `ProgressStage`, and `ErrorCode.RUNTIME_CANCELLED`.
- Produces: `AssistantService.handle(message, progress=None)` with deterministic stage order and terminal cancellation audit.

- [ ] **Step 1: Write a failing successful-stage test**

Add to `tests/integration/test_assistant_service.py`:

```python
@pytest.mark.asyncio
async def test_service_emits_deterministic_progress_stages(tmp_path: Path) -> None:
    from personal_agent.domain.enums import ProgressStage

    runtime = FakeAgentRuntime(RuntimeResult(content="ok"))
    harness = await _build_harness(tmp_path, runtime)
    events: list[ProgressEvent] = []

    output = await harness["service"].handle(_message("hello"), progress=events.append)

    assert output.content == "ok"
    assert [event.stage for event in events] == [
        ProgressStage.PREPARING_CONTEXT,
        ProgressStage.CALLING_MODEL,
        ProgressStage.SAVING_RESULT,
        ProgressStage.COMPLETED,
    ]
    assert len({event.run_id for event in events}) == 1
    assert all(event.tool_name is None for event in events)
    await harness["database"].dispose()
```

Import `ProgressEvent` for the type annotation.

- [ ] **Step 2: Run the stage test and verify RED**

Run:

```powershell
.\agent\Scripts\python.exe -m pytest tests\integration\test_assistant_service.py::test_service_emits_deterministic_progress_stages -v
```

Expected: FAIL because `handle()` does not accept `progress`.

- [ ] **Step 3: Implement orchestration-stage emission**

Change the signature:

```python
async def handle(
    self,
    message: InboundMessage,
    progress: ProgressReporter | None = None,
) -> OutboundMessage:
```

After `runs.start()`, emit:

```python
self._report(
    progress,
    ProgressEvent(run_id=run_id, stage=ProgressStage.PREPARING_CONTEXT),
)
```

Immediately before `runtime.run()`, emit `CALLING_MODEL`, and pass
`progress=progress` to the Runtime. Immediately before persistence of the
assistant output, emit `SAVING_RESULT`. Emit `COMPLETED` only after
`runs.complete()` succeeds.

Add one small helper:

```python
@staticmethod
def _report(
    progress: ProgressReporter | None,
    event: ProgressEvent,
) -> None:
    if progress is not None:
        progress(event)
```

- [ ] **Step 4: Run the stage test and verify GREEN**

Run:

```powershell
.\agent\Scripts\python.exe -m pytest tests\integration\test_assistant_service.py::test_service_emits_deterministic_progress_stages -v
```

Expected: PASS.

- [ ] **Step 5: Write a failing cancellation-audit test**

Add imports for `asyncio` and `ProgressReporter`, then add:

```python
@pytest.mark.asyncio
async def test_cancelled_request_marks_run_failed(tmp_path: Path) -> None:
    class CancellingRuntime:
        async def run(
            self,
            request: RuntimeRequest,
            progress: ProgressReporter | None = None,
        ) -> RuntimeResult:
            del request, progress
            raise asyncio.CancelledError

    harness = await _build_harness(tmp_path, CancellingRuntime())

    with pytest.raises(asyncio.CancelledError):
        await harness["service"].handle(_message("hello"))

    run = await harness["runs"].find_by_input_message("user-a", "message-a")
    assert run is not None
    assert run.status is RunStatus.FAILED
    assert run.error_code == ErrorCode.RUNTIME_CANCELLED.value
    await harness["database"].dispose()
```

- [ ] **Step 6: Run the cancellation test and verify RED**

Run:

```powershell
.\agent\Scripts\python.exe -m pytest tests\integration\test_assistant_service.py::test_cancelled_request_marks_run_failed -v
```

Expected: FAIL because cancellation leaves the Run in `RUNNING`.

- [ ] **Step 7: Implement terminal cancellation audit**

Import `asyncio` and add an exception branch before `except DomainError`:

```python
except asyncio.CancelledError:
    await self._runs.fail(
        run_id,
        ErrorCode.RUNTIME_CANCELLED.value,
        self._clock(),
    )
    raise
```

Update the two existing custom test runtimes in
`tests/integration/test_assistant_service.py` to accept
`progress: ProgressReporter | None = None` and discard it.

- [ ] **Step 8: Run Task 2 tests and quality checks**

Run:

```powershell
.\agent\Scripts\python.exe -m pytest tests\integration\test_assistant_service.py -v
.\agent\Scripts\python.exe -m ruff check src\personal_agent\application\assistant_service.py tests\integration\test_assistant_service.py
.\agent\Scripts\python.exe -m mypy src
```

Expected: all AssistantService tests PASS, Ruff reports no errors, and mypy
reports no issues.

- [ ] **Step 9: Commit Task 2**

```powershell
git add src/personal_agent/application/assistant_service.py tests/integration/test_assistant_service.py
git commit -m "feat: report assistant lifecycle progress"
```

### Task 3: Emit approved Tool execution stages from Claude Runtime

**Files:**
- Modify: `src/personal_agent/runtime/claude_runtime.py`
- Modify: `tests/unit/test_claude_runtime_config.py`

**Interfaces:**
- Consumes: `ProgressReporter`, `ProgressEvent`, registered `ToolDefinition` metadata.
- Produces: Runtime events for `EXECUTING_TOOL` and subsequent `CALLING_MODEL`, without exposing SDK messages or Tool arguments.

- [ ] **Step 1: Write a failing Runtime progress test**

Add to `tests/unit/test_claude_runtime_config.py`:

```python
@pytest.mark.asyncio
async def test_runtime_reports_only_registered_tool_metadata(tmp_path: Path) -> None:
    from personal_agent.domain.enums import ProgressStage, RiskLevel
    from personal_agent.domain.models import ProgressEvent

    async def fake_query(
        *,
        prompt: str,
        options: object,
    ) -> AsyncIterator[object]:
        del prompt, options
        yield FakeAssistantMessage(
            [
                FakeToolBlock(
                    "tool-1",
                    "mcp__personal_agent__current_time",
                    {"timezone": "Asia/Shanghai", "secret": "must-not-escape"},
                )
            ]
        )
        yield FakeAssistantMessage([FakeTextBlock("done")])
        yield FakeResultMessage(result="done", session_id="provider-session")

    runtime = _runtime(tmp_path, fake_query)
    events: list[ProgressEvent] = []

    await runtime.run(  # type: ignore[attr-defined]
        _request(ExecutionMode.REACT, "现在几点？"),
        progress=events.append,
    )

    assert [(event.stage, event.tool_name, event.tool_risk) for event in events] == [
        (
            ProgressStage.EXECUTING_TOOL,
            "current_time",
            RiskLevel.READ_ONLY,
        ),
        (ProgressStage.CALLING_MODEL, None, None),
    ]
    assert "Asia/Shanghai" not in repr(events)
    assert "must-not-escape" not in repr(events)
```

- [ ] **Step 2: Run the Runtime progress test and verify RED**

Run:

```powershell
.\agent\Scripts\python.exe -m pytest tests\unit\test_claude_runtime_config.py::test_runtime_reports_only_registered_tool_metadata -v
```

Expected: FAIL because `ClaudeAgentRuntime.run()` does not accept or emit
progress.

- [ ] **Step 3: Implement registered Tool progress mapping**

Update `ClaudeAgentRuntime.run()` to accept the optional reporter. Before
iterating, build an approved metadata map from `_definitions_for(request)`:

```python
definitions = self._definitions_for(request)
approved_tools = {
    f"mcp__{_SERVER_NAME}__{definition.name}": definition
    for definition in definitions
}
tool_in_progress = False
```

At the beginning of each SDK message after a Tool-use message, emit:

```python
if tool_in_progress:
    progress(
        ProgressEvent(
            run_id=request.run_id,
            stage=ProgressStage.CALLING_MODEL,
        )
    )
    tool_in_progress = False
```

When a Tool block is observed, look up its SDK name in `approved_tools`. Only
when found, emit:

```python
progress(
    ProgressEvent(
        run_id=request.run_id,
        stage=ProgressStage.EXECUTING_TOOL,
        tool_name=definition.name,
        tool_risk=definition.risk_level,
    )
)
tool_in_progress = True
```

Never place `tool_input` in `ProgressEvent`.

- [ ] **Step 4: Run Runtime tests and quality checks**

Run:

```powershell
.\agent\Scripts\python.exe -m pytest tests\unit\test_claude_runtime_config.py -v
.\agent\Scripts\python.exe -m ruff check src\personal_agent\runtime tests\unit\test_claude_runtime_config.py
.\agent\Scripts\python.exe -m mypy src
```

Expected: all Runtime tests PASS, Ruff reports no errors, and mypy reports no
issues.

- [ ] **Step 5: Commit Task 3**

```powershell
git add src/personal_agent/runtime/claude_runtime.py tests/unit/test_claude_runtime_config.py
git commit -m "feat: report approved tool execution progress"
```

### Task 4: Render dynamic CLI progress and handle cancellation safely

**Files:**
- Create: `src/personal_agent/cli/progress.py`
- Modify: `src/personal_agent/cli/main.py`
- Modify: `pyproject.toml`
- Modify: `tests/integration/test_cli.py`

**Interfaces:**
- Consumes: `ProgressEvent`, `ProgressReporter`, `ProgressStage`, and `RiskLevel`.
- Produces: `rich_progress_session()` and injectable `ProgressFactory` used by `create_cli()`.

- [ ] **Step 1: Write failing progress-description tests**

Add to `tests/integration/test_cli.py`:

```python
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
```

- [ ] **Step 2: Run the description test and verify RED**

Run:

```powershell
.\agent\Scripts\python.exe -m pytest tests\integration\test_cli.py::test_progress_description -v
```

Expected: FAIL because `personal_agent.cli.progress` does not exist.

- [ ] **Step 3: Implement the Rich progress session**

Add `"rich>=13"` to runtime dependencies in `pyproject.toml`.

Create `src/personal_agent/cli/progress.py`:

```python
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager

from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, TimeElapsedColumn

from personal_agent.domain.enums import ProgressStage, RiskLevel
from personal_agent.domain.models import ProgressEvent
from personal_agent.domain.ports import ProgressReporter

ProgressFactory = Callable[[], AbstractContextManager[ProgressReporter]]


def progress_description(event: ProgressEvent) -> str:
    if event.stage is ProgressStage.PREPARING_CONTEXT:
        return "准备上下文"
    if event.stage is ProgressStage.CALLING_MODEL:
        return "调用模型"
    if event.stage is ProgressStage.EXECUTING_TOOL:
        category = (
            "执行只读工具"
            if event.tool_risk is RiskLevel.READ_ONLY
            else "执行受控工具"
        )
        return f"{category}：{event.tool_name or 'unknown'}"
    if event.stage is ProgressStage.SAVING_RESULT:
        return "保存结果"
    return "已完成"


@contextmanager
def rich_progress_session() -> Iterator[ProgressReporter]:
    console = Console(stderr=True)
    progress = Progress(
        SpinnerColumn(),
        TextColumn("{task.description}"),
        TimeElapsedColumn(),
        console=console,
        transient=True,
        disable=not console.is_terminal,
    )
    with progress:
        task_id = progress.add_task("准备上下文", total=None)

        def report(event: ProgressEvent) -> None:
            progress.update(task_id, description=progress_description(event))

        yield report
```

- [ ] **Step 4: Run the description tests and verify GREEN**

Run:

```powershell
.\agent\Scripts\python.exe -m pytest tests\integration\test_cli.py::test_progress_description -v
```

Expected: all description cases PASS.

- [ ] **Step 5: Write failing CLI wiring and cancellation tests**

Add a recording progress context manager to `tests/integration/test_cli.py` and
test that Chat passes the reporter to the service:

```python
def test_chat_reports_progress_and_prints_answer_once(tmp_path: Path) -> None:
    from contextlib import contextmanager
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
```

Add a cancellation boundary test:

```python
def test_chat_handles_keyboard_interrupt_without_traceback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextlib import contextmanager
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
```

Import `Iterator`, `InboundMessage`, `OutboundMessage`, `ProgressEvent`,
`ProgressReporter`, `ProgressStage`, and `RiskLevel`.

- [ ] **Step 6: Run CLI wiring tests and verify RED**

Run:

```powershell
.\agent\Scripts\python.exe -m pytest tests\integration\test_cli.py::test_chat_reports_progress_and_prints_answer_once tests\integration\test_cli.py::test_chat_handles_keyboard_interrupt_without_traceback -v
```

Expected: FAIL because `create_cli()` does not accept `progress_factory` and
Chat does not handle cancellation.

- [ ] **Step 7: Wire progress and safe errors into Chat**

Update `create_cli()`:

```python
def create_cli(
    application_factory: ApplicationFactory = build_application,
    *,
    progress_factory: ProgressFactory = rich_progress_session,
) -> typer.Typer:
```

Wrap the Chat service call:

```python
try:
    with progress_factory() as report:
        output = asyncio.run(
            application.service.handle(
                inbound_message,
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
```

Build `inbound_message` before the `try` block. Use the same progress session for
the `memories remember` command; on cancellation print `请求已取消` and exit with
code 130, and on `DomainError` print the safe error and exit with code 1.

- [ ] **Step 8: Run Task 4 tests and quality checks**

Run:

```powershell
.\agent\Scripts\python.exe -m pip install -e ".[dev]"
.\agent\Scripts\python.exe -m pytest tests\integration\test_cli.py -v
.\agent\Scripts\python.exe -m ruff check src\personal_agent\cli tests\integration\test_cli.py
.\agent\Scripts\python.exe -m mypy src
```

Expected: CLI tests PASS, Ruff reports no errors, and mypy reports no issues.

- [ ] **Step 9: Commit Task 4**

```powershell
git add pyproject.toml src/personal_agent/cli tests/integration/test_cli.py
git commit -m "feat: show CLI progress and elapsed time"
```

### Task 5: Documentation and complete V1 verification

**Files:**
- Modify: `README.md`
- Test: existing complete test suite

**Interfaces:**
- Consumes: completed progress feature.
- Produces: user-facing CLI behavior documentation and final acceptance evidence.

- [ ] **Step 1: Document progress and cancellation**

Add to the README CLI section:

```text
交互式 Chat 在等待期间显示准备上下文、调用模型、执行受控 Tool、保存结果和累计耗时。
最终答案仍一次性输出；没有自动超时，可以用 Ctrl+C 取消当前请求并继续会话。
进度不显示 Prompt、Tool 参数、文件正文、记忆值或密钥。
```

- [ ] **Step 2: Run complete non-live gates**

Run:

```powershell
.\agent\Scripts\python.exe -m pytest -m "not live" -q
.\agent\Scripts\python.exe -m pytest tests\acceptance\test_v1_acceptance.py -q
.\agent\Scripts\python.exe -m ruff check .
.\agent\Scripts\python.exe -m mypy src
```

Expected: all non-live and V1 acceptance tests PASS, Ruff reports no errors, and
mypy reports no issues.

- [ ] **Step 3: Run scope and secret scans**

Run:

```powershell
rg -l "from claude_agent_sdk|import claude_agent_sdk" src -g "*.py"
rg --files src | rg -i "scheduler|replan|embedding|multi.?agent|web.?ui"
git grep -l -E "ANTHROPIC_(API_KEY|AUTH_TOKEN)=.+|172\.[0-9]+\.[0-9]+\.[0-9]+"
git diff --check
```

Expected: SDK imports only in `runtime/claude_runtime.py`, no V2 source file, no
populated credential or internal endpoint, and no whitespace errors.

- [ ] **Step 4: Run enterprise gateway live smoke**

Only after Step 2 passes:

```powershell
Remove-Item Env:ANTHROPIC_API_KEY -ErrorAction SilentlyContinue
$env:PERSONAL_AGENT_CLAUDE_MODEL = "sonnet"
.\agent\Scripts\python.exe -m pytest tests\live\test_claude_runtime.py -m live -v
```

Expected: `1 passed` and no secret value in output.

- [ ] **Step 5: Commit documentation**

```powershell
git add README.md
git commit -m "docs: explain CLI progress and cancellation"
```

- [ ] **Step 6: Verify the committed state**

Run:

```powershell
git status --short
.\agent\Scripts\python.exe -m pytest -m "not live" -q
.\agent\Scripts\python.exe -m ruff check .
.\agent\Scripts\python.exe -m mypy src
```

Expected: only the user's pre-existing `AGENT.md/AGENTS.md` changes remain;
all project gates PASS.
