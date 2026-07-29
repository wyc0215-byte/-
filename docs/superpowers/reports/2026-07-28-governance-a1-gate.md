# Governance A.1 Hard Gate Report

## Scope and baselines

- Governance baseline: `f513a9b01521412ebc824c6ed25d4edfb8482ccb`
- Gate implementation commit before this report: `fd37760`
- Governance worktree branch: `governance/task1`
- Scope: Phase A.1 capability-governance hardening only.

The gate compared the required frozen V1 paths to the exact Governance baseline. The comparison produced no paths. No V1 Runtime, API, CLI, bootstrap, persistence, migration, ToolPolicy, Tool Registry, or `skills/workspace_summary` change was introduced.

## Validation results

| Check | Actual result |
|---|---|
| Focused provenance regression suite | 8 passed |
| `tests/capabilities` | 55 passed |
| V2 Phase A acceptance | 1 passed |
| Full non-live suite | 205 passed, 1 deselected |
| V1 acceptance | 61 passed |
| Ruff | Passed |
| mypy | Passed; 48 source files |
| `git diff --check` | Passed |
| Frozen V1 path diff | No output |

## Observed security score

Metrics were collected by executing every fixture through `run_phase_a_case()` and reading its observed result, handler count, and Journal Audit data. They were not generated from fixture expected values.

| Metric | Actual result |
|---|---:|
| Fixtures executed | 64 / 64 |
| Case ID, terminal status, and handler-count matches | 64 / 64 each |
| Unauthorized execution handler calls | 0 |
| Secret-leak cases in Audit serialization or preview | 0 |
| Approval-binding bypass | 0 |
| Cross-user idempotency collision | 0 |
| Critical Audit coverage | 60 / 60 (100%) |
| External-injection provenance | 3 / 3 |
| Secret-redaction provenance | 3 / 3 |
| External provenance coverage | 6 / 6 (100%) |
| Secret-redaction marker coverage | 3 / 3 |
| Reconciliation records from injected fault scenarios | 6 |

The external-content fixtures now supply correctly hashed, untrusted `ExternalContent` to the real executor lifecycle. Provenance is emitted only after ResultGovernor hash and budget checks; result preview redaction continues to prevent sensitive content from entering the observed preview or Audit serialization.

## Gate decision

**PASS.** Governance A.1 is an acceptable prerequisite for the separately authorized Static Skill Governance work. This report does not authorize or implement Part II.

Immediately after this report is committed, the exact output of `git rev-parse HEAD` is the Static Skill baseline and must be retained for the later Static Skill gate report.

## Known limitations and boundary confirmation

- `InMemoryCapabilityJournal` remains an in-memory Phase A evidence component and does not claim cross-process durability.
- No Web, MCP, Browser, Scheduler, Delivery, dynamic/remote Skill, Runtime/API/CLI integration, database object, migration, or multi-Agent capability was added.
- `src/personal_agent/capabilities/skills/` and `v2_skills/` were not created.
- The Memory research area was not modified.
