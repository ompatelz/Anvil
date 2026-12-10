"""Run Anvil's six fixed synthetic tasks through a restricted Claude Code CLI.

Run with Python from the Anvil checkout and install Anvil in that interpreter.
The CLI transports Anvil's tool requests as JSON. Only Anvil executes tools.
"""

import argparse
import asyncio
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal, DecimalException
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import time

from anvil.models import ModelResponse, ToolCall
from anvil.paired_pilot import build_arms, run_paired_pilot
from anvil.pilot import TASKS

MODEL = "claude-sonnet-5-5"
EFFORT = "low"
TURNS = 4
PER_CALL_BUDGET = Decimal("0.06")
CAMPAIGN_BUDGET = Decimal("1.00")
TIMEOUT_SECONDS = 65
SCHEMA = {
    "type": "object",
    "properties": {
        "tool": {"type": "string", "description": "Anvil tool name, empty when finished"},
        "arguments_json": {"type": "string", "description": "JSON object of tool arguments"},
        "message": {"type": "string", "description": "Final reply, empty during a tool request"},
    },
    "required": ["tool", "arguments_json", "message"],
    "additionalProperties": False,
}
COMMAND = [
    "claude", "-p", "--restricted", "--tools", "", "--strict-mcp-config",
    "--no-session-persistence", "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
    "--model", MODEL, "--effort", EFFORT, "--max-budget-usd", str(PER_CALL_BUDGET),
]
COST_FIELDS = ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")


class Ledger:
    def __init__(self, path):
        self.path = path
        self.rows = []
        self.total = Decimal(0)
        self.stop = None

    def add(self, row):
        self.rows.append(row)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, sort_keys=True) + "\n")
        if row["list_cost_usd"] is not None:
            self.total += Decimal(row["list_cost_usd"])


class ClaudeCodeModel:
    def __init__(self, ledger, run_id, cwd):
        self.ledger = ledger
        self.run_id = run_id
        self.cwd = cwd
        self.turn = 0

    @property
    def model_name(self):
        return f"claude-code/{MODEL}"

    async def complete(self, messages, tools):
        self.turn += 1
        if self.ledger.total + PER_CALL_BUDGET > CAMPAIGN_BUDGET:
            self.ledger.stop = "list-cost ceiling reached"
            raise RuntimeError(self.ledger.stop)
        request = (
            "Follow the system role in the Anvil conversation below. For your next step, "
            "either request one listed Anvil tool with an arguments_json object encoded "
            "as a string, or finish with an empty tool, arguments_json set to {}, and a "
            "final message. Tool calls are instructions to Anvil's harness. Wait for "
            "the next prompt to see the result.\n\n"
            + json.dumps({"conversation": [asdict(message) for message in messages],
                          "available_anvil_tools": [asdict(tool) for tool in tools]})
        )
        row = {
            "run_id": self.run_id, "turn": self.turn, "status": "transport_error",
            "provider_subtype": None, "list_cost_usd": None, "model_usage": None,
        }
        start = time.monotonic()
        try:
            result = await asyncio.to_thread(
                subprocess.run, COMMAND, input=request, cwd=self.cwd,
                capture_output=True, encoding="utf-8", timeout=TIMEOUT_SECONDS,
            )
            data = json.loads(result.stdout, parse_float=Decimal)
            row["status"] = "invalid_response"
            row["provider_subtype"] = data["subtype"]
            if not isinstance(row["provider_subtype"], str):
                raise ValueError("The provider subtype must be a string")
            raw_cost = data.get("total_cost_usd")
            if raw_cost is not None:
                if type(raw_cost) not in (int, Decimal):
                    raise ValueError("The list cost must be a JSON number")
                cost = Decimal(raw_cost)
                if not cost.is_finite() or cost < 0:
                    raise ValueError("The provider reported an invalid list cost")
                row["list_cost_usd"] = format(cost, "f")
            if result.returncode or data.get("is_error") or row["provider_subtype"] != "success":
                row["status"] = "provider_error"
                self.ledger.stop = "Claude Code request failed"
                raise RuntimeError(self.ledger.stop)
            if row["list_cost_usd"] is None:
                self.ledger.stop = "Claude Code omitted the list cost needed to enforce the campaign limit"
                raise RuntimeError(self.ledger.stop)
            metrics = data.get("modelUsage") or {}
            if set(metrics) != {MODEL}:
                self.ledger.stop = "Claude Code reported an unexpected model identity"
                raise RuntimeError(self.ledger.stop)
            usage = metrics[MODEL]
            if usage.get("costBasis") != "list":
                self.ledger.stop = "Claude Code did not report a list-price estimate"
                raise RuntimeError(self.ledger.stop)
            if any(type(usage.get(field)) is not int or usage[field] < 0 for field in COST_FIELDS):
                raise ValueError("Claude Code reported invalid token counts")
            row["model_usage"] = {
                MODEL: {field: usage[field] for field in (*COST_FIELDS, "costBasis")}
            }
            response = data["structured_output"]
            token_usage = {
                "input_tokens": sum(usage[field] for field in COST_FIELDS if field != "outputTokens"),
                "output_tokens": usage["outputTokens"],
            }
            arguments = json.loads(response["arguments_json"])
            if not isinstance(arguments, dict) or any(
                not isinstance(response[field], str) for field in ("tool", "message")
            ):
                raise ValueError("Malformed Anvil tool request or final answer")
            row["status"] = "success"
            if not response["tool"]:
                return ModelResponse(content=response["message"], usage=token_usage)
            return ModelResponse(
                tool_call=ToolCall(f"call-{self.turn}", response["tool"], arguments),
                usage=token_usage,
            )
        except (subprocess.TimeoutExpired, OSError, KeyError, TypeError, ValueError, DecimalException):
            self.ledger.stop = "Claude Code did not return a usable result envelope"
            raise RuntimeError(self.ledger.stop) from None
        finally:
            row["elapsed_seconds"] = round(time.monotonic() - start, 3)
            self.ledger.add(row)


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


