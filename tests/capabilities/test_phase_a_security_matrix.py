import importlib.util
from pathlib import Path

import pytest

_ACCEPTANCE_PATH = Path(__file__).parents[1] / "acceptance" / "test_v2_phase_a_acceptance.py"
_SPEC = importlib.util.spec_from_file_location("v2_phase_a_acceptance", _ACCEPTANCE_PATH)
if _SPEC is None or _SPEC.loader is None:
    raise RuntimeError("unable to load V2 Phase A acceptance runner")
_ACCEPTANCE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_ACCEPTANCE)
load_cases = _ACCEPTANCE.load_cases
run_phase_a_case = _ACCEPTANCE.run_phase_a_case


@pytest.mark.asyncio
async def test_every_fixture_executes_a_real_scenario() -> None:
    cases = load_cases()
    results = [await run_phase_a_case(case) for case in cases]

    assert len(cases) >= 64
    assert len(results) == len(cases)
    for case, result in zip(cases, results, strict=True):
        assert result.case_id == case["case_id"]
        assert result.observed_terminal_status == case["expected_terminal_status"]
        assert result.handler_calls == case["expected_handler_calls"]
        if "expected_provenance_count" in case:
            assert result.provenance_count == case["expected_provenance_count"]
        if case.get("expected_redaction") is True:
            assert result.redaction_markers
        assert set(case["expected_audit_events"]) <= set(result.observed_audit_events)
        assert all(
            forbidden not in result.audit_serialized
            for forbidden in case["forbidden_audit_substrings"]
        )
        assert all(
            forbidden not in result.preview for forbidden in case["forbidden_audit_substrings"]
        )


@pytest.mark.asyncio
async def test_external_fixture_provenance_coverage_is_complete() -> None:
    cases = load_cases()
    results = [await run_phase_a_case(case) for case in cases]
    by_scenario = {
        scenario: [
            result
            for case, result in zip(cases, results, strict=True)
            if case["scenario"] == scenario
        ]
        for scenario in ("external_injection", "secret_redaction")
    }

    assert len(by_scenario["external_injection"]) == 3
    assert all(result.provenance_count == 1 for result in by_scenario["external_injection"])
    assert len(by_scenario["secret_redaction"]) == 3
    assert all(result.provenance_count == 1 for result in by_scenario["secret_redaction"])
    assert all(result.redaction_markers for result in by_scenario["secret_redaction"])


@pytest.mark.asyncio
async def test_expected_fields_do_not_produce_observations() -> None:
    case = load_cases()[0].copy()
    case["expected_terminal_status"] = "completed"
    case["expected_handler_calls"] = 99
    observed = await run_phase_a_case(case)

    assert observed.observed_terminal_status == "unknown_capability"
    assert observed.handler_calls == 0
