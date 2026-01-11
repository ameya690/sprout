from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources


@dataclass(frozen=True, slots=True)
class Step:
    ask: str
    answer: str


@dataclass(frozen=True, slots=True)
class Lesson:
    id: str
    title: str
    topics: tuple[str, ...]
    ages: tuple[int, int]
    steps: tuple[Step, ...]

    def fits_age(self, age: int | None) -> bool:
        return age is None or self.ages[0] <= age <= self.ages[1]


class Curriculum:
    def __init__(self, lessons: list[Lesson]) -> None:
        self.lessons = {lesson.id: lesson for lesson in lessons}

    @classmethod
    def from_json(cls, raw: str) -> Curriculum:
        data = json.loads(raw)
        return cls(
            [
                Lesson(
                    id=item["id"],
                    title=item["title"],
                    topics=tuple(item["topics"]),
                    ages=(item["ages"][0], item["ages"][1]),
                    steps=tuple(Step(**s) for s in item["steps"]),
                )
                for item in data["lessons"]
            ]
        )

    def get(self, lesson_id: str) -> Lesson | None:
        return self.lessons.get(lesson_id)

    def pick(
        self,
        topic: str | None,
        age: int | None,
        interests: list[str],
        completed: set[str],
    ) -> Lesson | None:
        """Best next lesson: matches the topic (or the child's interests), fits their age,
        and hasn't been completed. Falls back to a completed one rather than nothing."""
        wanted = {w.lower() for w in ([topic] if topic else interests)}

        def score(lesson: Lesson) -> tuple[int, int, int]:
            topical = any(
                w in t or t in w for w in wanted for t in (*lesson.topics, lesson.title.lower())
            )
            return (int(lesson.id not in completed), int(topical), int(lesson.fits_age(age)))

        ranked = sorted(self.lessons.values(), key=score, reverse=True)
        if not ranked:
            return None
        best = ranked[0]
        if topic and not score(best)[1]:
            return None  # asked for something we don't teach; let the model improvise
        return best

    def catalogue(self) -> str:
        return "\n".join(
            f"- {lesson.id}: {lesson.title} (ages {lesson.ages[0]}-{lesson.ages[1]})"
            for lesson in self.lessons.values()
        )


@lru_cache
def default_curriculum() -> Curriculum:
    raw = resources.files("sprout.lessons").joinpath("curriculum.json").read_text("utf-8")
    return Curriculum.from_json(raw)
