"""Regression checks for the Claude Code portfolio runner, without hosted calls."""

import json
from pathlib import Path
import runpy
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


RUNNER = (
    Path(__file__).resolve().parents[1]
    / "docs/evidence/hosted-edit-format/run_hosted_pilot.py"
)


class HostedEvidenceRunnerTests(unittest.IsolatedAsyncioTestCase):
    async def test_ambiguous_provider_responses_stop_the_campaign(self):
        runner = runpy.run_path(str(RUNNER))
        model = runner["MODEL"]
        usage = {field: 2 for field in runner["COST_FIELDS"]} | {"costBasis": "list"}
        valid = {
            "subtype": "success",
            "is_error": False,
            "total_cost_usd": 0.01,
            "modelUsage": {model: usage},
            "structured_output": {"tool": "", "arguments_json": "{}", "message": "done"},
        }
        cases = [
            ({"structured_output": {"tool": "", "message": "missing arguments"}}, "invalid_response"),
            ({"total_cost_usd": None}, "invalid_response"),
            ({"modelUsage": {"different-model": usage}}, "invalid_response"),
            ({"subtype": "error", "result": "failed to generate output"}, "provider_error"),
        ]
        for overrides, status in cases:
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as directory:
                output = Path(directory) / "pilot"
                result = subprocess.CompletedProcess([], 0, json.dumps(valid | overrides), "")
                cli = Mock(return_value=result)
                process = SimpleNamespace(
                    run=cli,
                    check_output=Mock(return_value="test-claude"),
                    TimeoutExpired=subprocess.TimeoutExpired,
                )
                with (
                    patch.dict(
                        runner["run"].__globals__,
                        {"git": lambda *_: "", "subprocess": process},
                    ),
                    self.assertRaises(SystemExit),
                ):
                    await runner["run"](output)

                cli.assert_called_once()
                self.assertTrue((output / "incomplete.json").exists())
                self.assertFalse((output / "summary.json").exists())
                report_path = output / "paired/report.json"
                if report_path.exists():
                    report = json.loads(report_path.read_text(encoding="utf-8"))
                    self.assertFalse(report["complete"])
                    self.assertEqual("model_error", report["attempts"][0]["agent_status"])
                row = json.loads((output / "provider-usage.jsonl").read_text(encoding="utf-8"))
                self.assertEqual(status, row["status"])
