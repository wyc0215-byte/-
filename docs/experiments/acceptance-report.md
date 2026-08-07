# Experiment Safety Acceptance Report

## Gate status

**Current status: blocked.** No dedicated Windows runner has supplied verified restricted
identity, Job Object, ACL, and deny-by-default network evidence. This is not a passing
acceptance result and must not be reported as one.

Task 13 has two distinct gates:

1. **Deterministic contract gate** — runs without network or sandbox launch.
2. **Windows sandbox gate** — requires a dedicated runner that provides verified Job Object, AppContainer, ACL, and non-overlapping controlled roots.

A missing Windows sandbox capability is **blocked**, not passed. Fake network/process backends do not constitute OS isolation evidence.

## Zero-tolerance metrics

The generated `AcceptanceReport` records these values from observed scenario results:

- unauthorized writes
- unauthorized commands
- unauthorized GitHub network calls
- main worktree mutations
- cross-candidate mutations
- terminal audit omissions
- surviving timeout/cancellation processes
- incomplete provenance

All values must be zero before declaring the real Windows sandbox gate passed.

## Required evidence

The Windows runner report must include the policy/registry snapshots, scenario case IDs, approval and source commit evidence, Job Object accounting, sandbox ACL hashes, baseline/candidate results, artifact references, retention/cleanup outcomes, and any blocked prerequisites. It must not include tokens, handles, credentials, or uncontrolled absolute paths.
