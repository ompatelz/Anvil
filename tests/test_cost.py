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

    def _complete_run(self, model="mock/test"):
        for kind, data in (
            ("run_started", {}),
            ("model_request", {}),
            ("model_response", {"usage": {"input_tokens": 1000, "output_tokens": 200}}),
            ("run_finished", {}),
        ):
            self.trace.emit(run_id="selected", event_type=kind, model=model, data=data)

    def test_unpriced_model_and_bool_token_counts_give_no_estimate(self):
        self._complete_run(model="other/model")
        report = estimate_run(self.trace.path, "selected", self.prices)
        self.assertEqual("unavailable_unpriced_model", report["status"])
        self.assertIsNone(report["estimated_cost_usd"])

        self.trace.path.unlink()
        for kind, data in (
            ("run_started", {}),
            ("model_request", {}),
            ("model_response", {"usage": {"input_tokens": True, "output_tokens": 2}}),
            ("run_finished", {}),
        ):
            self.emit(kind, data)
        self.assertEqual(
            "unavailable_incomplete_usage",
            estimate_run(self.trace.path, "selected", self.prices)["status"],
        )

    def test_malformed_traces_and_tables_are_rejected(self):
        self._complete_run()
        self.emit("run_started")  # a second start after the run ended
        with self.assertRaises(ValueError):
            estimate_run(self.trace.path, "selected", self.prices)
        self.trace.path.unlink()
        self.emit("run_started")
        self.emit("model_request")  # never finished
        with self.assertRaisesRegex(ValueError, "no complete trace"):
            estimate_run(self.trace.path, "selected", self.prices)
        self.prices.write_text('{"schema_version":2,"as_of":"2026-01-01","models":{}}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "schema version 1"):
            estimate_run(self.trace.path, "selected", self.prices)

    def test_cost_command_exit_codes(self):
        import contextlib
        import io

        from anvil.cost import run_cost_command

        self._complete_run()
        args = ["--trace", str(self.trace.path), "--prices", str(self.prices)]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(0, run_cost_command([*args, "--run-id", "selected"]))
        self.assertEqual("0.00225", json.loads(out.getvalue())["estimated_cost_usd"])
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(2, run_cost_command([*args, "--run-id", "missing"]))
        self.assertIn("Cost report error", err.getvalue())

