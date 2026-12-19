from __future__ import annotations

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from langchain_core.messages import AIMessage

from anvil.langchain_model import LangChainModel
from anvil.models import Message, ToolCall


class Scripted:
    """A fake chat model that returns one prepared response without any network."""

    def __init__(self, response) -> None:
        self.response = response

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, messages):
        return self.response


class ParsingTests(unittest.IsolatedAsyncioTestCase):
    async def complete(self, response, **kwargs):
        return await LangChainModel(Scripted(response), **kwargs).complete(
            [Message(role="user", content="hi")], []
        )

    async def test_malformed_tool_calls_are_rejected(self) -> None:
        bad = {
            "not a sequence": "oops",
            "non-object call": ["oops"],
            "missing name": [{"args": {}}],
            "non-string name": [{"name": 3, "args": {}}],
            "non-object args": [{"name": "x", "args": "[]"}],
        }
        for label, calls in bad.items():
            with self.subTest(label), self.assertRaises(ValueError):
                await self.complete(SimpleNamespace(content="", tool_calls=calls))

    async def test_missing_call_id_and_args_get_defaults(self) -> None:
        response = await self.complete(
            SimpleNamespace(content="", tool_calls=[{"name": "list_dir"}, {"name": "x", "id": 7}])
        )
        self.assertEqual(
            [("langchain-call-1", {}), ("7", {})],
            [(call.call_id, call.arguments) for call in response.tool_calls],
        )

    async def test_block_content_keeps_only_text_and_odd_content_is_empty(self) -> None:
        blocks = [{"type": "text", "text": "a"}, {"type": "tool_use"}, "x", {"text": 5}, {"text": "b"}]
        self.assertEqual("a\nb", (await self.complete(SimpleNamespace(content=blocks))).content)
        self.assertEqual("", (await self.complete(SimpleNamespace(content=None))).content)

    async def test_usage_ignores_non_integers_and_missing_metadata(self) -> None:
        usage = {"input_tokens": 3, "output_tokens": "4", "total_tokens": None}
        response = await self.complete(SimpleNamespace(content="x", usage_metadata=usage))
        self.assertEqual({"input_tokens": 3}, response.usage)
        for metadata in (None, "text", {}, {"input_tokens": "1"}):
            with self.subTest(metadata):
                self.assertIsNone(
                    (await self.complete(SimpleNamespace(content="x", usage_metadata=metadata))).usage
                )

    async def test_boolean_token_counts_are_not_usage(self) -> None:
        response = await self.complete(
            SimpleNamespace(content="x", usage_metadata={"input_tokens": True, "output_tokens": 2})
        )
        self.assertEqual({"output_tokens": 2}, response.usage)

    async def test_provider_message_is_kept_only_for_openrouter(self) -> None:
        raw = AIMessage(content="x")
        self.assertIsNone((await self.complete(raw)).provider_message)
        self.assertIs(raw, (await self.complete(raw, provider="openrouter")).provider_message)

    async def test_missing_langchain_raises_a_helpful_error(self) -> None:
        with patch.dict(sys.modules, {"langchain_core.messages": None}):
            with self.assertRaisesRegex(RuntimeError, "optional"):
                await self.complete(AIMessage(content="x"))


class MessageConversionTests(unittest.TestCase):
    def test_tool_result_without_call_id_and_unknown_role_are_rejected(self) -> None:
        model = LangChainModel(Scripted(None))
        for message in (Message(role="tool", content="r", name="read_file"), Message(role="bogus", content="")):
            with self.subTest(message.role), self.assertRaises(ValueError):
                model._convert_message(message, AIMessage, None, None, None)

    def test_single_tool_call_field_and_provider_message_are_replayed(self) -> None:
        model = LangChainModel(Scripted(None))
        call = ToolCall("c1", "read_file", {"path": "a"})
        converted = model._convert_message(
            Message(role="assistant", content="", tool_call=call), AIMessage, None, None, None
        )
        self.assertEqual("c1", converted.tool_calls[0]["id"])
        original = AIMessage(content="kept")
        kept = model._convert_message(
            Message(role="assistant", content="", provider_message=original), AIMessage, None, None, None
        )
        self.assertIs(original, kept)

    def test_model_name_falls_back_to_the_class_name(self) -> None:
        self.assertEqual("Scripted", LangChainModel(Scripted(None)).model_name)
        self.assertEqual("custom", LangChainModel(Scripted(None), model_name="custom").model_name)


if __name__ == "__main__":
    unittest.main()
