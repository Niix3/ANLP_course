"""Восемь файловых инструментов и выборочная загрузка skills."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path
from urllib.parse import urlparse

import httpx
from langchain_core.tools import tool

from lab01.paths import PathError, is_under_skills, relative_posix, resolve_in_workspace, workspace

MAX_READ_CHARS = 20_000
MAX_WEB_CHARS = 20_000
MAX_LINE_CHARS = 500
MAX_GREP_MATCHES = 200
MAX_N = 2_000
DOCUMENT_NAMESPACE = uuid.UUID("6f1d4c2a-9b7e-4e1a-8c3d-5a6b7c8d9e0f")
SKILLS = {
    "organize_files": "skills/organize_files/SKILL.md",
    "index_excerpts": "skills/index_excerpts/SKILL.md",
}


def _dump(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


def ok(tool_name: str, **data: object) -> str:
    return _dump({"ok": True, "tool": tool_name, "data": data, "error": None})


def err(tool_name: str, code: str, message: str, **data: object) -> str:
    body = data or None
    return _dump(
        {
            "ok": False,
            "tool": tool_name,
            "data": body,
            "error": {"type": code, "message": message},
        }
    )


def _guard(tool_name: str, func, *args, **kwargs) -> str:
    try:
        return func(*args, **kwargs)
    except PathError as exc:
        return err(tool_name, exc.code, exc.message)
    except Exception as exc:  # наблюдение агенту, а не падение процесса
        return err(tool_name, "tool_error", str(exc))


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise PathError("not_utf8", f"Файл не в UTF-8: {exc}") from exc


def _positive_int(tool_name: str, n: int, field: str) -> str | None:
    if isinstance(n, bool) or not isinstance(n, int) or n <= 0 or n > MAX_N:
        return err(tool_name, "invalid_n", f"{field} должно быть целым от 1 до {MAX_N}")
    return None


def _load_catalog() -> tuple[dict, str | None]:
    catalog_path = workspace() / "catalog.json"
    if not catalog_path.exists():
        return {"documents": []}, None
    try:
        data = json.loads(catalog_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return {"documents": []}, f"catalog.json не разобран: {exc}"
    if not isinstance(data, dict) or not isinstance(data.get("documents"), list):
        return {"documents": []}, "catalog.json должен содержать список documents"
    return data, None


def _identity(relative: str, digest: str) -> dict:
    catalog, warning = _load_catalog()
    for document in catalog["documents"]:
        if not isinstance(document, dict):
            continue
        if relative in {document.get("current_path"), document.get("original_path")}:
            return {
                "document_id": document.get("document_id"),
                "id_source": "catalog",
                "content_hash": digest,
                "known_current_path": document.get("current_path"),
                "catalog_warning": warning,
            }
    same_hash = [
        document
        for document in catalog["documents"]
        if isinstance(document, dict) and document.get("content_hash") == digest
    ]
    if len(same_hash) == 1:
        document = same_hash[0]
        return {
            "document_id": document.get("document_id"),
            "id_source": "catalog",
            "content_hash": digest,
            "known_current_path": document.get("current_path"),
            "catalog_warning": warning,
        }
    return {
        "document_id": str(uuid.uuid5(DOCUMENT_NAMESPACE, relative)),
        "id_source": "new",
        "content_hash": digest,
        "known_current_path": None,
        "catalog_warning": warning,
    }


def _clip(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit], True


def _clip_line(text: str) -> tuple[str, bool]:
    return _clip(text, MAX_LINE_CHARS)


def read_file(path: str) -> str:
    resolved = resolve_in_workspace(path)
    if not resolved.exists():
        return err("read", "not_found", f"Файл не найден: {path}")
    if resolved.is_dir():
        return err("read", "is_directory", "read читает файл; для папки используй ls")
    text = _read_text(resolved)
    shown, truncated = _clip(text, MAX_READ_CHARS)
    relative = relative_posix(resolved)
    digest = _hash_file(resolved)
    return ok(
        "read",
        path=relative,
        text=shown,
        truncated=truncated,
        line_count=len(text.splitlines()),
        bytes=resolved.stat().st_size,
        identity=_identity(relative, digest),
    )


def head_file(path: str, n: int) -> str:
    invalid = _positive_int("head", n, "n")
    if invalid:
        return invalid
    resolved = resolve_in_workspace(path)
    if not resolved.exists():
        return err("head", "not_found", f"Файл не найден: {path}")
    if resolved.is_dir():
        return err("head", "is_directory", "head читает файл")
    lines = _read_text(resolved).splitlines()
    chosen = lines[:n]
    return ok(
        "head",
        path=relative_posix(resolved),
        n=n,
        lines=chosen,
        line_count=len(chosen),
        file_line_count=len(lines),
        truncated=False,
    )


def tail_file(path: str, n: int) -> str:
    invalid = _positive_int("tail", n, "n")
    if invalid:
        return invalid
    resolved = resolve_in_workspace(path)
    if not resolved.exists():
        return err("tail", "not_found", f"Файл не найден: {path}")
    if resolved.is_dir():
        return err("tail", "is_directory", "tail читает файл")
    lines = _read_text(resolved).splitlines()
    chosen = lines[-n:] if n else []
    return ok(
        "tail",
        path=relative_posix(resolved),
        n=n,
        lines=chosen,
        line_count=len(chosen),
        file_line_count=len(lines),
        truncated=False,
    )


def _iter_search_files(root: Path, recursive: bool) -> list[Path]:
    if root.is_file():
        return [root]
    iterator = root.rglob("*") if recursive else root.iterdir()
    files = []
    for entry in iterator:
        if entry.is_file() and not entry.is_symlink():
            files.append(entry)
        elif entry.is_symlink() and entry.is_file():
            files.append(entry)
    return sorted(files, key=lambda item: item.as_posix())


def grep_files(pattern: str, path: str, recursive: bool = False, max_matches: int = 50) -> str:
    if not isinstance(pattern, str) or pattern == "":
        return err("grep", "invalid_pattern", "pattern — непустая буквальная подстрока, не регулярное выражение")
    invalid = _positive_int("grep", max_matches, "max_matches")
    if invalid:
        return invalid
    if max_matches > MAX_GREP_MATCHES:
        return err("grep", "invalid_n", f"max_matches не больше {MAX_GREP_MATCHES}")
    resolved = resolve_in_workspace(path)
    if not resolved.exists():
        return err("grep", "not_found", f"Путь не найден: {path}")
    matches = []
    skipped = []
    truncated = False
    for file_path in _iter_search_files(resolved, recursive):
        try:
            checked = resolve_in_workspace(str(file_path))
            lines = _read_text(checked).splitlines()
        except PathError as exc:
            skipped.append({"path": file_path.name, "reason": exc.code})
            continue
        relative = relative_posix(checked)
        for number, line in enumerate(lines, start=1):
            if pattern not in line:
                continue
            if len(matches) >= max_matches:
                truncated = True
                break
            shown, line_truncated = _clip_line(line)
            matches.append(
                {
                    "path": relative,
                    "line": number,
                    "text": shown,
                    "line_truncated": line_truncated,
                }
            )
        if truncated:
            break
    return ok(
        "grep",
        pattern=pattern,
        path=relative_posix(resolved),
        recursive=recursive,
        matches=matches,
        truncated=truncated,
        skipped=skipped,
    )


def ls_dir(path: str) -> str:
    resolved = resolve_in_workspace(path)
    if not resolved.exists():
        return err("ls", "not_found", f"Папка не найдена: {path}")
    if not resolved.is_dir():
        return err("ls", "not_a_directory", "ls показывает один уровень папки")
    root = workspace().resolve()
    directory = resolved.relative_to(root)
    entries = []
    for entry in resolved.iterdir():
        try:
            outside = False
            if entry.is_symlink():
                try:
                    resolve_in_workspace(str(entry))
                except PathError:
                    outside = True
            kind = "symlink" if entry.is_symlink() else "dir" if entry.is_dir() else "file"
            size = None if kind == "dir" else entry.lstat().st_size
            listed = (directory / entry.name).as_posix()
            entries.append(
                {
                    "name": entry.name,
                    "path": listed,
                    "type": kind,
                    "size": size,
                    "target_outside_workspace": outside,
                }
            )
        except OSError as exc:
            entries.append({"name": entry.name, "type": "error", "size": None, "error": str(exc)})
    entries.sort(key=lambda item: item["name"].casefold())
    return ok("ls", path=relative_posix(resolved) if resolved != workspace().resolve() else ".", entries=entries)


def write_file(path: str, content: str, mode: str = "overwrite") -> str:
    if mode not in {"overwrite", "append"}:
        return err("write", "invalid_mode", "mode должен быть overwrite или append")
    if not isinstance(content, str):
        return err("write", "invalid_content", "content должен быть строкой UTF-8")
    resolved = resolve_in_workspace(path)
    if is_under_skills(resolved):
        return err("write", "protected_path", "Каталог skills не изменяется")
    if resolved.exists() and resolved.is_dir():
        return err("write", "is_directory", "Нельзя записать текст вместо папки")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    parent = resolve_in_workspace(str(resolved.parent))
    if parent != resolved.parent.resolve():
        return err("write", "outside_workspace", "Родительская папка выходит за workspace")
    encoding_kwargs = {"encoding": "utf-8", "newline": "\n"}
    if mode == "append":
        with resolved.open("a", **encoding_kwargs) as handle:
            handle.write(content)
    else:
        resolved.write_text(content, **encoding_kwargs)
    return ok(
        "write",
        path=relative_posix(resolved),
        mode=mode,
        bytes=resolved.stat().st_size,
    )


def move_file(source: str, destination: str) -> str:
    src = resolve_in_workspace(source)
    if not src.exists():
        return err("move", "not_found", f"Исходный файл не найден: {source}")
    if src.is_dir():
        return err("move", "is_directory", "move переносит файл, не папку")
    if is_under_skills(src) or relative_posix(src) == "catalog.json":
        return err("move", "protected_path", "Служебный файл skills или catalog.json нельзя перемещать")
    dest_input = Path(destination)
    root = workspace().resolve()
    dest_candidate = dest_input if dest_input.is_absolute() else root / dest_input
    dest_resolved = dest_candidate.resolve()
    if dest_resolved != root and root not in dest_resolved.parents:
        return err("move", "outside_workspace", "Назначение выходит за пределы workspace")
    if dest_resolved.exists() and dest_resolved.is_dir():
        dest_resolved = (dest_resolved / src.name).resolve()
        if root not in dest_resolved.parents:
            return err("move", "outside_workspace", "Назначение выходит за пределы workspace")
    if is_under_skills(dest_resolved):
        return err("move", "protected_path", "Нельзя перемещать файлы в skills")
    if dest_resolved == src.resolve():
        return err("move", "same_path", "Источник и назначение совпадают")
    if dest_resolved.exists():
        return err(
            "move",
            "conflict",
            f"Файл уже существует: {relative_posix(dest_resolved)}. Исходный файл не тронут.",
            source=relative_posix(src),
            destination=relative_posix(dest_resolved),
        )
    source_label = relative_posix(src)
    before = _hash_file(src)
    dest_resolved.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dest_resolved))
    after = _hash_file(dest_resolved)
    return ok(
        "move",
        source=source_label,
        destination=relative_posix(dest_resolved),
        source_removed=not src.exists(),
        content_hash=after,
        content_unchanged=before == after,
        bytes=dest_resolved.stat().st_size,
    )


def web_fetch_url(url: str, *, timeout: float | None = None, max_chars: int = MAX_WEB_CHARS) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return err("web_fetch", "invalid_url", "Допустимы только абсолютные URL http и https")
    limit = timeout if timeout is not None else float(os.environ.get("WEB_FETCH_TIMEOUT", "15"))
    try:
        with httpx.Client(timeout=limit, follow_redirects=True, headers={"User-Agent": "lab01-agent/1.0"}) as client:
            with client.stream("GET", url) as response:
                chunks: list[str] = []
                total = 0
                truncated = False
                for piece in response.iter_text():
                    if not piece:
                        continue
                    remaining = max_chars - total
                    if remaining <= 0:
                        truncated = True
                        break
                    if len(piece) > remaining:
                        chunks.append(piece[:remaining])
                        truncated = True
                        break
                    chunks.append(piece)
                    total += len(piece)
                text = "".join(chunks)
                payload = {
                    "url": url,
                    "final_url": str(response.url),
                    "status": response.status_code,
                    "text": text,
                    "truncated": truncated,
                }
                if response.status_code >= 400:
                    return err(
                        "web_fetch",
                        "http_status",
                        f"HTTP {response.status_code}",
                        **payload,
                    )
                return ok("web_fetch", **payload)
    except httpx.TimeoutException:
        return err("web_fetch", "timeout", f"Таймаут запроса к {url}")
    except httpx.HTTPError as exc:
        return err("web_fetch", "http_error", str(exc), url=url)


def _skill_text(name: str) -> tuple[str, str, str]:
    relative = SKILLS[name]
    path = resolve_in_workspace(relative)
    raw = _read_text(path)
    description = ""
    body = raw
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            for line in parts[1].splitlines():
                if line.startswith("description:"):
                    description = line.split(":", 1)[1].strip()
            body = parts[2].strip()
    return relative, description, body


def load_skill_file(name: str) -> str:
    if name not in SKILLS:
        allowed = ", ".join(SKILLS)
        return err("load_skill", "unknown_skill", f"Неизвестный skill. Доступны: {allowed}")
    relative, description, body = _skill_text(name)
    return ok(
        "load_skill",
        name=name,
        path=relative,
        description=description,
        instructions=body,
    )


@tool
def read(path: str) -> str:
    """Прочитать UTF-8 файл внутри workspace. Вернуть путь, текст, признак усечения, хеш и document_id."""
    return _guard("read", read_file, path)


@tool
def head(path: str, n: int) -> str:
    """Вернуть первые n строк файла. n — положительное целое; у короткого файла вернутся все строки."""
    return _guard("head", head_file, path, n)


@tool
def tail(path: str, n: int) -> str:
    """Вернуть последние n строк файла в исходном порядке. Пустой файл даёт пустой список."""
    return _guard("tail", tail_file, path, n)


@tool
def grep(pattern: str, path: str, recursive: bool = False, max_matches: int = 50) -> str:
    """Найти буквальную подстроку в файле или папке. Вернуть путь, номер строки с 1 и текст строки."""
    return _guard("grep", grep_files, pattern, path, recursive, max_matches)


@tool
def ls(path: str) -> str:
    """Показать один уровень папки: имя, тип и размер. Повторный вызов видит файлы, появившиеся позже."""
    return _guard("ls", ls_dir, path)


@tool
def write(path: str, content: str, mode: str = "overwrite") -> str:
    """Записать UTF-8 текст в режиме overwrite или append и создать родительские папки внутри workspace."""
    return _guard("write", write_file, path, content, mode)


@tool
def move(source: str, destination: str) -> str:
    """Переместить файл внутри workspace, не перезаписывая существующий файл и не меняя содержимое."""
    return _guard("move", move_file, source, destination)


@tool
def web_fetch(url: str) -> str:
    """Скачать текстовую или HTML-страницу по http(s) URL. Вернуть исходный и конечный URL, статус, текст и усечение."""
    return _guard("web_fetch", web_fetch_url, url)


@tool
def load_skill(name: str) -> str:
    """Загрузить один skill: organize_files или index_excerpts. Второй skill этим вызовом не подгружается."""
    return _guard("load_skill", load_skill_file, name)


FILE_TOOLS = [read, head, tail, grep, ls, write, move, web_fetch]
AGENT_TOOLS = [*FILE_TOOLS, load_skill]
