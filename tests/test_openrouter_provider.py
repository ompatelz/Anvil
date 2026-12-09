import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from anvil.agent import Agent
from anvil.cli import _build_hosted_model, build_parser
from anvil.tools import WorkspaceTools
from anvil.trace import JsonlTrace


class OpenRouterTests(unittest.IsolatedAsyncioTestCase):
    async def test_replays_provider_tool_message_without_logging_reasoning(self):
        from langchain_core.messages import AIMessage

        first_response = AIMessage(
            content="",
            additional_kwargs={"reasoning_details": [{"text": "private-reasoning-marker"}]},
            tool_calls=[{"id": "call-1", "name": "list_dir", "args": {"path": "."}}],
        )
        requests = []

        class Stub:
            def bind_tools(self, tools):
                return self

            async def ainvoke(self, messages):
                requests.append(messages)
                return first_response if len(requests) == 1 else AIMessage(content="Done")

        module = types.ModuleType("langchain_openrouter")
        module.ChatOpenRouter = Mock(return_value=Stub())
        args = build_parser().parse_args([
            "--provider", "openrouter", "--model", "deepseek/deepseek-v4.1-flash-1017",
            "--model-timeout", "2.5",
        ])
        with patch.dict(sys.modules, {"langchain_openrouter": module}):
            model = _build_hosted_model(args)
        module.ChatOpenRouter.assert_called_once_with(
            model="deepseek/deepseek-v4.1-flash-1017", timeout=2500,
            max_retries=0, reasoning=None,
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            trace = JsonlTrace(root / "trace.jsonl")
            result = await Agent(model=model, tools=WorkspaceTools(root), trace=trace).run("List files.")
            data = trace.path.read_text(encoding="utf-8")
        self.assertEqual("completed", result.status)
        self.assertIs(first_response, requests[1][-2])
        self.assertEqual("call-1", requests[1][-1].tool_call_id)
        self.assertNotIn("private-reasoning-marker", data)
        self.assertIn('"provider": "openrouter"', data)
