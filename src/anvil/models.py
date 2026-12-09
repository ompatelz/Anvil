"""Small model interface and deterministic mock used by the first vertical slice."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, Sequence


@dataclass(frozen=True)
class ToolCall:
    """A structured tool request returned by a model."""

    call_id: str
    name: str
    arguments: dict[str, object]


@dataclass(frozen=True)
class ToolSpec:
    """Provider-neutral description of a tool available to the model."""

    name: str
    description: str
    parameters: dict[str, object]


@dataclass(frozen=True)
class Message:
    """One message in the provider-neutral conversation history."""

    role: str
    content: str
    name: str | None = None
    tool_call_id: str | None = None
    tool_call: ToolCall | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    provider_message: object | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class ModelResponse:
    """Normalized model response; usage is absent for the local mock."""

    content: str = ""
    tool_call: ToolCall | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    usage: dict[str, int] | None = None
    provider_message: object | None = field(default=None, repr=False, compare=False)

    @property
    def requested_tool_calls(self) -> tuple[ToolCall, ...]:
        """Return normalized calls while keeping the single-call mock API simple."""
        if self.tool_calls:
            return self.tool_calls
        if self.tool_call is not None:
            return (self.tool_call,)
        return ()


class Model(Protocol):
    """Interface implemented by mock and future hosted-model adapters."""

    @property
    def model_name(self) -> str: ...

    async def complete(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
    ) -> ModelResponse: ...


@dataclass
class MockModel:
    """Return a fixed response sequence without network or API credentials."""

    responses: Sequence[ModelResponse]
    model_name: str = "mock/scripted-v1"
    calls: list[list[Message]] = field(default_factory=list, init=False)
    _index: int = field(default=0, init=False, repr=False)

    async def complete(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
    ) -> ModelResponse:
        del tools  # The scripted mock does not need to inspect provider schemas.
        self.calls.append(list(messages))
        if self._index >= len(self.responses):
            raise RuntimeError("mock response sequence is exhausted")
        response = self.responses[self._index]
        self._index += 1
        return response
