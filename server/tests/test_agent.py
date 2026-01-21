from __future__ import annotations

import json
from collections.abc import AsyncIterator

from sprout import safety
from sprout.agent.agent import Agent, FirstToken
from sprout.agent.fake_llm import FakeLLM
from sprout.agent.llm import (
    LLMEvent,
    Message,
    Stop,
    TextDelta,
    ToolCall,
    ToolSpec,
    append_user_text,
)
from sprout.agent.ollama_llm import to_ollama_messages, to_ollama_tools
from sprout.agent.prompts import build_system_prompt
from sprout.agent.tools import TOOLS, ToolExecutor
from sprout.lessons.curriculum import default_curriculum
from sprout.memory.store import MemoryStore


async def collect(agent: Agent, history: list[Message]) -> str:
    out = []
    async for ev in agent.run("system", history):
        if isinstance(ev, TextDelta):
            out.append(ev.text)
    return "".join(out)


async def test_tool_round_trip_keeps_history_well_formed(memory: MemoryStore) -> None:
    tools = ToolExecutor(memory, default_curriculum(), "kid")
    history: list[Message] = [{"role": "user", "content": "my name is Pip"}]
    spoken = await collect(Agent(FakeLLM(), tools), history)

    assert "Hi Pip" in spoken
    assert [m["role"] for m in history] == ["user", "assistant", "user", "assistant"]
    tool_use = history[1]["content"][0]
    tool_result = history[2]["content"][0]
    assert tool_use["type"] == "tool_use" and tool_result["tool_use_id"] == tool_use["id"]
    assert (await memory.get_profile("kid")).name == "Pip"


async def test_first_token_marker_comes_once_before_text(memory: MemoryStore) -> None:
    tools = ToolExecutor(memory, default_curriculum(), "kid")
    events = [
        e async for e in Agent(FakeLLM(), tools).run("s", [{"role": "user", "content": "hi"}])
    ]
    assert isinstance(events[0], FirstToken)
    assert sum(isinstance(e, FirstToken) for e in events) == 1


class LoopingLLM:
    """Always calls a tool; the agent must stop after MAX_TOOL_ROUNDS."""

    def __init__(self) -> None:
        self.rounds = 0

    async def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> AsyncIterator[LLMEvent]:
        self.rounds += 1
        yield ToolCall(id=f"t{self.rounds}", name="get_child_profile", input={})
        yield Stop("tool_use")

    async def complete(self, system: str, prompt: str) -> str:
        return ""


async def test_tool_rounds_are_bounded(memory: MemoryStore) -> None:
    llm = LoopingLLM()
    await collect(Agent(llm, ToolExecutor(memory, default_curriculum(), "kid")), [])
    assert llm.rounds == 4


async def test_unknown_tool_and_bad_args_are_errors_not_crashes(memory: MemoryStore) -> None:
    ex = ToolExecutor(memory, default_curriculum(), "kid")
    out, err = await ex.run("launch_rocket", {})
    assert err and "unknown tool" in out
    out, err = await ex.run("remember_fact", {"key": "age", "value": "old"})
    assert err
    out, err = await ex.run("record_lesson_progress", {"lesson_id": "nope", "correct": True})
    assert err


async def test_lessons_advance_after_two_misses_and_complete(memory: MemoryStore) -> None:
    ex = ToolExecutor(memory, default_curriculum(), "kid")
    started = json.loads((await ex.run("start_lesson", {"lesson_id": "animal-sounds"}))[0])
    assert started["step"] == 1 and started["of"] == 4

    miss = json.loads(
        (await ex.run("record_lesson_progress", {"lesson_id": "animal-sounds", "correct": False}))[
            0
        ]
    )
    assert miss["step"] == 1 and not miss["moved_on"]
    miss = json.loads(
        (await ex.run("record_lesson_progress", {"lesson_id": "animal-sounds", "correct": False}))[
            0
        ]
    )
    assert miss["step"] == 2 and miss["moved_on"]
    for _ in range(3):
        res = json.loads(
            (
                await ex.run(
                    "record_lesson_progress", {"lesson_id": "animal-sounds", "correct": True}
                )
            )[0]
        )
    assert res["completed"] and res["correct"] == 3
    assert [u.status for u in ex.effects.lesson_updates][-1] == "completed"


async def test_start_lesson_picks_by_interest_and_age(memory: MemoryStore) -> None:
    await memory.set_age("kid", 7)
    await memory.add_interest("kid", "dinosaurs")
    ex = ToolExecutor(memory, default_curriculum(), "kid")
    res = json.loads((await ex.run("start_lesson", {}))[0])
    assert res["lesson_id"] == "dinosaur-facts"
    res = json.loads((await ex.run("start_lesson", {"topic": "knitting"}))[0])
    assert res["ok"] is False


async def test_memory_never_stores_more_than_the_caps(memory: MemoryStore) -> None:
    for i in range(20):
        await memory.add_interest("kid", f"thing {i}")
    interests = (await memory.get_profile("kid")).interests
    assert len(interests) == 12 and interests[0] == "thing 19"
    await memory.set_age("kid", 99)
    assert (await memory.get_profile("kid")).age is None


async def test_system_prompt_for_new_and_returning_child(memory: MemoryStore) -> None:
    cur = default_curriculum()
    profile = await memory.start_session("kid", "s1", 60)
    first = build_system_prompt(profile, {}, [], {}, cur)
    assert "don't know their name" in first and "first time" in first

    await memory.set_name("kid", "Ivy")
    await memory.set_fact("kid", "pet", "a cat called Mo")
    await memory.add_summary("kid", "Ivy counted to ten.", keep=5)
    profile = await memory.start_session("kid", "s2", 60)
    again = build_system_prompt(
        profile,
        await memory.get_facts("kid"),
        await memory.get_summaries("kid", 5),
        {},
        cur,
    )
    assert "- Name: Ivy" in again and "- pet: a cat called Mo" in again
    assert "Ivy counted to ten." in again and "greeting them by name" in again


def test_append_user_text_merges_consecutive_user_turns() -> None:
    history: list[Message] = [{"role": "user", "content": "my favorite"}]
    append_user_text(history, "animal is a fox")
    assert history == [{"role": "user", "content": "my favorite animal is a fox"}]
    history.append({"role": "assistant", "content": "Cool!"})
    append_user_text(history, "yes")
    assert len(history) == 3


def test_ollama_translation() -> None:
    history: list[Message] = [
        {"role": "user", "content": "my name is Pip"},
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "t1",
                    "name": "remember_fact",
                    "input": {"key": "name", "value": "Pip"},
                }
            ],
        },
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "{}"}],
        },
    ]
    out = to_ollama_messages("sys", history)
    assert [m["role"] for m in out] == ["system", "user", "assistant", "tool"]
    assert out[2]["tool_calls"][0]["function"]["arguments"] == {"key": "name", "value": "Pip"}
    tools = to_ollama_tools(TOOLS)
    assert {t["function"]["name"] for t in tools} == {t["name"] for t in TOOLS}


def test_safety_filter() -> None:
    assert safety.check("Cows say moo!").ok
    assert safety.check("Hello there, friend.").ok  # "hell" inside "hello" is fine
    for bad in ("That's a gun.", "Visit www.example.com", "Call 555-123-4567", "Keep it a secret"):
        v = safety.check(bad)
        assert not v.ok and v.text == safety.REDIRECT
    assert safety.check("*giggles* Hi! 🌱").text == "Hi!"
