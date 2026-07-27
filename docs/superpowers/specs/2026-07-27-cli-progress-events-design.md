# CLI Application Progress Events Design

## Context

Personal Agent V1 currently returns only a terminal `OutboundMessage`.
`ClaudeAgentRuntime` consumes the Claude Agent SDK message stream internally,
buffers text, and returns one `RuntimeResult`. The CLI synchronously waits for
`AssistantService.handle()` and prints only the completed answer.

For complex requests, context assembly, multiple model turns, and approved Tool
calls can take long enough that users cannot distinguish healthy processing from
a stalled process. The requested V1 improvement is deterministic operational
feedback: show the current application stage and elapsed time, then print the
complete answer once.

## Goals

- Display a dynamic CLI status with elapsed time while a request is running.
- Report only deterministic application lifecycle stages.
- Report an approved Tool name and its risk-derived display category when a Tool
  actually begins execution.
- Keep the final assistant answer non-streaming and print it exactly once.
- Allow a request to run without an application-imposed hard timeout.
- Make `Ctrl+C` cancel the current request cleanly without a Python traceback.
- Ensure a cancelled Run reaches a terminal database state.
- Preserve the existing API contract and all V1 security boundaries.

## Non-goals

- Exposing model reasoning, chain-of-thought, partial answer tokens, SDK-internal
  messages, or complete prompts.
- Adding background tasks, Task Memory, Scheduler, Replan, P&E, or asynchronous
  task orchestration.
- Adding WebSocket, SSE, Web UI, desktop UI, or message-channel progress.
- Persisting a detailed progress-event history.
- Introducing an automatic request timeout.

## Options Considered

### 1. CLI-only spinner

Wrap `AssistantService.handle()` in one generic spinner.

This is small but cannot truthfully show context, model, Tool, and persistence
stages because the CLI cannot observe those boundaries.

### 2. Application-level progress events — selected

Add a provider-neutral progress event and optional reporter to the application
and Runtime ports. `AssistantService` emits orchestration stages,
`ClaudeAgentRuntime` emits approved Tool execution stages, and the CLI renders
them.

This keeps the CLI independent of Claude Agent SDK, provides accurate stages,
and remains a small V1 channel feature rather than a task orchestration system.

### 3. Expose the raw Claude SDK stream

Forward provider messages directly to the CLI.

This would couple the CLI to SDK types, weaken the Runtime boundary, and risk
displaying provider-internal or sensitive information. It is rejected.

## Domain Model and Interfaces

Add a provider-neutral `ProgressStage` enum:

```text
PREPARING_CONTEXT
CALLING_MODEL
EXECUTING_TOOL
SAVING_RESULT
COMPLETED
```

Add an immutable `ProgressEvent` containing:

```text
run_id
stage
tool_name | None
tool_risk | None
```

The event never contains user content, Prompt text, Tool arguments, Tool output,
file contents, memory values, credentials, or provider messages.

Add an optional synchronous `ProgressReporter` callback to:

```text
AssistantService.handle(message, progress=None)
AgentRuntime.run(request, progress=None)
```

The optional parameter preserves all existing callers. API code continues to
call `handle(message)` without a reporter. Fake and Claude runtimes implement
the same provider-neutral port.

## Event Flow

For a successful Direct request:

```text
AssistantService
  -> PREPARING_CONTEXT
  -> CALLING_MODEL
  -> ClaudeAgentRuntime
  -> SAVING_RESULT
  -> persist assistant message and complete Run
  -> COMPLETED
```

For a ReAct request:

```text
AssistantService
  -> PREPARING_CONTEXT
  -> CALLING_MODEL
  -> ClaudeAgentRuntime
       -> EXECUTING_TOOL immediately before the approved handler
       -> CALLING_MODEL immediately after the handler returns
  -> SAVING_RESULT
  -> persist assistant message and complete Run
  -> COMPLETED
```

The Runtime derives `tool_name` and `tool_risk` from the registered
`ToolDefinition`; it never accepts them from model-provided display text.

## CLI Interaction

The CLI uses Rich's progress renderer with:

- a spinner;
- a stage description;
- a monotonic elapsed-time column.

Rich becomes a direct runtime dependency rather than an accidental transitive
dependency of Typer.

The dynamic line uses these descriptions:

```text
准备上下文
调用模型
执行只读工具：<approved tool name>
执行受控工具：<approved tool name>
继续调用模型
保存结果
```

Read-only Tool risk displays as `执行只读工具`. All V1 write or destructive
risks display as `执行受控工具`. The dynamic line is removed after completion,
then the complete answer is printed once.

When output is not an interactive terminal, the renderer does not emit ANSI
animation. This keeps redirected output and test output clean.

## Cancellation and Error Handling

There is no hard timeout. The elapsed timer continues until completion or manual
cancellation.

On `Ctrl+C`:

1. the active async request is cancelled;
2. `AssistantService` catches `asyncio.CancelledError`;
3. the Run is marked `FAILED` with `RUNTIME_CANCELLED`;
4. cancellation is re-raised so Runtime and SDK resources can close;
5. the CLI stops the progress renderer and prints one concise cancellation line;
6. no Python traceback is displayed.

`RUNTIME_CANCELLED` is a narrow extension to the V1 guide's error-code list,
required by the user's explicit cancellation requirement. The Run schema and
status model are unchanged.

Other `DomainError` failures also stop the renderer and produce a concise error
code and safe message. Full tracebacks remain unavailable in normal CLI mode.

## Security

- Progress events expose only enum values, `run_id`, registered Tool names, and
  registered Tool risk.
- Elapsed time is computed by the CLI with a monotonic clock.
- No progress event is written into prompts or long-term memory.
- Progress rendering never prints environment variables or SDK messages.
- Existing ToolPolicy decisions and Tool argument validation remain unchanged.
- API behavior, authentication, and response schemas remain unchanged.

## Test Strategy

All unit and integration tests use fake runtimes and do not call a real model.

1. Domain tests validate immutable event fields and stage values.
2. AssistantService integration tests record and assert successful stage order.
3. Runtime unit tests assert Tool progress is emitted immediately before the
   handler and that only registered name/risk metadata is present.
4. CLI integration tests use an injected deterministic renderer to assert stage
   text, elapsed-time formatting, one final answer, and no secret values.
5. Cancellation tests assert the Run becomes `FAILED` with
   `RUNTIME_CANCELLED`, the CLI prints a concise cancellation message, and no
   traceback appears.
6. Existing API tests prove the HTTP contract is unchanged.
7. Run the complete non-live suite, Ruff, mypy, scope scans, and then the
   enterprise gateway live smoke.

## Acceptance Criteria

- A long-running CLI request always shows a stage and increasing elapsed time in
  an interactive terminal.
- Direct and ReAct stage sequences are accurate.
- Tool display metadata comes only from the static Tool registry.
- The final answer remains non-streaming and appears exactly once.
- `Ctrl+C` leaves no Run in `RUNNING` and prints no traceback.
- No progress or error output contains secrets, prompts, file bodies, Tool
  arguments, Tool results, or complete memory values.
- HTTP API behavior and all V1 scope restrictions remain unchanged.
- Non-live tests, Ruff, mypy, and enterprise live smoke all pass.
