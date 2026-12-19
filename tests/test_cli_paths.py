from __future__ import annotations

import argparse
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from anvil.cli import _build_hosted_model, main


class FakeGraph:
    def __init__(self, result=None, error=None, state=None) -> None:
        self.result, self.error = result or {}, error
        self.state = state
        self.invoked = []

    def invoke(self, payload, config=None, **kwargs):
        self.invoked.append(payload)
        if self.error:
            raise self.error
        return self.result

    def get_state(self, config):
        return self.state


def fake_open(graph):
    @contextlib.contextmanager
    def opener(**kwargs):
        yield graph

    return opener


def run(argv) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class WorkspaceCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "README.md").write_text("# Demo\n", encoding="utf-8")


class DemoTests(WorkspaceCase):
    def test_mock_demo_runs_offline_and_writes_a_trace(self) -> None:
        trace = self.root / "t.jsonl"
        code, out, _ = run(["--workspace", str(self.root), "--trace", str(trace)])
        self.assertEqual(0, code)
        self.assertIn("status: completed", out)
        self.assertTrue(trace.exists())


class ModelActivityTests(WorkspaceCase):
    def activity(self, graph, *extra):
        with patch("anvil.cli._build_hosted_model", return_value=object()), patch(
            "anvil.cli.open_activity_graph", fake_open(graph)
        ):
            return run(["--workspace", str(self.root), "--model", "m", *extra])

    def test_completed_and_awaiting_approval_exit_zero_and_print_resume_hint(self) -> None:
        done = FakeGraph({"status": "completed", "final_message": "ok", "turns": 2})
        code, out, _ = self.activity(done, "--history-window", "3")
        self.assertEqual(0, code)
        self.assertIn("status: completed", out)
        self.assertEqual(3, done.invoked[0]["history_window_turns"])

        paused = FakeGraph(
            {"status": "awaiting_approval", "proposal_id": "cp-1", "__interrupt__": [1]}
        )
        code, out, _ = self.activity(paused)
        self.assertEqual(0, code)
        self.assertIn("pending checkpoint: cp-1", out)
        self.assertIn("resume with: anvil resume", out)
        self.assertNotIn("history_window_turns", paused.invoked[0])

    def test_failed_status_and_graph_errors_are_nonzero(self) -> None:
        self.assertEqual(1, self.activity(FakeGraph({"status": "model_error"}))[0])
        code, _, err = self.activity(FakeGraph(error=RuntimeError("boom")))
        self.assertEqual(2, code)
        self.assertIn("activity error: boom", err)


class ResumeTests(WorkspaceCase):
    def resume(self, graph):
        with patch("anvil.cli.open_activity_graph", fake_open(graph)):
            return run(["resume", "act-1", "--workspace", str(self.root)])

    def test_unknown_activity_and_finished_activity(self) -> None:
        from types import SimpleNamespace

        code, out, _ = self.resume(FakeGraph(state=SimpleNamespace(values={}, next=())))
        self.assertEqual(2, code)
        self.assertIn("not found", out)
        finished = SimpleNamespace(values={"status": "completed"}, next=())
        code, out, _ = self.resume(FakeGraph(state=finished))
        self.assertEqual(0, code)
        self.assertIn("activity status: completed", out)

    def test_missing_workflow_extra_is_reported(self) -> None:
        with patch.dict(sys.modules, {"langgraph.types": None}):
            code, _, err = run(["resume", "act-1", "--workspace", str(self.root)])
        self.assertEqual(2, code)
        self.assertIn("workflow extra", err)


class HostedModelBuilderTests(unittest.TestCase):
    def args(self, **overrides) -> argparse.Namespace:
        values = {"provider": "openai", "model": "m", "effort": None, "model_timeout": 5.0}
        return argparse.Namespace(**{**values, **overrides})

    def test_openai_rejects_effort(self) -> None:
        with self.assertRaisesRegex(SystemExit, "--effort"):
            _build_hosted_model(self.args(effort="high"))

    def test_missing_provider_packages_give_install_hints(self) -> None:
        for provider, module, extra in (
            ("openai", "langchain_openai", "openai"),
            ("anthropic", "langchain_anthropic", "anthropic"),
            ("openrouter", "langchain_openrouter", "openrouter"),
        ):
            with self.subTest(provider), patch.dict(sys.modules, {module: None}):
                with self.assertRaisesRegex(SystemExit, extra):
                    _build_hosted_model(self.args(provider=provider))


class CommandErrorTests(WorkspaceCase):
    def test_pilot_rejects_bad_timeout_and_cost_reports_missing_files(self) -> None:
        for flag in ("nan", "0", "-1"):
            with self.subTest(flag), self.assertRaises(SystemExit), patch("sys.stderr"):
                main(["pilot", "--model", "m", "--out", str(self.root / "o"), "--model-timeout", flag])
        code, _, err = run(
            ["cost", "--trace", str(self.root / "no"), "--run-id", "r", "--prices", str(self.root / "no")]
        )
        self.assertEqual(2, code)
        self.assertIn("Cost report error", err)


if __name__ == "__main__":
    unittest.main()
