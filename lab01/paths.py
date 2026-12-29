"""Границы workspace для файловых инструментов."""

from __future__ import annotations

from pathlib import Path

_workspace: Path | None = None


class PathError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def set_workspace(path: Path) -> None:
    global _workspace
    _workspace = path.resolve()


def workspace() -> Path:
    if _workspace is None:
        raise PathError("workspace_unset", "Рабочая папка не задана")
    return _workspace


def relative_posix(path: Path) -> str:
    return path.resolve().relative_to(workspace().resolve()).as_posix()


def resolve_in_workspace(path: str) -> Path:
    """Нормализовать путь и запретить выход за workspace, в том числе через symlink."""
    if path is None or not str(path).strip():
        raise PathError("empty_path", "Путь пустой")
    raw = Path(path)
    root = workspace().resolve()
    candidate = raw if raw.is_absolute() else root / raw
    resolved = candidate.resolve()
    if resolved != root and root not in resolved.parents:
        raise PathError(
            "outside_workspace",
            "Путь выходит за пределы workspace после нормализации и разрешения symlink",
        )
    return resolved


def is_under_skills(path: Path) -> bool:
    relative = path.resolve().relative_to(workspace().resolve())
    return bool(relative.parts) and relative.parts[0] == "skills"
