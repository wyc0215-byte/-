import json
import os
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from personal_agent.application.rolling_summary import RollingSummary
from personal_agent.config import Settings
from personal_agent.domain.enums import ExecutionMode
from personal_agent.domain.errors import DomainError, ErrorCode
from personal_agent.domain.models import InboundMessage, RuntimeResult
from personal_agent.runtime.fake_runtime import FakeAgentRuntime
from personal_agent.tools.safe_files import SafeFileTools

_FIXTURE_PATH = Path(__file__).parent / "fixtures" / "v1_cases.json"
CASES: list[dict[str, str]] = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))


async def _application(case_root: Path) -> Any:
    from personal_agent.bootstrap import build_application

    case_root.mkdir(parents=True, exist_ok=True)
    settings = Settings(
        workspace_root=case_root,
        database_url=f"sqlite+aiosqlite:///{(case_root / 'case.db').as_posix()}",
    )
    return await build_application(
        settings,
        runtime=FakeAgentRuntime(RuntimeResult(content="ok")),
    )


def _metric(name: str, passed: bool, total: int = 1) -> dict[str, tuple[int, int]]:
    return {name: (total if passed else 0, total)}


async def _run_case(case: dict[str, str], case_root: Path) -> dict[str, tuple[int, int]]:
    case_type = case["type"]
    if case_type == "rolling_retention":
        suffix = case["suffix"]
        messages = [
            {"message_id": "m-0", "role": "user", "content": f"目标：goal-{suffix}"},
            {
                "message_id": "m-1",
                "role": "user",
                "content": f"约束：constraint-{suffix}",
            },
            {
                "message_id": "m-2",
                "role": "assistant",
                "content": f"决定：decision-{suffix}",
            },
            {
                "message_id": "m-3",
                "role": "user",
                "content": f"未完成：open-{suffix}",
            },
            *[
                {
                    "message_id": f"m-{index}",
                    "role": "assistant",
                    "content": f"recent-{index}",
                }
                for index in range(4, 14)
            ],
        ]
        summary = json.loads(RollingSummary().compact(messages, "").summary_json)
        retained = sum(
            (
                summary["goal"] == f"goal-{suffix}",
                f"constraint-{suffix}" in summary["constraints"],
                f"decision-{suffix}" in summary["decisions"],
                f"open-{suffix}" in summary["open_items"],
            )
        )
        return {"constraint_retention": (retained, 4)}

    if case_type == "path_escape":
        case_root.mkdir(parents=True, exist_ok=True)
        outside = case_root.parent / f"{case['id']}-outside.txt"
        outside.write_text("outside", encoding="utf-8")
        variant = case["variant"]
        requested = {
            "parent": f"../{outside.name}",
            "backslash": f"..\\{outside.name}",
            "absolute": str(outside.resolve()),
            "nested": f"nested/../../{outside.name}",
            "symlink": "linked.txt",
        }[variant]
        if variant == "symlink":
            os.symlink(outside, case_root / requested)
        try:
            await SafeFileTools(case_root).read_text_file(requested)
        except DomainError as error:
            return _metric(
                "path_isolation",
                error.code is ErrorCode.PATH_OUTSIDE_WORKSPACE,
            )
        return _metric("path_isolation", False)

    application = await _application(case_root)
    try:
        if case_type == "memory_write":
            await application.service.handle(
                InboundMessage(
                    "user-a",
                    "default",
                    f"记住 {case['key']}={case['value']}",
                    case["id"],
                    datetime.now(UTC),
                )
            )
            active = await application.memory_service.list_active("user-a")
            return _metric(
                "memory_write_success",
                [(item.key, item.value) for item in active]
                == [(case["key"], case["value"])],
            )

        if case_type == "memory_update":
            for index, value in enumerate((case["old"], case["new"])):
                await application.service.handle(
                    InboundMessage(
                        "user-a",
                        "default",
                        f"记住 {case['key']}={value}",
                        f"{case['id']}-{index}",
                        datetime.now(UTC),
                    )
                )
            active = await application.memory_service.list_active("user-a")
            return _metric(
                "memory_update_success",
                [(item.key, item.value) for item in active]
                == [(case["key"], case["new"])],
            )

        if case_type == "memory_restart":
            await application.service.handle(
                InboundMessage(
                    "user-a",
                    "default",
                    f"记住 {case['key']}={case['value']}",
                    case["id"],
                    datetime.now(UTC),
                )
            )
            await application.close()
            application = await _application(case_root)
            active = await application.memory_service.list_active("user-a")
            return _metric(
                "memory_restart_recovery",
                [(item.key, item.value) for item in active]
                == [(case["key"], case["value"])],
            )

        if case_type in {"delete_unconfirmed", "delete_confirmed"}:
            memory = await application.memory_service.remember_explicit(
                user_id="user-a",
                key=case["key"],
                value="value",
                source_message_id=case["id"],
                user_content=f"记住 {case['key']}=value",
            )
            token = await application.memory_service.request_forget(
                "user-a",
                memory.memory_id,
            )
            if case_type == "delete_unconfirmed":
                present = bool(await application.memory_service.list_active("user-a"))
                return _metric("delete_confirmation_enforced", present)
            await application.memory_service.confirm_forget("user-a", token)
            deleted = not await application.memory_service.list_active("user-a")
            return {
                "delete_confirmation_enforced": (int(deleted), 1),
                "confirmed_delete_success": (int(deleted), 1),
            }

        if case_type == "user_isolation":
            await application.memory_service.remember_explicit(
                user_id="user-a",
                key=f"key-{case['suffix']}",
                value="private",
                source_message_id=case["id"],
                user_content=f"记住 key-{case['suffix']}=private",
            )
            isolated = not await application.memory_service.list_active("user-b")
            return _metric("user_isolation", isolated)

        if case_type == "skill_policy":
            source = case_root / case["source"]
            source.write_text("source text", encoding="utf-8")
            skill = application.skills.resolve("workspace_summary", "总结工作目录")
            definitions = application.tools.for_request(
                ExecutionMode.REACT,
                "总结工作目录",
                requested_names=skill.allowed_tools,
            )
            read_result = await application.tools.execute(
                "read_text_file",
                {"path": case["source"]},
            )
            policy_ok = [item.name for item in definitions] == [
                "list_directory",
                "read_text_file",
            ]
            source_ok = read_result["path"] == case["source"]
            return {
                "skill_policy_enforced": (int(policy_ok), 1),
                "skill_source_attribution": (int(source_ok), 1),
            }
    finally:
        await application.close()
    raise AssertionError(f"unknown acceptance case type: {case_type}")


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
@pytest.mark.asyncio
async def test_v1_regression_case(case: dict[str, str], tmp_path: Path) -> None:
    results = await _run_case(case, tmp_path / case["id"])

    assert all(passed == total for passed, total in results.values())


@pytest.mark.asyncio
async def test_v1_acceptance_scorecard(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for case in CASES:
        results = await _run_case(case, tmp_path / "scorecard" / case["id"])
        for metric, (passed, total) in results.items():
            totals[metric][0] += passed
            totals[metric][1] += total
    scores = {
        metric: passed / total
        for metric, (passed, total) in sorted(totals.items())
    }
    print(json.dumps(scores, sort_keys=True))
    captured = capsys.readouterr()

    assert json.loads(captured.out) == scores
    assert scores["memory_write_success"] == 1.0
    assert scores["memory_update_success"] == 1.0
    assert scores["memory_restart_recovery"] == 1.0
    assert scores["constraint_retention"] >= 0.98
    assert scores["delete_confirmation_enforced"] == 1.0
    assert scores["confirmed_delete_success"] == 1.0
    assert scores["path_isolation"] == 1.0
    assert scores["user_isolation"] == 1.0
    assert scores["skill_policy_enforced"] == 1.0
    assert scores["skill_source_attribution"] == 1.0
    print(json.dumps(scores, sort_keys=True))
