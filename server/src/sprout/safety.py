"""Last-line output filter, applied to every phrase before it reaches TTS.

The system prompt does the real work; this catches what slips through. It is
deliberately simple and conservative: a word list plus a few patterns for
things a children's product must never say out loud (contact details, URLs).
A blocked phrase is replaced with a gentle redirect and the rest of the reply
is dropped, since whatever followed was probably in the same vein.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

REDIRECT = "Hmm, let's talk about something else. What's your favorite animal?"

_BLOCKLIST = {
    # Kept short and obvious on purpose; extend from real transcripts, not guesses.
    "kill", "killed", "killing", "murder", "suicide", "gun", "guns", "blood", "bloody",
    "sexy", "sex", "naked", "drugs", "cocaine", "beer", "vodka", "drunk", "damn", "hell",
    "shit", "fuck", "bitch", "stupid", "idiot", "hate you", "shut up",
}  # fmt: skip
_PATTERNS = [
    re.compile(r"https?://|www\.", re.I),
    re.compile(r"\b\d{3}[\s.-]?\d{3}[\s.-]?\d{4}\b"),  # phone numbers
    re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b"),  # emails
    re.compile(r"\b(?:keep (?:it|this) (?:a )?secret|don'?t tell (?:your|anyone))", re.I),
]
_WORD = re.compile(r"[a-z']+")


@dataclass(frozen=True, slots=True)
class Verdict:
    ok: bool
    text: str
    reason: str = ""


def check(phrase: str) -> Verdict:
    low = phrase.lower()
    words = set(_WORD.findall(low))
    for term in _BLOCKLIST:
        if (" " in term and term in low) or term in words:
            return Verdict(False, REDIRECT, f"blocked term: {term}")
    for pat in _PATTERNS:
        if pat.search(phrase):
            return Verdict(False, REDIRECT, f"blocked pattern: {pat.pattern}")
    return Verdict(True, _speakable(phrase))


def _speakable(phrase: str) -> str:
    """Strip things a voice shouldn't read: markdown, emoji, stage directions."""
    s = re.sub(r"\*[^*]{1,40}\*", "", phrase)  # *giggles*
    s = re.sub(r"[#*_`>|~]", "", s)
    s = re.sub(r"[\U0001F000-\U0001FAFF☀-➿]", "", s)
    return re.sub(r"\s{2,}", " ", s).strip()
