"""Compare edit formats on the same fixed synthetic tasks with a caller-supplied model."""

from __future__ import annotations

import hashlib
import json
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .agent import Agent, edit_prompt_for_format
from .cost import estimate_run
from .models import Model
from .pilot import FILE, PILOT_VERSION, TASKS, Task, score
from .tools import WorkspaceTools
from .trace import JsonlTrace

EDIT_FORMATS = ("whole-file", "search-replace")  # default pair; the original invocation
EDIT_FORMAT_CHOICES = ("whole-file", "search-replace", "unified-diff")
EXPERIMENTS = ("edit-format", "repo-map", "history")
ARM_CONFIG_VERSION = 1


@dataclass(frozen=True)
class Arm:
    """One configuration of the single factor under test; everything else is held fixed."""

    name: str
    edit_format: str
    repo_map: bool = False
    history_window_turns: int | None = None

    def config(self) -> dict[str, object]:
        return {
            "edit_format": self.edit_format,
            "repo_map": self.repo_map,
            "history_window_turns": self.history_window_turns,
        }


def build_arms(
    experiment: str = "edit-format",
    *,
    edit_formats: tuple[str, str] = EDIT_FORMATS,
    edit_format: str = "whole-file",
    history_window: int | None = None,
) -> tuple[Arm, Arm]:
    """Return the two arms of exactly one experiment, rejecting settings of any other factor."""
    if experiment not in EXPERIMENTS:
        raise ValueError(f"unknown experiment: {experiment!r}")
    if edit_format not in EDIT_FORMAT_CHOICES:
        raise ValueError(f"unknown edit format: {edit_format!r}")
    if experiment != "history" and history_window is not None:
        raise ValueError("a history window is only valid for the history experiment")
    if experiment == "edit-format":
        if edit_format != "whole-file":
            raise ValueError("the edit-format experiment sets its own formats; omit edit_format")
        if len(edit_formats) != 2 or edit_formats[0] == edit_formats[1] or any(
            item not in EDIT_FORMAT_CHOICES for item in edit_formats
        ):
            raise ValueError("edit-format needs two different, known edit formats")
        return tuple(Arm(name, name) for name in edit_formats)  # type: ignore[return-value]
    if tuple(edit_formats) != EDIT_FORMATS:
        raise ValueError("edit formats can only be chosen for the edit-format experiment")
    if experiment == "repo-map":
        return (Arm("repo-map-off", edit_format), Arm("repo-map-on", edit_format, repo_map=True))
    if history_window is None or isinstance(history_window, bool) or history_window < 1:
        raise ValueError("the history experiment needs a positive history window")
    return (
        Arm("history-full", edit_format),
        Arm(f"history-last-{history_window}", edit_format, history_window_turns=history_window),
    )


async def _attempt(
    task: Task, arm: Arm, model: Model, trace: Path, *, max_turns: int
) -> dict[str, object]:
    edit_format = arm.edit_format
    run_id = f"{task.task_id}.{arm.name}"
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / FILE).write_bytes(task.buggy.encode("utf-8"))
        tools = WorkspaceTools(
            root,
            enable_edit_proposals=edit_format == "whole-file",
            enable_search_replace=edit_format == "search-replace",
            enable_unified_diff=edit_format == "unified-diff",
            enable_repo_map=arm.repo_map,
        )
        prompt, version = edit_prompt_for_format(edit_format)
        agent = Agent(
            model=model,
            tools=tools,
            trace=JsonlTrace(trace),
            max_turns=max_turns,
            history_window_turns=arm.history_window_turns,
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
        "arm": arm.name,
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
    experiment: str = "edit-format",
    edit_formats: tuple[str, str] = EDIT_FORMATS,
    edit_format: str = "whole-file",
    history_window: int | None = None,
) -> dict[str, object]:
    """Record a paired snapshot for six tasks in a new artifact directory.

    One experiment per run: `edit-format` (default: whole-file vs search-replace; `edit_formats`
    may name any two formats), `repo-map` (off vs on) or `history` (full vs last N turns). Every
    other setting is identical across the two arms and recorded in the report.

    Model calls use the supplied adapter. The scorer inspects checkpoint bytes
    using AST equality and requires the intended path. No proposal is applied.
    """
    if max_turns < 1:
        raise ValueError("max_turns must be positive")
    arms = build_arms(
        experiment, edit_formats=tuple(edit_formats), edit_format=edit_format,
        history_window=history_window,
    )
    price_bytes = prices.read_bytes() if prices is not None else None
    output_dir.mkdir(parents=True, exist_ok=False)
    if price_bytes is not None:
        prices = output_dir / "prices.json"
        prices.write_bytes(price_bytes)
    plan = [
        (task, arm)
        for index, task in enumerate(TASKS)
        for arm in (arms if index % 2 == 0 else arms[::-1])
    ]
    fixtures = json.dumps([task.__dict__ for task in TASKS], sort_keys=True).encode("utf-8")
    attempts = []
    per_arm = {}
    for arm in arms:
        per_arm[arm.name] = {"attempted": 0, "resolved": 0}
        if prices is not None:
            per_arm[arm.name].update(
                estimated_total_usd=None, estimated_cost_per_resolved_usd=None
            )
    report = {
        "schema_version": 1,
        "fixture_version": PILOT_VERSION,
        "fixtures_sha256": hashlib.sha256(fixtures).hexdigest(),
        "model_id": None,
        "max_turns": max_turns,
        "scorer": "python_ast_equality",
        "experiment": experiment,
        "arm_config_version": ARM_CONFIG_VERSION,
        "arms": {arm.name: arm.config() for arm in arms},
        "per_arm": per_arm,
        "complete": False,
        "planned_run_ids": [f"{task.task_id}.{arm.name}" for task, arm in plan],
        "attempts": attempts,
    }
    if experiment == "edit-format":
        report["per_format"] = per_arm  # key kept for readers of the original report

    def save_report() -> None:
        staging = output_dir / ".report.json.tmp"
        staging.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        staging.replace(output_dir / "report.json")

    save_report()
    for task, arm in plan:
        model = model_factory()
        if report["model_id"] is None:
            report["model_id"] = model.model_name
            save_report()
        elif report["model_id"] != model.model_name:
            raise ValueError("both arms must use the same model identifier")
        run_id = f"{task.task_id}.{arm.name}"
        trace = output_dir / f"{run_id}.jsonl"
        attempt = await _attempt(task, arm, model, trace, max_turns=max_turns)
        if prices is not None:
            attempt["cost"] = estimate_run(trace, run_id, prices)
        attempts.append(attempt)
        summary = per_arm[arm.name]
        summary["attempted"] += 1
        summary["resolved"] += int(attempt["resolved"])
        save_report()

    if prices is not None:
        for arm in arms:
            summary = per_arm[arm.name]
            estimates = [
                row["cost"]["estimated_cost_usd"] for row in attempts if row["arm"] == arm.name
            ]
            if all(estimate is not None for estimate in estimates):
                total = sum((Decimal(estimate) for estimate in estimates), Decimal(0))
                summary["estimated_total_usd"] = format(total, "f")
                if summary["resolved"]:
                    summary["estimated_cost_per_resolved_usd"] = format(
                        total / summary["resolved"], "f"
                    )
    report["complete"] = True
    save_report()
    return report
