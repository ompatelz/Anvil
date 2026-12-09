"""Optional LangGraph lifecycle for durable, approval-gated Anvil activities."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TypedDict

from .agent import Agent, edit_prompt_for_format
from .checkpoints import CheckpointStore
from .models import Model
from .tools import WorkspaceTools
from .trace import JsonlTrace


class ActivityState(TypedDict, total=False):
    activity_id: str
    workspace: str
    task: str
    trace_path: str
    max_turns: int
    model_timeout_seconds: float
    edit_format: str
    repo_map: bool
    history_window_turns: int
    agent_status: str
    final_message: str
    turns: int
    proposal_id: str
    approval_status: str
    status: str


EDIT_FORMATS = ("whole-file", "search-replace", "unified-diff")
ModelFactory = Callable[[ActivityState], Model]


@contextmanager
def open_activity_graph(
    *,
    database_path: Path,
    model_factory: ModelFactory,
) -> Iterator[Any]:
    """Open a local SQLite checkpointer and compile Anvil's approval lifecycle."""
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver
        from langgraph.graph import END, START, StateGraph
        from langgraph.types import interrupt
    except ImportError as exc:
        raise RuntimeError(
            "durable activity runs are optional; install Anvil with the [workflow] extra"
        ) from exc

    database_path.parent.mkdir(parents=True, exist_ok=True)
    with SqliteSaver.from_conn_string(str(database_path)) as checkpointer:
        checkpointer.setup()

        def run_agent(state: ActivityState) -> dict[str, object]:
            workspace = Path(state["workspace"]).resolve(strict=True)
            edit_format = state.get("edit_format", "whole-file")
            if edit_format not in EDIT_FORMATS:
                raise ValueError(f"unknown edit format: {edit_format!r}")
            system_prompt, prompt_version = edit_prompt_for_format(edit_format)
            tools = WorkspaceTools(
                workspace,
                enable_edit_proposals=edit_format == "whole-file",
                enable_search_replace=edit_format == "search-replace",
                enable_unified_diff=edit_format == "unified-diff",
                enable_repo_map=bool(state.get("repo_map", False)),
            )
            agent = Agent(
                model=model_factory(state),
                tools=tools,
                trace=JsonlTrace(Path(state["trace_path"])),
                max_turns=state.get("max_turns", 8),
                model_timeout_seconds=state.get("model_timeout_seconds", 120.0),
                system_prompt=system_prompt,
                prompt_version=prompt_version,
                history_window_turns=state.get("history_window_turns"),
            )
            result = asyncio.run(
                agent.run(state["task"], run_id=state["activity_id"])
            )
            pending = [
                checkpoint
                for checkpoint in tools.checkpoints.list()
                if checkpoint.run_id == state["activity_id"]
                and checkpoint.status == "pending"
            ]
            if len(pending) > 1:
                raise RuntimeError("one edit proposal per activity is supported in this release")
            return {
                "agent_status": result.status,
                "final_message": result.final_message,
                "turns": result.turns,
                "proposal_id": pending[0].checkpoint_id if pending else "",
                "status": "awaiting_approval" if pending else result.status,
            }

        def route_after_agent(state: ActivityState) -> str:
            return "approval" if state.get("proposal_id") else END

        def approval(state: ActivityState) -> dict[str, str]:
            store = CheckpointStore(Path(state["workspace"]))
            checkpoint_id = state["proposal_id"]
            checkpoint = store.get(checkpoint_id)
            decision = interrupt(
                {
                    "type": "file_edit_approval",
                    "checkpoint_id": checkpoint_id,
                    "path": checkpoint.path,
                    "diff": store.diff(checkpoint_id),
                    "base_sha256": checkpoint.base_sha256,
                    "proposed_sha256": checkpoint.proposed_sha256,
                }
            )
            if not isinstance(decision, Mapping):
                raise ValueError("approval response must be an object")
            if decision.get("checkpoint_id") != checkpoint_id:
                raise ValueError("approval response does not match the waiting checkpoint")
            approved = decision.get("approved")
            if not isinstance(approved, bool):
                raise ValueError("approval response must include a boolean 'approved'")
            if approved:
                store.approve_and_apply(checkpoint_id, confirmed=True)
                return {"approval_status": "applied", "status": "completed"}
            store.reject(checkpoint_id)
            return {"approval_status": "rejected", "status": "rejected"}

        builder = StateGraph(ActivityState)
        builder.add_node("run_agent", run_agent)
        builder.add_node("approval", approval)
        builder.add_edge(START, "run_agent")
        builder.add_conditional_edges("run_agent", route_after_agent)
        builder.add_edge("approval", END)
        yield builder.compile(checkpointer=checkpointer)
