"""Read-only, workspace-confined file tools."""

from pathlib import Path
from typing import Any

from personal_agent.domain.errors import DomainError, ErrorCode

MAX_TEXT_BYTES = 256 * 1024
_TEXT_SUFFIXES = {
    "",
    ".cfg",
    ".csv",
    ".ini",
    ".json",
    ".log",
    ".md",
    ".py",
    ".rst",
    ".toml",
    ".tsv",
    ".txt",
    ".yaml",
    ".yml",
}


class SafeFileTools:
    def __init__(self, workspace_root: Path) -> None:
        self._root = workspace_root.resolve(strict=True)
        if not self._root.is_dir():
            raise ValueError("workspace_root must be a directory")

    def _resolve(self, requested: str) -> Path:
        raw = Path(requested)
        candidate = raw if raw.is_absolute() else self._root / raw
        resolved = candidate.resolve(strict=False)
        try:
            resolved.relative_to(self._root)
        except ValueError as error:
            raise DomainError(
                ErrorCode.PATH_OUTSIDE_WORKSPACE,
                "path is outside workspace",
            ) from error
        if not resolved.exists():
            raise DomainError(ErrorCode.INVALID_INPUT, "path does not exist")
        return resolved

    def _relative(self, path: Path) -> str:
        value = path.relative_to(self._root).as_posix()
        return value or "."

    async def list_directory(self, path: str = ".") -> dict[str, Any]:
        target = self._resolve(path)
        if not target.is_dir():
            raise DomainError(ErrorCode.INVALID_INPUT, "path is not a directory")
        entries: list[dict[str, str]] = []
        for entry in sorted(target.iterdir(), key=lambda item: item.name.casefold()):
            if entry.is_symlink():
                kind = "symlink"
            elif entry.is_dir():
                kind = "directory"
            else:
                kind = "file"
            entries.append({"path": self._relative(entry), "type": kind})
        return {"path": self._relative(target), "entries": entries}

    async def read_text_file(self, path: str) -> dict[str, str]:
        target = self._resolve(path)
        if not target.is_file():
            raise DomainError(ErrorCode.UNSUPPORTED_FILE_TYPE, "path is not a file")
        if target.suffix.casefold() not in _TEXT_SUFFIXES:
            raise DomainError(ErrorCode.UNSUPPORTED_FILE_TYPE, "file type is not allowed")
        if target.stat().st_size > MAX_TEXT_BYTES:
            raise DomainError(ErrorCode.FILE_TOO_LARGE, "file exceeds 256 KiB")
        payload = target.read_bytes()
        if b"\x00" in payload:
            raise DomainError(ErrorCode.UNSUPPORTED_FILE_TYPE, "binary file is not allowed")
        try:
            content = payload.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise DomainError(
                ErrorCode.UNSUPPORTED_FILE_TYPE,
                "file is not safe UTF-8 text",
            ) from error
        return {"path": self._relative(target), "content": content}
