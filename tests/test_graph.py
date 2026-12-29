import tempfile
import unittest
from pathlib import Path

from langchain.agents import create_agent
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.errors import GraphRecursionError

from lab01.paths import set_workspace
from lab01.tools import AGENT_TOOLS


class LoopModel(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "loop"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        call_id = f"call_{sum(isinstance(message, AIMessage) for message in messages) + 1}"
        message = AIMessage(
            content="",
            tool_calls=[{"name": "ls", "args": {"path": "."}, "id": call_id, "type": "tool_call"}],
        )
        return ChatResult(generations=[ChatGeneration(message=message)])


class GraphTests(unittest.IsolatedAsyncioTestCase):
    def test_mermaid_contains_model_tools_cycle(self) -> None:
        from langchain_core.language_models.fake_chat_models import GenericFakeChatModel

        model = GenericFakeChatModel(messages=iter([AIMessage(content="ок")]))
        agent = create_agent(model, AGENT_TOOLS, system_prompt="схема")
        mermaid = agent.get_graph().draw_mermaid()
        self.assertIn("model", mermaid)
        self.assertIn("tools", mermaid)

    async def test_tool_loop_stops_on_recursion_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "input").mkdir()
            set_workspace(root)
            agent = create_agent(LoopModel(), AGENT_TOOLS, system_prompt="цикл").with_config(
                {"recursion_limit": 4}
            )
            with self.assertRaises(GraphRecursionError):
                await agent.ainvoke(
                    {"messages": [HumanMessage(content="зацикли")]},
                    config={"recursion_limit": 4},
                )

    async def test_history_is_not_duplicated_between_turns(self) -> None:
        class Scripted(BaseChatModel):
            def __init__(self) -> None:
                super().__init__()
                self._pending = iter(
                    [AIMessage(content="первый ответ"), AIMessage(content="второй ответ")]
                )

            @property
            def _llm_type(self) -> str:
                return "scripted"

            def bind_tools(self, tools, **kwargs):
                return self

            def _generate(self, messages, stop=None, run_manager=None, **kwargs):
                return ChatResult(generations=[ChatGeneration(message=next(self._pending))])

        model = Scripted()
        agent = create_agent(model, AGENT_TOOLS, system_prompt="диалог")
        history = [HumanMessage(content="первая")]
        history = list((await agent.ainvoke({"messages": list(history)}))["messages"])
        history.append(HumanMessage(content="вторая"))
        history = list((await agent.ainvoke({"messages": list(history)}))["messages"])
        human = [message.content for message in history if isinstance(message, HumanMessage)]
        self.assertEqual(human, ["первая", "вторая"])

    async def test_tool_result_keeps_tool_call_id(self) -> None:
        class OneTool(BaseChatModel):
            def __init__(self) -> None:
                super().__init__()
                self._step = 0

            @property
            def _llm_type(self) -> str:
                return "one-tool"

            def bind_tools(self, tools, **kwargs):
                return self

            def _generate(self, messages, stop=None, run_manager=None, **kwargs):
                self._step += 1
                if self._step == 1:
                    message = AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "ls",
                                "args": {"path": "."},
                                "id": "call_ls_1",
                                "type": "tool_call",
                            }
                        ],
                    )
                else:
                    message = AIMessage(content="папка просмотрена")
                return ChatResult(generations=[ChatGeneration(message=message)])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            root.joinpath("input").mkdir()
            set_workspace(root)
            agent = create_agent(OneTool(), AGENT_TOOLS, system_prompt="один вызов")
            result = await agent.ainvoke({"messages": [HumanMessage(content="что в папке")]})
        messages = result["messages"]
        tool_messages = [message for message in messages if isinstance(message, ToolMessage)]
        self.assertEqual(len(tool_messages), 1)
        self.assertEqual(tool_messages[0].tool_call_id, "call_ls_1")
        self.assertIn("папка просмотрена", messages[-1].content)


if __name__ == "__main__":
    unittest.main()
