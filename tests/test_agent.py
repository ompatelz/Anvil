from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from anvil.agent import Agent
from anvil.models import MockModel, ModelResponse, ToolCall
from anvil.tools import WorkspaceTools
from anvil.trace import JsonlTrace


class WorkspaceToolsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        (self.root / "src").mkdir()
        (self.root / "src" / "hello.py").write_text("print('hello')\n", encoding="utf-8")
        (self.root / ".env").write_text("TOKEN=do-not-read\n", encoding="utf-8")
        self.tools = WorkspaceTools(self.root)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_read_list_and_grep_workspace_content(self) -> None:
        self.assertIn("dir\tsrc", self.tools.execute("list_dir", {}).output)
        self.assertEqual(
            "print('hello')\n",
            self.tools.execute("read_file", {"path": "src/hello.py"}).output,
        )
        self.assertIn(
            "src/hello.py:1:print('hello')",
            self.tools.execute("grep", {"query": "hello"}).output,
        )

    def test_blocks_paths_outside_workspace(self) -> None:
        result = self.tools.execute("read_file", {"path": "../outside.txt"})
        self.assertFalse(result.ok)
        self.assertIn("escapes the workspace", result.output)

    def test_blocks_likely_secret_file(self) -> None:
        result = self.tools.execute("read_file", {"path": ".env"})
        self.assertFalse(result.ok)
        self.assertIn("secret files is blocked", result.output)
        self.assertNotIn("TOKEN", result.output)

    def test_blocks_git_metadata_for_every_read_tool(self) -> None:
        (self.root / ".git").mkdir()
        (self.root / ".git" / "config").write_text("url = https://tok@example.com/r", encoding="utf-8")
        for name, arguments in (
            ("read_file", {"path": ".git/config"}),
            ("list_dir", {"path": ".git"}),
            ("grep", {"query": "tok", "path": ".git"}),
        ):
            with self.subTest(name):
                result = self.tools.execute(name, arguments)
                self.assertFalse(result.ok)
                self.assertNotIn("tok@", result.output)

    def test_git_metadata_is_blocked_in_any_case_and_via_dotdot(self) -> None:
        (self.root / ".git").mkdir()
        (self.root / ".git" / "config").write_text("tok", encoding="utf-8")
        for path in (".GIT/config", ".Git/config", "src/../.git/config"):
            with self.subTest(path):
                self.assertFalse(self.tools.execute("read_file", {"path": path}).ok)

    def test_links_to_outside_the_workspace_are_not_followed(self) -> None:
        import os
        import subprocess

        with tempfile.TemporaryDirectory() as outside:
            Path(outside, "loot.txt").write_text("OUTSIDE", encoding="utf-8")
            link = self.root / "link"
            try:
                os.symlink(outside, link, target_is_directory=True)
            except OSError:  # no symlink privilege on Windows: a junction needs none
                made = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(link), outside], capture_output=True
                )
                if made.returncode != 0:
                    self.skipTest("cannot create a symlink or junction here")
            for name, arguments in (
                ("read_file", {"path": "link/loot.txt"}),
                ("list_dir", {"path": "link"}),
            ):
                with self.subTest(name):
                    result = self.tools.execute(name, arguments)
                    self.assertFalse(result.ok)
                    self.assertNotIn("OUTSIDE", result.output)
            self.assertNotIn("OUTSIDE", self.tools.execute("grep", {"query": "OUTSIDE"}).output)
            (os.unlink if link.is_symlink() else os.rmdir)(link)  # the link only, never the target

    def test_output_is_bounded_and_oversized_files_refused(self) -> None:
        tools = WorkspaceTools(self.root, max_output_chars=50)
        (self.root / "big.txt").write_text("x" * 500, encoding="utf-8")
        result = tools.execute("read_file", {"path": "big.txt"})
        self.assertLessEqual(len(result.output), 50 + len("\n[output truncated]"))
        self.assertTrue(result.output.endswith("[output truncated]"))
        (self.root / "huge.txt").write_bytes(b"x" * 256_001)
        self.assertFalse(tools.execute("read_file", {"path": "huge.txt"}).ok)

    def test_blocks_paths_beneath_likely_secret_directory(self) -> None:
        secret_dir = self.root / "secrets"
        secret_dir.mkdir()
        (secret_dir / "notes.txt").write_text("private", encoding="utf-8")
        result = self.tools.execute("read_file", {"path": "secrets/notes.txt"})
        self.assertFalse(result.ok)
        self.assertNotIn("private", result.output)

    def test_rejects_unknown_arguments_and_tools(self) -> None:
        extra = self.tools.execute("read_file", {"path": "src/hello.py", "shell": "whoami"})
        unknown = self.tools.execute("bash", {"command": "whoami"})
        self.assertFalse(extra.ok)
        self.assertFalse(unknown.ok)


class AgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_run_summary_aggregates_reported_usage_latency_and_tool_errors(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            trace_path = root / "trace.jsonl"
            model = MockModel(
                responses=(
                    ModelResponse(
                        tool_call=ToolCall("bad-tool", "unknown", {}),
                        usage={"input_tokens": 3, "output_tokens": 1, "total_tokens": 4},
                    ),
                    ModelResponse(
                        content="Finished.",
                        usage={"input_tokens": 6, "output_tokens": 2, "total_tokens": 8},
                    ),
                )
            )
            await Agent(
                model=model,
                tools=WorkspaceTools(root),
                trace=JsonlTrace(trace_path),
            ).run("Exercise telemetry")

            events = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
            summary = events[-1]["data"]["summary"]
            self.assertEqual(2, summary["model_calls"])
            self.assertEqual(2, summary["usage_reported_calls"])
            self.assertEqual(
                {"input_tokens": 9, "output_tokens": 3, "total_tokens": 12},
                summary["tokens"],
            )
            self.assertEqual(1, summary["tool_calls"])
            self.assertEqual(1, summary["tool_errors"])
            self.assertEqual(0, summary["model_errors"])
            self.assertEqual(0, summary["timeouts"])
            self.assertIsNone(summary["cost_usd"])
            self.assertEqual("unavailable_no_versioned_price_table", summary["cost_status"])
            self.assertGreaterEqual(summary["elapsed_seconds"], summary["model_latency_seconds"])
            response_events = [event for event in events if event["type"] == "model_response"]
            self.assertTrue(all(event["data"]["latency_seconds"] >= 0 for event in response_events))

    async def test_executes_scripted_tool_calls_and_writes_ordered_trace(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "README.md").write_text("# Demo\n", encoding="utf-8")
            trace_path = root / "runs" / "trace.jsonl"
            model = MockModel(
                responses=(
                    ModelResponse(tool_call=ToolCall("c1", "list_dir", {"path": "."})),
                    ModelResponse(tool_call=ToolCall("c2", "read_file", {"path": "README.md"})),
                    ModelResponse(content="The README heading is Demo."),
                )
            )
            agent = Agent(
                model=model,
                tools=WorkspaceTools(root),
                trace=JsonlTrace(trace_path),
            )

            result = await agent.run("Inspect README.md")

            self.assertEqual("completed", result.status)
            self.assertEqual(3, result.turns)
            self.assertEqual(3, len(model.calls))
            self.assertEqual("system", model.calls[0][0].role)
            self.assertEqual("user", model.calls[0][1].role)
            events = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(list(range(1, len(events) + 1)), [event["seq"] for event in events])
            self.assertEqual(["run_manifest", "run_started"], [e["type"] for e in events[:2]])
            self.assertEqual("run_finished", events[-1]["type"])
            self.assertTrue(all(event["run_id"] == result.run_id for event in events))
            self.assertEqual(2, sum(event["type"] == "tool_result" for event in events))

    async def test_stops_at_turn_limit(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            model = MockModel(
                responses=(
                    ModelResponse(tool_call=ToolCall("c1", "list_dir", {"path": "."})),
                    ModelResponse(content="done"),
                )
            )
            result = await Agent(
                model=model,
                tools=WorkspaceTools(root),
                trace=JsonlTrace(root / "trace.jsonl"),
                max_turns=1,
            ).run("List this workspace")

            self.assertEqual("max_turns", result.status)
            self.assertEqual(1, result.turns)

    async def test_stops_after_repeated_identical_calls(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            repeated = ModelResponse(tool_call=ToolCall("same", "list_dir", {"path": "."}))
            model = MockModel(responses=(repeated, repeated, repeated, ModelResponse(content="done")))
            result = await Agent(
                model=model,
                tools=WorkspaceTools(root),
                trace=JsonlTrace(root / "trace.jsonl"),
                max_repeated_tool_calls=2,
            ).run("List this workspace")

            self.assertEqual("no_progress", result.status)
            self.assertEqual(3, result.turns)

    async def test_stops_when_model_call_times_out(self) -> None:
        class SlowModel:
            model_name = "mock/slow"

            async def complete(self, messages, tools):
                import asyncio

                await asyncio.sleep(1)

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            trace_path = root / "trace.jsonl"
            result = await Agent(
                model=SlowModel(),
                tools=WorkspaceTools(root),
                trace=JsonlTrace(trace_path),
                model_timeout_seconds=0.01,
            ).run("wait")

            self.assertEqual("timeout", result.status)
            self.assertIn("exceeded", result.final_message)
            events = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
            summary = events[-1]["data"]["summary"]
            self.assertEqual(1, summary["timeouts"])
            self.assertGreaterEqual(summary["model_latency_seconds"], 0)

    async def test_executes_multiple_calls_from_one_model_response(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "README.md").write_text("# Demo\n", encoding="utf-8")
            response = ModelResponse(
                tool_calls=(
                    ToolCall("c1", "list_dir", {"path": "."}),
                    ToolCall("c2", "read_file", {"path": "README.md"}),
                )
            )
            model = MockModel(responses=(response, ModelResponse(content="Done.")))
            trace_path = root / "trace.jsonl"
            result = await Agent(
                model=model,
                tools=WorkspaceTools(root),
                trace=JsonlTrace(trace_path),
            ).run("Inspect the workspace")

            events = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual("completed", result.status)
            self.assertEqual(2, result.turns)
            self.assertEqual(2, sum(event["type"] == "tool_result" for event in events))

    async def test_stops_before_exceeding_total_tool_call_limit(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            response = ModelResponse(
                tool_calls=(
                    ToolCall("c1", "list_dir", {"path": "."}),
                    ToolCall("c2", "list_dir", {"path": "."}),
                )
            )
            result = await Agent(
                model=MockModel(responses=(response,)),
                tools=WorkspaceTools(root),
                trace=JsonlTrace(root / "trace.jsonl"),
                max_tool_calls=1,
            ).run("Inspect the workspace")

            self.assertEqual("max_tool_calls", result.status)

    async def test_unexpected_tool_exception_is_a_tool_error_not_a_crash(self) -> None:
        class ExplodingTools(WorkspaceTools):
            def execute(self, name, arguments, *, run_id=None):
                raise RuntimeError("secret-detail")

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            model = MockModel(
                responses=(
                    ModelResponse(tool_calls=(ToolCall("c1", "list_dir", {}),)),
                    ModelResponse(content="done"),
                )
            )
            trace_path = root / "trace.jsonl"
            result = await Agent(
                model=model, tools=ExplodingTools(root), trace=JsonlTrace(trace_path)
            ).run("Inspect")

            events = [json.loads(line) for line in trace_path.read_text("utf-8").splitlines()]
            tool_result = next(e for e in events if e["type"] == "tool_result")
            self.assertEqual("completed", result.status)
            self.assertFalse(tool_result["data"]["ok"])
            self.assertNotIn("secret-detail", tool_result["data"]["output"])
            self.assertEqual("run_finished", events[-1]["type"])


if __name__ == "__main__":
    unittest.main()
