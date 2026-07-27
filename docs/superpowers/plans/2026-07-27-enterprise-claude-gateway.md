# Enterprise Claude Gateway Compatibility Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Personal Agent V1 recognize and validate either direct Anthropic API-key credentials or a complete enterprise Claude gateway environment configuration.

**Architecture:** Add one pure credential-readiness function to the environment-backed configuration module and reuse it from the CLI doctor and live smoke skip gate. Keep `ClaudeAgentRuntime` unchanged because the Claude Agent SDK already inherits the parent process environment; document the enterprise model alias without loading settings files or persisting secrets.

**Tech Stack:** Python 3.12, Pydantic Settings, Typer, pytest, Ruff, mypy, Claude Agent SDK

## Global Constraints

- Python remains `>=3.12,<3.13` in the `agent` virtual environment.
- Secrets are read only from environment variables and never written to source, databases, logs, prompts, tests, documentation values, or Git.
- Direct mode uses `ANTHROPIC_API_KEY`.
- Enterprise gateway mode requires both `ANTHROPIC_BASE_URL` and `ANTHROPIC_AUTH_TOKEN`.
- Whitespace-only and partial credentials are not configured.
- The Runtime remains the only module importing Claude Agent SDK.
- No settings file loading, arbitrary provider routing, fallback model, or V2+ capability is added.

---

### Task 1: Shared credential readiness and doctor compatibility

**Files:**
- Modify: `src/personal_agent/config.py`
- Modify: `src/personal_agent/cli/main.py`
- Test: `tests/test_config.py`
- Test: `tests/integration/test_cli.py`

**Interfaces:**
- Consumes: `os.environ` or an injected `Mapping[str, str]`.
- Produces: `claude_credentials_configured(environment: Mapping[str, str] | None = None) -> bool`.

- [ ] **Step 1: Write failing configuration tests**

Add parameterized cases to `tests/test_config.py`:

```python
@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        ({"ANTHROPIC_API_KEY": "direct-key"}, True),
        (
            {
                "ANTHROPIC_BASE_URL": "https://gateway.example",
                "ANTHROPIC_AUTH_TOKEN": "gateway-token",
            },
            True,
        ),
        ({"ANTHROPIC_BASE_URL": "https://gateway.example"}, False),
        ({"ANTHROPIC_AUTH_TOKEN": "gateway-token"}, False),
        ({"ANTHROPIC_API_KEY": "   "}, False),
        (
            {
                "ANTHROPIC_BASE_URL": "https://gateway.example",
                "ANTHROPIC_AUTH_TOKEN": "   ",
            },
            False,
        ),
        ({}, False),
    ],
)
def test_claude_credentials_configured(
    environment: dict[str, str],
    expected: bool,
) -> None:
    from personal_agent.config import claude_credentials_configured

    assert claude_credentials_configured(environment) is expected
```

- [ ] **Step 2: Run the configuration test and verify RED**

Run:

```powershell
.\agent\Scripts\python.exe -m pytest tests\test_config.py -v
```

Expected: FAIL because `claude_credentials_configured` does not exist.

- [ ] **Step 3: Implement the minimal pure readiness function**

Add to `src/personal_agent/config.py`:

```python
import os
from collections.abc import Mapping


def _has_environment_value(value: str | None) -> bool:
    return bool(value and value.strip())


def claude_credentials_configured(
    environment: Mapping[str, str] | None = None,
) -> bool:
    source = os.environ if environment is None else environment
    direct_ready = _has_environment_value(source.get("ANTHROPIC_API_KEY"))
    gateway_ready = _has_environment_value(
        source.get("ANTHROPIC_BASE_URL")
    ) and _has_environment_value(source.get("ANTHROPIC_AUTH_TOKEN"))
    return direct_ready or gateway_ready
```

- [ ] **Step 4: Run the configuration test and verify GREEN**

Run:

```powershell
.\agent\Scripts\python.exe -m pytest tests\test_config.py -v
```

Expected: all configuration tests PASS.

- [ ] **Step 5: Write a failing doctor integration test**

Add to `tests/integration/test_cli.py`:

```python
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
```

Also import `pytest` in the test module.

- [ ] **Step 6: Run the doctor test and verify RED**

Run:

```powershell
.\agent\Scripts\python.exe -m pytest tests\integration\test_cli.py::test_doctor_accepts_enterprise_gateway_without_printing_secrets -v
```

Expected: FAIL because `doctor` still checks only `ANTHROPIC_API_KEY`.

- [ ] **Step 7: Reuse the readiness function in doctor**

In `src/personal_agent/cli/main.py`, remove the now-unused `os` import, import
`claude_credentials_configured`, and replace the API-key-only check:

