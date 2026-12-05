"""Command-line deterministic demonstration for Anvil's first slice."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from .langchain_model import LangChainModel
from .agent import Agent
from .models import MockModel, ModelResponse, ToolCall
from .tools import WorkspaceTools
from .trace import JsonlTrace


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="anvil",
        description="Run Anvil with a deterministic mock or an optional LangChain model.",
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
    parser.add_argument(
        "--model",
        help=(
            "optional OpenAI model identifier; requires the openai extra and may incur API costs"
        ),
    )
    parser.add_argument(
        "--task",
        default="Inspect the repository README and summarize what this project does.",
        help="task sent to the model (used with --model)",
    )
    parser.add_argument("--max-turns", type=int, default=8, help="maximum model calls per run")
    parser.add_argument(
        "--model-timeout",
        type=float,
        default=120.0,
        help="timeout in seconds for each model call",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.model:
        try:
            from langchain_openai import ChatOpenAI
        except ImportError as exc:
            raise SystemExit(
                'Install Anvil with `pip install -e ".[openai]"` before using --model.'
            ) from exc
        model = LangChainModel(
            ChatOpenAI(model=args.model, timeout=args.model_timeout, max_retries=0),
            model_name=f"openai/{args.model}",
        )
        task = args.task
    else:
        model = MockModel(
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
        task = "List the workspace and inspect README.md."
    tools = WorkspaceTools(args.workspace)
    agent = Agent(
        model=model,
        tools=tools,
        trace=JsonlTrace(args.trace),
        max_turns=args.max_turns,
        model_timeout_seconds=args.model_timeout,
    )
    result = asyncio.run(agent.run(task))
    print(result.final_message)
    print(f"status: {result.status}")
    print(f"turns: {result.turns}")
    print(f"trace: {args.trace.resolve()}")
    return 0 if result.status == "completed" else 1
