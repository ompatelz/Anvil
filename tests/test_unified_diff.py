from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from anvil.agent import Agent, edit_prompt_for_format
from anvil.checkpoints import CheckpointError, CheckpointStore
from anvil.cli import build_parser
from anvil.manifest import tool_schema_fingerprint
from anvil.models import MockModel, ModelResponse, ToolCall
from anvil.tools import UNIFIED_DIFF_TOOL, WorkspaceTools
from anvil.trace import JsonlTrace
from anvil.unified_diff import MAX_DIFF_BYTES, MAX_HUNKS, apply_unified_diff

SRC = "def add(a, b):\n    return a - b\n\n\ndef neg(a):\n    return a\n"
FIX = "@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a - b\n+    return a + b\n"
SECRET = "PRIVATE_PATCH_MARKER"


class ApplyTests(unittest.TestCase):
    def test_basic_multi_hunk_and_insert_delete(self) -> None:
        diff = FIX + "@@ -6,1 +6,2 @@\n+    # negate\n     return a\n"
        self.assertEqual(
            "def add(a, b):\n    return a + b\n\n\ndef neg(a):\n    # negate\n    return a\n",
            apply_unified_diff(SRC, diff),
        )
        # empty old range inserts after the named line; pure deletion
        self.assertEqual("x\nnew\ny\n", apply_unified_diff("x\ny\n", "@@ -1,0 +2,1 @@\n+new\n"))
        self.assertEqual("x\n", apply_unified_diff("x\ny\n", "@@ -2 +1,0 @@\n-y\n"))

    def test_new_start_must_match_result_position(self) -> None:
        # nonempty new ranges
        for new in ("+2,2", "+0,2", "+3,2"):
            with self.subTest(new), self.assertRaises(ValueError):
                apply_unified_diff(SRC, FIX.replace("+1,2", new))
        # empty new ranges name the line before the gap
        with self.assertRaises(ValueError):
            apply_unified_diff("x\ny\n", "@@ -2 +2,0 @@\n-y\n")
        self.assertEqual("x\n", apply_unified_diff("x\ny\n", "@@ -2 +1,0 @@\n-y\n"))
        self.assertEqual("y\n", apply_unified_diff("x\ny\n", "@@ -1 +0,0 @@\n-x\n"))
        # an earlier hunk that grows the file shifts later new coordinates
        text = "a\nb\nc\nd\n"
        grow = "@@ -1,1 +1,2 @@\n a\n+a2\n"
        self.assertEqual("a\na2\nb\nc\nD\n", apply_unified_diff(text, grow + "@@ -4,1 +5,1 @@\n-d\n+D\n"))
        with self.assertRaises(ValueError):  # old-side coordinate reused on the new side
            apply_unified_diff(text, grow + "@@ -4,1 +4,1 @@\n-d\n+D\n")

    def test_final_newline_state_is_preserved(self) -> None:
        self.assertEqual("a\nB", apply_unified_diff("a\nb", "@@ -2 +2 @@\n-b\n+B"))

    def test_inserting_into_an_empty_file_ends_with_a_newline(self) -> None:
        self.assertEqual("a\nb\n", apply_unified_diff("", "@@ -0,0 +1,2 @@\n+a\n+b"))

    def test_strict_rejections(self) -> None:
        bad = {
            "fuzz/offset": "@@ -2,2 +2,2 @@\n def add(a, b):\n-    return a - b\n+    return a + b\n",
            "wrong context": "@@ -1,2 +1,2 @@\n def sub(a, b):\n-    return a - b\n+    return a + b\n",
            "count mismatch": "@@ -1,2 +1,3 @@\n def add(a, b):\n-    return a - b\n+    return a + b\n",
            "no header": " def add(a, b):\n",
            "file headers": "--- a/app.py\n+++ b/app.py\n" + FIX,
            "blank line without prefix": "@@ -1,1 +1,1 @@\n def add(a, b):\n\n",
            "bad prefix": "@@ -1,1 +1,1 @@\n\\ No newline\n",
            "past end": "@@ -99,1 +99,1 @@\n-x\n+y\n",
            "out of order": "@@ -5,1 +5,1 @@\n def neg(a):\n" + "@@ -1,1 +1,1 @@\n def add(a, b):\n",
            "overlap": FIX + "@@ -2,1 +2,1 @@\n     return a - b\n",
            "stray CR": FIX.replace("\n", "\r\n", 1) + "\r",
            "empty": " \n",
            "huge": "@@ -1,1 +1,1 @@\n" + " x" * MAX_DIFF_BYTES,
            "too many hunks": "".join(f"@@ -1,0 +{i},1 @@\n+z\n" for i in range(MAX_HUNKS + 1)),
        }
        for name, diff in bad.items():
            with self.subTest(name), self.assertRaises(ValueError):
                apply_unified_diff(SRC, diff)

    def test_errors_never_echo_diff_or_file_text(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            apply_unified_diff(SRC, f"@@ -1,1 +1,1 @@\n-{SECRET}\n+{SECRET}2\n")
        self.assertNotIn(SECRET, str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            apply_unified_diff(SRC, f"{SECRET}\n")
        self.assertNotIn(SECRET, str(ctx.exception))


class UnifiedDiffCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.target = self.root / "app.py"
        self.target.write_bytes(SRC.encode())
        self.tools = WorkspaceTools(self.root, enable_unified_diff=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def call(self, **arguments: object):
        return self.tools.execute(UNIFIED_DIFF_TOOL, arguments, run_id="r1")


class ToolTests(UnifiedDiffCase):
    def test_exposure_is_opt_in_and_exclusive(self) -> None:
        names = [s.name for s in self.tools.specs]
        self.assertEqual(["list_dir", "read_file", "grep", UNIFIED_DIFF_TOOL], names)
        self.assertNotEqual(
            tool_schema_fingerprint(self.tools.specs),
            tool_schema_fingerprint(WorkspaceTools(self.root, enable_search_replace=True).specs),
        )
        off = WorkspaceTools(self.root).execute(UNIFIED_DIFF_TOOL, {"path": "app.py", "diff": FIX})
        self.assertFalse(off.ok)

    def test_stage_approve_undo_and_workspace_untouched_until_approval(self) -> None:
        out = self.call(path="app.py", diff=FIX)
        self.assertTrue(out.ok, out.output)
        self.assertEqual(SRC, self.target.read_text())
        store: CheckpointStore = self.tools.checkpoints
        cp = store.list()[0]
        self.assertIn("+    return a + b", store.diff(cp.checkpoint_id))
        store.approve_and_apply(cp.checkpoint_id, confirmed=True)
        self.assertIn("a + b", self.target.read_text())
        store.undo(cp.checkpoint_id)
        self.assertEqual(SRC, self.target.read_text())

    def test_stale_file_is_not_overwritten(self) -> None:
        self.assertTrue(self.call(path="app.py", diff=FIX).ok)
        self.target.write_bytes(b"changed\n")
        with self.assertRaises(CheckpointError):
            self.tools.checkpoints.approve_and_apply(
                self.tools.checkpoints.list()[0].checkpoint_id, confirmed=True
            )
        self.assertEqual("changed\n", self.target.read_text())

    def test_crlf_preserved_and_mixed_refused(self) -> None:
        self.target.write_bytes(SRC.replace("\n", "\r\n").encode())
        self.assertTrue(self.call(path="app.py", diff=FIX).ok)
        self.assertNotIn(b"\r\n\n", self.tools.checkpoints.list()[0].proposed_content)
        self.assertEqual(
            SRC.replace("a - b", "a + b").replace("\n", "\r\n").encode(),
            self.tools.checkpoints.list()[0].proposed_content,
        )
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        (Path(other.name) / "m.py").write_bytes(b"a\r\nb\nc\n")
        tools = WorkspaceTools(Path(other.name), enable_unified_diff=True)
        self.assertFalse(tools.execute(UNIFIED_DIFF_TOOL, {"path": "m.py", "diff": "@@ -1 +1 @@\n-a\n+z"}).ok)

    def test_one_proposal_per_run_and_noop_and_bad_args(self) -> None:
        self.assertTrue(self.call(path="app.py", diff=FIX).ok)
        self.assertFalse(self.call(path="app.py", diff=FIX).ok)
        t2 = WorkspaceTools(self.root, enable_unified_diff=True)
        for args in (
            {"path": "app.py"},
            {"path": "app.py", "diff": 3},
            {"path": 1, "diff": FIX},
            {"path": "app.py", "diff": FIX, "extra": 1},
            {"path": "app.py", "diff": "@@ -1,1 +1,1 @@\n def add(a, b):\n"},  # no-op
            {"path": "../x.py", "diff": FIX},
            {"path": ".env", "diff": FIX},
            {"path": "new.py", "diff": FIX},
        ):
            with self.subTest(args):
                self.assertFalse(t2.execute(UNIFIED_DIFF_TOOL, args, run_id="r2").ok)
        self.assertEqual(1, len(self.tools.checkpoints.list()))


class BoundedReadTests(UnifiedDiffCase):
    def test_oversize_base_refused_for_every_staging_path_and_read_is_bounded(self) -> None:
        from unittest.mock import patch

        limit = 256_000
        self.target.write_bytes(b"x" * (limit + 1))
        self.assertFalse(self.call(path="app.py", diff="@@ -1 +1 @@\n-x\n+y").ok)
        store = self.tools.checkpoints
        with self.assertRaises(CheckpointError):
            store.stage("app.py", "y\n")
        with self.assertRaises(CheckpointError):
            store.stage_replacement("app.py", "x", "y")
        sizes: list[int] = []
        real = Path.open

        def spy(path, mode="r", *a, **k):
            stream = real(path, mode, *a, **k)
            if path.name == "app.py" and "b" in mode:
                inner = stream.read
                stream.read = lambda n=-1: (sizes.append(n), inner(n))[1]  # type: ignore[method-assign]
            return stream

        with patch.object(Path, "open", spy), self.assertRaises(CheckpointError):
            store.stage("app.py", "y\n")
        self.assertEqual([limit + 1], sizes)
        self.target.write_bytes(b"x" * limit)  # exactly at the limit is still readable
        self.assertEqual(limit, len(store._read_bounded(self.target)))


class RedactionTests(UnifiedDiffCase):
    def run_agent(self, *calls: ToolCall) -> list[dict]:
        trace = self.root / "t.jsonl"
        responses = tuple(ModelResponse(tool_call=c) for c in calls) + (ModelResponse(content="ok"),)
        asyncio.run(Agent(model=MockModel(responses), tools=self.tools, trace=JsonlTrace(trace)).run("t"))
        text = trace.read_text(encoding="utf-8")
        self.assertNotIn(SECRET, text)
        return [json.loads(line) for line in text.splitlines()]

    def test_valid_failed_and_malformed_calls_never_leak_patch_text(self) -> None:
        events = self.run_agent(
            ToolCall("1", UNIFIED_DIFF_TOOL, {"path": "app.py", "diff": f"@@ -1 +1 @@\n-{SECRET}\n+x"}),
            ToolCall("2", UNIFIED_DIFF_TOOL, {"path": "app.py", "diff": SECRET, SECRET: SECRET}),
            ToolCall("3", UNIFIED_DIFF_TOOL, {"path": 5, "diff": [SECRET]}),
        )
        args = [e["data"]["arguments"] for e in events if e["type"] == "tool_call"]
        self.assertEqual(3, len(args))
        self.assertIn("diff_sha256", args[0])
        self.assertEqual(1, args[1]["unexpected_argument_count"])
        self.assertEqual({"path_type": "int", "diff_type": "list"}, {k: args[2][k] for k in ("path_type", "diff_type")})
        self.assertTrue(all(a["content_redacted"] for a in args))

    def test_non_dict_arguments_are_redacted(self) -> None:
        self.assertEqual(
            {"arguments_type": "str", "content_redacted": True},
            Agent._redacted_edit_arguments(SECRET, ("diff",)),
        )


class CliAndPromptTests(unittest.TestCase):
    def test_flag_and_prompt_identity(self) -> None:
        self.assertEqual("unified-diff", build_parser().parse_args(["--edit-format", "unified-diff"]).edit_format)
        prompt, version = edit_prompt_for_format("unified-diff")
        self.assertEqual("anvil-edit-unified-diff-v1", version)
        self.assertIn("propose_unified_diff", prompt)
        for other in ("whole-file", "search-replace"):
            self.assertNotIn("propose_unified_diff", edit_prompt_for_format(other)[0])
            self.assertNotIn(edit_prompt_for_format(other)[1], version)

    def test_activity_graph_offers_only_the_diff_tool(self) -> None:
        try:
            from anvil.workflow import EDIT_FORMATS
        except ImportError:  # pragma: no cover
            self.skipTest("workflow extra not installed")
        self.assertIn("unified-diff", EDIT_FORMATS)


if __name__ == "__main__":
    unittest.main()
