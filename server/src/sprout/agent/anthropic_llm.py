"""Claude via the Anthropic Messages API, streaming with tool use."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, cast

from anthropic import AsyncAnthropic

from sprout.agent.llm import LLMEvent, Message, Stop, TextDelta, ToolCall, ToolSpec


class AnthropicLLM:
    def __init__(self, api_key: str, model: str, max_tokens: int) -> None:
        # Fail fast on a dead network rather than leaving a child waiting.
        self._client = AsyncAnthropic(api_key=api_key, timeout=15.0, max_retries=1)
        self._model = model
        self._max_tokens = max_tokens

    async def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> AsyncIterator[LLMEvent]:
        async with self._client.messages.stream(
            model=self._model,
            max_tokens=self._max_tokens,
            # The system prompt is stable for a whole session (persona + this
            # child's memory), so mark it cacheable.
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=cast(Any, messages),
            tools=cast(Any, tools),
        ) as stream:
            async for event in stream:
                if event.type == "text":
                    yield TextDelta(event.text)
            final = await stream.get_final_message()

        for block in final.content:
            if block.type == "tool_use":
                yield ToolCall(id=block.id, name=block.name, input=dict(cast(Any, block.input)))
        yield Stop(final.stop_reason or "end_turn")

    async def complete(self, system: str, prompt: str) -> str:
        resp = await self._client.messages.create(
            model=self._model,
            max_tokens=400,
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        return "".join(b.text for b in resp.content if b.type == "text").strip()
