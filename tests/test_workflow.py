from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from langgraph.types import Command

from anvil.checkpoints import CheckpointStore
from anvil.cli import main
from anvil.models import MockModel, ModelResponse, ToolCall
from anvil.workflow import open_activity_graph


class ActivityWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name)
        self.target = self.workspace / "app.py"
        self.target.write_text("print('before')\n", encoding="utf-8")
        self.database = self.workspace / ".anvil" / "activities.sqlite"
        self.trace = self.workspace / ".anvil" / "runs" / "activity.jsonl"
        self.activity_id = "activity-test-1"
        self.config = {"configurable": {"thread_id": self.activity_id}}

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _model(self) -> MockModel:
        return MockModel(
            responses=(
                ModelResponse(
                    tool_call=ToolCall(
                        "edit-1",
                        "propose_file_edit",
                        {"path": "app.py", "content": "print('after')\n"},
                    )
                ),
                ModelResponse(content="I staged a review checkpoint."),
            )
        )

    def test_activity_pauses_in_sqlite_and_resumes_after_graph_restart(self) -> None:
        with open_activity_graph(
            database_path=self.database,
            model_factory=lambda _state: self._model(),
        ) as graph:
            paused = graph.invoke(
                {
                    "activity_id": self.activity_id,
                    "workspace": str(self.workspace),
                    "task": "Update app.py",
                    "trace_path": str(self.trace),
                },
                self.config,
                durability="sync",
            )

        self.assertEqual("awaiting_approval", paused["status"])
        self.assertTrue(paused["__interrupt__"])
        self.assertEqual("print('before')\n", self.target.read_text(encoding="utf-8"))
        checkpoint_id = paused["proposal_id"]
        self.assertEqual("pending", CheckpointStore(self.workspace).get(checkpoint_id).status)

        with patch("builtins.input", return_value="yes"):
            exit_code = main(["resume", self.activity_id, "--workspace", str(self.workspace)])

        self.assertEqual(0, exit_code)
        self.assertEqual("applied", CheckpointStore(self.workspace).get(checkpoint_id).status)
        self.assertEqual("print('after')\n", self.target.read_text(encoding="utf-8"))

    def test_rejection_resumes_activity_without_modifying_file(self) -> None:
        with open_activity_graph(
            database_path=self.database,
            model_factory=lambda _state: self._model(),
        ) as graph:
            paused = graph.invoke(
                {
                    "activity_id": self.activity_id,
                    "workspace": str(self.workspace),
                    "task": "Update app.py",
                    "trace_path": str(self.trace),
                },
                self.config,
                durability="sync",
            )
        checkpoint_id = paused["proposal_id"]
        with open_activity_graph(
            database_path=self.database,
            model_factory=lambda _state: self._model(),
        ) as graph:
            resumed = graph.invoke(
                Command(resume={"checkpoint_id": checkpoint_id, "approved": False}),
                self.config,
                durability="sync",
            )

        self.assertEqual("rejected", resumed["status"])
        self.assertEqual("rejected", CheckpointStore(self.workspace).get(checkpoint_id).status)
        self.assertEqual("print('before')\n", self.target.read_text(encoding="utf-8"))

    def test_resume_refuses_to_overwrite_a_file_changed_while_paused(self) -> None:
        with open_activity_graph(
            database_path=self.database,
            model_factory=lambda _state: self._model(),
        ) as graph:
            paused = graph.invoke(
                {
                    "activity_id": self.activity_id,
                    "workspace": str(self.workspace),
                    "task": "Update app.py",
                    "trace_path": str(self.trace),
                },
                self.config,
                durability="sync",
            )
        checkpoint_id = paused["proposal_id"]
        self.target.write_text("print('manual change')\n", encoding="utf-8")

        with patch("builtins.input", return_value="yes"):
            exit_code = main(["resume", self.activity_id, "--workspace", str(self.workspace)])

        self.assertEqual(2, exit_code)
        self.assertEqual("stale", CheckpointStore(self.workspace).get(checkpoint_id).status)
        self.assertEqual("print('manual change')\n", self.target.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
