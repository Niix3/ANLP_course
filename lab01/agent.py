"""Сборка библиотечного ReAct-агента LangChain/LangGraph."""

from __future__ import annotations

import logging
import warnings

from langchain.agents import create_agent
from langchain_openai import ChatOpenAI

from lab01.config import Settings
from lab01.paths import set_workspace
from lab01.prompt import prompt_with_mcp_tools
from lab01.tools import AGENT_TOOLS

warnings.filterwarnings("ignore", message="`langchain.mcp` is in beta")


def build_model(settings: Settings) -> ChatOpenAI:
    kwargs = {
        "model": settings.model,
        "api_key": settings.api_key,
        "base_url": settings.base_url,
        "timeout": 120,
        "max_retries": 2,
        # Университетский шлюз обычно отдаёт Chat Completions, не Responses API.
        "use_responses_api": False,
    }
    if settings.temperature is not None:
        kwargs["temperature"] = settings.temperature
    return ChatOpenAI(**kwargs)


async def build_agent(settings: Settings):
    """Подключить MCP и вернуть готовый граф create_agent вместе с именами MCP-tools."""
    from langchain.mcp import MCPAdapter

    logging.getLogger("fastmcp").setLevel(logging.ERROR)
    logging.getLogger("mcp").setLevel(logging.ERROR)
    set_workspace(settings.workspace)
    settings.workspace.mkdir(parents=True, exist_ok=True)
    model = build_model(settings)
    async with MCPAdapter(settings.mcp_server) as adapter:
        mcp_tools = await adapter.list_tools()
    names = [item.name for item in mcp_tools]
    agent = create_agent(
        model,
        [*AGENT_TOOLS, *mcp_tools],
        system_prompt=prompt_with_mcp_tools(names),
        name="lab01-file-organizer",
    ).with_config({"recursion_limit": settings.recursion_limit})
    return agent, names
