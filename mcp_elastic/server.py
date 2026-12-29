"""Тонкий MCP-сервер записи и поиска выдержек в Elasticsearch.

Запуск отдельно: python mcp_elastic/server.py
Агент поднимает тот же файл через stdio.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("FASTMCP_LOG_LEVEL", "ERROR")
os.environ.setdefault("FASTMCP_ENABLE_RICH_LOGGING", "false")

from dotenv import load_dotenv
from fastmcp import FastMCP
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

mcp = FastMCP("lab01-excerpts")

MAPPINGS = {
    "properties": {
        "excerpt_id": {"type": "keyword"},
        "document_id": {"type": "keyword"},
        "current_path": {"type": "keyword"},
        "title": {"type": "text"},
        "category": {"type": "keyword"},
        "text": {"type": "text"},
        "start_line": {"type": "integer"},
        "end_line": {"type": "integer"},
        "content_hash": {"type": "keyword"},
        "indexed_at": {"type": "date"},
    }
}


class Excerpt(BaseModel):
    excerpt_id: str
    document_id: str
    current_path: str
    title: str
    category: str
    text: str = Field(min_length=1)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    content_hash: str
    indexed_at: str | None = None


def index_name() -> str:
    return os.environ.get("ES_INDEX", "lab01-excerpts")


def elasticsearch_client():
    from elasticsearch import Elasticsearch

    return Elasticsearch(os.environ.get("ES_URL", "http://localhost:9200"), request_timeout=8)


def ensure_index(client) -> None:
    name = index_name()
    if not client.indices.exists(index=name):
        client.indices.create(
            index=name,
            settings={"number_of_shards": 1, "number_of_replicas": 0},
            mappings=MAPPINGS,
        )


def _failure(code: str, message: str, **data) -> dict:
    return {"ok": False, "tool": data.pop("tool", ""), "data": data or None, "error": {"type": code, "message": message}}


def _validate(excerpt: Excerpt) -> str | None:
    if excerpt.end_line < excerpt.start_line:
        return "end_line меньше start_line"
    if not excerpt.text.strip():
        return "пустую выдержку индексировать нельзя"
    return None


def upsert_excerpt_records(excerpts: list[Excerpt]) -> dict:
    """Записать или заменить выдержки. Повтор того же excerpt_id не создаёт вторую запись."""
    if not excerpts:
        return _failure("empty_batch", "Список выдержек пуст", tool="upsert_excerpts")
    for excerpt in excerpts:
        problem = _validate(excerpt)
        if problem:
            return _failure("invalid_excerpt", problem, tool="upsert_excerpts", excerpt_id=excerpt.excerpt_id)
    try:
        client = elasticsearch_client()
        ensure_index(client)
        written = []
        now = datetime.now(timezone.utc).isoformat()
        for excerpt in excerpts:
            body = excerpt.model_dump()
            body["indexed_at"] = body.get("indexed_at") or now
            client.index(index=index_name(), id=excerpt.excerpt_id, document=body, refresh="wait_for")
            written.append(excerpt.excerpt_id)
        return {"ok": True, "tool": "upsert_excerpts", "data": {"excerpt_ids": written, "count": len(written)}, "error": None}
    except Exception as exc:
        return _failure("elasticsearch_unavailable", str(exc), tool="upsert_excerpts")


def search_excerpt_records(query: str = "", size: int = 5, document_id: str = "") -> dict:
    """Лексический поиск по тексту и заголовку. document_id ограничивает один документ."""
    if size < 1 or size > 20:
        return _failure("invalid_size", "size должен быть от 1 до 20", tool="search_excerpts")
    if not query.strip() and not document_id.strip():
        return _failure("empty_query", "Нужна строка query или document_id", tool="search_excerpts")
    filters = []
    must = []
    if query.strip():
        must.append({"multi_match": {"query": query, "fields": ["text^2", "title"]}})
    if document_id.strip():
        filters.append({"term": {"document_id": document_id}})
    es_query = {"bool": {"must": must or [{"match_all": {}}], "filter": filters}}
    try:
        client = elasticsearch_client()
        ensure_index(client)
        response = client.search(index=index_name(), query=es_query, size=size)
        hits = []
        for hit in response["hits"]["hits"]:
            source = hit.get("_source", {})
            hits.append(
                {
                    "excerpt_id": source.get("excerpt_id"),
                    "document_id": source.get("document_id"),
                    "current_path": source.get("current_path"),
                    "title": source.get("title"),
                    "category": source.get("category"),
                    "text": source.get("text"),
                    "start_line": source.get("start_line"),
                    "end_line": source.get("end_line"),
                    "content_hash": source.get("content_hash"),
                    "score": hit.get("_score"),
                }
            )
        total = response["hits"]["total"]
        total_value = total.get("value") if isinstance(total, dict) else total
        return {
            "ok": True,
            "tool": "search_excerpts",
            "data": {"hits": hits, "total": total_value},
            "error": None,
        }
    except Exception as exc:
        return _failure("elasticsearch_unavailable", str(exc), tool="search_excerpts")


def update_excerpt_path(document_id: str, current_path: str) -> dict:
    """Обновить current_path всех выдержек документа. Число записей не меняется."""
    if not document_id.strip() or not current_path.strip():
        return _failure("invalid_path_update", "Нужны document_id и current_path", tool="update_document_path")
    try:
        client = elasticsearch_client()
        ensure_index(client)
        response = client.update_by_query(
            index=index_name(),
            query={"term": {"document_id": document_id}},
            script={
                "source": "ctx._source.current_path = params.path",
                "params": {"path": current_path},
            },
            refresh=True,
        )
        return {
            "ok": True,
            "tool": "update_document_path",
            "data": {"updated": response.get("updated", 0), "document_id": document_id, "current_path": current_path},
            "error": None,
        }
    except Exception as exc:
        return _failure("elasticsearch_unavailable", str(exc), tool="update_document_path")


def export_index() -> list[dict]:
    client = elasticsearch_client()
    ensure_index(client)
    response = client.search(index=index_name(), query={"match_all": {}}, size=1000)
    return [hit.get("_source", {}) for hit in response["hits"]["hits"]]


@mcp.tool
def upsert_excerpts(excerpts: list[Excerpt]) -> dict:
    """Записать или заменить выдержки в Elasticsearch. Тот же excerpt_id обновляет прежнюю запись."""
    return upsert_excerpt_records(excerpts)


@mcp.tool
def search_excerpts(query: str = "", size: int = 5, document_id: str = "") -> dict:
    """Найти выдержки по тексту. Вернуть текст, путь, строки и document_id."""
    return search_excerpt_records(query, size, document_id)


@mcp.tool
def update_document_path(document_id: str, current_path: str) -> dict:
    """После переноса файла записать новый current_path во все его выдержки."""
    return update_excerpt_path(document_id, current_path)


if __name__ == "__main__":
    mcp.run(show_banner=False)
