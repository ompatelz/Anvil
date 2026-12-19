from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from anvil.agent import Agent
from anvil.checkpoints import CheckpointError, CheckpointStore
from anvil.cli import main
from anvil.models import MockModel, ModelResponse, ToolCall
from anvil.tools import WorkspaceTools
from anvil.trace import JsonlTrace


class CheckpointStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.target = self.root / "app.py"
        self.target.write_text("print('before')\n", encoding="utf-8")
        self.store = CheckpointStore(self.root)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_diff_marks_a_missing_final_newline(self) -> None:
        self.target.write_bytes(b"one\ntwo")
        checkpoint = self.store.stage("app.py", "one\ntwo\n")

        self.assertEqual(
            "--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,2 @@\n one\n-two\n"
            "\\ No newline at end of file\n+two\n",
            self.store.diff(checkpoint.checkpoint_id),
        )

    def test_failed_save_leaves_no_temp_file(self) -> None:
        with patch("anvil.checkpoints.json.dump", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.store.stage("app.py", "print('after')\n")

        self.assertEqual([], list((self.root / ".anvil" / "checkpoints").iterdir()))

    def test_staging_persists_diff_without_changing_workspace(self) -> None:
        checkpoint = self.store.stage("app.py", "print('after')\n", run_id="run-1")

        self.assertEqual("print('before')\n", self.target.read_text(encoding="utf-8"))
        restarted_store = CheckpointStore(self.root)
        self.assertEqual("pending", restarted_store.get(checkpoint.checkpoint_id).status)
        self.assertEqual("run-1", checkpoint.run_id)
        diff = restarted_store.diff(checkpoint.checkpoint_id)
        self.assertIn("-print('before')", diff)
        self.assertIn("+print('after')", diff)
        self.assertIn("\n+print('after')", diff)

    def test_stage_preserves_existing_windows_line_endings(self) -> None:
        self.target.write_bytes(b"print('before')\r\n")
        checkpoint = self.store.stage("app.py", "print('after')\n")

        self.assertEqual(b"print('after')\r\n", checkpoint.proposed_content)
        self.assertIn("+print('after')", self.store.diff(checkpoint.checkpoint_id))

    def test_new_file_is_only_created_after_approval_and_undo_removes_it(self) -> None:
        new_file = self.root / "pkg" / "new_module.py"
        (self.root / "pkg").mkdir()

        checkpoint = self.store.stage("pkg/new_module.py", "value = 42\n")

        self.assertFalse(new_file.exists())
        self.assertFalse(checkpoint.base_exists)
        self.assertIn("--- /dev/null", self.store.diff(checkpoint.checkpoint_id))
        with self.assertRaisesRegex(CheckpointError, "explicit approval"):
            self.store.approve_and_apply(checkpoint.checkpoint_id, confirmed=False)
        self.assertFalse(new_file.exists())

        applied = self.store.approve_and_apply(checkpoint.checkpoint_id, confirmed=True)
        self.assertEqual("applied", applied.status)
        self.assertEqual("value = 42\n", new_file.read_text(encoding="utf-8"))

        undone = self.store.undo(checkpoint.checkpoint_id)
        self.assertEqual("undone", undone.status)
        self.assertFalse(new_file.exists())

    def test_new_file_rejects_target_created_while_waiting_for_approval(self) -> None:
        new_file = self.root / "new_module.py"
        checkpoint = self.store.stage("new_module.py", "value = 42\n")
        new_file.write_text("human content\n", encoding="utf-8")

        with self.assertRaisesRegex(CheckpointError, "existence changed"):
            self.store.approve_and_apply(checkpoint.checkpoint_id, confirmed=True)
        self.assertEqual("human content\n", new_file.read_text(encoding="utf-8"))
        self.assertEqual("stale", self.store.get(checkpoint.checkpoint_id).status)

    def test_apply_requires_explicit_approval_and_undo_restores_original(self) -> None:
        checkpoint = self.store.stage("app.py", "print('after')\n")

        with self.assertRaisesRegex(CheckpointError, "explicit approval"):
            self.store.approve_and_apply(checkpoint.checkpoint_id, confirmed=False)
        self.assertEqual("print('before')\n", self.target.read_text(encoding="utf-8"))

        applied = self.store.approve_and_apply(checkpoint.checkpoint_id, confirmed=True)
        self.assertEqual("applied", applied.status)
        self.assertEqual(
            ["pending", "approved", "applied"],
            [status for status, _ in applied.history],
        )
        self.assertEqual("print('after')\n", self.target.read_text(encoding="utf-8"))
        undone = self.store.undo(checkpoint.checkpoint_id)
        self.assertEqual("undone", undone.status)
        self.assertEqual("undone", undone.history[-1][0])
        self.assertEqual("print('before')\n", self.target.read_text(encoding="utf-8"))

    def test_stale_file_is_never_overwritten(self) -> None:
        checkpoint = self.store.stage("app.py", "print('proposal')\n")
        self.target.write_text("print('human edit')\n", encoding="utf-8")

        with self.assertRaisesRegex(CheckpointError, "changed after checkpoint"):
            self.store.approve_and_apply(checkpoint.checkpoint_id, confirmed=True)
        self.assertEqual("print('human edit')\n", self.target.read_text(encoding="utf-8"))
        self.assertEqual("stale", self.store.get(checkpoint.checkpoint_id).status)

    def test_reject_and_guard_sensitive_or_internal_paths(self) -> None:
        checkpoint = self.store.stage("app.py", "print('proposal')\n")
        self.store.reject(checkpoint.checkpoint_id)
        self.assertEqual("rejected", self.store.get(checkpoint.checkpoint_id).status)

        with self.assertRaisesRegex(CheckpointError, "likely secret"):
            self.store.stage(".env", "API_KEY=x")
        with self.assertRaisesRegex(CheckpointError, "metadata"):
            self.store.stage(".anvil/state.json", "{}")
        read_private = WorkspaceTools(self.root).execute(
            "read_file", {"path": f".anvil/checkpoints/{checkpoint.checkpoint_id}.json"}
        )
        self.assertFalse(read_private.ok)
        self.assertIn("private run and checkpoint data", read_private.output)

    def test_checkpoint_cli_shows_diff_and_requires_yes_confirmation(self) -> None:
        checkpoint = self.store.stage("app.py", "print('proposal')\n")
        with patch("builtins.input", return_value="n"):
            result = main([
                "checkpoint", "approve", checkpoint.checkpoint_id,
                "--workspace", str(self.root),
            ])
        self.assertEqual(1, result)
        self.assertEqual("pending", self.store.get(checkpoint.checkpoint_id).status)
        self.assertEqual("print('before')\n", self.target.read_text(encoding="utf-8"))

    def test_checkpoint_cli_applies_only_after_yes_confirmation(self) -> None:
        checkpoint = self.store.stage("app.py", "print('approved')\n")
        with patch("builtins.input", return_value="yes"):
            result = main([
                "checkpoint", "approve", checkpoint.checkpoint_id,
                "--workspace", str(self.root),
            ])
        self.assertEqual(0, result)
        self.assertEqual("applied", self.store.get(checkpoint.checkpoint_id).status)
        self.assertEqual("print('approved')\n", self.target.read_text(encoding="utf-8"))

    def test_edit_tool_only_stages_proposal_when_enabled(self) -> None:
        tools = WorkspaceTools(self.root, enable_edit_proposals=True)
        outcome = tools.execute(
            "propose_file_edit",
            {"path": "app.py", "content": "print('proposal')\n"},
            run_id="run-2",
        )

        self.assertTrue(outcome.ok)
        self.assertIn("The workspace file is unchanged", outcome.output)
        self.assertEqual("print('before')\n", self.target.read_text(encoding="utf-8"))
        self.assertEqual(1, len(tools.checkpoints.list()))

    def test_activity_can_stage_only_one_proposal(self) -> None:
        tools = WorkspaceTools(self.root, enable_edit_proposals=True)
        first = tools.execute(
            "propose_file_edit",
            {"path": "app.py", "content": "print('first')\n"},
            run_id="single-proposal-run",
        )
        second = tools.execute(
            "propose_file_edit",
            {"path": "app.py", "content": "print('second')\n"},
            run_id="single-proposal-run",
        )

        self.assertTrue(first.ok)
        self.assertFalse(second.ok)
        self.assertIn("already has an edit proposal", second.output)
        self.assertEqual(1, len(tools.checkpoints.list()))

    def test_proposal_content_is_redacted_from_trace(self) -> None:
        trace_path = self.root / "trace.jsonl"
        proposed = "print('private proposed content')\n"
        model = MockModel(
            responses=(
                ModelResponse(
                    tool_call=ToolCall(
                        "proposal-1",
                        "propose_file_edit",
                        {"path": "app.py", "content": proposed},
                    )
                ),
                ModelResponse(content="I created a review checkpoint; it is not applied."),
            )
        )
        tools = WorkspaceTools(self.root, enable_edit_proposals=True)
        agent = Agent(
            model=model,
            tools=tools,
            trace=JsonlTrace(trace_path),
        )

        asyncio.run(agent.run("Update app.py"))
        trace_text = trace_path.read_text(encoding="utf-8")
        events = [json.loads(line) for line in trace_text.splitlines()]
        proposal_events = [event for event in events if event["type"] in {"tool_call", "model_request"}]
        self.assertTrue(proposal_events)
        self.assertEqual("print('before')\n", self.target.read_text(encoding="utf-8"))
        self.assertEqual("pending", tools.checkpoints.list()[0].status)
        self.assertNotIn("private proposed content", trace_text)
        self.assertIn('"content_redacted": true', trace_text)


if __name__ == "__main__":
    unittest.main()
