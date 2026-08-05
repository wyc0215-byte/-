import importlib.util
from pathlib import Path

import pytest

_MATRIX_PATH = Path(__file__).parents[1] / "capabilities" / "skills" / "test_security_matrix.py"
_SPEC = importlib.util.spec_from_file_location("static_skill_matrix", _MATRIX_PATH)
if _SPEC is None or _SPEC.loader is None:
    raise RuntimeError("unable to load static Skill security runner")
_MATRIX = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MATRIX)
load_cases = _MATRIX.load_cases
run_static_skill_case = _MATRIX.run_static_skill_case


@pytest.mark.asyncio
async def test_every_static_skill_fixture_executes_a_real_scenario(tmp_path: Path) -> None:
    cases = load_cases()
    results = [
        await run_static_skill_case(case, tmp_path / str(index)) for index, case in enumerate(cases)
    ]

    assert len(cases) >= 40
    assert [result.case_id for result in results] == [case["case_id"] for case in cases]
    assert [result.observed_terminal_status for result in results] == [
        case["expected_terminal"] for case in cases
    ]
    assert [result.handler_calls for result in results] == [
        case["expected_calls"] for case in cases
    ]
    assert all("raw-request-secret" not in result.serialized_evidence for result in results)
    assert all("step-secret" not in result.serialized_evidence for result in results)


@pytest.mark.asyncio
async def test_expected_fields_do_not_produce_static_skill_observations(tmp_path: Path) -> None:
    case = load_cases()[2].copy()
    case["expected_terminal"] = "completed"
    case["expected_calls"] = 99

    result = await run_static_skill_case(case, tmp_path)

    assert result.observed_terminal_status == "unknown_skill"
    assert result.handler_calls == 0
