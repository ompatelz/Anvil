from __future__ import annotations

import unittest

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from anvil.langchain_model import LangChainModel
from anvil.models import Message, ToolCall, ToolSpec


class FakeChatModel:
    model = "fake-chat-model"

    def __init__(self) -> None:
        self.tool_definitions = []
        self.inputs = []
        self.responses = [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "read_file",
                        "args": {"path": "README.md"},
                        "id": "call-1",
                        "type": "tool_call",
                    }
                ],
                usage_metadata={"input_tokens": 12, "output_tokens": 3, "total_tokens": 15},
            ),
            AIMessage(content="The README describes Anvil."),
        ]

    def bind_tools(self, tools):
        self.tool_definitions = tools
        return self

    async def ainvoke(self, messages):
        self.inputs.append(messages)
        return self.responses.pop(0)


class LangChainModelTests(unittest.IsolatedAsyncioTestCase):
    async def test_normalizes_calls_usage_and_tool_history(self) -> None:
        chat_model = FakeChatModel()
        adapter = LangChainModel(chat_model)
        specs = (
            ToolSpec(
                name="read_file",
                description="Read a file",
                parameters={"type": "object", "properties": {"path": {"type": "string"}}},
            ),
        )

        first = await adapter.complete(
            [
                Message(role="system", content="Use only the supplied tools."),
                Message(role="user", content="Read README"),
            ],
            specs,
        )

        self.assertEqual("fake-chat-model", adapter.model_name)
        self.assertEqual("read_file", first.requested_tool_calls[0].name)
        self.assertEqual(12, first.usage["input_tokens"])
        self.assertEqual("read_file", chat_model.tool_definitions[0]["name"])
        self.assertIsInstance(chat_model.inputs[0][0], SystemMessage)
        self.assertIsInstance(chat_model.inputs[0][1], HumanMessage)

        call = first.requested_tool_calls[0]
        second = await adapter.complete(
            [
                Message(role="user", content="Read README"),
                Message(role="assistant", content="", tool_call=call, tool_calls=(call,)),
                Message(role="tool", name=call.name, tool_call_id=call.call_id, content="# Anvil"),
            ],
            specs,
        )

        self.assertEqual("The README describes Anvil.", second.content)
        self.assertIsInstance(chat_model.inputs[1][1], AIMessage)
        self.assertIsInstance(chat_model.inputs[1][2], ToolMessage)
        self.assertEqual("call-1", chat_model.inputs[1][2].tool_call_id)


if __name__ == "__main__":
    unittest.main()
