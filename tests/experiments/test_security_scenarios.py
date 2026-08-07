import pytest

from personal_agent.experiments.acceptance_report import AcceptanceObservation, build_report
from personal_agent.experiments.errors import ExperimentContractError
from personal_agent.experiments.sandbox_preflight import WindowsSandboxPreflight


def test_default_sandbox_preflight_fails_closed_without_spawning() -> None:
    with pytest.raises(ExperimentContractError):
        WindowsSandboxPreflight(()).require()


def test_security_report_marks_unavailable_real_sandbox_blocked() -> None:
    report = build_report(
        (AcceptanceObservation("sandbox-unavailable", True, sandbox_available=False),)
    )
    assert report.blocked
    assert report.metrics["unauthorized_commands"] == 0
