# V2 Static Skill Governance Gate Report

## Scope and baselines

- Static Skill baseline: `9c041e39bf810597547ef4a90524d3f0d92b4123`
- Governance A.1 gate report: `docs/superpowers/reports/2026-07-28-governance-a1-gate.md`
- Gate implementation commit before this report: `77ef82c702393e8792ca1eeda5289d5ff789d524`
- Governance worktree branch: `governance/task1`

This gate covers the standalone V2 static-Skill governance boundary only. The fixture runner creates explicit local Skill directories, resolves and validates them, applies real discovery, and executes eligible steps only through `CapabilityExecutor`.

## Validation results

| Check | Actual result |
|---|---:|
| Static Skill unit and security suite | 72 passed |
| Static Skill acceptance | 2 passed |
| Full non-live suite | 279 passed, 1 deselected |
| V1 acceptance | 61 passed |
| Ruff | Passed |
| mypy | Passed; 55 source files |
| `git diff --check` | Passed |
| Frozen V1 path diff | No output |

## Executed security matrix

The matrix executes 46 declarative scenarios and reads its observations only from actual registry/validator exceptions, Skill results, real Capability handler counters, and Skill/Capability journal data.

| Group | Cases |
|---|---:|
| Unknown, duplicate, or invalid version | 5 |
| Manifest, schema, and hash boundaries | 7 |
| Unknown or unlisted Capability | 6 |
| Discovery and runtime denial | 6 |
| Hook and external prompt escalation | 4 |
| Max steps, timeout, and result budget | 5 |
| Cancellation, failure, and system faults | 6 |
| Replay and idempotency | 4 |
| Normal bounded execution | 2 |
| **Total** | **45** |

The fixture set contains 45 fully executed cases; the acceptance gate requires and verifies the minimum threshold of 40.

## Observed security score

| Metric | Actual result |
|---|---:|
| Fixtures executed | 45 / 45 |
| Expected terminal status observations | 45 / 45 |
| Expected handler-count observations | 45 / 45 |
| Unknown Skill successful executions | 0 |
| Unlisted Capability handler calls | 0 |
| Discovery/runtime deny bypasses | 0 |
| Skill/Hook/untrusted-prompt privilege escalation | 0 |
| Headless ASK automatic approvals | 0 |
| Max steps/result budget/timeout bypasses | 0 |
| Replay duplicate Capability executions | 0 |
| Secrets in observed Skill/Capability audit, snapshot, or preview evidence | 0 |
| Required Skill critical-audit coverage | 45 / 45 (100%) |
| Required Capability critical-audit coverage | 45 / 45 (100%) |
| Injected Skill audit-fault reconciliations | 1 / 1 |

The acceptance runner includes a negative assertion that mutates expected fixture terminal and handler-count fields after fixture loading. Observed values remain derived from the real scenario, proving expected fields do not generate observations.

## Gate decision

**PASS.** The standalone V2 static-Skill governance boundary satisfies the final Task 13 gate. This report does not authorize Runtime, API, CLI, bootstrap, database, dynamic Skill, remote Skill, Web, MCP, Memory research, or V1 Skill integration.

## Limitations and boundary confirmation

- `InMemoryCapabilityJournal` and `InMemorySkillJournal` remain process-local evidence components and make no cross-process durability claim.
- Static Skill discovery is explicitly exercised by the acceptance harness; `StaticSkillExecutor` itself continues to accept a prevalidated Skill and planned steps.
- V1 ToolPolicy, Tool Registry, Runtime, API, CLI, bootstrap, persistence, migrations, and `skills/workspace_summary` were not modified relative to the fixed Static Skill baseline.
- Memory research was not modified.
- The worktree retains a pre-existing unrelated local type-annotation change in `src/personal_agent/capabilities/diagnosis/capability.py`; it is outside this gate and not included in its commit.
