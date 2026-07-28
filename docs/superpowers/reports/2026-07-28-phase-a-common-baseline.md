# Phase A Common Baseline Gate Report

## Baseline and scope

- Intended inherited baseline: `94931a12a58e50d7cd1d6bd1e7fa914f7f0c9820`
- Branch: `feat/personal-agent-v1`
- Approved implementation scope:
  - `src/personal_agent/capabilities/**`
  - `tests/capabilities/**`
  - `tests/acceptance/fixtures/v2_phase_a_cases.json`
  - `tests/acceptance/test_v2_phase_a_acceptance.py`
  - this report
- Pre-existing user worktree state deliberately left unstaged and unmodified:
  - deleted `AGENT.md`, `CLAUDE.md`, `personal-agent-development-roadmap.md`, and `personal-agent-v1-development-guide.md`
  - untracked repository governance design and roadmap documents

## Implemented Phase A baseline

The standalone `personal_agent.capabilities` package supplies immutable contracts, an explicit static catalog, an independent default-deny policy, bound in-memory approval, restrictive trusted hooks, bounded explicit local evidence, result governance, an in-memory journal, and the single `CapabilityExecutor` lifecycle.

No V1 Runtime, API, CLI, bootstrap, persistence, migration, V1 ToolPolicy/tool registry, or V1 static Skill path was modified. No new dependency, database object, network/Web/MCP/Browser/Scheduler/Delivery implementation, arbitrary Shell/file access, dynamic Skill, or Runtime integration was added.

The initial V2 Phase A acceptance corpus contains 11 deterministic real executor scenarios. It is intentionally below the A.1 Task 1 requirement of 64+ fixtures: that expansion and the dedicated `test_phase_a_security_matrix.py` are deferred until this common baseline is reviewed and approved.

## Completed checks

All required checks used the restored project Python 3.12.10 environment.

| Check | Outcome |
|---|---|
| Focused Phase A tests and V2 Phase A acceptance | Passed: 34 tests |
| Full non-live suite: `python -m pytest -m "not live" -q` | Passed: 183 tests, 1 deselected; 1 existing unknown-`live`-mark warning from `D:\mytest\personal_helper\tests\live\test_claude_runtime.py` |
| V1 acceptance: `python -m pytest tests/acceptance/test_v1_acceptance.py -q` | Passed: 61 tests |
| Ruff: `python -m ruff check .` | Passed |
| mypy: `python -m mypy src` | Passed: 48 source files |
| `git diff --check` | Passed |
| Frozen V1 path diff against inherited SHA | No output |

The common-baseline gates now pass. No pre-existing user document state was staged or modified.

## Known A.1 work intentionally deferred

- Task 1: expand to 64+ explicit fixtures and prove every fixture executes a real scenario.
- Tasks 2–6: hardened journal snapshots/namespaces, complete approval binding verification, discovery/hook/audit-fault hardening, enforced aggregate evidence budgets, and the A.1 hard gate.
- All Static Skill implementation remains out of scope until Governance A.1 fully passes.
