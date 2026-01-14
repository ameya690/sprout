"""End-of-session summary that becomes part of the next session's system prompt."""

from __future__ import annotations

import logging

from sprout.agent.llm import LLM, Message, text_of
from sprout.agent.prompts import SUMMARY_SYSTEM

log = logging.getLogger(__name__)


def transcript_for_summary(history: list[Message], max_chars: int = 4000) -> str:
    lines = []
    for m in history:
        text = text_of(m).strip()
        if not text:
            continue  # tool plumbing
        who = "Child" if m["role"] == "user" else "Sprout"
        lines.append(f"{who}: {text}")
    out = "\n".join(lines)
    return out[-max_chars:]


async def summarize(llm: LLM, history: list[Message]) -> str | None:
    transcript = transcript_for_summary(history)
    if transcript.count("Child:") == 0:
        return None
    try:
        summary = await llm.complete(SUMMARY_SYSTEM, f"Conversation:\n{transcript}")
    except Exception:  # summaries are best-effort; never fail session teardown
        log.exception("summary failed")
        return None
    return summary.strip()[:400] or None
