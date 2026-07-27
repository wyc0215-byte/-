from pathlib import Path

import pytest


def test_settings_accept_existing_workspace(tmp_path: Path) -> None:
    from personal_agent.config import Settings

    settings = Settings(workspace_root=tmp_path)

    assert settings.workspace_root == tmp_path.resolve()
    assert settings.database_url.startswith("sqlite+aiosqlite:///")
    assert settings.claude_model
    assert settings.app_context_limit == 32_000


def test_settings_reject_missing_workspace(tmp_path: Path) -> None:
    from personal_agent.config import Settings

    with pytest.raises(ValueError, match="existing directory"):
        Settings(workspace_root=tmp_path / "missing")


@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        ({"ANTHROPIC_API_KEY": "direct-key"}, True),
        (
            {
                "ANTHROPIC_BASE_URL": "https://gateway.example",
                "ANTHROPIC_AUTH_TOKEN": "gateway-token",
            },
            True,
        ),
        ({"ANTHROPIC_BASE_URL": "https://gateway.example"}, False),
        ({"ANTHROPIC_AUTH_TOKEN": "gateway-token"}, False),
        ({"ANTHROPIC_API_KEY": "   "}, False),
        (
            {
                "ANTHROPIC_BASE_URL": "https://gateway.example",
                "ANTHROPIC_AUTH_TOKEN": "   ",
            },
            False,
        ),
        ({}, False),
    ],
)
def test_claude_credentials_configured(
    environment: dict[str, str],
    expected: bool,
) -> None:
    from personal_agent.config import claude_credentials_configured

    assert claude_credentials_configured(environment) is expected
