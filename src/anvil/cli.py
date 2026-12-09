"""Command-line runner and checkpoint approval controls for Anvil."""

from __future__ import annotations

import argparse
import asyncio
import math
import sys
import uuid
from collections.abc import Sequence
from decimal import DecimalException
from pathlib import Path

from .agent import Agent
from .checkpoints import CheckpointError, CheckpointStore
from .cost import run_cost_command
from .langchain_model import LangChainModel
from .models import MockModel, Model, ModelResponse, ToolCall
from .paired_pilot import (
    EDIT_FORMAT_CHOICES as PILOT_EDIT_FORMATS,
    EDIT_FORMATS as PILOT_DEFAULT_FORMATS,
    EXPERIMENTS as PILOT_EXPERIMENTS,
    run_paired_pilot,
)
from .sandbox import DEFAULT_IMAGE, SandboxError, run_tests
from .tools import WorkspaceTools
from .trace import JsonlTrace
from .workflow import EDIT_FORMATS, open_activity_graph

PROVIDERS = ("openai", "anthropic", "openrouter")
ANTHROPIC_EFFORTS = ("low", "medium", "high", "xhigh", "max")


def _build_hosted_model(args: argparse.Namespace) -> LangChainModel:
    """Build the provider-specific LangChain chat model. Keys come only from the environment."""
    if args.provider == "openrouter":
        try:
            from langchain_openrouter import ChatOpenRouter
        except ImportError as exc:
            raise SystemExit(
                'Install Anvil with `pip install -e ".[openrouter,workflow]"` for --provider openrouter.'
            ) from exc
        return LangChainModel(
            ChatOpenRouter(
                model=args.model,
                timeout=max(1, math.ceil(args.model_timeout * 1000)),
                max_retries=0,
                reasoning={"effort": args.effort} if args.effort else None,
            ),
            model_name=f"openrouter/{args.model}",
            provider="openrouter",
            requested_effort=args.effort,
        )
    if args.provider == "anthropic":
        try:
            from langchain_anthropic import ChatAnthropic
        except ImportError as exc:
            raise SystemExit(
                'Install Anvil with `pip install -e ".[anthropic,workflow]"` for --provider anthropic.'
            ) from exc
        effort = args.effort or "medium"
        return LangChainModel(
            ChatAnthropic(
                model=args.model, effort=effort, timeout=args.model_timeout, max_retries=0
            ),
            model_name=f"anthropic/{args.model}",
            provider="anthropic",
            requested_effort=effort,
        )
    if args.effort:
        raise SystemExit("--effort is only supported with Anthropic and OpenRouter.")
    try:
        from langchain_openai import ChatOpenAI
    except ImportError as exc:
        raise SystemExit(
            'Install Anvil with `pip install -e ".[openai,workflow]"` before using --model.'
        ) from exc
    return LangChainModel(
        ChatOpenAI(model=args.model, timeout=args.model_timeout, max_retries=0),
        model_name=f"openai/{args.model}",
    )


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="anvil",
        description="Run Anvil with a deterministic mock or an optional LangChain model.",
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        default=Path.cwd(),
        help="workspace the tools may access (default: current directory)",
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
            "hosted model identifier; requires its provider extra and workflow and may incur API costs"
        ),
    )
    parser.add_argument(
        "--provider",
        choices=PROVIDERS,
        default="openai",
        help="hosted model provider for --model (default: openai)",
    )
    parser.add_argument(
        "--effort",
        choices=ANTHROPIC_EFFORTS,
        help=(
            "requested reasoning effort for Anthropic or OpenRouter. Anthropic defaults "
            "to medium. OpenRouter uses the model default unless specified"
        ),
    )
    parser.add_argument(
        "--task",
        default="Inspect the repository README and summarize what this project does.",
        help="task sent to the model (used with --model)",
    )
    parser.add_argument(
        "--edit-format",
        choices=EDIT_FORMATS,
        default="whole-file",
        help=(
            "edit tool offered to the model (used with --model): 'whole-file' = propose_file_edit "
            "(default); 'search-replace' = propose_search_replace (existing files only); "
            "'unified-diff' = propose_unified_diff (strict bounded hunks, existing files only). "
            "Exactly one is offered. Either only stages a checkpoint for human approval."
        ),
    )
    parser.add_argument(
        "--repo-map",
        action="store_true",
        help=(
            "offer the python_repo_map tool (bounded static symbol names and line numbers of "
            "Python files; off by default, tool schema unchanged when off)"
        ),
    )
    parser.add_argument(
        "--history-window",
        type=_positive_int,
        metavar="N",
        help=(
            "opt-in truncation: send only the system prompt, the task and the last N complete "
            "turns (default: full history). Omitted turns are recorded in the trace"
        ),
    )
    parser.add_argument("--max-turns", type=int, default=8, help="maximum model calls per run")
    parser.add_argument(
        "--model-timeout",
        type=float,
        default=120.0,
        help="timeout in seconds for each model call",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if raw_args and raw_args[0] == "pilot":
        return _run_paired_pilot_command(raw_args[1:])
    if raw_args and raw_args[0] == "cost":
        return run_cost_command(raw_args[1:])
    if raw_args and raw_args[0] == "checkpoint":
        return _run_checkpoint_command(raw_args[1:])
    if raw_args and raw_args[0] == "resume":
        return _resume_activity_command(raw_args[1:])
    if raw_args and raw_args[0] == "test":
        return _run_test_command(raw_args[1:])
    args = build_parser().parse_args(raw_args)
    if args.model:
        model = _build_hosted_model(args)
        task = args.task
        return _run_model_activity(args, task, model)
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
    tools = WorkspaceTools(args.workspace, enable_edit_proposals=bool(args.model), enable_repo_map=args.repo_map)
    agent = Agent(
        model=model,
        tools=tools,
        trace=JsonlTrace(args.trace),
        max_turns=args.max_turns,
        model_timeout_seconds=args.model_timeout,
        history_window_turns=args.history_window,
    )
    result = asyncio.run(agent.run(task))
    print(result.final_message)
    print(f"status: {result.status}")
    print(f"turns: {result.turns}")
    print(f"trace: {args.trace.resolve()}")
    if tools.checkpoints is not None:
        for checkpoint in tools.checkpoints.list():
            if checkpoint.run_id == result.run_id and checkpoint.status == "pending":
                print(f"pending checkpoint: {checkpoint.checkpoint_id}")
                print(f"review with: anvil checkpoint show {checkpoint.checkpoint_id}")
    return 0 if result.status == "completed" else 1


def _run_paired_pilot_command(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="anvil pilot", description="Run one paired experiment on six synthetic tasks."
    )
    parser.add_argument("--provider", choices=PROVIDERS, default="anthropic")
    parser.add_argument("--model", required=True, help="hosted model identifier (billable)")
    parser.add_argument("--effort", choices=ANTHROPIC_EFFORTS)
    parser.add_argument("--out", type=Path, required=True, help="new directory for traces and report")
    parser.add_argument("--prices", type=Path, help="dated local price table for cost estimates")
    parser.add_argument("--max-turns", type=_positive_int, default=4)
    parser.add_argument("--model-timeout", type=float, default=120.0)
    parser.add_argument(
        "--experiment", choices=PILOT_EXPERIMENTS, default="edit-format",
        help="the single factor compared: edit-format (default), repo-map off/on, or history full/window",
    )
    parser.add_argument(
        "--edit-formats", nargs=2, metavar=("A", "B"), choices=PILOT_EDIT_FORMATS,
        help="edit-format experiment only: the two formats to compare (default: whole-file search-replace)",
    )
    parser.add_argument(
        "--edit-format", choices=PILOT_EDIT_FORMATS,
        help="repo-map/history experiments only: the edit format held fixed (default: whole-file)",
    )
    parser.add_argument(
        "--history-window", type=_positive_int,
        help="history experiment only (required there): keep the last N turns in the windowed arm",
    )
    args = parser.parse_args(argv)
    if args.experiment == "edit-format" and args.edit_format:
        parser.error("--edit-format applies to the repo-map and history experiments; use --edit-formats")
    if args.experiment != "edit-format" and args.edit_formats:
        parser.error("--edit-formats applies only to the edit-format experiment")
    if args.experiment == "history" and args.history_window is None:
        parser.error("--experiment history requires --history-window")
    if args.experiment != "history" and args.history_window is not None:
        parser.error("--history-window applies only to the history experiment")
    if not math.isfinite(args.model_timeout) or args.model_timeout <= 0:
        parser.error("--model-timeout must be finite and positive")
    try:
        report = asyncio.run(run_paired_pilot(
            lambda: _build_hosted_model(args),
            args.out,
            max_turns=args.max_turns,
            prices=args.prices,
            experiment=args.experiment,
            edit_formats=tuple(args.edit_formats or PILOT_DEFAULT_FORMATS),
            edit_format=args.edit_format or "whole-file",
            history_window=args.history_window,
        ))
    except (OSError, ValueError, DecimalException) as exc:
        print(f"pilot error: {exc}", file=sys.stderr)
        return 2
    for arm, counts in report["per_arm"].items():
        print(f"{arm}: {counts['resolved']}/{counts['attempted']} resolved")
    print(f"report: {args.out / 'report.json'}")
    return 0


def _run_model_activity(args: argparse.Namespace, task: str, model: Model) -> int:
    workspace = args.workspace.resolve(strict=True)
    CheckpointStore(workspace).list()  # Create and validate the private .anvil directory.
    activity_id = str(uuid.uuid4())
    trace_path = args.trace.resolve()

    try:
        with open_activity_graph(
            database_path=workspace / ".anvil" / "activities.sqlite",
            model_factory=lambda _state: model,
        ) as graph:
            result = graph.invoke(
                {
                    "activity_id": activity_id,
                    "workspace": str(workspace),
                    "task": task,
                    "trace_path": str(trace_path),
                    "max_turns": args.max_turns,
                    "model_timeout_seconds": args.model_timeout,
                    "edit_format": args.edit_format,
                    "repo_map": args.repo_map,
                    **(
                        {"history_window_turns": args.history_window}
                        if args.history_window is not None
                        else {}
                    ),
                },
                {"configurable": {"thread_id": activity_id}},
                durability="sync",
            )
    except (CheckpointError, OSError, RuntimeError, ValueError) as exc:
        print(f"activity error: {exc}", file=sys.stderr)
        return 2

    print(result.get("final_message", ""))
    print(f"activity: {activity_id}")
    print(f"status: {result.get('status', 'unknown')}")
    print(f"turns: {result.get('turns', 0)}")
    print(f"trace: {trace_path}")
    if result.get("__interrupt__"):
        checkpoint_id = result.get("proposal_id")
        print(f"pending checkpoint: {checkpoint_id}")
        print(f"resume with: anvil resume {activity_id} --workspace {workspace}")
    return 0 if result.get("status") in {"completed", "awaiting_approval"} else 1


def _run_checkpoint_command(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="anvil checkpoint")
    actions = parser.add_subparsers(dest="action", required=True)
    list_command = actions.add_parser("list", help="list durable review checkpoints")
    list_command.add_argument("--workspace", type=Path, default=Path.cwd())
    for action in ("show", "approve", "reject", "undo"):
        command = actions.add_parser(action)
        command.add_argument("checkpoint_id")
        command.add_argument("--workspace", type=Path, default=Path.cwd())
    args = parser.parse_args(list(argv))
    try:
        store = CheckpointStore(args.workspace)
        if args.action == "list":
            checkpoints = store.list()
            if not checkpoints:
                print("No checkpoints.")
            for checkpoint in checkpoints:
                run = f"\trun={checkpoint.run_id}" if checkpoint.run_id else ""
                print(f"{checkpoint.checkpoint_id}\t{checkpoint.status}\t{checkpoint.path}{run}")
            return 0

        checkpoint = store.get(args.checkpoint_id)
        if args.action == "show":
            print(f"checkpoint: {checkpoint.checkpoint_id}")
            print(f"status: {checkpoint.status}")
            print(f"path: {checkpoint.path}")
            print(f"base sha256: {checkpoint.base_sha256}")
            print(f"proposed sha256: {checkpoint.proposed_sha256}")
            print(store.diff(args.checkpoint_id), end="")
            return 0
        if args.action == "approve":
            confirmed = checkpoint.status == "approved"
            if checkpoint.status == "pending":
                print(store.diff(args.checkpoint_id), end="")
                try:
                    answer = input("Apply this exact change? [y/N] ").strip().casefold()
                except EOFError:
                    answer = ""
                if answer not in {"y", "yes"}:
                    print("Approval not given; checkpoint remains pending.")
                    return 1
                confirmed = True
            applied = store.approve_and_apply(args.checkpoint_id, confirmed=confirmed)
            print(f"Applied checkpoint {applied.checkpoint_id} to {applied.path}.")
            return 0
        if args.action == "reject":
            rejected = store.reject(args.checkpoint_id)
            print(f"Rejected checkpoint {rejected.checkpoint_id}; workspace unchanged.")
            return 0
        if args.action == "undo":
            undone = store.undo(args.checkpoint_id)
            print(f"Undid checkpoint {undone.checkpoint_id}; restored {undone.path}.")
            return 0
    except (CheckpointError, OSError) as exc:
        print(f"checkpoint error: {exc}", file=sys.stderr)
        return 2
    return 2


def _resume_activity_command(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="anvil resume")
    parser.add_argument("activity_id")
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    args = parser.parse_args(list(argv))
    try:
        from langgraph.types import Command

        workspace = args.workspace.resolve(strict=True)
        store = CheckpointStore(workspace)
        store.list()  # Create and validate the private .anvil directory.

        def unavailable_model(_state):
            raise RuntimeError("the paused activity unexpectedly requested a new model call")

        config = {"configurable": {"thread_id": args.activity_id}}
        with open_activity_graph(
            database_path=workspace / ".anvil" / "activities.sqlite",
            model_factory=unavailable_model,
        ) as graph:
            snapshot = graph.get_state(config)
            state = snapshot.values
            checkpoint_id = state.get("proposal_id")
            if not checkpoint_id or "approval" not in snapshot.next:
                print(f"activity status: {state.get('status', 'not found or already complete')}")
                return 0 if state else 2

            checkpoint = store.get(checkpoint_id)
            print(f"activity: {args.activity_id}")
            print(f"checkpoint: {checkpoint_id} ({checkpoint.path})")
            print(store.diff(checkpoint_id), end="")
            try:
                answer = input("Approve and apply this change? [y/N] ").strip().casefold()
            except EOFError:
                answer = ""
            approved = answer in {"y", "yes"}
            result = graph.invoke(
                Command(
                    resume={
                        "checkpoint_id": checkpoint_id,
                        "approved": approved,
                    }
                ),
                config,
                durability="sync",
            )
        print(f"activity status: {result.get('status', 'unknown')}")
        if approved:
            print(f"applied checkpoint: {checkpoint_id}")
        else:
            print(f"rejected checkpoint: {checkpoint_id}")
        return 0 if result.get("status") in {"completed", "rejected"} else 1
    except ImportError as exc:
        print("resume requires the optional workflow extra; install Anvil with `.[workflow]`.", file=sys.stderr)
        return 2
    except (CheckpointError, OSError, RuntimeError, ValueError) as exc:
        print(f"resume error: {exc}", file=sys.stderr)
        return 2


def _run_test_command(argv: Sequence[str]) -> int:
    """Run Anvil's own tests in the fixed Docker profile. No command input is accepted."""
    parser = argparse.ArgumentParser(
        prog="anvil test",
        description=(
            "Run this repository's Python tests in a locked-down Docker container "
            "(fixed profile; Docker required, no host fallback)."
        ),
    )
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument(
        "--image",
        default=DEFAULT_IMAGE,
        help=f"local image built from docker/test-runner.Dockerfile (default: {DEFAULT_IMAGE})",
    )
    args = parser.parse_args(list(argv))
    try:
        result = run_tests(
            args.workspace,
            image=args.image,
            on_status=lambda message: print(message, file=sys.stderr),
        )
    except SandboxError as exc:
        print(f"sandbox error: {exc}", file=sys.stderr)
        return 2
    print(result.output.rstrip())
    if result.output_truncated:
        print("[output truncated: limit reached, container killed]")
    print(f"status: {result.status}")
    print(f"exit code: {result.exit_code}")
    print(f"duration: {result.duration_seconds:.1f}s")
    print(f"image: {result.image} ({result.image_id})")
    print(f"docker server: {result.docker_version}")
    return 0 if result.status == "passed" else 1
