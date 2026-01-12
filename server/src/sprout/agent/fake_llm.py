"""A scripted, rule-based stand-in for the LLM.

Not a chatbot: just enough pattern matching to exercise every path the real
model takes (plain replies, each tool, multi-round tool use) deterministically
and offline. Replies stream word by word like a real model.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from typing import Any

from sprout.agent.llm import LLMEvent, Message, Stop, TextDelta, ToolCall, ToolSpec, text_of

_NAME = re.compile(r"\bmy name is (\w+)|\bi'?m called (\w+)", re.I)
_LIKE = re.compile(r"\bi (?:really )?(?:like|love) ([\w ]+)", re.I)
_AGE = re.compile(r"\bi'?m (\w+) years? old|\bi am (\w+) years? old", re.I)
_WORDS = {"three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}


def _active_lesson(messages: list[Message], system: str) -> str | None:
    """The lesson in progress: from the latest lesson tool result in history or, if the
    history was rewritten by a barge-in, from the lesson state in the system prompt."""
    for m in reversed(messages):
        content = m["content"]
        if not isinstance(content, list):
            continue
        for b in content:
            if b.get("type") != "tool_result":
                continue
            data = json.loads(b["content"])
            if "lesson_id" in data or "completed" in data:
                return None if data.get("completed") else str(data.get("lesson_id"))
    found = re.search(r"\(([\w-]+)\): stopped at step", system)
    return found.group(1) if found else None


class FakeLLM:
    def __init__(self, token_delay_s: float = 0.0, first_token_delay_s: float = 0.0) -> None:
        self.token_delay_s = token_delay_s
        self.first_token_delay_s = first_token_delay_s
        self.calls: list[tuple[str, list[Message]]] = []
        self._ids = 0

    async def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> AsyncIterator[LLMEvent]:
        self.calls.append((system, [dict(m) for m in messages]))
        if self.first_token_delay_s:
            await asyncio.sleep(self.first_token_delay_s)
        text, calls = self._decide(system, messages)
        for i, word in enumerate(text.split(" ")):
            if self.token_delay_s:
                await asyncio.sleep(self.token_delay_s)
            yield TextDelta(word if i == 0 else " " + word)
        for c in calls:
            yield c
        yield Stop("tool_use" if calls else "end_turn")

    async def complete(self, system: str, prompt: str) -> str:
        said = [
            line[len("Child: ") :] for line in prompt.splitlines() if line.startswith("Child: ")
        ]
        return "The child said: " + "; ".join(f'"{s}"' for s in said)[:200] + "."

    # ---------------------------------------------------------------- rules

    def _call(self, name: str, **args: Any) -> ToolCall:
        self._ids += 1
        return ToolCall(id=f"toolu_fake_{self._ids}", name=name, input=args)

    def _decide(self, system: str, messages: list[Message]) -> tuple[str, list[ToolCall]]:
        last = messages[-1]
        content = last["content"]
        if isinstance(content, list) and any(b.get("type") == "tool_result" for b in content):
            return self._after_tools(messages, content), []

        said = text_of(last).strip()
        low = said.lower()
        known_name = re.search(r"- Name: (\w+)", system)

        if any(w in low for w in ("bye", "goodbye", "stop now")):
            name = known_name.group(1) if known_name else "friend"
            return f"Bye bye, {name}! Talk soon.", [self._call("end_session", reason="goodbye")]
        if m := _NAME.search(said):
            name = (m.group(1) or m.group(2)).capitalize()
            return "", [self._call("remember_fact", key="name", value=name)]
        if m := _AGE.search(said):
            raw = (m.group(1) or m.group(2)).lower()
            age = str(_WORDS.get(raw, raw))
            return "", [self._call("remember_fact", key="age", value=age)]
        if re.match(r"(hi|hello|hey)\b", low) and known_name and not _NAME.search(said):
            likes = re.search(r"- Likes: ([^,\n]+)", system)
            nudge = f" Still thinking about {likes.group(1)}?" if likes else ""
            return f"Welcome back, {known_name.group(1)}!{nudge}", []
        if any(w in low for w in ("lesson", "teach me", "play a game", "learn")):
            topic = low.split("about", 1)[1].strip(" ?.!") if "about" in low else None
            return "", [self._call("start_lesson", **({"topic": topic} if topic else {}))]
        if (lesson_id := _active_lesson(messages, system)) and len(low) < 40:
            return "", [self._call("record_lesson_progress", lesson_id=lesson_id, correct=True)]
        if m := _LIKE.search(said):
            thing = m.group(1).strip()
            return f"Ooh, {thing}! That's so cool.", [
                self._call("remember_fact", key="interest", value=thing)
            ]
        if not said:
            return "Hmm, I didn't catch that. Can you say it again?", []
        if known_name:
            return f"That's really interesting, {known_name.group(1)}. Tell me more!", []
        return "That's really interesting! What's your name?", []

    def _after_tools(self, messages: list[Message], results: list[dict[str, Any]]) -> str:
        call_names = {
            b["id"]: b["name"]
            for b in messages[-2]["content"]
            if isinstance(b, dict) and b.get("type") == "tool_use"
        }
        for r in results:
            name = call_names.get(r["tool_use_id"], "")
            data = json.loads(r["content"])
            if name == "remember_fact":
                (key, value), *_ = data["remembered"].items()
                if key == "name":
                    return f"Hi {value}! What a lovely name. What do you like to do?"
                if key == "age":
                    return f"Wow, {value} years old! That's a great age."
                return "Which one is your favorite?" if key == "interest" else "Cool!"
            if name in ("start_lesson", "record_lesson_progress"):
                if data.get("completed"):
                    return "You did it! You finished the whole lesson. High five!"
                if "ask" in data:
                    prefix = "Great job! " if name == "record_lesson_progress" else "Let's play! "
                    return prefix + str(data["ask"])
                return "Let's just chat about that instead."
        return ""  # e.g. end_session: the goodbye was already said
