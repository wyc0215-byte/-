import pytest

from personal_agent.domain.enums import ExecutionMode


@pytest.mark.parametrize(
    ("content", "mode", "skill"),
    [
        ("你好，请介绍一下自己", ExecutionMode.DIRECT, None),
        ("现在几点？", ExecutionMode.REACT, None),
        ("请读取 notes.md", ExecutionMode.REACT, None),
        ("记住：称呼=小郑", ExecutionMode.REACT, None),
        ("请总结工作目录", ExecutionMode.REACT, "workspace_summary"),
    ],
)
def test_router_uses_deterministic_v1_rules(
    content: str,
    mode: ExecutionMode,
    skill: str | None,
) -> None:
    from personal_agent.application.router import RequestRouter

    decision = RequestRouter().route(content)

    assert decision.mode is mode
    assert decision.skill_name == skill
