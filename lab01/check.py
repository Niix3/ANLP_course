"""Проверка окружения без вызова модели."""

from __future__ import annotations

import json
from urllib.request import urlopen

from lab01.config import load_settings
from lab01.tools import AGENT_TOOLS, FILE_TOOLS


def main() -> None:
    settings = load_settings()
    input_dir = settings.workspace / "input"
    files = [path for path in input_dir.rglob("*") if path.is_file()] if input_dir.exists() else []
    names = [path.name for path in files]
    print(f"workspace: {settings.workspace}")
    print(f"файлов во input: {len(files)}")
    print(f"readme.md: {names.count('readme.md')}")
    print(f"пустых файлов: {sum(path.stat().st_size == 0 for path in files)}")
    print(f"файловых tools: {len(FILE_TOOLS)} ({', '.join(tool.name for tool in FILE_TOOLS)})")
    print(f"всего tools агента без MCP: {len(AGENT_TOOLS)}")
    if settings.llm_configured:
        print(f"LLM: модель {settings.model}, адрес задан, ключ задан")
    else:
        print("LLM: вставьте LLM_API_KEY, LLM_BASE_URL и LLM_MODEL в файл .env")
    try:
        with urlopen(settings.es_url, timeout=3) as response:
            payload = json.loads(response.read().decode("utf-8"))
        print(f"Elasticsearch: доступен, {payload.get('tagline', 'ok')}")
    except Exception as exc:
        print(f"Elasticsearch: недоступен ({exc}). Запустите docker compose up -d")


if __name__ == "__main__":
    main()
