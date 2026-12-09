"""Opt-in deterministic history window: keep system + task and the last N complete turns.

A turn is one assistant message plus every tool response that answers it, so a multi-call
turn is never split. This is truncation only: nothing is summarized and no model is called.
"""

from __future__ import annotations

from collections.abc import Sequence

from .models import Message

PREFIX_MESSAGES = 2  # system prompt + task


def window_history(
    messages: Sequence[Message], keep_turns: int
) -> tuple[list[Message], dict[str, int]]:
    """Return the windowed messages and counts of what was omitted."""
    if keep_turns < 1:
        raise ValueError("keep_turns must be positive")
    prefix, rest = list(messages[:PREFIX_MESSAGES]), messages[PREFIX_MESSAGES:]
    turns: list[list[Message]] = []
    for message in rest:
        if message.role == "tool":
            if not turns:
                raise ValueError("tool message without a preceding assistant request")
            turns[-1].append(message)
        else:
            turns.append([message])
    dropped = turns[:-keep_turns]
    kept = turns[len(dropped):]
    summary = {
        "kept_turns": len(kept),
        "omitted_turns": len(dropped),
        "omitted_messages": sum(len(t) for t in dropped),
    }
    return prefix + [m for t in kept for m in t], summary
