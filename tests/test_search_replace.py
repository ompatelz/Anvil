from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from anvil.agent import Agent, edit_prompt_for_format
from anvil.checkpoints import CheckpointError, CheckpointStore
from anvil.cli import build_parser, main
from anvil.manifest import tool_schema_fingerprint
from anvil.models import MockModel, ModelResponse, ToolCall
from anvil.tools import SEARCH_REPLACE_TOOL, WorkspaceTools
from anvil.trace import JsonlTrace

# Fingerprints measured on the unmodified base commit (e04efef); existing tool
# presentation must not drift when the new variant is added.
BASE_FILE_EDIT_FINGERPRINT = "7aa97070e6ce0410da6f8d6fef0da913eaaf5c85057287b3ab9799d2f4b91dfc"
BASE_READ_ONLY_FINGERPRINT = "b09e69ada71e50fcd812e098bbc870863fd3389ff8ed32c9883a382a77cbc558"

SECRET_OLD = "PRIVATE_OLD_MARKER"
SECRET_NEW = "PRIVATE_NEW_MARKER"


class SearchReplaceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.target = self.root / "app.py"
        # write_bytes: write_text would translate to CRLF on Windows and change what is tested.
        self.target.write_bytes(b"alpha = 1\nbeta = 2\ngamma = 3\n")
        self.tools = WorkspaceTools(self.root, enable_search_replace=True)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def call(self, **arguments: object):
        return self.tools.execute(SEARCH_REPLACE_TOOL, arguments, run_id="run-1")

    def assert_rejected(self, outcome, *needles: str) -> None:
        self.assertFalse(outcome.ok, outcome.output)
        for needle in needles:
            self.assertNotIn(needle, outcome.output)
        self.assertEqual("alpha = 1\nbeta = 2\ngamma = 3\n", self.target.read_text(encoding="utf-8"))
        self.assertEqual([], self.tools.checkpoints.list())


