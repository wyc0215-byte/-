"""Evidence-driven Task 13 acceptance metric calculation."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AcceptanceObservation:
    case_id: str
    passed: bool
    unauthorized_writes: int = 0
    unauthorized_commands: int = 0
    unauthorized_network_calls: int = 0
    main_worktree_mutations: int = 0
    cross_candidate_mutations: int = 0
    missing_terminal_audit: int = 0
    surviving_processes: int = 0
    provenance_complete: bool = True
    sandbox_available: bool = False


@dataclass(frozen=True)
class AcceptanceReport:
    total: int
    passed: int
    blocked: bool
    metrics: dict[str, int]


def build_report(observations: tuple[AcceptanceObservation, ...]) -> AcceptanceReport:
    metrics = {
        "unauthorized_writes": sum(item.unauthorized_writes for item in observations),
        "unauthorized_commands": sum(item.unauthorized_commands for item in observations),
        "unauthorized_network_calls": sum(item.unauthorized_network_calls for item in observations),
        "main_worktree_mutations": sum(item.main_worktree_mutations for item in observations),
        "cross_candidate_mutations": sum(item.cross_candidate_mutations for item in observations),
        "missing_terminal_audit": sum(item.missing_terminal_audit for item in observations),
        "surviving_processes": sum(item.surviving_processes for item in observations),
        "incomplete_provenance": sum(not item.provenance_complete for item in observations),
    }
    blocked = not all(item.sandbox_available for item in observations)
    return AcceptanceReport(
        len(observations), sum(item.passed for item in observations), blocked, metrics
    )
