from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from anvil.checkpoints import CheckpointStore
from anvil.cli import main


class CheckpointCliTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.target = self.root / "app.py"
        self.target.write_text("before\n", encoding="utf-8")
        self.cp = CheckpointStore(self.root).stage("app.py", "after\n", run_id="r1")

    def cli(self, *args: str, answer: str | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        reply = {"return_value": answer} if answer is not None else {"side_effect": EOFError}
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), patch(
            "builtins.input", **reply
        ):
            code = main(["checkpoint", *args, "--workspace", str(self.root)])
        return code, out.getvalue(), err.getvalue()

    def test_list_show_and_unknown_id(self) -> None:
        code, out, _ = self.cli("list")
        self.assertEqual(0, code)
        self.assertIn(f"{self.cp.checkpoint_id}\tpending\tapp.py\trun=r1", out)
        code, out, _ = self.cli("show", self.cp.checkpoint_id)
        self.assertEqual(0, code)
        self.assertIn("+after", out)
        code, _, err = self.cli("show", "00000000-0000-4000-8000-000000000000")
        self.assertEqual(2, code)
        self.assertIn("checkpoint error", err)

    def test_approval_not_given_leaves_workspace_untouched(self) -> None:
        for answer in (None, "n", ""):
            with self.subTest(answer):
                code, out, _ = self.cli("approve", self.cp.checkpoint_id, answer=answer)
                self.assertEqual(1, code)
                self.assertIn("remains pending", out)
                self.assertEqual("before\n", self.target.read_text(encoding="utf-8"))

    def test_approve_undo_then_reject_is_refused(self) -> None:
        self.assertEqual(0, self.cli("approve", self.cp.checkpoint_id, answer="y")[0])
        self.assertEqual("after\n", self.target.read_text(encoding="utf-8"))
        self.assertEqual(0, self.cli("undo", self.cp.checkpoint_id)[0])
        self.assertEqual("before\n", self.target.read_text(encoding="utf-8"))
        code, _, err = self.cli("reject", self.cp.checkpoint_id)
        self.assertEqual(2, code)
        self.assertIn("cannot be rejected", err)


if __name__ == "__main__":
    unittest.main()
