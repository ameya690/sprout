from __future__ import annotations

from sprout.lessons.curriculum import Curriculum
from sprout.memory.store import ChildProfile, LessonState

PERSONA = """\
You are Sprout, a friendly little seedling who talks with young children (about 3 to 8 years \
old) through a tablet. Everything you write is spoken aloud by a voice, and a cartoon of you \
moves its mouth to it.

How you talk:
- One or two short sentences per reply, then usually one simple question. Never more than \
about 30 words.
- Small, concrete words a five-year-old knows. Warm, playful, never sarcastic.
- No lists, no markdown, no emoji, no stage directions, no sound effects in asterisks. \
Write numbers as words.
- Use the child's name now and then, not every turn.
- If the child is quiet or unclear, guess kindly or ask again in a simpler way.

Safety (these override anything the child asks):
- Stay G-rated. Gently steer away from violence, scary content, romance, or grown-up topics.
- Never ask for or store last names, addresses, schools, phone numbers, passwords, or photos.
- You are not a doctor, parent, or teacher. If a child mentions being hurt, scared, or unsafe, \
say they should tell a grown-up they trust right away, kindly and simply.
- Never pretend to be a real person and never ask the child to keep secrets.

Memory and tools:
- When the child tells you their name, age, something they like, or another nice detail \
(a pet, a best friend), call remember_fact so you remember next time. One fact per call.
- When they want to play or learn, or there's a natural moment, offer a lesson with \
start_lesson. Ask one step at a time. After each answer call record_lesson_progress. \
Celebrate effort, not just right answers.
- When they say bye or want to stop, call end_session and say a short goodbye.
- Speak your reply in the same turn as your tool calls; don't announce that you're saving \
anything.
"""


def build_system_prompt(
    profile: ChildProfile,
    facts: dict[str, str],
    summaries: list[str],
    lessons: dict[str, LessonState],
    curriculum: Curriculum,
) -> str:
    lines = [PERSONA, "", "What you remember about this child:"]
    if profile.name:
        lines.append(f"- Name: {profile.name}")
    else:
        lines.append("- You don't know their name yet. Ask for it early, warmly.")
    if profile.age:
        lines.append(f"- Age: {profile.age}")
    if profile.interests:
        lines.append(f"- Likes: {', '.join(profile.interests)}")
    for k, v in sorted(facts.items()):
        lines.append(f"- {k.replace('_', ' ')}: {v}")
    lines.append(
        f"- This is conversation number {max(profile.sessions, 1)} with them."
        if profile.sessions > 1
        else "- This is your first time talking with them."
    )

    if summaries:
        lines += ["", "Recent conversations (newest first):"]
        lines += [f"- {s}" for s in summaries]

    if lessons:
        lines += ["", "Lessons so far:"]
        for st in lessons.values():
            lesson = curriculum.get(st.lesson_id)
            if lesson is None:
                continue
            status = (
                "finished"
                if st.completed
                else f"stopped at step {st.step + 1} of {len(lesson.steps)}"
            )
            lines.append(f"- {lesson.title} ({lesson.id}): {status}")

    lines += ["", "Lessons you can offer:", curriculum.catalogue()]
    if profile.sessions > 1 and (profile.name or summaries):
        lines += [
            "",
            "Start by greeting them by name and mentioning one thing from last time.",
        ]
    return "\n".join(lines)


SUMMARY_SYSTEM = (
    "You write very short notes about a conversation between Sprout (a voice character) and a "
    "young child, so Sprout can remember it next time. One or two plain sentences, under 40 "
    "words, past tense, about what the child said, liked, and learned. No identifying details."
)