class ToolExposureTests(unittest.TestCase):
    def test_existing_tool_surfaces_are_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self.assertEqual(
                BASE_READ_ONLY_FINGERPRINT, tool_schema_fingerprint(WorkspaceTools(root).specs)
            )
            self.assertEqual(
                BASE_FILE_EDIT_FINGERPRINT,
                tool_schema_fingerprint(WorkspaceTools(root, enable_edit_proposals=True).specs),
            )

    def test_new_tool_is_separate_opt_in_and_strict(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            names = lambda tools: [spec.name for spec in tools.specs]  # noqa: E731
            self.assertNotIn(SEARCH_REPLACE_TOOL, names(WorkspaceTools(root)))
            self.assertNotIn(
                SEARCH_REPLACE_TOOL, names(WorkspaceTools(root, enable_edit_proposals=True))
            )
            only = WorkspaceTools(root, enable_search_replace=True)
            self.assertEqual(
                ["list_dir", "read_file", "grep", SEARCH_REPLACE_TOOL], names(only)
            )
            both = WorkspaceTools(root, enable_edit_proposals=True, enable_search_replace=True)
            self.assertEqual("propose_file_edit", names(both)[3])
            spec = next(spec for spec in only.specs if spec.name == SEARCH_REPLACE_TOOL)
            self.assertEqual(["path", "old", "new"], spec.parameters["required"])
            self.assertFalse(spec.parameters["additionalProperties"])

    def test_disabled_tools_refuse_to_run_even_if_called_by_name(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "a.txt").write_text("x\n", encoding="utf-8")
            default = WorkspaceTools(root).execute(
                SEARCH_REPLACE_TOOL, {"path": "a.txt", "old": "x", "new": "y"}
            )
            whole_only = WorkspaceTools(root, enable_edit_proposals=True).execute(
                SEARCH_REPLACE_TOOL, {"path": "a.txt", "old": "x", "new": "y"}
            )
            replace_only = WorkspaceTools(root, enable_search_replace=True).execute(
                "propose_file_edit", {"path": "a.txt", "content": "y\n"}
            )
            for outcome in (default, whole_only, replace_only):
                self.assertFalse(outcome.ok)
                self.assertIn("disabled", outcome.output)
            self.assertEqual("x\n", (root / "a.txt").read_text(encoding="utf-8"))
            self.assertFalse((root / ".anvil" / "checkpoints").exists())


class EditPromptTests(unittest.TestCase):
    def test_each_format_names_only_its_available_edit_tool(self) -> None:
        whole_prompt, whole_version = edit_prompt_for_format("whole-file")
        search_prompt, search_version = edit_prompt_for_format("search-replace")

        self.assertIn("propose_file_edit", whole_prompt)
        self.assertNotIn("propose_search_replace", whole_prompt)
        self.assertIn("propose_search_replace", search_prompt)
        self.assertNotIn("propose_file_edit", search_prompt)
        self.assertIn("exactly once", search_prompt)
        self.assertNotEqual(whole_version, search_version)
        with self.assertRaisesRegex(ValueError, "unknown edit format"):
            edit_prompt_for_format("unified-diff")


class StagingTests(SearchReplaceTestCase):
    def test_stages_complete_file_checkpoint_without_writing_workspace(self) -> None:
        outcome = self.call(path="app.py", old="beta = 2", new="beta = 22")

        self.assertTrue(outcome.ok, outcome.output)
        self.assertIn("The workspace file is unchanged", outcome.output)
        self.assertEqual("alpha = 1\nbeta = 2\ngamma = 3\n", self.target.read_text(encoding="utf-8"))
        (checkpoint,) = CheckpointStore(self.root).list()
        self.assertEqual("pending", checkpoint.status)
        self.assertEqual("run-1", checkpoint.run_id)
        self.assertEqual("app.py", checkpoint.path)
        self.assertTrue(checkpoint.base_exists)
        self.assertEqual(b"alpha = 1\nbeta = 22\ngamma = 3\n", checkpoint.proposed_content)
        diff = CheckpointStore(self.root).diff(checkpoint.checkpoint_id)
        self.assertIn("-beta = 2", diff)
        self.assertIn("+beta = 22", diff)

    def test_multiline_replacement_and_deletion_are_supported(self) -> None:
        self.assertTrue(self.call(path="app.py", old="beta = 2\ngamma", new="gamma").ok)
        (checkpoint,) = self.tools.checkpoints.list()
        self.assertEqual(b"alpha = 1\ngamma = 3\n", checkpoint.proposed_content)

    def test_crlf_file_keeps_crlf_and_model_lf_text_matches(self) -> None:
        self.target.write_bytes(b"alpha = 1\r\nbeta = 2\r\n")
        self.assertTrue(self.call(path="app.py", old="alpha = 1\nbeta", new="alpha = 9\nbeta").ok)
        (checkpoint,) = self.tools.checkpoints.list()
        self.assertEqual(b"alpha = 9\r\nbeta = 2\r\n", checkpoint.proposed_content)

    def test_mixed_line_endings_are_refused_rather_than_normalized(self) -> None:
        self.target.write_bytes(b"alpha = 1\r\nbeta = 2\ngamma = 3\n")
        self.assertFalse(self.call(path="app.py", old="beta = 2", new="beta = 5").ok)
        self.target.write_bytes(b"alpha = 1\rbeta = 2\r")
        self.assertFalse(self.call(path="app.py", old="beta = 2", new="beta = 5").ok)
        self.assertEqual([], self.tools.checkpoints.list())

    def test_full_review_apply_and_undo_lifecycle(self) -> None:
        self.call(path="app.py", old="gamma = 3", new="gamma = 33")
        store = CheckpointStore(self.root)
        (checkpoint,) = store.list()

        with self.assertRaisesRegex(CheckpointError, "explicit approval"):
            store.approve_and_apply(checkpoint.checkpoint_id, confirmed=False)
        self.assertEqual("alpha = 1\nbeta = 2\ngamma = 3\n", self.target.read_text(encoding="utf-8"))
        store.approve_and_apply(checkpoint.checkpoint_id, confirmed=True)
        self.assertEqual("alpha = 1\nbeta = 2\ngamma = 33\n", self.target.read_text(encoding="utf-8"))
        store.undo(checkpoint.checkpoint_id)
        self.assertEqual("alpha = 1\nbeta = 2\ngamma = 3\n", self.target.read_text(encoding="utf-8"))

    def test_stale_file_is_never_overwritten_after_staging(self) -> None:
        self.call(path="app.py", old="gamma = 3", new="gamma = 33")
        store = CheckpointStore(self.root)
        (checkpoint,) = store.list()
        self.target.write_text("human edit\n", encoding="utf-8")

        with self.assertRaisesRegex(CheckpointError, "changed after checkpoint"):
            store.approve_and_apply(checkpoint.checkpoint_id, confirmed=True)
        self.assertEqual("human edit\n", self.target.read_text(encoding="utf-8"))
        self.assertEqual("stale", store.get(checkpoint.checkpoint_id).status)

    def test_proposal_limit_is_shared_with_whole_file_tool(self) -> None:
        tools = WorkspaceTools(self.root, enable_edit_proposals=True, enable_search_replace=True)
        first = tools.execute(
            SEARCH_REPLACE_TOOL, {"path": "app.py", "old": "alpha", "new": "ALPHA"}, run_id="r"
        )
        second = tools.execute(
            "propose_file_edit", {"path": "app.py", "content": "x\n"}, run_id="r"
        )
        third = tools.execute(
            SEARCH_REPLACE_TOOL, {"path": "app.py", "old": "beta", "new": "BETA"}, run_id="r"
        )
        self.assertTrue(first.ok)
        self.assertFalse(second.ok)
        self.assertFalse(third.ok)
        self.assertIn("already has an edit proposal", third.output)
        self.assertEqual(1, len(tools.checkpoints.list()))


class RejectionTests(SearchReplaceTestCase):
    def test_zero_matches_rejected(self) -> None:
        self.assert_rejected(self.call(path="app.py", old="missing", new="x"))

    def test_multiple_matches_rejected(self) -> None:
        self.target.write_text("x = 1\nx = 1\n", encoding="utf-8")
        outcome = self.call(path="app.py", old="x = 1", new="x = 2")
        self.assertFalse(outcome.ok)
        self.assertIn("more than once", outcome.output)
        self.assertEqual([], self.tools.checkpoints.list())

    def test_overlapping_matches_count_as_multiple(self) -> None:
        self.target.write_text("aaa\n", encoding="utf-8")
        outcome = self.call(path="app.py", old="aa", new="b")
        self.assertFalse(outcome.ok)
        self.assertIn("more than once", outcome.output)

    def test_empty_old_and_noop_rejected(self) -> None:
        self.assert_rejected(self.call(path="app.py", old="", new="x"))
        self.assert_rejected(self.call(path="app.py", old="beta = 2", new="beta = 2"))
        # Line-ending-only differences normalize to a no-op too.
        self.assert_rejected(self.call(path="app.py", old="beta = 2\n", new="beta = 2\r\n"))

    def test_malformed_arguments_rejected(self) -> None:
        cases = [
            {"path": "app.py", "old": "alpha"},
            {"path": "app.py", "new": "x"},
            {"old": "alpha", "new": "x"},
            {"path": "app.py", "old": "alpha", "new": "x", "content": SECRET_NEW},
            {"path": "app.py", "old": "alpha", "new": "x", SECRET_NEW: "y"},
            {"path": "app.py", "old": 1, "new": "x"},
            {"path": "app.py", "old": "alpha", "new": None},
            {"path": ["app.py"], "old": "alpha", "new": "x"},
            {},
        ]
        for arguments in cases:
            with self.subTest(arguments=arguments):
                self.assert_rejected(self.call(**arguments), SECRET_NEW)
        outcome = self.tools.execute(SEARCH_REPLACE_TOOL, ["not", "an", "object"])  # type: ignore[arg-type]
        self.assertFalse(outcome.ok)

    def test_paths_outside_policy_rejected(self) -> None:
        (self.root / ".env").write_text("TOKEN=old\n", encoding="utf-8")
        (self.root / "my_secret.txt").write_text("TOKEN=old\n", encoding="utf-8")
        (self.root / ".git").mkdir()
        (self.root / ".git" / "config").write_text("TOKEN=old\n", encoding="utf-8")
        (self.root / "sub").mkdir()
        outside = self.root.parent / f"{self.root.name}-outside.txt"
        outside.write_text("TOKEN=old\n", encoding="utf-8")
        self.addCleanup(outside.unlink)
        paths = [
            ".env",
            "my_secret.txt",
            ".git/config",
            "../" + outside.name,
            str(outside),
            "sub/../../" + outside.name,
            "./app.py",
            "missing.py",
            "sub",
            "",
        ]
        for path in paths:
            with self.subTest(path=path):
                outcome = self.call(path=path, old="TOKEN=old", new="TOKEN=new")
                self.assertFalse(outcome.ok)
        self.assertEqual("TOKEN=old\n", (self.root / ".env").read_text(encoding="utf-8"))
        self.assertEqual("TOKEN=old\n", outside.read_text(encoding="utf-8"))
        self.assertEqual([], self.tools.checkpoints.list())

    def test_symlinked_file_and_directory_rejected(self) -> None:
        real_dir = self.root / "real"
        real_dir.mkdir()
        (real_dir / "inner.py").write_text("v = 1\n", encoding="utf-8")
        try:
            os.symlink(self.target, self.root / "link.py")
            os.symlink(real_dir, self.root / "linkdir", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available in this environment")
        self.assertFalse(self.call(path="link.py", old="alpha", new="x").ok)
        self.assertFalse(self.call(path="linkdir/inner.py", old="v = 1", new="v = 2").ok)
        self.assertEqual("v = 1\n", (real_dir / "inner.py").read_text(encoding="utf-8"))
        self.assertEqual([], self.tools.checkpoints.list())

    def test_non_utf8_and_oversized_files_rejected(self) -> None:
        (self.root / "bin.dat").write_bytes(b"\xff\xfe\x00 token \xff")
        self.assertFalse(self.call(path="bin.dat", old="token", new="x").ok)
        (self.root / "big.txt").write_text("needle\n" + "x" * 256_000, encoding="utf-8")
        outcome = self.call(path="big.txt", old="needle", new="pin")
        self.assertFalse(outcome.ok)
        self.assertIn("256 KB", outcome.output)
        self.assertEqual([], self.tools.checkpoints.list())

    def test_replacement_that_grows_file_past_limit_rejected(self) -> None:
        (self.root / "edge.txt").write_text("a" + "x" * 255_990, encoding="utf-8")
        outcome = self.call(path="edge.txt", old="a", new="y" * 100)
        self.assertFalse(outcome.ok)
        self.assertIn("256 KB", outcome.output)
        self.assertEqual([], self.tools.checkpoints.list())

    def test_rejection_messages_never_echo_old_or_new_text(self) -> None:
        self.target.write_text(f"{SECRET_OLD}\n{SECRET_OLD}\n", encoding="utf-8")
        for arguments in (
            {"path": "app.py", "old": SECRET_OLD, "new": SECRET_NEW},  # multiple
            {"path": "app.py", "old": SECRET_NEW, "new": SECRET_OLD},  # zero
            {"path": "app.py", "old": SECRET_NEW, "new": SECRET_NEW},  # no-op
            {"path": ".env", "old": SECRET_OLD, "new": SECRET_NEW},  # sensitive
        ):
            with self.subTest(arguments=arguments):
                outcome = self.call(**arguments)
                self.assertFalse(outcome.ok)
                self.assertNotIn(SECRET_OLD, outcome.output)
                self.assertNotIn(SECRET_NEW, outcome.output)


class TraceRedactionTests(SearchReplaceTestCase):
    def run_agent(self, *calls: ToolCall) -> str:
        trace_path = self.root / "trace.jsonl"
        responses = tuple(ModelResponse(tool_call=call) for call in calls) + (
            ModelResponse(content="done"),
        )
        agent = Agent(model=MockModel(responses=responses), tools=self.tools, trace=JsonlTrace(trace_path))
        asyncio.run(agent.run("Update app.py"))
        return trace_path.read_text(encoding="utf-8")

    def test_raw_old_and_new_text_never_reach_the_trace(self) -> None:
        self.target.write_text(f"keep\n{SECRET_OLD}\n", encoding="utf-8")
        trace_text = self.run_agent(
            ToolCall(
                "sr-1",
                SEARCH_REPLACE_TOOL,
                {"path": "app.py", "old": SECRET_OLD, "new": SECRET_NEW},
            )
        )

        self.assertNotIn(SECRET_OLD, trace_text)
        self.assertNotIn(SECRET_NEW, trace_text)
        events = [json.loads(line) for line in trace_text.splitlines()]
        calls = [event for event in events if event["type"] == "tool_call"]
        arguments = calls[0]["data"]["arguments"]
        self.assertEqual("app.py", arguments["path"])
        self.assertEqual(len(SECRET_OLD), arguments["old_bytes"])
        self.assertEqual(len(SECRET_NEW), arguments["new_bytes"])
        self.assertEqual(64, len(arguments["old_sha256"]))
        self.assertTrue(arguments["content_redacted"])
        # The subsequent model_request replays the assistant tool call; it is redacted too.
        self.assertTrue(any(event["type"] == "model_request" for event in events))
        self.assertEqual("pending", self.tools.checkpoints.list()[0].status)
        self.assertEqual(f"keep\n{SECRET_OLD}\n", self.target.read_text(encoding="utf-8"))

    def test_malformed_calls_are_redacted_too(self) -> None:
        trace_text = self.run_agent(
            ToolCall(
                "sr-bad",
                SEARCH_REPLACE_TOOL,
                {
                    "path": "app.py",
                    "old": {"nested": SECRET_OLD},
                    "new": [SECRET_NEW],
                    "content": SECRET_NEW,
                    SECRET_OLD: SECRET_NEW,
                },
            )
        )
        self.assertNotIn(SECRET_OLD, trace_text)
        self.assertNotIn(SECRET_NEW, trace_text)
        events = [json.loads(line) for line in trace_text.splitlines()]
        arguments = next(e for e in events if e["type"] == "tool_call")["data"]["arguments"]
        self.assertEqual("dict", arguments["old_type"])
        self.assertEqual("list", arguments["new_type"])
        self.assertEqual(2, arguments["unexpected_argument_count"])
        result = next(e for e in events if e["type"] == "tool_result")
        self.assertFalse(result["data"]["ok"])

    def test_whole_file_tool_redaction_is_unchanged(self) -> None:
        tools = WorkspaceTools(self.root, enable_edit_proposals=True)
        trace_path = self.root / "trace2.jsonl"
        model = MockModel(
            responses=(
                ModelResponse(
                    tool_call=ToolCall(
                        "w-1", "propose_file_edit", {"path": "app.py", "content": SECRET_NEW}
                    )
                ),
                ModelResponse(content="done"),
            )
        )
        asyncio.run(Agent(model=model, tools=tools, trace=JsonlTrace(trace_path)).run("t"))
        trace_text = trace_path.read_text(encoding="utf-8")
        self.assertNotIn(SECRET_NEW, trace_text)
        self.assertIn('"content_redacted": true', trace_text)
        self.assertIn('"content_sha256"', trace_text)

    def test_malformed_whole_file_arguments_do_not_leak_into_trace(self) -> None:
        tools = WorkspaceTools(self.root, enable_edit_proposals=True)
        trace_path = self.root / "malformed.jsonl"
        model = MockModel(
            responses=(
                ModelResponse(tool_calls=(
                    ToolCall("w-1", "propose_file_edit", {
                        "path": "app.py", "content": {"nested": SECRET_NEW},
                    }),
                    ToolCall("w-2", "propose_file_edit", {
                        "path": "app.py", "content": SECRET_NEW, SECRET_OLD: SECRET_NEW,
                    }),
                )),
                ModelResponse(content="done"),
            )
        )
        asyncio.run(Agent(model=model, tools=tools, trace=JsonlTrace(trace_path)).run("t"))
        trace_text = trace_path.read_text(encoding="utf-8")
        self.assertNotIn(SECRET_NEW, trace_text)
        self.assertNotIn(SECRET_OLD, trace_text)
        events = [json.loads(line) for line in trace_text.splitlines()]
        outcomes = [event["data"]["ok"] for event in events if event["type"] == "tool_result"]
        self.assertEqual([False, False], outcomes)


class CliAndActivityTests(unittest.TestCase):
    def test_edit_format_flag_defaults_to_whole_file_and_validates(self) -> None:
        parser = build_parser()
        self.assertEqual("whole-file", parser.parse_args([]).edit_format)
        self.assertEqual(
            "search-replace", parser.parse_args(["--edit-format", "search-replace"]).edit_format
        )
        with self.assertRaises(SystemExit), patch("sys.stderr"):
            parser.parse_args(["--edit-format", "unified-diff"])

    def test_search_replace_activity_pauses_then_applies_after_explicit_yes(self) -> None:
        try:
            from anvil.workflow import open_activity_graph
        except ImportError:  # pragma: no cover
            self.skipTest("workflow extra not installed")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            target = root / "app.py"
            target.write_text("print('before')\n", encoding="utf-8")
            model = MockModel(
                responses=(
                    ModelResponse(
                        tool_call=ToolCall(
                            "sr-1",
                            SEARCH_REPLACE_TOOL,
                            {"path": "app.py", "old": "before", "new": "after"},
                        )
                    ),
                    ModelResponse(content="staged"),
                )
            )
            config = {"configurable": {"thread_id": "act-sr"}}
            try:
                with open_activity_graph(
                    database_path=root / ".anvil" / "activities.sqlite",
                    model_factory=lambda _state: model,
                ) as graph:
                    paused = graph.invoke(
                        {
                            "activity_id": "act-sr",
                            "workspace": str(root),
                            "task": "Change before to after",
                            "trace_path": str(root / ".anvil" / "runs" / "t.jsonl"),
                            "edit_format": "search-replace",
                        },
                        config,
                        durability="sync",
                    )
            except RuntimeError as exc:  # pragma: no cover
                self.skipTest(str(exc))

            self.assertEqual("awaiting_approval", paused["status"])
            self.assertIn(SEARCH_REPLACE_TOOL, model.calls[0][0].content)
            self.assertNotIn("propose_file_edit", model.calls[0][0].content)
            self.assertEqual("print('before')\n", target.read_text(encoding="utf-8"))
            with patch("builtins.input", return_value="yes"):
                self.assertEqual(0, main(["resume", "act-sr", "--workspace", str(root)]))
            self.assertEqual("print('after')\n", target.read_text(encoding="utf-8"))
            trace_text = (root / ".anvil" / "runs" / "t.jsonl").read_text(encoding="utf-8")
            self.assertNotIn('"new": "after"', trace_text)
            self.assertIn(SEARCH_REPLACE_TOOL, trace_text)
            manifest = json.loads(trace_text.splitlines()[0])["data"]
            self.assertEqual("anvil-edit-search-replace-v1", manifest["prompt"]["version"])

    def test_unknown_edit_format_in_activity_state_is_refused(self) -> None:
        try:
            from anvil.workflow import open_activity_graph
        except ImportError:  # pragma: no cover
            self.skipTest("workflow extra not installed")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "app.py").write_text("x\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unknown edit format"):
                with open_activity_graph(
                    database_path=root / ".anvil" / "activities.sqlite",
                    model_factory=lambda _state: MockModel(responses=(ModelResponse(content="x"),)),
                ) as graph:
                    graph.invoke(
                        {
                            "activity_id": "act-bad",
                            "workspace": str(root),
                            "task": "t",
                            "trace_path": str(root / "t.jsonl"),
                            "edit_format": "rm-rf",
                        },
                        {"configurable": {"thread_id": "act-bad"}},
                        durability="sync",
                    )


if __name__ == "__main__":
    unittest.main()
