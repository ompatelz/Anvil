from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from anvil.cli import build_parser, main
from anvil.langchain_model import LangChainModel
from anvil.models import ModelResponse

SECRET = "sk-ant-test-secret"


class FakeChatAnthropic:
    """Stands in for langchain_anthropic.ChatAnthropic; never touches the network."""

    instances: list["FakeChatAnthropic"] = []

    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        FakeChatAnthropic.instances.append(self)


def _fake_module() -> types.ModuleType:
    module = types.ModuleType("langchain_anthropic")
    module.ChatAnthropic = FakeChatAnthropic
    return module


class ProviderSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeChatAnthropic.instances.clear()

    def test_defaults_keep_openai_and_no_effort(self) -> None:
        args = build_parser().parse_args([])
        self.assertEqual("openai", args.provider)
        self.assertIsNone(args.effort)

    def test_invalid_provider_and_effort_rejected(self) -> None:
        for bad in (["--provider", "gemini"], ["--effort", "turbo"]):
            with self.assertRaises(SystemExit):
                build_parser().parse_args(bad)

    def test_effort_refused_for_openai(self) -> None:
        with self.assertRaises(SystemExit) as ctx:
            main(["--model", "m", "--effort", "medium"])
        self.assertIn("only supported", str(ctx.exception))

    def test_missing_extra_gives_install_hint(self) -> None:
        with patch.dict(sys.modules, {"langchain_anthropic": None}):
            with self.assertRaises(SystemExit) as ctx:
                main(["--provider", "anthropic", "--model", "claude-sonnet-5-5"])
        self.assertIn(".[anthropic,workflow]", str(ctx.exception))

    def test_anthropic_activity_uses_existing_workflow_and_records_identity(self) -> None:
        try:
            import langgraph  # noqa: F401
        except ImportError:  # pragma: no cover
            self.skipTest("workflow extra not installed")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            trace = root / "t.jsonl"
            with patch.dict(sys.modules, {"langchain_anthropic": _fake_module()}), patch.dict(
                "os.environ", {"ANTHROPIC_API_KEY": SECRET}
            ), patch("anvil.cli.LangChainModel", wraps=LangChainModel) as wrapped, patch(
                "anvil.cli.open_activity_graph"
            ) as graph_factory:
                graph_factory.return_value.__enter__.return_value.invoke.return_value = {
                    "status": "completed"
                }
                rc = main(
                    [
                        "--provider", "anthropic", "--model", "claude-sonnet-5-5",
                        "--workspace", str(root), "--trace", str(trace),
                    ]
                )
            self.assertEqual(0, rc)
            self.assertEqual(
                {"model": "claude-sonnet-5-5", "effort": "medium", "timeout": 120.0, "max_retries": 0},
                FakeChatAnthropic.instances[0].kwargs,
            )
            built = wrapped.call_args
            self.assertEqual("anthropic/claude-sonnet-5-5", built.kwargs["model_name"])
            self.assertEqual("medium", built.kwargs["requested_effort"])
            self.assertNotIn("api_key", FakeChatAnthropic.instances[0].kwargs)

    def test_explicit_effort_is_passed_through(self) -> None:
        with patch.dict(sys.modules, {"langchain_anthropic": _fake_module()}), patch(
            "anvil.cli._run_model_activity", return_value=0
        ):
            main(["--provider", "anthropic", "--model", "m", "--effort", "xhigh"])
        self.assertEqual("xhigh", FakeChatAnthropic.instances[0].kwargs["effort"])


class ManifestIdentityTests(unittest.IsolatedAsyncioTestCase):
    async def _first_manifest(self, model) -> dict:
        from anvil.agent import Agent
        from anvil.tools import WorkspaceTools
        from anvil.trace import JsonlTrace

        class Wrapper(LangChainModel):
            async def complete(self, messages, tools):
                return ModelResponse(content="done")

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            await Agent(model=model(Wrapper), tools=WorkspaceTools(root), trace=JsonlTrace(root / "t.jsonl")).run("x")
            text = (root / "t.jsonl").read_text("utf-8")
        self.assertNotIn(SECRET, text)
        return json.loads(text.splitlines()[0])["data"]["model"]

    async def test_anthropic_identity_recorded(self) -> None:
        m = await self._first_manifest(
            lambda W: W(object(), model_name="anthropic/claude-sonnet-5-5",
                        provider="anthropic", requested_effort="medium")
        )
        self.assertEqual("anthropic", m["provider"])
        self.assertEqual("medium", m["requested_effort"])

    async def test_default_manifest_has_no_provider_keys(self) -> None:
        m = await self._first_manifest(lambda W: W(object(), model_name="openai/x"))
        self.assertEqual({"adapter", "model_id"}, set(m))


if __name__ == "__main__":
    unittest.main()
