"""Optional adapter from LangChain chat models to Anvil's small model protocol."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .models import Message, ModelResponse, ToolCall, ToolSpec


class LangChainModel:
    """Use LangChain for provider/model interoperability, not agent orchestration.

    Pass a configured LangChain chat model instance. Importing this adapter does
    not require LangChain; the dependency is needed when ``complete`` runs.
    """

    def __init__(
        self,
        chat_model: Any,
        *,
        model_name: str | None = None,
        provider: str | None = None,
        requested_effort: str | None = None,
    ) -> None:
        self.chat_model = chat_model
        # Reproducibility identity only; the manifest records them when set.
        self.provider = provider
        self.requested_effort = requested_effort
        self._model_name = model_name or str(
            getattr(chat_model, "model_name", None)
            or getattr(chat_model, "model", None)
            or type(chat_model).__name__
        )

    @property
    def model_name(self) -> str:
        return self._model_name

    async def complete(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
    ) -> ModelResponse:
        try:
            from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
        except ImportError as exc:
            raise RuntimeError(
                "LangChain model support is optional; install Anvil with the [openai] extra."
            ) from exc

        langchain_messages = [
            self._convert_message(message, AIMessage, HumanMessage, SystemMessage, ToolMessage)
            for message in messages
        ]
        tool_definitions = [
            {"name": spec.name, "description": spec.description, "parameters": spec.parameters}
            for spec in tools
        ]
        response = await self.chat_model.bind_tools(tool_definitions).ainvoke(langchain_messages)
        content = self._text_content(getattr(response, "content", ""))
        calls = self._tool_calls(getattr(response, "tool_calls", ()))
        usage = self._usage(getattr(response, "usage_metadata", None))
        # Keep the provider's structured reasoning alongside its tool calls for replay.
        # Agent traces serialize normalized fields explicitly and omit this object.
        return ModelResponse(
            content=content, tool_calls=calls, usage=usage,
            provider_message=response if self.provider == "openrouter" else None,
        )

    @staticmethod
    def _convert_message(message, ai_message, human_message, system_message, tool_message):
        if message.role == "user":
            return human_message(content=message.content)
        if message.role == "system":
            return system_message(content=message.content)
        if message.role == "tool":
            if not message.tool_call_id:
                raise ValueError("tool result is missing its call ID")
            return tool_message(
                content=message.content,
                tool_call_id=message.tool_call_id,
                name=message.name or "tool",
            )
        if message.role == "assistant":
            if isinstance(message.provider_message, ai_message):
                return message.provider_message
            calls = message.tool_calls or (
                (message.tool_call,) if message.tool_call is not None else ()
            )
            normalized_calls = [
                {"name": call.name, "args": call.arguments, "id": call.call_id, "type": "tool_call"}
                for call in calls
            ]
            return ai_message(content=message.content, tool_calls=normalized_calls)
        raise ValueError(f"unsupported conversation role: {message.role}")

    @staticmethod
    def _tool_calls(raw_calls: object) -> tuple[ToolCall, ...]:
        if not isinstance(raw_calls, Sequence) or isinstance(raw_calls, (str, bytes)):
            raise ValueError("LangChain returned malformed tool calls")
        normalized: list[ToolCall] = []
        for index, call in enumerate(raw_calls, start=1):
            if not isinstance(call, Mapping):
                raise ValueError("LangChain returned a non-object tool call")
            name = call.get("name")
            arguments = call.get("args", {})
            call_id = call.get("id") or f"langchain-call-{index}"
            if not isinstance(name, str) or not isinstance(arguments, Mapping):
                raise ValueError("LangChain returned an invalid tool name or arguments")
            normalized.append(
                ToolCall(
                    call_id=str(call_id),
                    name=name,
                    arguments=dict(arguments),
                )
            )
        return tuple(normalized)

    @staticmethod
    def _text_content(content: object) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, Sequence) and not isinstance(content, (str, bytes)):
            text_parts = [
                block["text"]
                for block in content
                if isinstance(block, Mapping) and isinstance(block.get("text"), str)
            ]
            return "\n".join(text_parts)
        return ""

    @staticmethod
    def _usage(metadata: object) -> dict[str, int] | None:
        if not isinstance(metadata, Mapping):
            return None
        usage = {
            key: value
            for key in ("input_tokens", "output_tokens", "total_tokens")
            if isinstance((value := metadata.get(key)), int)
        }
        return usage or None