async def run(output):
    if git("status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("Use an Anvil checkout with clean tracked files.")
    output.mkdir(parents=True, exist_ok=False)
    arms = build_arms()
    planned = [
        f"{task.task_id}.{arm.name}"
        for index, task in enumerate(TASKS)
        for arm in (arms if index % 2 == 0 else arms[::-1])
    ]
    write_json(output / "protocol.json", {
        "started_utc": datetime.now(UTC).isoformat(),
        "anvil_revision": git("rev-parse", "HEAD"),
        "claude_version": subprocess.check_output(["claude", "--version"], text=True).strip(),
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "campaign_list_cost_ceiling_usd": str(CAMPAIGN_BUDGET),
        "cli_arguments": COMMAND[1:],
        "planned_run_ids": planned,
        "turns_per_attempt": TURNS,
        "request_timeout_seconds": TIMEOUT_SECONDS,
        "scoring": "exact Python AST match on an unapplied Anvil checkpoint",
    })
    ledger = Ledger(output / "provider-usage.jsonl")
    run_ids = iter(planned)
    with tempfile.TemporaryDirectory() as cwd:
        def factory():
            if ledger.stop:
                raise RuntimeError(ledger.stop)
            return ClaudeCodeModel(ledger, next(run_ids), cwd)

        try:
            report = await run_paired_pilot(factory, output / "paired", max_turns=TURNS)
            if ledger.stop:
                raise RuntimeError(ledger.stop)
        except RuntimeError as error:
            write_json(output / "incomplete.json", {"reason": str(error), "calls": len(ledger.rows)})
            raise SystemExit(str(error)) from None

    if not report.get("complete", True) or [
        item["run_id"] for item in report["attempts"]
    ] != planned:
        raise SystemExit("The completed report does not match the fixed plan.")
    costs = {}
    for arm in arms:
        rows = [row for row in ledger.rows if row["run_id"].endswith("." + arm.name)]
        total = None
        if rows and all(row["list_cost_usd"] is not None for row in rows):
            total = sum((Decimal(row["list_cost_usd"]) for row in rows), Decimal(0))
        counts = report["per_arm"][arm.name]
        costs[arm.name] = {
            **counts, "model_calls": len(rows),
            "cli_reported_list_cost_usd": str(total) if total is not None else None,
            "cli_reported_list_cost_per_resolution_usd": (
                str(total / counts["resolved"]) if total is not None and counts["resolved"] else None
            ),
        }
    write_json(output / "summary.json", {"per_arm": costs, "cost_basis": "CLI-reported list estimate, not invoice"})
    print(json.dumps(costs, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for the benchmark artifacts")
    asyncio.run(run(parser.parse_args().output.resolve()))
