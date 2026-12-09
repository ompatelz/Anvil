from __future__ import annotations

import itertools
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from anvil.cli import build_parser
from anvil.manifest import tool_schema_fingerprint
from unittest import mock

from anvil import repomap
from anvil.tools import REPO_MAP_TOOL, WorkspaceTools

# Same read-only fingerprint measured on the base commit; the flag must not change it when off.
BASE_READ_ONLY_FINGERPRINT = "b09e69ada71e50fcd812e098bbc870863fd3389ff8ed32c9883a382a77cbc558"

SOURCE = '''"""DOC_MARKER"""
SECRET_LITERAL = "LITERAL_MARKER"

class Alpha:
    """DOC_MARKER"""
    def method(self, x="DEFAULT_MARKER"):
        return "BODY_MARKER"

async def beta():
    def inner(): pass

if True:
    def gamma(): pass
'''


class RepoMapTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "b.py").write_text(SOURCE, encoding="utf-8")
        (self.root / "a.py").write_text("def first(): pass\n", encoding="utf-8")
        self.tools = WorkspaceTools(self.root, enable_repo_map=True)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def run_map(self, **arguments: object):
        return self.tools.execute(REPO_MAP_TOOL, arguments)

    def test_disabled_by_default_and_schema_unchanged(self) -> None:
        off = WorkspaceTools(self.root)
        self.assertEqual(tool_schema_fingerprint(off.specs), BASE_READ_ONLY_FINGERPRINT)
        self.assertNotIn(REPO_MAP_TOOL, [s.name for s in off.specs])
        self.assertFalse(off.execute(REPO_MAP_TOOL, {}).ok)
        self.assertIn(REPO_MAP_TOOL, [s.name for s in self.tools.specs])
        self.assertFalse(build_parser().parse_args([]).repo_map)
        self.assertTrue(build_parser().parse_args(["--repo-map"]).repo_map)

    def test_names_and_locations_only_in_sorted_order(self) -> None:
        outcome = self.run_map()
        self.assertTrue(outcome.ok)
        self.assertEqual(
            outcome.output.splitlines(),
            [
                "a.py", "  def first L1",
                "b.py", "  class Alpha L4", "    def method L6",
                "  def beta L9", "  def gamma L13",
            ],
        )
        self.assertEqual(outcome.output, self.run_map().output)
        for marker in ("MARKER", "SECRET_LITERAL", "inner"):
            self.assertNotIn(marker, outcome.output)

    def test_sensitive_ignored_and_bad_inputs(self) -> None:
        (self.root / "secrets.py").write_text("def leak(): pass\n", encoding="utf-8")
        (self.root / ".env.py").write_text("def leak2(): pass\n", encoding="utf-8")
        (self.root / "node_modules").mkdir()
        (self.root / "node_modules" / "m.py").write_text("def dep(): pass\n", encoding="utf-8")
        (self.root / "broken.py").write_text("def (:\n", encoding="utf-8")
        (self.root / "bin.py").write_bytes(b"\xff\xfe\x00")
        out = self.run_map().output
        for hidden in ("leak", "dep", "secrets.py", "node_modules"):
            self.assertNotIn(hidden, out)
        self.assertIn("2 file(s) skipped", out)
        self.assertFalse(self.run_map(path="..").ok)
        self.assertFalse(self.run_map(path="secrets.py").ok)
        self.assertFalse(self.run_map(path="a.py", extra=1).ok)
        self.assertFalse(self.run_map(path="README.txt").ok)

    def test_limits(self) -> None:
        for i in range(210):
            (self.root / f"m{i:03}.py").write_text("def f(): pass\n", encoding="utf-8")
        big = WorkspaceTools(self.root, enable_repo_map=True, max_output_chars=10_000_000)
        out = big.execute(REPO_MAP_TOOL, {}).output
        self.assertIn("200-read limit", out)
        self.assertEqual(sum(1 for l in out.splitlines() if l.endswith(".py")), 200)
        small = WorkspaceTools(self.root, enable_repo_map=True, max_output_chars=50)
        self.assertLessEqual(len(small.execute(REPO_MAP_TOOL, {}).output), 50 + 30)
        (self.root / "huge.py").write_text("x = 1\n" * 50_000, encoding="utf-8")
        self.assertNotIn("huge.py", self.run_map(path="huge.py").output)

    def test_links_rejected(self) -> None:
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        (Path(outside.name) / "x.py").write_text("def escaped(): pass\n", encoding="utf-8")
        link = self.root / "lnk"
        try:
            if os.name == "nt":
                subprocess.run(["cmd", "/c", "mklink", "/J", str(link), outside.name],
                               check=True, capture_output=True)
            else:
                link.symlink_to(outside.name, target_is_directory=True)
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("cannot create link on this machine")
        self.assertNotIn("escaped", self.run_map().output)
        self.assertFalse(self.run_map(path="lnk").ok)
        self.assertFalse(self.run_map(path="lnk/x.py").ok)

    def test_visited_entries_count_directories(self) -> None:
        for i in range(30):
            (self.root / f"d{i:02}").mkdir()  # directories only: no filename ever counted
        with mock.patch.object(repomap, "MAX_SCANNED_ENTRIES", 10):
            out = self.run_map().output
        self.assertIn("10-entry limit", out)

    def test_enumeration_is_bounded_and_never_a_subset(self) -> None:
        for i in range(10):
            (self.root / f"z{i}.txt").write_text("", encoding="utf-8")
        seen = []
        real = itertools.islice

        def spy(iterable, n):
            seen.append(n)
            return real(iterable, n)

        with mock.patch.object(repomap.itertools, "islice", spy):
            self.assertIsNone(repomap._list_dir(self.root, 4))
            self.assertEqual(len(repomap._list_dir(self.root, 100)), 12)
        self.assertEqual(seen, [5, 101])  # allowance + one sentinel, never the whole directory
        with mock.patch.object(repomap, "MAX_SCANNED_ENTRIES", 6):
            out = self.run_map().output
        self.assertIn("6-entry limit", out)
        self.assertNotIn("a.py", out)  # oversized root: nothing selected from it

    def test_failed_parses_count_toward_read_limit(self) -> None:
        for i in range(8):
            (self.root / f"bad{i}.py").write_text("def (:\n", encoding="utf-8")
        with mock.patch.object(repomap, "MAX_READS", 3):
            out = self.run_map().output
        self.assertIn("3-read limit", out)
        self.assertIn("a.py", out)  # sorted first, parsed
        self.assertNotIn("bad2.py", out)

    def test_bytes_enforced_at_read_time(self) -> None:
        # A file that grew after stat (or lies about size) must not be read past the limit.
        data = repomap._read_limited(self.root / "b.py", 10)
        self.assertEqual(len(data), 11)
        (self.root / "big.py").write_text("x = 1\n" * 100, encoding="utf-8")
        with mock.patch.object(repomap, "MAX_FILE_BYTES", 50):
            out = self.run_map().output
        self.assertNotIn("big.py", out)
        self.assertIn("skipped", out)
        with mock.patch.object(repomap, "MAX_TOTAL_BYTES", 20):
            self.assertIn("20-byte input limit", self.run_map().output)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs POSIX FIFOs")
    def test_special_files_not_read(self) -> None:
        os.mkfifo(self.root / "pipe.py")
        self.assertNotIn("pipe.py", self.run_map().output)
        self.assertFalse(self.run_map(path="pipe.py").ok)
        with self.assertRaises(OSError):
            repomap._read_limited(self.root / "pipe.py", 10)

    def test_ignored_ancestors_rejected_for_explicit_paths(self) -> None:
        for name in ("node_modules", ".git", "__pycache__"):
            (self.root / name / "pkg").mkdir(parents=True)
            (self.root / name / "pkg" / "m.py").write_text("def dep(): pass\n", encoding="utf-8")
            self.assertFalse(self.run_map(path=f"{name}/pkg/m.py").ok, name)
            self.assertFalse(self.run_map(path=f"{name}/pkg").ok, name)
            self.assertFalse(self.run_map(path=name).ok, name)
        self.assertFalse(self.run_map(path="x/../node_modules/pkg/m.py").ok)

    def test_casefold_ties_are_ordered(self) -> None:
        names = ["A.py", "a.py"]
        if os.path.exists(self.root / "A.py") and os.path.samefile(self.root / "A.py", self.root / "a.py"):
            self.skipTest("case-insensitive filesystem")
        for n in names:
            (self.root / n).write_text("def f(): pass\n", encoding="utf-8")
        self.assertEqual(
            repomap._sort_key("A.py") < repomap._sort_key("a.py"), True
        )
        listed = [l for l in self.run_map().output.splitlines() if l.endswith(".py")]
        self.assertEqual(listed[:2], ["A.py", "a.py"])


if __name__ == "__main__":
    unittest.main()
