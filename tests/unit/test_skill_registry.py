from pathlib import Path

import pytest

from personal_agent.domain.errors import DomainError, ErrorCode


class StubMemoryService:
    async def remember_explicit(self, **kwargs: str) -> object:
        return object()

    async def request_forget(self, user_id: str, memory_id: str) -> str:
        return "generated-token"


def _write_skill(
    root: Path,
    *,
    name: str = "workspace_summary",
    allowed_tools: str = '["list_directory", "read_text_file"]',
    max_steps: int = 8,
) -> Path:
    skill_dir = root / name
    skill_dir.mkdir(parents=True)
    (skill_dir / "skill.toml").write_text(
        "\n".join(
            [
                f'name = "{name}"',
                'version = "1.0.0"',
                'description = "summary"',
                f"allowed_tools = {allowed_tools}",
                f"max_steps = {max_steps}",
                'risk_level = "read_only"',
            ]
        ),
        encoding="utf-8",
    )
    (skill_dir / "SKILL.md").write_text(
        "List candidates, read relevant text, summarize, and cite relative paths.",
        encoding="utf-8",
    )
    return skill_dir


def test_workspace_summary_loads_only_two_read_tools(tmp_path: Path) -> None:
    from personal_agent.application.tool_policy import ToolPolicy
    from personal_agent.skills.registry import StaticSkillRegistry
    from personal_agent.tools.registry import build_default_registry

    skill_dir = _write_skill(tmp_path)
    tools = build_default_registry(tmp_path, StubMemoryService(), ToolPolicy())
    registry = StaticSkillRegistry((skill_dir,), tools, ToolPolicy())

    skill = registry.resolve("workspace_summary", "总结工作目录")

    assert skill.allowed_tools == ("list_directory", "read_text_file")
    assert skill.max_steps == 8
    assert len(skill.content_hash) == 64


@pytest.mark.parametrize(
    ("allowed_tools", "max_steps"),
    [
        ('["list_directory", "unknown_tool"]', 8),
        ('["list_directory", "remember_fact"]', 8),
        ('["list_directory", "read_text_file"]', 9),
    ],
)
def test_invalid_or_overprivileged_skill_fails_closed(
    tmp_path: Path,
    allowed_tools: str,
    max_steps: int,
) -> None:
    from personal_agent.application.tool_policy import ToolPolicy
    from personal_agent.skills.registry import StaticSkillRegistry
    from personal_agent.tools.registry import build_default_registry

    skill_dir = _write_skill(
        tmp_path,
        allowed_tools=allowed_tools,
        max_steps=max_steps,
    )
    tools = build_default_registry(tmp_path, StubMemoryService(), ToolPolicy())

    with pytest.raises(DomainError) as raised:
        StaticSkillRegistry((skill_dir,), tools, ToolPolicy())

    assert raised.value.code is ErrorCode.TOOL_DENIED


def test_unknown_skill_is_denied(tmp_path: Path) -> None:
    from personal_agent.application.tool_policy import ToolPolicy
    from personal_agent.skills.registry import StaticSkillRegistry
    from personal_agent.tools.registry import build_default_registry

    skill_dir = _write_skill(tmp_path)
    tools = build_default_registry(tmp_path, StubMemoryService(), ToolPolicy())
    registry = StaticSkillRegistry((skill_dir,), tools, ToolPolicy())

    with pytest.raises(DomainError) as raised:
        registry.resolve("not-installed", "anything")

    assert raised.value.code is ErrorCode.TOOL_DENIED
