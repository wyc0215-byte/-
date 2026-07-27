# Enterprise Claude Gateway Compatibility Design

## Context

Personal Agent V1 already delegates model execution to `ClaudeAgentRuntime` and
inherits environment variables through the Claude Agent SDK. A live check showed
that the configured enterprise Claude-compatible gateway is reachable and its
Bearer token is accepted when the model alias `sonnet` is used.

The remaining gap is readiness detection: the CLI `doctor` command and the live
smoke test currently consider only `ANTHROPIC_API_KEY`. They therefore report an
enterprise gateway configuration as missing even though the Runtime can use it.

## Goals

- Recognize both supported environment-only credential modes:
  - direct Anthropic: non-empty `ANTHROPIC_API_KEY`;
  - enterprise gateway: non-empty `ANTHROPIC_BASE_URL` and
    `ANTHROPIC_AUTH_TOKEN`.
- Keep all secret values out of source code, databases, logs, prompts, tests,
  documentation examples, and Git.
- Make `doctor` and the live smoke test use the same credential-readiness rule.
- Document `PERSONAL_AGENT_CLAUDE_MODEL=sonnet` as the enterprise gateway model
  configuration verified in this environment.
- Preserve every existing V1 security boundary and scope restriction.

## Non-goals

- Reading Claude Code `settings.json` or any other secret-bearing file.
- Persisting or transforming credentials inside the application.
- Supporting arbitrary HTTP providers or adding model routing.
- Changing the default V1 model for direct Anthropic users.
- Adding fallback models, retries, scheduling, or any V2+ capability.

## Options Considered

### 1. Environment-native dual credential detection — selected

Add one small, side-effect-free readiness function that accepts either direct
API-key credentials or the complete enterprise gateway pair. Reuse it in
`doctor` and the live smoke test.

This matches the existing SDK behavior, preserves environment-only secret
handling, and keeps the two authentication modes explicit.

### 2. Copy the gateway token into `ANTHROPIC_API_KEY`

Rejected because it conflates Bearer-token and API-key authentication, can cause
both credential types to be supplied, and produced an invalid-key response
against the direct Anthropic endpoint during diagnosis.

### 3. Load the company Claude Code settings file

Rejected because V1 deliberately disables SDK setting sources. Reading a
secret-bearing settings file would weaken isolation and create an additional
secret-discovery path.

## Design

### Credential readiness

Add a function in the environment-backed configuration module:

```text
ready =
    non_empty(ANTHROPIC_API_KEY)
    OR (
        non_empty(ANTHROPIC_BASE_URL)
        AND non_empty(ANTHROPIC_AUTH_TOKEN)
    )
```

Whitespace-only values are not ready. A gateway URL without a token, or a token
without a gateway URL, is not ready. The function returns only a boolean and
never logs or returns credential values.

### Runtime behavior

`ClaudeAgentRuntime` remains unchanged. The installed Claude Agent SDK merges
the parent process environment into its child process, so the existing adapter
already passes the gateway URL and Bearer token without exposing SDK types or
secrets outside the Runtime boundary.

`PERSONAL_AGENT_CLAUDE_MODEL` remains the only application-owned model setting.
Direct users retain the existing default. Enterprise gateway users set it to
the verified alias `sonnet`.

### CLI and live smoke

`doctor` reports Claude credentials as configured when the shared readiness
function returns true. It continues to print readiness only, never values.

The live smoke uses the same readiness function for its skip condition. It
continues to execute only when explicitly selected with the `live` marker and
after non-live gates pass.

### Documentation

The empty environment-variable example lists both credential modes without
values. The README presents direct and enterprise configurations separately and
warns users not to configure both modes simultaneously.

## Test Strategy

Use TDD for each behavior:

1. Unit tests cover direct API key, complete gateway pair, partial gateway pair,
   missing values, and whitespace-only values.
2. CLI integration tests prove `doctor` recognizes the gateway pair and never
   prints either secret.
3. The live smoke condition recognizes either credential mode.
4. Run the full non-live suite, Ruff, and mypy.
5. Run the real enterprise gateway smoke with
   `PERSONAL_AGENT_CLAUDE_MODEL=sonnet`; no credential value may appear in test
   output.

## Acceptance Criteria

- Direct Anthropic configuration behavior remains compatible.
- Enterprise gateway configuration is reported as ready without an API key.
- Partial or blank gateway configuration is not reported as ready.
- No secret value is persisted or emitted.
- All non-live tests, Ruff, and mypy pass.
- The real enterprise gateway live smoke passes with a non-empty response.
- No V2+ module or capability is introduced.
