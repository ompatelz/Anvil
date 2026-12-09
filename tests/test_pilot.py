from __future__ import annotations

import json
import unittest

from anvil import pilot


class PilotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.first = pilot.run_pilot()

    def test_fixtures_are_consistent(self) -> None:
        for t in pilot.TASKS:
            self.assertEqual(1, t.buggy.count(t.old), t.task_id)
            self.assertEqual(t.reference, t.buggy.replace(t.old, t.new), t.task_id)
            self.assertFalse(pilot.score(t.buggy.replace(t.old, t.wrong_new), t.reference), t.task_id)

    def test_scorer_is_structural_and_never_trusts_bad_input(self) -> None:
        ref = "def f(a):\n    return a + 1\n"
        self.assertTrue(pilot.score("def f(a):\n  # note\n  return a+1\n", ref))
        self.assertFalse(pilot.score("def f(a):\n    return a - 1\n", ref))
        self.assertFalse(pilot.score("def f(a) return", ref))
        self.assertFalse(pilot.score("\x00", ref))

    def test_controls_behave(self) -> None:
        agg = self.first["aggregate"]
        self.assertTrue(agg["all_controls_ok"])
        self.assertEqual(len(pilot.TASKS) * len(pilot.ARMS), agg["attempts"])
        self.assertEqual(agg["positive_controls"], agg["positive_controls_resolved"])
        self.assertEqual(0, agg["negative_controls_falsely_resolved"])
        outcomes = {a["arm"]: a["outcome"] for a in self.first["attempts"]}
        self.assertEqual("wrong_fix", outcomes["whole_file_wrong_fix"])
        self.assertEqual("edit_failure", outcomes["search_replace_bad_old"])
        self.assertEqual("no_proposal", outcomes["no_proposal"])
        self.assertEqual("rejected", outcomes["correct_but_rejected"])

    def test_results_are_reproducible(self) -> None:
        dump = lambda r: json.dumps(r, sort_keys=True)  # noqa: E731
        self.assertEqual(dump(self.first), dump(pilot.run_pilot()))

    def test_main_exit_code_and_output(self) -> None:
        import contextlib, io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(0, pilot.main([]))
        self.assertEqual(self.first, json.loads(buf.getvalue()))


if __name__ == "__main__":
    unittest.main()
