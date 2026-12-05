"""Bounded asynchronous model/tool loop for Anvil's first vertical slice."""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass
from typing import Literal

from .models import Message, Model, ToolCall
from .tools import WorkspaceTools
from .trace import JsonlTrace


RunStatus = Literal["completed", "max_turns", "no_progress", "model_error", "timeout"]


@dataclass(frozen=True)
class RunResult:
    run_id: str
    status: RunStatus
    final_message: str
    turns: int


class Agent:
    """Coordinate a model, read-only workspace tools, and an append-only trace."""

    def __init__(
        self,
        *,
        model: Model,
        tools: WorkspaceTools,
        trace: JsonlTrace,
        max_turns: int = 8,
        max_repeated_tool_calls: int = 3,
        model_timeout_seconds: float = 120.0,
    ) -> None:
        if max_turns < 1:
            raise ValueError("max_turns must be positive")
        if max_repeated_tool_calls < 1:
            raise ValueError("max_repeated_tool_calls must be positive")
        if model_timeout_seconds <= 0:
            raise ValueError("model_timeout_seconds must be positive")
        self.model = model
        self.tools = tools
        self.trace = trace
        self.max_turns = max_turns
        self.max_repeated_tool_calls = max_repeated_tool_calls
        self.model_timeout_seconds = model_timeout_seconds

    async def run(self, task: str) -> RunResult:
        if not task.strip():
            raise ValueError("task must not be empty")
        run_id = str(uuid.uuid4())
        messages = [Message(role="user", content=task)]
        self.trace.emit(
            run_id=run_id,
            event_type="run_started",
            model=self.model.model_name,
            data={"task": task, "max_turns": self.max_turns},
        )
        last_signature: str | None = None
        repeat_count = 0

        for turn in range(1, self.max_turns + 1):
            self.trace.emit(
                run_id=run_id,
                event_type="model_request",
                model=self.model.model_name,
                data={
                    "turn": turn,
                    "messages": [self._message_data(message) for message in messages],
                    "tools": [spec.name for spec in self.tools.specs],
                },
            )
            try:
                response = await asyncio.wait_for(
                    self.model.complete(messages, self.tools.specs),
                    timeout=self.model_timeout_seconds,
                )
            except TimeoutError:
                detail = f"model call exceeded {self.model_timeout_seconds:g} seconds"
                self.trace.emit(
                    run_id=run_id,
                    event_type="timeout",
                    model=self.model.model_name,
                    data={"turn": turn, "reason": "model_timeout", "limit_seconds": self.model_timeout_seconds},
                )
                return self._finish(run_id, "timeout", detail, turn)
            except Exception as exc:
                detail = f"{type(exc).__name__}: {exc}"[:1_000]
                self.trace.emit(
                    run_id=run_id,
                    event_type="model_error",
                    model=self.model.model_name,
                    data={"turn": turn, "error": detail},
                )
                return self._finish(run_id, "model_error", detail, turn)

            self.trace.emit(
                run_id=run_id,
                event_type="model_response",
                model=self.model.model_name,
                data={
                    "turn": turn,
                    "content": response.content,
                    "tool_call": self._tool_call_data(response.tool_call),
                    "usage": response.usage,
                },
            )
            if response.tool_call is None:
                if not response.content.strip():
                    return self._finish(run_id, "model_error", "model returned an empty response", turn)
                return self._finish(run_id, "completed", response.content, turn)

            call = response.tool_call
            signature = json.dumps(
                {"name": call.name, "arguments": call.arguments},
                sort_keys=True,
                separators=(",", ":"),
            )
            if signature == last_signature:
                repeat_count += 1
            else:
                last_signature = signature
                repeat_count = 1
            if repeat_count > self.max_repeated_tool_calls:
                message = "Stopped after repeated identical tool calls."
                self.trace.emit(
                    run_id=run_id,
                    event_type="stop",
                    model=self.model.model_name,
                    data={"turn": turn, "reason": "no_progress"},
                )
                return self._finish(run_id, "no_progress", message, turn)

            messages.append(
                Message(role="assistant", content=response.content, tool_call=call)
            )
            self.trace.emit(
                run_id=run_id,
                event_type="tool_call",
                model=self.model.model_name,
                data={"turn": turn, **self._tool_call_data(call)},
            )
            outcome = await asyncio.to_thread(self.tools.execute, call.name, call.arguments)
            self.trace.emit(
                run_id=run_id,
                event_type="tool_result",
                model=self.model.model_name,
                data={
                    "turn": turn,
                    "call_id": call.call_id,
                    "name": call.name,
                    "ok": outcome.ok,
                    "output": outcome.output,
                },
            )
            messages.append(
                Message(
                    role="tool",
                    name=call.name,
                    tool_call_id=call.call_id,
                    content=outcome.output,
                )
            )

        message = f"Stopped after reaching the {self.max_turns}-turn limit."
        self.trace.emit(
            run_id=run_id,
            event_type="stop",
            model=self.model.model_name,
            data={"turn": self.max_turns, "reason": "max_turns"},
        )
        return self._finish(run_id, "max_turns", message, self.max_turns)

    def _finish(self, run_id: str, status: RunStatus, message: str, turns: int) -> RunResult:
        result = RunResult(run_id, status, message, turns)
        self.trace.emit(
            run_id=run_id,
            event_type="run_finished",
            model=self.model.model_name,
            data={
                "status": result.status,
                "final_message": result.final_message,
                "turns": result.turns,
            },
        )
        return result

    @staticmethod
    def _tool_call_data(call: ToolCall | None) -> dict[str, object] | None:
        if call is None:
            return None
        return {"call_id": call.call_id, "name": call.name, "arguments": call.arguments}

    @classmethod
    def _message_data(cls, message: Message) -> dict[str, object]:
        return {
            "role": message.role,
            "content": message.content,
            "name": message.name,
            "tool_call_id": message.tool_call_id,
            "tool_call": cls._tool_call_data(message.tool_call),
        }
