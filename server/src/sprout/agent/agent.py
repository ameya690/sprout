"""The tool-use loop.

Streams the model's text out as it's generated (so TTS can start on the first
phrase) and runs tools between rounds. Messages are appended to the caller's
history only in complete units (an assistant message with its tool_use blocks
together with the matching tool_result message), so cancelling a turn midway
never leaves the history in a shape the API rejects.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any

from sprout.agent.llm import LLM, Message, Stop, TextDelta, ToolCall
from sprout.agent.tools import TOOLS, ToolExecutor

MAX_TOOL_ROUNDS = 3


@dataclass(frozen=True, slots=True)
class FirstToken:
    """Marks the first model output of the turn, text or tool call (latency metric)."""


AgentEvent = TextDelta | FirstToken


class Agent:
    def __init__(self, llm: LLM, tools: ToolExecutor) -> None:
        self.llm = llm
        self.tools = tools

    async def run(self, system: str, history: list[Message]) -> AsyncGenerator[AgentEvent, None]:
        first = True
        for _ in range(MAX_TOOL_ROUNDS + 1):
            text: list[str] = []
            calls: list[ToolCall] = []
            async for ev in self.llm.stream(system, history, TOOLS):
                if first and not isinstance(ev, Stop):
                    first = False
                    yield FirstToken()
                if isinstance(ev, TextDelta):
                    text.append(ev.text)
                    yield ev
                elif isinstance(ev, ToolCall):
                    calls.append(ev)

            assistant: list[dict[str, Any]] = []
            if spoken := "".join(text):
                assistant.append({"type": "text", "text": spoken})
            if not calls:
                if assistant:
                    history.append({"role": "assistant", "content": assistant})
                return

            assistant += [
                {"type": "tool_use", "id": c.id, "name": c.name, "input": c.input} for c in calls
            ]
            results = []
            for c in calls:
                out, is_error = await self.tools.run(c.name, c.input)
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": c.id,
                        "content": out,
                        "is_error": is_error,
                    }
                )
            history.append({"role": "assistant", "content": assistant})
            history.append({"role": "user", "content": results})
            # Separate the spoken text of consecutive rounds.
            if text and not spoken.endswith((" ", "\n")):
                yield TextDelta(" ")
