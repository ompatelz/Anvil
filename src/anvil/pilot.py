"""Offline workflow pilot: scripted attempts on fixed synthetic tasks, scored by a trusted fixed check.

This is NOT a model benchmark. No model is called; each "attempt" is a deterministic script played
through the real Agent, proposal tools and checkpoint approve/reject lifecycle. The pilot shows the
workflow and scorer behave as designed (positive and negative controls), nothing about capability.
Scoring never executes any code: it parses the final file and compares its AST to a fixed reference.
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import hashlib
import json
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .agent import Agent, edit_prompt_for_format
from .checkpoints import CheckpointStore
from .models import MockModel, ModelResponse, ToolCall
from .tools import WorkspaceTools
from .trace import JsonlTrace

PILOT_VERSION = "1"
LABEL = "offline workflow pilot (scripted attempts, synthetic tasks; not a model benchmark)"


@dataclass(frozen=True)
class Task:
    task_id: str
    description: str
    buggy: str
    old: str  # the exact buggy snippet (unique in `buggy`)
    new: str  # the correct snippet
    wrong_new: str  # a plausible but incorrect snippet
    reference: str  # fixed expected file content


FILE = "app.py"
TASKS: tuple[Task, ...] = (
    Task("add", "add() returns the wrong result.",
         "def add(a, b):\n    return a - b\n", "a - b", "a + b", "a * b",
         "def add(a, b):\n    return a + b\n"),
    Task("greet", "greet() should return 'Hello, <name>!'.",
         'def greet(name):\n    return "Hello " + name\n',
         '"Hello " + name', '"Hello, " + name + "!"', '"Hello, " + name',
         'def greet(name):\n    return "Hello, " + name + "!"\n'),
    Task("average", "average() truncates instead of returning a true mean.",
         "def average(xs):\n    return sum(xs) // len(xs)\n", "// len", "/ len", "% len",
         "def average(xs):\n    return sum(xs) / len(xs)\n"),
    Task("join_names", "join_names() should separate names with a comma and a space.",
         'def join_names(names):\n    return ",".join(names)\n', '",".join', '", ".join', '" ".join',
         'def join_names(names):\n    return ", ".join(names)\n'),
    Task("is_even", "is_even() is inverted.",
         "def is_even(n):\n    return n % 2 == 1\n", "== 1", "== 0", "!= 0",
         "def is_even(n):\n    return n % 2 == 0\n"),
    Task("clamp", "clamp() swaps its bounds.",
         "def clamp(x, lo, hi):\n    return max(hi, min(lo, x))\n", "max(hi, min(lo, x))",
         "max(lo, min(hi, x))", "min(hi, max(hi, x))",
         "def clamp(x, lo, hi):\n    return max(lo, min(hi, x))\n"),
)

# arm -> (edit format, behaviour, expected_resolved). Positive controls expect True, negatives False.
ARMS: dict[str, tuple[str, str, bool]] = {
    "whole_file_correct": ("whole-file", "correct", True),
    "search_replace_correct": ("search-replace", "correct", True),
    "whole_file_wrong_fix": ("whole-file", "wrong", False),
    "search_replace_bad_old": ("search-replace", "bad_old", False),
    "no_proposal": ("whole-file", "none", False),
    "correct_but_rejected": ("whole-file", "reject", False),
}


def _call(name: str, **arguments: object) -> ModelResponse:
    return ModelResponse(tool_call=ToolCall("c1", name, arguments))


def _script(task: Task, edit_format: str, behaviour: str) -> list[ModelResponse]:
    steps = [_call("read_file", path=FILE)]
    if behaviour != "none":
        if edit_format == "whole-file":
            content = task.buggy.replace(task.old, task.wrong_new if behaviour == "wrong" else task.new)
            steps.append(_call("propose_file_edit", path=FILE, content=content))
        else:
            old = "NOT PRESENT" if behaviour == "bad_old" else task.old
            steps.append(_call("propose_search_replace", path=FILE, old=old, new=task.new))
    return steps + [ModelResponse(content="done")]


def score(final_source: str, reference: str) -> bool:
    """Trusted fixed check: parse only (never execute) and compare ASTs; unparsable counts as unresolved."""
    try:
        return ast.dump(ast.parse(final_source)) == ast.dump(ast.parse(reference))
    except (SyntaxError, ValueError):
        return False


def run_attempt(task: Task, arm: str) -> dict[str, object]:
    edit_format, behaviour, expected = ARMS[arm]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "ws"
        root.mkdir()
        target = root / FILE
        target.write_bytes(task.buggy.encode())  # bytes: no CRLF translation on Windows
        tools = WorkspaceTools(
            root,
            enable_edit_proposals=edit_format == "whole-file",
            enable_search_replace=edit_format == "search-replace",
        )
        prompt, prompt_version = edit_prompt_for_format(edit_format)
        run_id = f"{task.task_id}.{arm}"
        agent = Agent(
            model=MockModel(_script(task, edit_format, behaviour)),
            tools=tools,
            trace=JsonlTrace(Path(tmp) / "trace.jsonl"),
            system_prompt=prompt,
            prompt_version=prompt_version,
        )
        result = asyncio.run(agent.run(task.description, run_id=run_id))
        pending = [c for c in tools.checkpoints.list() if c.run_id == run_id and c.status == "pending"]
        approval = "no_proposal"
        if pending:
            store = CheckpointStore(root)
            if behaviour == "reject":
                store.reject(pending[0].checkpoint_id)
                approval = "rejected"
            else:
                store.approve_and_apply(pending[0].checkpoint_id, confirmed=True)
                approval = "applied"
        resolved = score(target.read_bytes().decode(), task.reference)
    label = "resolved" if resolved else ("wrong_fix" if approval == "applied" else approval)
    if not resolved and approval == "no_proposal" and behaviour != "none":
        label = "edit_failure"
    return {
        "task_id": task.task_id, "arm": arm, "edit_format": edit_format,
        "agent_status": result.status, "turns": result.turns, "approval": approval,
        "resolved": resolved, "expected_resolved": expected, "control_ok": resolved == expected,
        "outcome": label,
    }


def run_pilot() -> dict[str, object]:
    # Sanity: the scorer must reject every pristine buggy file and accept every reference.
    scorer_ok = all(not score(t.buggy, t.reference) and score(t.reference, t.reference) for t in TASKS)
    attempts = [run_attempt(t, arm) for t in TASKS for arm in ARMS]
    per_arm = {}
    for arm in ARMS:
        rows = [a for a in attempts if a["arm"] == arm]
        per_arm[arm] = {"attempts": len(rows), "resolved": sum(bool(a["resolved"]) for a in rows),
                        "expected_resolved": ARMS[arm][2]}
    fixtures = json.dumps([t.__dict__ for t in TASKS] + [ARMS], sort_keys=True).encode()
    ok = scorer_ok and all(a["control_ok"] for a in attempts)
    return {
        "label": LABEL,
        "pilot_version": PILOT_VERSION,
        "fixtures_sha256": hashlib.sha256(fixtures).hexdigest(),
        "aggregate": {
            "tasks": len(TASKS), "attempts": len(attempts),
            "resolved": sum(bool(a["resolved"]) for a in attempts),
            "positive_controls_resolved": sum(bool(a["resolved"]) for a in attempts if a["expected_resolved"]),
            "positive_controls": sum(bool(a["expected_resolved"]) for a in attempts),
            "negative_controls_falsely_resolved": sum(
                bool(a["resolved"]) for a in attempts if not a["expected_resolved"]),
            "negative_controls": sum(not a["expected_resolved"] for a in attempts),
            "scorer_sanity_ok": scorer_ok, "all_controls_ok": ok, "per_arm": per_arm,
        },
        "attempts": attempts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m anvil.pilot", description=LABEL)
    parser.add_argument("--out", type=Path, help="also write the results JSON to this path")
    args = parser.parse_args(argv)
    text = json.dumps(run_pilot(), indent=2, sort_keys=True) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8", newline="\n")
    sys.stdout.write(text)
    return 0 if json.loads(text)["aggregate"]["all_controls_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
