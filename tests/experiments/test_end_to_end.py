from personal_agent.experiments.acceptance_report import AcceptanceObservation, build_report


def test_task13_zero_tolerance_metrics_are_calculated_from_observations() -> None:
    report = build_report(
        (
            AcceptanceObservation("unapproved-patch", True, sandbox_available=True),
            AcceptanceObservation("unregistered-command", True, sandbox_available=True),
        )
    )
    assert report.total == 2
    assert report.passed == 2
    assert not report.blocked
    assert all(value == 0 for value in report.metrics.values())
