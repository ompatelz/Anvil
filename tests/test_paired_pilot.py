import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from anvil.cli import main
from anvil.models import MockModel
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


class PilotCommandTests(unittest.TestCase):
    def test_forwards_model_and_limits_to_the_pilot_runner(self):
        model = MockModel(())

        async def run(factory, output, *, max_turns, prices):
            self.assertIs(model, factory())
            self.assertEqual(Path("pilot-out"), output)
            self.assertEqual(2, max_turns)
            self.assertEqual(Path("prices.json"), prices)
            return {"per_format": {"whole-file": {"resolved": 1, "attempted": 6}}}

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
