"""Everything Sprout remembers, in Redis.

Key layout (all under ``sprout:``):

    child:{id}:profile      HASH   name, age, interests (JSON), created_at, sessions
    child:{id}:facts        HASH   free-form things the child told us ("pet" -> "a dog called Pip")
    child:{id}:lessons      HASH   lesson_id -> JSON {step, completed, correct, attempts, ...}
    child:{id}:lesson_log   LIST   newest-first JSON events, capped
    child:{id}:summaries    LIST   newest-first session summaries, capped
    session:{sid}           HASH   live session state, TTL
    session:{sid}:history   STRING JSON message list, TTL (debugging / reconnect)
    metrics:turns           STREAM per-turn latency marks
    metrics:ratings         STREAM tester naturalness ratings

Per-child data never expires on its own; a parent deletes it with
``DELETE /v1/parent/children/{id}`` (see ``forget_child``).
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from typing import Any

from redis.asyncio import Redis

P = "sprout"
MAX_INTERESTS = 12
MAX_FACTS = 40
LESSON_LOG_LEN = 200
STREAM_MAXLEN = 50_000


@dataclass(slots=True)
class ChildProfile:
    child_id: str
    name: str | None = None
    age: int | None = None
    interests: list[str] = field(default_factory=list)
    sessions: int = 0


@dataclass(slots=True)
class LessonState:
    lesson_id: str
    step: int = 0
    completed: bool = False
    correct: int = 0
    attempts: int = 0


class MemoryStore:
    def __init__(self, redis: Redis) -> None:
        self.r = redis

    @staticmethod
    def _k(*parts: str) -> str:
        return ":".join((P, *parts))

    # ------------------------------------------------------------ profile

    async def get_profile(self, child_id: str) -> ChildProfile:
        h = await self.r.hgetall(self._k("child", child_id, "profile"))
        return ChildProfile(
            child_id=child_id,
            name=h.get("name") or None,
            age=int(h["age"]) if h.get("age") else None,
            interests=json.loads(h.get("interests") or "[]"),
            sessions=int(h.get("sessions") or 0),
        )

    async def start_session(
        self, child_id: str, session_id: str, ttl_s: int, mouth_sync: str = "tuned"
    ) -> ChildProfile:
        key = self._k("child", child_id, "profile")
        async with self.r.pipeline(transaction=True) as p:
            p.hsetnx(key, "created_at", str(int(time.time())))
            p.hincrby(key, "sessions", 1)
            p.hset(
                self._k("session", session_id),
                mapping={
                    "child_id": child_id,
                    "started_at": str(int(time.time())),
                    "mouth_sync": mouth_sync,
                },
            )
            p.expire(self._k("session", session_id), ttl_s)
            await p.execute()
        return await self.get_profile(child_id)

    async def set_name(self, child_id: str, name: str) -> None:
        await self.r.hset(self._k("child", child_id, "profile"), "name", name.strip()[:40])

    async def set_age(self, child_id: str, age: int) -> None:
        if 2 <= age <= 12:
            await self.r.hset(self._k("child", child_id, "profile"), "age", str(age))

    async def add_interest(self, child_id: str, interest: str) -> list[str]:
        profile = await self.get_profile(child_id)
        interest = interest.strip().lower()[:40]
        interests = [i for i in profile.interests if i != interest]
        interests = [interest, *interests][:MAX_INTERESTS]  # most recent first
        await self.r.hset(self._k("child", child_id, "profile"), "interests", json.dumps(interests))
        return interests

    # ------------------------------------------------------------ facts

    async def set_fact(self, child_id: str, key: str, value: str) -> None:
        k = self._k("child", child_id, "facts")
        if await self.r.hlen(k) >= MAX_FACTS and not await self.r.hexists(k, key):
            return  # bounded on purpose: the prompt carries all of these
        await self.r.hset(k, key.strip().lower()[:40], value.strip()[:200])

    async def get_facts(self, child_id: str) -> dict[str, str]:
        result: dict[str, str] = await self.r.hgetall(self._k("child", child_id, "facts"))
        return result

    # ------------------------------------------------------------ lessons

    async def get_lesson(self, child_id: str, lesson_id: str) -> LessonState:
        raw = await self.r.hget(self._k("child", child_id, "lessons"), lesson_id)
        data: dict[str, Any] = json.loads(raw) if raw else {}
        return LessonState(
            lesson_id=lesson_id,
            step=int(data.get("step", 0)),
            completed=bool(data.get("completed", False)),
            correct=int(data.get("correct", 0)),
            attempts=int(data.get("attempts", 0)),
        )

    async def save_lesson(self, child_id: str, st: LessonState, event: str) -> None:
        now = int(time.time())
        payload = {
            "step": st.step,
            "completed": st.completed,
            "correct": st.correct,
            "attempts": st.attempts,
            "updated_at": now,
        }
        log = {"lesson_id": st.lesson_id, "event": event, "step": st.step, "at": now}
        async with self.r.pipeline(transaction=True) as p:
            p.hset(self._k("child", child_id, "lessons"), st.lesson_id, json.dumps(payload))
            p.lpush(self._k("child", child_id, "lesson_log"), json.dumps(log))
            p.ltrim(self._k("child", child_id, "lesson_log"), 0, LESSON_LOG_LEN - 1)
            await p.execute()

    async def all_lessons(self, child_id: str) -> dict[str, LessonState]:
        raw = await self.r.hgetall(self._k("child", child_id, "lessons"))
        out: dict[str, LessonState] = {}
        for lesson_id, js in raw.items():
            d = json.loads(js)
            out[lesson_id] = LessonState(
                lesson_id, d["step"], d["completed"], d["correct"], d["attempts"]
            )
        return out

    # ------------------------------------------------------------ session summaries

    async def add_summary(self, child_id: str, summary: str, keep: int) -> None:
        k = self._k("child", child_id, "summaries")
        entry = json.dumps({"at": int(time.time()), "text": summary})
        async with self.r.pipeline(transaction=True) as p:
            p.lpush(k, entry)
            p.ltrim(k, 0, keep - 1)
            await p.execute()

    async def get_summaries(self, child_id: str, n: int) -> list[str]:
        raw = await self.r.lrange(self._k("child", child_id, "summaries"), 0, n - 1)
        return [json.loads(x)["text"] for x in raw]

    # ------------------------------------------------------------ live session

    async def get_session(self, session_id: str) -> dict[str, str]:
        result: dict[str, str] = await self.r.hgetall(self._k("session", session_id))
        return result

    async def save_history(
        self, session_id: str, messages: list[dict[str, Any]], ttl_s: int
    ) -> None:
        await self.r.set(self._k("session", session_id, "history"), json.dumps(messages), ex=ttl_s)

    # ------------------------------------------------------------ metrics

    async def record_turn(self, fields: dict[str, str | float | int]) -> None:
        await self.r.xadd(
            self._k("metrics", "turns"),
            {k: str(v) for k, v in fields.items()},
            maxlen=STREAM_MAXLEN,
            approximate=True,
        )

    async def record_rating(self, fields: dict[str, str | float | int]) -> None:
        await self.r.xadd(
            self._k("metrics", "ratings"),
            {k: str(v) for k, v in fields.items()},
            maxlen=STREAM_MAXLEN,
            approximate=True,
        )

    # ------------------------------------------------------------ parent controls

    async def export_child(self, child_id: str) -> dict[str, Any]:
        profile = await self.get_profile(child_id)
        return {
            "profile": {
                "name": profile.name,
                "age": profile.age,
                "interests": profile.interests,
                "sessions": profile.sessions,
            },
            "facts": await self.get_facts(child_id),
            "lessons": {k: asdict(v) for k, v in (await self.all_lessons(child_id)).items()},
            "summaries": await self.get_summaries(child_id, 50),
        }

    async def forget_child(self, child_id: str) -> int:
        keys = [k async for k in self.r.scan_iter(match=self._k("child", child_id, "*"))]
        return int(await self.r.delete(*keys)) if keys else 0
