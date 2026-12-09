"""Compare edit formats on the same fixed synthetic tasks with a caller-supplied model."""

from __future__ import annotations

import hashlib
import json
import tempfile
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

from .agent import Agent, edit_prompt_for_format
from .cost import estimate_run
from .models import Model
from .pilot import FILE, PILOT_VERSION, TASKS, Task, score
from .tools import WorkspaceTools
from .trace import JsonlTrace

EDIT_FORMATS = ("whole-file", "search-replace")


async def _attempt(
    task: Task, edit_format: str, model: Model, trace: Path, *, max_turns: int
) -> dict[str, object]:
    run_id = f"{task.task_id}.{edit_format}"
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / FILE).write_bytes(task.buggy.encode("utf-8"))
        tools = WorkspaceTools(
            root,
            enable_edit_proposals=edit_format == "whole-file",
            enable_search_replace=edit_format == "search-replace",
        )
        prompt, version = edit_prompt_for_format(edit_format)
        agent = Agent(
            model=model,
            tools=tools,
            trace=JsonlTrace(trace),
            max_turns=max_turns,
            system_prompt=prompt,
            prompt_version=version,
        )
        result = await agent.run(task.description, run_id=run_id)
        assert tools.checkpoints is not None
        candidates = [
            checkpoint for checkpoint in tools.checkpoints.list()
            if checkpoint.run_id == run_id and checkpoint.status == "pending"
        ]
    proposal = candidates[0] if len(candidates) == 1 else None
    resolved = (
        result.status == "completed"
        and proposal is not None
        and proposal.path == FILE
        and score(proposal.proposed_content.decode("utf-8"), task.reference)
    )
    return {
        "run_id": run_id,
        "task_id": task.task_id,
        "edit_format": edit_format,
        "agent_status": result.status,
        "proposal_staged": proposal is not None,
        "resolved": resolved,
        "turns": result.turns,
        "trace_file": trace.name,
    }


async def run_paired_pilot(
    model_factory: Callable[[], Model],
    output_dir: Path,
    *,
    max_turns: int = 4,
    prices: Path | None = None,
) -> dict[str, object]:
    """Record a paired snapshot for six tasks in a new artifact directory.

    Model calls use the supplied adapter. The scorer inspects checkpoint bytes
    using AST equality and requires the intended path. No proposal is applied.
    """
    if max_turns < 1:
        raise ValueError("max_turns must be positive")
    price_bytes = prices.read_bytes() if prices is not None else None
    output_dir.mkdir(parents=True, exist_ok=False)
    if price_bytes is not None:
        prices = output_dir / "prices.json"
        prices.write_bytes(price_bytes)
    attempts = []
    model_id = None
    for index, task in enumerate(TASKS):
        order = EDIT_FORMATS if index % 2 == 0 else EDIT_FORMATS[::-1]
        for edit_format in order:
            model = model_factory()
            if model_id is None:
                model_id = model.model_name
            elif model_id != model.model_name:
                raise ValueError("both arms must use the same model identifier")
            trace = output_dir / f"{task.task_id}.{edit_format}.jsonl"
            attempt = await _attempt(task, edit_format, model, trace, max_turns=max_turns)
            if prices is not None:
                attempt["cost"] = estimate_run(trace, f"{task.task_id}.{edit_format}", prices)
            attempts.append(attempt)

    fixtures = json.dumps([task.__dict__ for task in TASKS], sort_keys=True).encode("utf-8")
    per_format = {}
    for edit_format in EDIT_FORMATS:
        rows = [attempt for attempt in attempts if attempt["edit_format"] == edit_format]
        resolved = sum(bool(row["resolved"]) for row in rows)
        summary = {"attempted": len(rows), "resolved": resolved}
        if prices is not None:
            estimates = [row["cost"]["estimated_cost_usd"] for row in rows]
            total = (
                sum((Decimal(estimate) for estimate in estimates), Decimal(0))
                if all(estimate is not None for estimate in estimates) else None
            )
            summary["estimated_total_usd"] = format(total, "f") if total is not None else None
            summary["estimated_cost_per_resolved_usd"] = (
                format(total / resolved, "f") if total is not None and resolved else None
            )
        per_format[edit_format] = summary
    report = {
        "schema_version": 1,
        "fixture_version": PILOT_VERSION,
        "fixtures_sha256": hashlib.sha256(fixtures).hexdigest(),
        "model_id": model_id,
        "max_turns": max_turns,
        "scorer": "python_ast_equality",
        "per_format": per_format,
        "attempts": attempts,
    }
    (output_dir / "report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return report
