from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from anvil.checkpoints import CheckpointError, CheckpointStore


class LifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.target = self.root / "app.py"
        self.target.write_text("before\n", encoding="utf-8")
        self.store = CheckpointStore(self.root)

    def test_undo_restores_the_base_and_cannot_repeat(self) -> None:
        cp = self.store.stage("app.py", "after\n")
        self.store.approve_and_apply(cp.checkpoint_id, confirmed=True)
        self.assertEqual("undone", self.store.undo(cp.checkpoint_id).status)
        self.assertEqual("before\n", self.target.read_text(encoding="utf-8"))
        with self.assertRaises(CheckpointError):
            self.store.undo(cp.checkpoint_id)

    def test_undo_of_a_new_file_removes_it(self) -> None:
        cp = self.store.stage("new.py", "x = 1\n")
        self.store.approve_and_apply(cp.checkpoint_id, confirmed=True)
        self.assertTrue((self.root / "new.py").exists())
        self.store.undo(cp.checkpoint_id)
        self.assertFalse((self.root / "new.py").exists())

    def test_undo_refuses_a_file_edited_after_apply(self) -> None:
        cp = self.store.stage("app.py", "after\n")
        self.store.approve_and_apply(cp.checkpoint_id, confirmed=True)
        self.target.write_text("someone else\n", encoding="utf-8")
        with self.assertRaisesRegex(CheckpointError, "changed after apply"):
            self.store.undo(cp.checkpoint_id)
        self.assertEqual("someone else\n", self.target.read_text(encoding="utf-8"))
        self.assertEqual("stale", self.store.get(cp.checkpoint_id).status)

    def test_replaying_an_applied_checkpoint_over_a_changed_file_is_refused(self) -> None:
        cp = self.store.stage("app.py", "after\n")
        self.store.approve_and_apply(cp.checkpoint_id, confirmed=True)
        self.assertEqual("applied", self.store.approve_and_apply(cp.checkpoint_id, confirmed=True).status)
        self.target.write_text("changed\n", encoding="utf-8")
        with self.assertRaisesRegex(CheckpointError, "refusing to replay"):
            self.store.approve_and_apply(cp.checkpoint_id, confirmed=True)

    def test_apply_needs_confirmation_and_stale_base_is_never_overwritten(self) -> None:
        cp = self.store.stage("app.py", "after\n")
        with self.assertRaisesRegex(CheckpointError, "explicit approval"):
            self.store.approve_and_apply(cp.checkpoint_id, confirmed=False)
        self.target.write_text("edited\n", encoding="utf-8")
        with self.assertRaisesRegex(CheckpointError, "changed after checkpoint"):
            self.store.approve_and_apply(cp.checkpoint_id, confirmed=True)
        self.assertEqual("edited\n", self.target.read_text(encoding="utf-8"))
        self.assertEqual("stale", self.store.get(cp.checkpoint_id).status)

    def test_new_file_checkpoint_is_stale_if_the_file_appears_first(self) -> None:
        cp = self.store.stage("new.py", "x = 1\n")
        (self.root / "new.py").write_text("mine\n", encoding="utf-8")
        with self.assertRaises(CheckpointError):
            self.store.approve_and_apply(cp.checkpoint_id, confirmed=True)
        self.assertEqual("mine\n", (self.root / "new.py").read_text(encoding="utf-8"))

    def test_reject_is_idempotent_and_blocks_apply(self) -> None:
        cp = self.store.stage("app.py", "after\n")
        self.assertEqual("rejected", self.store.reject(cp.checkpoint_id).status)
        self.assertEqual("rejected", self.store.reject(cp.checkpoint_id).status)
        with self.assertRaises(CheckpointError):
            self.store.approve_and_apply(cp.checkpoint_id, confirmed=True)

    def test_tampered_checkpoint_and_bad_ids_are_rejected(self) -> None:
        cp = self.store.stage("app.py", "after\n")
        path = self.root / ".anvil" / "checkpoints" / f"{cp.checkpoint_id}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["status"] = "applied"
        path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(CheckpointError):
            self.store.get(cp.checkpoint_id)
        for bad in ("../x", "not-a-uuid", cp.checkpoint_id.upper()):
            with self.subTest(bad), self.assertRaises(CheckpointError):
                self.store.get(bad)

    def test_os_aliases_of_protected_names_are_blocked(self) -> None:
        (self.root / ".git").mkdir()
        (self.root / ".git" / "config").write_text("x\n", encoding="utf-8")
        for bad in (
            ".git./config",
            ".git /config",
            ".anvil./checkpoints/x",
            "app.py::$DATA",
            "app.py.",
            *(("CON", "nul.txt") if os.name == "nt" else ()),  # device names only exist on Windows
            "GIT~1/config",  # 8.3 short name; only an alias on Windows, so just must not be staged
        ):
            with self.subTest(bad), self.assertRaises(CheckpointError):
                self.store.stage(bad, "x\n")
        self.assertEqual("x\n", (self.root / ".git" / "config").read_text(encoding="utf-8"))

    def test_blocked_paths(self) -> None:
        (self.root / "sub").mkdir()
        for bad in ("../x.py", "/abs.py", ".git/config", "sub/.env", "my_secret.txt", "", "a/b/c.py", "."):
            with self.subTest(bad), self.assertRaises(CheckpointError):
                self.store.stage(bad, "x\n")


if __name__ == "__main__":
    unittest.main()
