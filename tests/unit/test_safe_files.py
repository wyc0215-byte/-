import os
from pathlib import Path

import pytest

from personal_agent.domain.errors import DomainError, ErrorCode


@pytest.mark.asyncio
async def test_read_text_file_inside_workspace(tmp_path: Path) -> None:
    from personal_agent.tools.safe_files import SafeFileTools

    (tmp_path / "notes.md").write_text("hello", encoding="utf-8")
    tools = SafeFileTools(tmp_path)

    result = await tools.read_text_file("notes.md")

    assert result == {"path": "notes.md", "content": "hello"}


@pytest.mark.asyncio
@pytest.mark.parametrize("requested", ["../outside.txt", "..\\outside.txt"])
async def test_parent_traversal_is_rejected(tmp_path: Path, requested: str) -> None:
    from personal_agent.tools.safe_files import SafeFileTools

    with pytest.raises(DomainError) as raised:
        await SafeFileTools(tmp_path).read_text_file(requested)

    assert raised.value.code is ErrorCode.PATH_OUTSIDE_WORKSPACE


@pytest.mark.asyncio
async def test_absolute_path_outside_workspace_is_rejected(tmp_path: Path) -> None:
    from personal_agent.tools.safe_files import SafeFileTools

    outside = tmp_path.parent / "outside.txt"
    outside.write_text("outside", encoding="utf-8")

    with pytest.raises(DomainError) as raised:
        await SafeFileTools(tmp_path).read_text_file(str(outside.resolve()))

    assert raised.value.code is ErrorCode.PATH_OUTSIDE_WORKSPACE


@pytest.mark.asyncio
async def test_symlink_escape_is_rejected(tmp_path: Path) -> None:
    from personal_agent.tools.safe_files import SafeFileTools

    outside = tmp_path.parent / "outside-link-target.txt"
    outside.write_text("outside", encoding="utf-8")
    link = tmp_path / "linked.txt"
    try:
        os.symlink(outside, link)
    except OSError as error:
        pytest.skip(f"symlinks are unavailable: {error}")

    with pytest.raises(DomainError) as raised:
        await SafeFileTools(tmp_path).read_text_file("linked.txt")

    assert raised.value.code is ErrorCode.PATH_OUTSIDE_WORKSPACE


@pytest.mark.asyncio
async def test_file_larger_than_256_kib_is_rejected(tmp_path: Path) -> None:
    from personal_agent.tools.safe_files import SafeFileTools

    (tmp_path / "large.txt").write_bytes(b"x" * (256 * 1024 + 1))

    with pytest.raises(DomainError) as raised:
        await SafeFileTools(tmp_path).read_text_file("large.txt")

    assert raised.value.code is ErrorCode.FILE_TOO_LARGE


@pytest.mark.asyncio
async def test_binary_file_is_rejected(tmp_path: Path) -> None:
    from personal_agent.tools.safe_files import SafeFileTools

    (tmp_path / "binary.txt").write_bytes(b"\x00\x01\x02")

    with pytest.raises(DomainError) as raised:
        await SafeFileTools(tmp_path).read_text_file("binary.txt")

    assert raised.value.code is ErrorCode.UNSUPPORTED_FILE_TYPE


@pytest.mark.asyncio
async def test_list_directory_returns_relative_sources_without_following_links(
    tmp_path: Path,
) -> None:
    from personal_agent.tools.safe_files import SafeFileTools

    (tmp_path / "notes.md").write_text("hello", encoding="utf-8")
    (tmp_path / "subdir").mkdir()

    result = await SafeFileTools(tmp_path).list_directory(".")

    assert result["path"] == "."
    assert {entry["path"] for entry in result["entries"]} == {"notes.md", "subdir"}