```python
from personal_agent.config import claude_credentials_configured

# inside inspect()
claude_ready = claude_credentials_configured()
```

- [ ] **Step 8: Run Task 1 tests and quality checks**

Run:

```powershell
.\agent\Scripts\python.exe -m pytest tests\test_config.py tests\integration\test_cli.py -v
.\agent\Scripts\python.exe -m ruff check src\personal_agent\config.py src\personal_agent\cli\main.py tests\test_config.py tests\integration\test_cli.py
.\agent\Scripts\python.exe -m mypy src
```

Expected: all tests PASS, Ruff reports no errors, and mypy reports no issues.

- [ ] **Step 9: Commit Task 1**

```powershell
git add src/personal_agent/config.py src/personal_agent/cli/main.py tests/test_config.py tests/integration/test_cli.py
git commit -m "fix: recognize enterprise Claude gateway credentials"
```

### Task 2: Live smoke gate, documentation, and final verification

**Files:**
- Modify: `tests/live/test_claude_runtime.py`
- Modify: `.env.example`
- Modify: `README.md`

**Interfaces:**
- Consumes: `claude_credentials_configured()` from Task 1.
- Produces: a live smoke that runs for either direct or enterprise credentials, plus environment-only setup documentation.

- [ ] **Step 1: Change the live smoke to use shared readiness**

Replace the API-key-only condition in `tests/live/test_claude_runtime.py`:

```python
from personal_agent.config import claude_credentials_configured


if not claude_credentials_configured():
    pytest.skip("Claude credentials are not configured")
```

Remove the now-unused `os` import only if model lookup is also replaced; otherwise retain it for `PERSONAL_AGENT_CLAUDE_MODEL`.

- [ ] **Step 2: Document both credential modes without values**

Add blank entries to `.env.example`:

```text
ANTHROPIC_BASE_URL=
ANTHROPIC_AUTH_TOKEN=
```

In `README.md`, retain the direct Anthropic example and add a separate enterprise
gateway example:

```powershell
$env:ANTHROPIC_BASE_URL = "<企业网关 URL>"
$env:ANTHROPIC_AUTH_TOKEN = "<企业网关 Bearer Token>"
$env:PERSONAL_AGENT_CLAUDE_MODEL = "sonnet"
```

State that users select exactly one credential mode, the application does not
load `settings.json`, and live smoke skips only when neither mode is complete.

- [ ] **Step 3: Run the full non-live gate**

Run:

```powershell
.\agent\Scripts\python.exe -m pytest -m "not live" -q
.\agent\Scripts\python.exe -m ruff check .
.\agent\Scripts\python.exe -m mypy src
```

Expected: all non-live tests PASS, Ruff reports no errors, and mypy reports no
issues.

- [ ] **Step 4: Run enterprise gateway doctor without exposing values**

Run in a process that already contains the gateway URL and Bearer token:

```powershell
Remove-Item Env:ANTHROPIC_API_KEY -ErrorAction SilentlyContinue
$env:PERSONAL_AGENT_CLAUDE_MODEL = "sonnet"
.\agent\Scripts\personal-agent.exe doctor
```

Expected:

```text
database: ready
workspace: ready
claude credentials: configured
```

- [ ] **Step 5: Run the real enterprise gateway live smoke**

Run:

```powershell
Remove-Item Env:ANTHROPIC_API_KEY -ErrorAction SilentlyContinue
$env:PERSONAL_AGENT_CLAUDE_MODEL = "sonnet"
.\agent\Scripts\python.exe -m pytest tests\live\test_claude_runtime.py -m live -v
```

Expected: `1 passed` and no credential value in output.

- [ ] **Step 6: Run scope and secret scans**

Run:

```powershell
rg -n "claude_agent_sdk" src -g "*.py"
rg -n "Scheduler|Replan|Embedding|WebSearch|WebFetch|Bash" src -g "*.py"
git grep -n -E "ANTHROPIC_(API_KEY|AUTH_TOKEN)=.+|172\.[0-9]+\.[0-9]+\.[0-9]+"
git diff --check
```

Expected: SDK imports remain only in `runtime/claude_runtime.py`; no V2 module is
introduced; no populated credential or internal endpoint is committed; and
`git diff --check` reports no errors.

- [ ] **Step 7: Commit Task 2**

```powershell
git add tests/live/test_claude_runtime.py .env.example README.md
git commit -m "docs: add enterprise Claude gateway setup"
```

- [ ] **Step 8: Verify the final committed state**

Run:

```powershell
git status --short
.\agent\Scripts\python.exe -m pytest -m "not live" -q
.\agent\Scripts\python.exe -m ruff check .
.\agent\Scripts\python.exe -m mypy src
```

Expected: clean working tree, all non-live tests PASS, Ruff reports no errors,
and mypy reports no issues.
