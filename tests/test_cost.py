import json
import tempfile
import unittest
from pathlib import Path

from anvil.cost import estimate_run
from anvil.trace import JsonlTrace


class CostReportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.trace = JsonlTrace(root / "trace.jsonl")
        self.prices = root / "prices.json"
        self.prices.write_text(
            '{"schema_version":1,"as_of":"2026-01-01","models":{"mock/test":'
            '{"input_usd_per_million":"1.25","output_usd_per_million":"5"}}}',
            encoding="utf-8",
        )

    def emit(self, kind, data=None, run_id="selected"):
        self.trace.emit(run_id=run_id, event_type=kind, model="mock/test", data=data or {})

    def test_prices_only_selected_run(self):
        self.emit("run_started")
        self.emit("model_request", run_id="other")
        self.emit("model_request")
        self.emit("model_response", {"usage": {"input_tokens": 1000, "output_tokens": 200}})
        self.emit("run_finished")
        report = estimate_run(self.trace.path, "selected", self.prices)
        self.assertEqual("0.00225", report["estimated_cost_usd"])
        self.assertEqual("2026-01-01", report["price_as_of"])
        self.assertEqual(64, len(report["price_table_sha256"]))

    def test_missing_response_means_cost_is_unknown(self):
        self.emit("run_started")
        self.emit("model_request")
        self.emit("run_finished", {"status": "timeout"})
        report = estimate_run(self.trace.path, "selected", self.prices)
        self.assertIsNone(report["estimated_cost_usd"])
        self.assertEqual("unavailable_incomplete_usage", report["status"])

    def test_rejects_invalid_rates(self):
        self.emit("run_started")
        self.emit("model_request")
        self.emit("model_response", {"usage": {"input_tokens": 1, "output_tokens": 2}})
        self.emit("run_finished")
        data = json.loads(self.prices.read_text(encoding="utf-8"))
        data["models"]["mock/test"]["input_usd_per_million"] = "NaN"
        self.prices.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "finite and nonnegative"):
            estimate_run(self.trace.path, "selected", self.prices)

    def test_blank_trace_lines_are_ignored(self):
        self.emit("run_started")
        self.emit("model_request")
        self.emit("model_response", {"usage": {"input_tokens": 1, "output_tokens": 2}})
        self.emit("run_finished")
        with self.trace.path.open("a", encoding="utf-8") as stream:
            stream.write("\n\n")
        self.assertEqual(
            "estimated_flat_token_rates",
            estimate_run(self.trace.path, "selected", self.prices)["status"],
        )
