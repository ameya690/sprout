"""Provider-neutral LLM interface.

Messages use the Anthropic content-block shape (role + list of text / tool_use /
tool_result blocks) as the canonical format; other adapters translate.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol

Message = dict[str, Any]
ToolSpec = dict[str, Any]  # {"name", "description", "input_schema"}


@dataclass(frozen=True, slots=True)
class TextDelta:
    text: str


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    input: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Stop:
    reason: str  # "end_turn" | "tool_use" | "max_tokens" | ...


LLMEvent = TextDelta | ToolCall | Stop


class LLM(Protocol):
    def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> AsyncIterator[LLMEvent]:
        """Stream one assistant message. Text deltas first, then any tool calls, then Stop."""
        ...

    async def complete(self, system: str, prompt: str) -> str:
        """One-shot, non-streaming completion (session summaries)."""
        ...


def text_of(message: Message) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") for b in content or [] if b.get("type") == "text")


def append_user_text(messages: list[Message], text: str) -> None:
    """Append a user turn, merging into the previous one if Sprout never got a word in.

    Happens when the child keeps talking after an endpoint and interrupts Sprout
    before any audio plays: the two halves are one thought.
    """
    if messages and messages[-1]["role"] == "user":
        last = messages[-1]
        content = last["content"]
        if isinstance(content, str):
            last["content"] = f"{content} {text}"
            return
        if all(b.get("type") == "text" for b in content):
            content.append({"type": "text", "text": text})
            return
    messages.append({"role": "user", "content": text})
