"""Estimate a completed run's API cost using a dated local price table."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date
from decimal import Decimal, DecimalException
from pathlib import Path
from typing import Sequence


def _rate(value: object) -> Decimal:
    if not isinstance(value, str):
        raise ValueError("rates must be decimal strings")
    rate = Decimal(value)
    if not rate.is_finite() or rate < 0:
        raise ValueError("rates must be finite and nonnegative")
    return rate


def estimate_run(trace: Path, run_id: str, prices: Path) -> dict[str, object]:
    raw_prices = prices.read_bytes()
    table = json.loads(raw_prices)
    if (
        not isinstance(table, dict)
        or type(table.get("schema_version")) is not int
        or table["schema_version"] != 1
        or not isinstance(table.get("as_of"), str)
        or not isinstance(table.get("models"), dict)
    ):
        raise ValueError("expected a schema version 1 price table with as_of and models")
    as_of = date.fromisoformat(table["as_of"]).isoformat()

    model = None
    finished = None
    requests = 0
    responses = 0
    input_tokens = 0
    output_tokens = 0
    complete_usage = True
    started = False
    with trace.open(encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            event = json.loads(line)
            if not isinstance(event, dict):
                raise ValueError("expected JSON objects in the trace")
            if event.get("run_id") != run_id:
                continue
            event_model = event.get("model")
            if not isinstance(event_model, str) or not event_model:
                raise ValueError("trace event is missing a model identifier")
            if model is not None and model != event_model:
                raise ValueError("the selected run mixes model identifiers")
            if finished is not None:
                raise ValueError("events follow the selected run's end")
            model = event_model
            kind = event.get("type")
            if kind == "run_started":
                if started:
                    raise ValueError("the selected run starts more than once")
                started = True
            if kind == "model_request":
                requests += 1
            if kind == "model_response":
                responses += 1
                data = event.get("data")
                usage = data.get("usage") if isinstance(data, dict) else None
                if not isinstance(usage, dict):
                    complete_usage = False
                    continue
                counts = (usage.get("input_tokens"), usage.get("output_tokens"))
                if any(type(count) is not int or count < 0 for count in counts):
                    complete_usage = False
                    continue
                input_tokens += counts[0]
                output_tokens += counts[1]
            if kind == "run_finished":
                finished = event

    if not started or finished is None:
        raise ValueError("the selected run has no complete trace")
    result: dict[str, object] = {
        "run_id": run_id,
        "model": model,
        "price_as_of": as_of,
        "price_table_sha256": hashlib.sha256(raw_prices).hexdigest(),
        "estimated_cost_usd": None,
    }
    rates = table["models"].get(model)
    if not complete_usage or requests == 0 or requests != responses:
        result["status"] = "unavailable_incomplete_usage"
    elif rates is None:
        result["status"] = "unavailable_unpriced_model"
    else:
        if not isinstance(rates, dict):
            raise ValueError("expected input and output rates for the selected model")
        cost = (
            input_tokens * _rate(rates.get("input_usd_per_million"))
            + output_tokens * _rate(rates.get("output_usd_per_million"))
        ) / 1_000_000
        result.update(
            status="estimated_flat_token_rates",
            estimated_cost_usd=format(cost, "f"),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
    return result


def run_cost_command(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="anvil cost")
    parser.add_argument("--trace", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--prices", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = estimate_run(args.trace, args.run_id, args.prices)
    except (OSError, ValueError, DecimalException) as exc:
        print(f"Cost report error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0 if result["estimated_cost_usd"] is not None else 1
