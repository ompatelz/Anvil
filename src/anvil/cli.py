"""Command-line deterministic demonstration for Anvil's first slice."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from .agent import Agent
from .models import MockModel, ModelResponse, ToolCall
from .tools import WorkspaceTools
from .trace import JsonlTrace


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="anvil",
        description="Run Anvil's local, deterministic mock demonstration.",
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        default=Path.cwd(),
        help="workspace the read-only tools may inspect (default: current directory)",
    )
    parser.add_argument(
        "--trace",
        type=Path,
        default=Path(".anvil/runs/demo.jsonl"),
        help="JSONL trajectory output path (default: .anvil/runs/demo.jsonl)",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    mock = MockModel(
        responses=(
            ModelResponse(tool_call=ToolCall("demo-1", "list_dir", {"path": "."})),
            ModelResponse(tool_call=ToolCall("demo-2", "read_file", {"path": "README.md"})),
            ModelResponse(
                content=(
                    "Mock demonstration completed. The scripted model made two read-only "
                    "tool calls; no hosted model or API was used."
                )
            ),
        )
    )
    tools = WorkspaceTools(args.workspace)
    agent = Agent(model=mock, tools=tools, trace=JsonlTrace(args.trace))
    result = asyncio.run(agent.run("List the workspace and inspect README.md."))
    print(result.final_message)
    print(f"status: {result.status}")
    print(f"turns: {result.turns}")
    print(f"trace: {args.trace.resolve()}")
    return 0 if result.status == "completed" else 1
