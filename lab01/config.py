"""Параметры запуска. Секреты читаются из окружения и файла .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
PLACEHOLDER_KEYS = {"", "your-key", "paste-your-key", "вставьте-ключ"}


@dataclass(frozen=True)
class Settings:
    root: Path
    workspace: Path
    api_key: str
    base_url: str
    model: str
    temperature: float | None
    es_url: str
    es_index: str
    recursion_limit: int
    web_fetch_timeout: float
    mcp_server: Path

    @property
    def llm_configured(self) -> bool:
        return self.api_key.strip().lower() not in PLACEHOLDER_KEYS and bool(
            self.base_url.strip() and self.model.strip()
        )


def load_settings() -> Settings:
    load_dotenv(ROOT / ".env")
    os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")

    workspace = Path(os.environ.get("WORKSPACE", "workspace"))
    if not workspace.is_absolute():
        workspace = ROOT / workspace

    raw_temperature = os.environ.get("LLM_TEMPERATURE", "0").strip().lower()
    if raw_temperature in {"", "none", "omit"}:
        temperature: float | None = None
    else:
        temperature = float(raw_temperature)

    return Settings(
        root=ROOT,
        workspace=workspace,
        api_key=os.environ.get("LLM_API_KEY", ""),
        base_url=os.environ.get("LLM_BASE_URL", "").strip(),
        model=os.environ.get("LLM_MODEL", "").strip(),
        temperature=temperature,
        es_url=os.environ.get("ES_URL", "http://localhost:9200").strip(),
        es_index=os.environ.get("ES_INDEX", "lab01-excerpts").strip(),
        recursion_limit=int(os.environ.get("RECURSION_LIMIT", "80")),
        web_fetch_timeout=float(os.environ.get("WEB_FETCH_TIMEOUT", "15")),
        mcp_server=ROOT / "mcp_elastic" / "server.py",
    )
