from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from anvil.agent import Agent
from anvil.cli import build_parser
from anvil.history import window_history
from anvil.models import Message, MockModel, ModelResponse, ToolCall
from anvil.tools import WorkspaceTools
from anvil.trace import JsonlTrace


def _turn(i: int, n_calls: int = 1) -> list[Message]:
    calls = tuple(ToolCall(f"c{i}-{j}", "list_dir", {"path": "."}) for j in range(n_calls))
    return [Message(role="assistant", content=f"a{i}", tool_calls=calls)] + [
        Message(role="tool", name="list_dir", tool_call_id=c.call_id, content="ok") for c in calls
    ]


PREFIX = [Message(role="system", content="sys"), Message(role="user", content="task")]


class WindowTests(unittest.TestCase):
    def test_keeps_prefix_and_last_turns_with_multi_call_group_intact(self) -> None:
        msgs = PREFIX + _turn(1) + _turn(2, 3) + _turn(3)
        out, info = window_history(msgs, 2)
        self.assertEqual(PREFIX + _turn(2, 3) + _turn(3), out)
        self.assertEqual({"kept_turns": 2, "omitted_turns": 1, "omitted_messages": 2}, info)
        # Every kept tool response still has its request and vice versa.
        requested = {c.call_id for m in out for c in m.tool_calls}
        answered = {m.tool_call_id for m in out if m.role == "tool"}
        self.assertEqual(requested, answered)

    def test_window_never_splits_a_group_at_any_size(self) -> None:
        msgs = PREFIX + _turn(1, 2) + _turn(2, 3) + _turn(3, 1)
        for n in range(1, 5):
            out, _ = window_history(msgs, n)
            requested = {c.call_id for m in out for c in m.tool_calls}
            answered = {m.tool_call_id for m in out if m.role == "tool"}
            self.assertEqual(requested, answered)

    def test_larger_window_is_identity_and_invalid_input_rejected(self) -> None:
        msgs = PREFIX + _turn(1)
        out, info = window_history(msgs, 5)
        self.assertEqual(msgs, out)
        self.assertEqual(0, info["omitted_turns"])
        with self.assertRaises(ValueError):
            window_history(msgs, 0)
        with self.assertRaises(ValueError):
            window_history(PREFIX + [Message(role="tool", content="x")], 1)


def _script() -> MockModel:
    call = lambda i: ToolCall(f"k{i}", "list_dir", {"path": f".{'/' * i}"})
    return MockModel(
        responses=(
            ModelResponse(tool_call=call(0)),
            ModelResponse(tool_calls=(call(1), call(2))),
            ModelResponse(tool_call=call(3)),
            ModelResponse(content="done"),
        )
    )


class AgentTests(unittest.IsolatedAsyncioTestCase):
    async def _run(self, **kwargs):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            model = _script()
            await Agent(
                model=model,
                tools=WorkspaceTools(root),
                trace=JsonlTrace(root / "t.jsonl"),
                max_repeated_tool_calls=9,
                **kwargs,
            ).run("task")
            events = [json.loads(l) for l in (root / "t.jsonl").read_text("utf-8").splitlines()]
        return model, events

    async def test_default_is_unchanged(self) -> None:
        model, events = await self._run()
        self.assertEqual(9, len(model.calls[-1]))
        self.assertEqual({"strategy": "none"}, events[0]["data"]["history"])
        for e in events:
            if e["type"] == "model_request":
                self.assertNotIn("history_window", e["data"])

    async def test_window_limits_model_input_and_traces_omissions(self) -> None:
        model, events = await self._run(history_window_turns=1)
        # system, task, last turn (assistant + 1 tool)
        self.assertEqual(4, len(model.calls[-1]))
        self.assertEqual("tool", model.calls[-1][-1].role)
        self.assertEqual(
            {"strategy": "last_turns", "keep_turns": 1}, events[0]["data"]["history"]
        )
        reqs = [e["data"] for e in events if e["type"] == "model_request"]
        self.assertEqual(
            {"kept_turns": 1, "omitted_turns": 2, "omitted_messages": 5},
            reqs[-1]["history_window"],
        )
        self.assertEqual(4, len(reqs[-1]["messages"]))
        self.assertNotIn("saving", json.dumps(reqs[-1]))

    def test_invalid_window_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Agent(model=_script(), tools=None, trace=None, history_window_turns=0)  # type: ignore[arg-type]


class CliWorkflowTests(unittest.TestCase):
    def test_flag_default_and_validation(self) -> None:
        parser = build_parser()
        self.assertIsNone(parser.parse_args([]).history_window)
        self.assertEqual(3, parser.parse_args(["--history-window", "3"]).history_window)
        with self.assertRaises(SystemExit):
            parser.parse_args(["--history-window", "0"])

    def test_workflow_forwards_setting_to_manifest(self) -> None:
        try:
            from anvil.workflow import open_activity_graph
        except ImportError:  # pragma: no cover
            self.skipTest("workflow extra not installed")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            trace = root / ".anvil" / "runs" / "t.jsonl"
            try:
                with open_activity_graph(
                    database_path=root / ".anvil" / "a.sqlite",
                    model_factory=lambda _s: MockModel(responses=(ModelResponse(content="ok"),)),
                ) as graph:
                    graph.invoke(
                        {
                            "activity_id": "h1",
                            "workspace": str(root),
                            "task": "t",
                            "trace_path": str(trace),
                            "history_window_turns": 2,
                        },
                        {"configurable": {"thread_id": "h1"}},
                        durability="sync",
                    )
            except RuntimeError as exc:  # pragma: no cover
                self.skipTest(str(exc))
            manifest = json.loads(trace.read_text("utf-8").splitlines()[0])["data"]
        self.assertEqual({"strategy": "last_turns", "keep_turns": 2}, manifest["history"])


if __name__ == "__main__":
    unittest.main()
