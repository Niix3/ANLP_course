"""Интерактивный CLI. История сообщений живёт внутри одной сессии."""

from __future__ import annotations

import asyncio
import json
import sys
import uuid
import warnings
from datetime import datetime, timezone
from pathlib import Path

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.errors import GraphRecursionError

from lab01.config import load_settings
from lab01.paths import set_workspace

warnings.filterwarnings("ignore", message="`langchain.mcp` is in beta")


def _configure_stdio() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def message_text(message) -> str:
    content = message.content
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text") or "")
        return "".join(parts)
    return str(content)


def _dump_message(message) -> dict:
    if hasattr(message, "model_dump"):
        payload = message.model_dump()
    else:
        payload = {"repr": repr(message)}
    payload["type"] = message.__class__.__name__
    return payload


class SessionTrace(BaseCallbackHandler):
    """Пишет переходы графа и пары tool call / result, не выводя ключ API."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = path.open("a", encoding="utf-8")

    def close(self) -> None:
        self._handle.close()

    def record(self, event: dict) -> None:
        event["ts"] = datetime.now(timezone.utc).isoformat()
        self._handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        self._handle.flush()

    def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None, tags=None, metadata=None, **kwargs):
        meta = metadata or {}
        node = meta.get("langgraph_node")
        if not node:
            return
        self.record(
            {
                "event": "graph_node",
                "node": node,
                "step": meta.get("langgraph_step"),
                "run_id": str(run_id),
                "parent_run_id": str(parent_run_id) if parent_run_id else None,
            }
        )

    def on_tool_start(self, serialized, input_str, *, run_id, parent_run_id=None, **kwargs):
        name = (serialized or {}).get("name") or kwargs.get("name")
        preview = input_str if isinstance(input_str, str) else json.dumps(input_str, ensure_ascii=False)
        print(f"  → {name} {preview[:240]}")
        self.record(
            {
                "event": "tool_start",
                "name": name,
                "input": preview,
                "run_id": str(run_id),
                "parent_run_id": str(parent_run_id) if parent_run_id else None,
            }
        )

    def on_tool_end(self, output, *, run_id, **kwargs):
        text = output if isinstance(output, str) else str(output)
        print(f"  ← готово ({min(len(text), 80)} симв. в наблюдении)")
        self.record({"event": "tool_end", "run_id": str(run_id), "output": text})

    def on_tool_error(self, error, *, run_id, **kwargs):
        print(f"  ← ошибка инструмента: {error}")
        self.record({"event": "tool_error", "run_id": str(run_id), "error": str(error)})


def _last_answer(messages) -> str:
    for message in reversed(messages):
        if isinstance(message, AIMessage):
            text = message_text(message).strip()
            if text:
                return text
    return "(модель закончила ход без текстового ответа)"


async def _amain() -> None:
    _configure_stdio()
    settings = load_settings()
    set_workspace(settings.workspace)
    settings.workspace.mkdir(parents=True, exist_ok=True)
    if not settings.llm_configured:
        print("В файле .env не хватает параметров университетской LLM.")
        print("Откройте NLP/lab01-agent/.env и вставьте значения:")
        print("  LLM_API_KEY=   <- ключ")
        print("  LLM_BASE_URL=  <- адрес OpenAI-совместимого API, обычно с /v1")
        print("  LLM_MODEL=     <- имя модели")
        print("Подключите VPN, если шлюз доступен только из сети университета.")
        raise SystemExit(1)

    from lab01.agent import build_agent

    print("Подключаю MCP Elasticsearch и собираю ReAct-агент...")
    try:
        agent, mcp_names = await build_agent(settings)
    except Exception as exc:
        print(f"Не удалось запустить MCP-сервер: {exc}")
        raise SystemExit(1) from exc

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    trace = SessionTrace(settings.root / "traces" / f"session-{stamp}.jsonl")
    trace.record(
        {
            "event": "session_start",
            "model": settings.model,
            "recursion_limit": settings.recursion_limit,
            "mcp_tools": mcp_names,
        }
    )
    print(f"Модель: {settings.model}")
    print(f"MCP: {', '.join(mcp_names) if mcp_names else 'нет инструментов'}")
    print(f"Трасса: {trace.path}")
    print("Команды: /exit — выйти, /help — краткая справка.")
    history: list = []
    try:
        while True:
            try:
                user_text = input("\nвы> ").strip()
            except EOFError:
                print()
                break
            if not user_text:
                continue
            if user_text.lower() in {"/exit", "/quit", "exit", "quit", "выход"}:
                break
            if user_text.lower() in {"/help", "help"}:
                print("Попросите посмотреть input, разложить файлы, перенести документ,")
                print("записать выдержки в Elastic или найти их. Новые файлы кладите в input")
                print("и напишите, что добавили их. История текущей сессии сохраняется.")
                continue

            turn_id = uuid.uuid4()
            trace.record({"event": "user_message", "run_id": str(turn_id), "text": user_text})
            history.append(HumanMessage(content=user_text))
            config = {
                "recursion_limit": settings.recursion_limit,
                "run_id": turn_id,
                "callbacks": [trace],
                "metadata": {"turn_run_id": str(turn_id)},
            }
            try:
                result = await agent.ainvoke({"messages": list(history)}, config)
                history = list(result["messages"])
            except GraphRecursionError:
                trace.record(
                    {
                        "event": "recursion_limit",
                        "run_id": str(turn_id),
                        "limit": settings.recursion_limit,
                    }
                )
                print(
                    f"агент> Остановка: достигнут лимит шагов графа ({settings.recursion_limit}). "
                    "Частичный результат сессии сохранён в трассе. Можно продолжить диалог."
                )
                continue
            except Exception as exc:
                trace.record({"event": "turn_error", "run_id": str(turn_id), "error": str(exc)})
                print(f"агент> Запрос к модели не выполнен: {exc}")
                history.pop()
                continue

            answer = _last_answer(history)
            trace.record(
                {
                    "event": "turn_end",
                    "run_id": str(turn_id),
                    "answer": answer,
                    "messages": [_dump_message(message) for message in history],
                }
            )
            print(f"агент> {answer}")
    finally:
        trace.record({"event": "session_end"})
        trace.close()
        print("Сессия закрыта.")


def main() -> None:
    asyncio.run(_amain())
