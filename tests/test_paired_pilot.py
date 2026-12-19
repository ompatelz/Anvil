import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from anvil.cli import main
from anvil.models import MockModel, ModelResponse, ToolCall
from anvil.paired_pilot import EDIT_FORMATS, run_paired_pilot
from anvil.pilot import TASKS, _script


class PairedPilotTests(unittest.IsolatedAsyncioTestCase):
    async def test_scores_paired_proposals_and_writes_reproducible_identities(self):
        pairs = [
            (task, edit_format)
            for index, task in enumerate(TASKS)
            for edit_format in (EDIT_FORMATS if index % 2 == 0 else EDIT_FORMATS[::-1])
        ]
        usage = {"input_tokens": 1000, "output_tokens": 0}
        scripts = iter([
            replace(response, usage=usage)
            for response in _script(task, edit_format, "correct" if edit_format == "whole-file" else "none")
        ] for task, edit_format in pairs)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "campaign"
            prices = Path(directory) / "prices.json"
            prices.write_text(
                '{"schema_version":1,"as_of":"2026-01-01","models":{"mock/scripted-v1":'
                '{"input_usd_per_million":"1","output_usd_per_million":"1"}}}',
                encoding="utf-8",
            )
            report = await run_paired_pilot(lambda: MockModel(next(scripts)), output, prices=prices)
            self.assertEqual(report, json.loads((output / "report.json").read_text()))
            self.assertTrue(report["complete"])
            self.assertEqual(report["planned_run_ids"], [row["run_id"] for row in report["attempts"]])
            self.assertEqual(prices.read_bytes(), (output / "prices.json").read_bytes())
            self.assertEqual(len(TASKS), report["per_format"]["whole-file"]["resolved"])
            self.assertEqual(0, report["per_format"]["search-replace"]["resolved"])
            self.assertEqual("0.003", report["per_format"]["whole-file"]["estimated_cost_per_resolved_usd"])
            self.assertEqual("0.012", report["per_format"]["search-replace"]["estimated_total_usd"])
            self.assertIsNone(report["per_format"]["search-replace"]["estimated_cost_per_resolved_usd"])
            self.assertEqual(len(pairs), len(report["attempts"]))
            for attempt in report["attempts"]:
                trace = output / attempt["trace_file"]
                with trace.open(encoding="utf-8") as stream:
                    manifest = json.loads(stream.readline())
                self.assertEqual(attempt["run_id"], manifest["run_id"])
                self.assertEqual("run_manifest", manifest["type"])
            with self.assertRaises(FileExistsError):
                await run_paired_pilot(lambda: MockModel(()), output)

    async def test_interruption_keeps_the_plan_and_completed_attempts(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "campaign"
            prices = Path(directory) / "prices.json"
            prices.write_text(
                '{"schema_version":1,"as_of":"2026-01-01","models":{}}', encoding="utf-8"
            )

            def factory():
                saved = json.loads((output / "report.json").read_text(encoding="utf-8"))
                self.assertFalse(saved["complete"])
                if saved["attempts"]:
                    raise KeyboardInterrupt()
                return MockModel(_script(TASKS[0], "whole-file", "correct"))

            with self.assertRaises(KeyboardInterrupt):
                await run_paired_pilot(factory, output, prices=prices)

            saved = json.loads((output / "report.json").read_text(encoding="utf-8"))
            self.assertFalse(saved["complete"])
            self.assertEqual(2 * len(TASKS), len(saved["planned_run_ids"]))
            self.assertEqual([saved["planned_run_ids"][0]], [row["run_id"] for row in saved["attempts"]])
            self.assertIsNone(saved["per_arm"]["whole-file"]["estimated_total_usd"])
            self.assertEqual(0, saved["per_arm"]["search-replace"]["attempted"])


class PilotCommandTests(unittest.TestCase):
    def test_forwards_model_and_limits_to_the_pilot_runner(self):
        model = MockModel(())

        async def run(factory, output, *, max_turns, prices, **experiment):
            self.assertEqual(
                {"experiment": "edit-format", "edit_formats": EDIT_FORMATS,
                 "edit_format": "whole-file", "history_window": None},
                experiment,
            )
            self.assertIs(model, factory())
            self.assertEqual(Path("pilot-out"), output)
            self.assertEqual(2, max_turns)
            self.assertEqual(Path("prices.json"), prices)
            return {"per_arm": {"whole-file": {"resolved": 1, "attempted": 6}}}

        with (
            patch("anvil.cli._build_hosted_model", return_value=model) as build,
            patch("anvil.cli.run_paired_pilot", side_effect=run),
        ):
            self.assertEqual(0, main([
                "pilot", "--model", "claude-sonnet-5-5", "--effort", "medium",
                "--out", "pilot-out", "--max-turns", "2", "--prices", "prices.json",
            ]))
        args = build.call_args.args[0]
        self.assertEqual("anthropic", args.provider)
        self.assertEqual("claude-sonnet-5-5", args.model)
        self.assertEqual("medium", args.effort)


def _correct_script(task, edit_format):
    """Deterministic correct proposal in any of the three formats (mock only)."""
    if edit_format == "unified-diff":
        old, new = task.buggy.splitlines()[1], task.reference.splitlines()[1]
        return [
            ModelResponse(tool_call=ToolCall("c1", "read_file", {"path": "app.py"})),
            ModelResponse(tool_call=ToolCall(
                "c2", "propose_unified_diff",
                {"path": "app.py", "diff": f"@@ -2 +2 @@\n-{old}\n+{new}"},
            )),
            ModelResponse(content="done"),
        ]
    return _script(task, edit_format, "correct")


def _manifest(output, attempt):
    with (output / attempt["trace_file"]).open(encoding="utf-8") as stream:
        return json.loads(stream.readline())["data"]


class ExperimentTests(unittest.IsolatedAsyncioTestCase):
    async def run_experiment(self, **kwargs):
        edit_format = kwargs.get("edit_format") or "whole-file"
        pair = (
            tuple(kwargs.get("edit_formats", EDIT_FORMATS))
            if kwargs.get("experiment", "edit-format") == "edit-format" else (edit_format, edit_format)
        )
        order = iter(
            (task, fmt)
            for index, task in enumerate(TASKS)
            for fmt in (pair if index % 2 == 0 else pair[::-1])
        )
        def factory():
            task, fmt = next(order)
            return MockModel(_correct_script(task, fmt))

        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        output = Path(self.directory.name) / "out"
        report = await run_paired_pilot(factory, output, **kwargs)
        return output, report

    async def test_default_report_keeps_original_keys_and_adds_arm_labels(self):
        output, report = await self.run_experiment(max_turns=4)
        self.assertEqual("edit-format", report["experiment"])
        self.assertEqual(1, report["schema_version"])
        self.assertEqual(report["per_arm"], report["per_format"])
        self.assertEqual({"attempted": 6, "resolved": 6}, report["per_format"]["whole-file"])
        self.assertEqual(
            {"whole-file": {"edit_format": "whole-file", "repo_map": False, "history_window_turns": None},
             "search-replace": {"edit_format": "search-replace", "repo_map": False, "history_window_turns": None}},
            report["arms"],
        )
        self.assertEqual(1, report["arm_config_version"])
        self.assertEqual(
            ["whole-file", "search-replace", "search-replace", "whole-file"],
            [a["arm"] for a in report["attempts"][:4]],
        )  # pair order alternates
        self.assertEqual("add.whole-file", report["attempts"][0]["run_id"])

    async def test_unified_diff_vs_whole_file(self):
        output, report = await self.run_experiment(edit_formats=("whole-file", "unified-diff"))
        self.assertEqual({"whole-file", "unified-diff"}, set(report["per_arm"]))
        self.assertEqual(6, report["per_arm"]["unified-diff"]["resolved"])
        names = {a["arm"]: _manifest(output, a)["tools"]["names"] for a in report["attempts"]}
        self.assertIn("propose_unified_diff", names["unified-diff"])
        self.assertNotIn("propose_unified_diff", names["whole-file"])
        self.assertNotIn("propose_file_edit", names["unified-diff"])

    async def test_repo_map_off_on_changes_only_the_map_tool(self):
        output, report = await self.run_experiment(experiment="repo-map", edit_format="search-replace")
        self.assertEqual({"repo-map-off", "repo-map-on"}, set(report["per_arm"]))
        self.assertNotIn("per_format", report)
        self.assertEqual(
            {"edit_format": "search-replace", "repo_map": True, "history_window_turns": None},
            report["arms"]["repo-map-on"],
        )
        seen = {}
        for attempt in report["attempts"]:
            manifest = _manifest(output, attempt)
            seen.setdefault(attempt["arm"], []).append(
                ("python_repo_map" in manifest["tools"]["names"], manifest["history"]["strategy"], manifest["prompt"]["version"])
            )
            self.assertEqual("search-replace", attempt["edit_format"])
        self.assertEqual({(False, "none", "anvil-edit-search-replace-v1")}, set(seen["repo-map-off"]))
        self.assertEqual({(True, "none", "anvil-edit-search-replace-v1")}, set(seen["repo-map-on"]))

    async def test_history_full_vs_window_changes_only_history(self):
        output, report = await self.run_experiment(experiment="history", history_window=1)
        self.assertEqual({"history-full", "history-last-1"}, set(report["per_arm"]))
        self.assertEqual(1, report["arms"]["history-last-1"]["history_window_turns"])
        histories = {}
        for attempt in report["attempts"]:
            manifest = _manifest(output, attempt)
            histories.setdefault(attempt["arm"], set()).add(
                (json.dumps(manifest["history"], sort_keys=True), "python_repo_map" in manifest["tools"]["names"])
            )
        self.assertEqual({('{"strategy": "none"}', False)}, histories["history-full"])
        self.assertEqual({('{"keep_turns": 1, "strategy": "last_turns"}', False)}, histories["history-last-1"])

    async def test_cost_handling_is_retained_for_new_experiments(self):
        with tempfile.TemporaryDirectory() as directory:
            prices = Path(directory) / "prices.json"
            prices.write_text(
                '{"schema_version":1,"as_of":"2026-01-01","models":{"mock/scripted-v1":'
                '{"input_usd_per_million":"1","output_usd_per_million":"1"}}}', encoding="utf-8")
            order = iter(task for task in TASKS for _ in range(2))
            output = Path(directory) / "o"
            report = await run_paired_pilot(
                lambda: MockModel([replace(r, usage={"input_tokens": 1000, "output_tokens": 0})
                                   for r in _correct_script(next(order), "whole-file")]),
                output, prices=prices, experiment="repo-map")
            for arm in ("repo-map-off", "repo-map-on"):
                self.assertEqual("0.018", report["per_arm"][arm]["estimated_total_usd"])
            self.assertEqual("0.003", report["per_arm"]["repo-map-on"]["estimated_cost_per_resolved_usd"])

    async def test_invalid_factor_combinations_are_refused_before_any_run(self):
        bad = [
            {"experiment": "bogus"},
            {"experiment": "history"},
            {"experiment": "history", "history_window": 0},
            {"experiment": "edit-format", "history_window": 2},
            {"experiment": "repo-map", "history_window": 2},
            {"experiment": "repo-map", "edit_formats": ("whole-file", "unified-diff")},
            {"experiment": "edit-format", "edit_format": "unified-diff"},
            {"edit_formats": ("whole-file", "whole-file")},
            {"edit_formats": ("whole-file", "nope")},
        ]
        for kwargs in bad:
            with self.subTest(kwargs), tempfile.TemporaryDirectory() as directory:
                out = Path(directory) / "o"
                with self.assertRaises(ValueError):
                    await run_paired_pilot(lambda: MockModel(()), out, **kwargs)
                self.assertFalse(out.exists())


class ExperimentFlagTests(unittest.TestCase):
    def run_cli(self, *flags):
        seen = {}

        async def run(factory, output, **kwargs):
            seen.update(kwargs)
            return {"per_arm": {}}

        with patch("anvil.cli._build_hosted_model", return_value=MockModel(())), \
                patch("anvil.cli.run_paired_pilot", side_effect=run):
            code = main(["pilot", "--model", "m", "--out", "o", *flags])
        return code, seen

    def test_flags_select_exactly_one_experiment(self):
        code, seen = self.run_cli("--edit-formats", "whole-file", "unified-diff")
        self.assertEqual((0, ("whole-file", "unified-diff"), "edit-format"),
                         (code, seen["edit_formats"], seen["experiment"]))
        code, seen = self.run_cli("--experiment", "repo-map", "--edit-format", "unified-diff")
        self.assertEqual(("repo-map", "unified-diff"), (seen["experiment"], seen["edit_format"]))
        code, seen = self.run_cli("--experiment", "history", "--history-window", "3")
        self.assertEqual(("history", 3), (seen["experiment"], seen["history_window"]))

    def test_mixing_factors_is_a_usage_error(self):
        for flags in (
            ("--experiment", "history"),
            ("--history-window", "2"),
            ("--experiment", "repo-map", "--history-window", "2"),
            ("--experiment", "repo-map", "--edit-formats", "whole-file", "unified-diff"),
            ("--edit-format", "unified-diff"),
            ("--history-window", "0", "--experiment", "history"),
        ):
            with self.subTest(flags), self.assertRaises(SystemExit), patch("sys.stderr"):
                self.run_cli(*flags)


class BuildArmsTests(unittest.TestCase):
    def test_history_window_must_be_a_positive_integer(self) -> None:
        from anvil.paired_pilot import build_arms

        for bad in (0, -1, True, 2.5, "3"):
            with self.subTest(bad), self.assertRaises(ValueError):
                build_arms("history", history_window=bad)
        self.assertEqual("history-last-2", build_arms("history", history_window=2)[1].name)
