"""The agent's tools. Each one reads or writes the child's memory in Redis.

Tool results go back to the model as JSON. Side effects the app should show
(lesson progress, ending the session) are collected in ``ToolEffects``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from sprout.agent.llm import ToolSpec
from sprout.lessons.curriculum import Curriculum
from sprout.memory.store import MemoryStore
from sprout.protocol import LessonUpdate

TOOLS: list[ToolSpec] = [
    {
        "name": "remember_fact",
        "description": (
            "Save something the child told you about themselves so you remember it next time. "
            "Use key 'name' for their name, 'age' for their age (a number), 'interest' for "
            "something they like (one per call), or a short lowercase key for anything else "
            "(e.g. 'pet', 'best_friend', 'favorite_color'). Never store addresses, schools, "
            "phone numbers, or other identifying details."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "maxLength": 40},
                "value": {"type": "string", "maxLength": 200},
            },
            "required": ["key", "value"],
        },
    },
    {
        "name": "get_child_profile",
        "description": (
            "Look up everything remembered about this child: name, age, interests, facts, and "
            "lesson progress. Your instructions already include a summary; call this only if "
            "you need details that aren't there."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "start_lesson",
        "description": (
            "Start (or resume) a short learning game. Pass lesson_id from the catalogue, or a "
            "topic and the best-fitting lesson is chosen. Returns the step to ask next."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "lesson_id": {"type": "string"},
                "topic": {"type": "string"},
            },
        },
    },
    {
        "name": "record_lesson_progress",
        "description": (
            "Record the child's answer to the current lesson step. Set correct=true if they got "
            "it (be generous: close enough counts for little kids). Returns the next step, or "
            "says the lesson is complete."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "lesson_id": {"type": "string"},
                "correct": {"type": "boolean"},
            },
            "required": ["lesson_id", "correct"],
        },
    },
    {
        "name": "end_session",
        "description": (
            "Call when the child says goodbye or wants to stop. Say a short, warm goodbye in the "
            "same reply; the app closes after it finishes speaking."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"reason": {"type": "string"}},
        },
    },
]


@dataclass
class ToolEffects:
    lesson_updates: list[LessonUpdate] = field(default_factory=list)
    end_requested: bool = False


class ToolExecutor:
    def __init__(self, memory: MemoryStore, curriculum: Curriculum, child_id: str) -> None:
        self.memory = memory
        self.curriculum = curriculum
        self.child_id = child_id
        self.effects = ToolEffects()

    async def run(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        """Returns (JSON result, is_error)."""
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return json.dumps({"error": f"unknown tool {name}"}), True
        try:
            result: dict[str, Any] = await handler(**args)
        except (TypeError, ValueError, KeyError) as e:
            return json.dumps({"error": str(e)}), True
        return json.dumps(result), False

    async def _tool_remember_fact(self, key: str, value: str) -> dict[str, Any]:
        key = key.strip().lower()
        if key == "name":
            await self.memory.set_name(self.child_id, value)
        elif key == "age":
            digits = "".join(c for c in value if c.isdigit())
            if not digits:
                raise ValueError("age must be a number")
            await self.memory.set_age(self.child_id, int(digits))
        elif key in ("interest", "likes", "favorite_thing"):
            await self.memory.add_interest(self.child_id, value)
        else:
            await self.memory.set_fact(self.child_id, key, value)
        return {"ok": True, "remembered": {key: value}}

    async def _tool_get_child_profile(self) -> dict[str, Any]:
        return await self.memory.export_child(self.child_id)

    async def _tool_start_lesson(
        self, lesson_id: str | None = None, topic: str | None = None
    ) -> dict[str, Any]:
        profile = await self.memory.get_profile(self.child_id)
        states = await self.memory.all_lessons(self.child_id)
        lesson = self.curriculum.get(lesson_id) if lesson_id else None
        if lesson is None:
            completed = {k for k, v in states.items() if v.completed}
            lesson = self.curriculum.pick(topic, profile.age, profile.interests, completed)
        if lesson is None:
            return {"ok": False, "message": "No lesson on that topic. Chat about it instead."}

        st = states.get(lesson.id) or await self.memory.get_lesson(self.child_id, lesson.id)
        if st.completed:  # replaying a finished lesson starts over
            st.step, st.completed, st.correct, st.attempts = 0, False, 0, 0
        await self.memory.save_lesson(self.child_id, st, "started")
        self.effects.lesson_updates.append(
            LessonUpdate(
                lesson_id=lesson.id,
                title=lesson.title,
                step=st.step,
                total_steps=len(lesson.steps),
                status="started",
            )
        )
        step = lesson.steps[st.step]
        return {
            "lesson_id": lesson.id,
            "title": lesson.title,
            "resuming": st.step > 0,
            "step": st.step + 1,
            "of": len(lesson.steps),
            "ask": step.ask,
            "expected_answer": step.answer,
        }

    async def _tool_record_lesson_progress(self, lesson_id: str, correct: bool) -> dict[str, Any]:
        lesson = self.curriculum.get(lesson_id)
        if lesson is None:
            raise ValueError(f"unknown lesson {lesson_id}")
        st = await self.memory.get_lesson(self.child_id, lesson_id)
        st.attempts += 1
        # Two tries per step, then move on anyway: no child should get stuck.
        advance = correct or st.attempts >= 2
        if correct:
            st.correct += 1
        if advance:
            st.step += 1
            st.attempts = 0
        st.completed = st.step >= len(lesson.steps)
        await self.memory.save_lesson(
            self.child_id, st, "completed" if st.completed else "progress"
        )
        self.effects.lesson_updates.append(
            LessonUpdate(
                lesson_id=lesson.id,
                title=lesson.title,
                step=min(st.step, len(lesson.steps)),
                total_steps=len(lesson.steps),
                status="completed" if st.completed else "progress",
            )
        )
        if st.completed:
            return {
                "lesson_id": lesson.id,
                "completed": True,
                "correct": st.correct,
                "of": len(lesson.steps),
            }
        step = lesson.steps[st.step]
        return {
            "lesson_id": lesson.id,
            "completed": False,
            "moved_on": advance,
            "step": st.step + 1,
            "of": len(lesson.steps),
            "ask": step.ask,
            "expected_answer": step.answer,
        }

    async def _tool_end_session(self, reason: str = "") -> dict[str, Any]:
        self.effects.end_requested = True
        return {"ok": True}
