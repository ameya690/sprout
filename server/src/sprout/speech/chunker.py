"""Turn a stream of LLM token deltas into phrases worth sending to TTS.

TTS engines sound best with whole clauses (they need context for prosody) but
every character we wait for is latency. The first phrase is cut aggressively,
at the first comma once there are a few words, because time-to-first-audio is
what the child feels. Later phrases can afford to wait for a sentence end.
"""

from __future__ import annotations

import re

# A period after a lone capital or a title is an abbreviation, not a sentence end:
# "T. rex", "Mr. Fox", "Dr. Bear". ("I." still ends a sentence.)
_ABBREV = r"(?<!\b[A-HJ-Z])(?<!\bMr)(?<!\bMs)(?<!\bDr)(?<!\bSt)(?<!\bMrs)"
_SENTENCE_END = re.compile(rf"(?:{_ABBREV}\.+|[!?…]+)[\"')\]]*\s")
_CLAUSE_END = re.compile(r"[,;:—]\s")


class PhraseChunker:
    def __init__(
        self, first_min_chars: int = 12, clause_min_chars: int = 40, max_chars: int = 160
    ) -> None:
        self._buf = ""
        self._emitted = 0
        self.first_min_chars = first_min_chars
        self.clause_min_chars = clause_min_chars
        self.max_chars = max_chars

    def feed(self, delta: str) -> list[str]:
        self._buf += delta
        out: list[str] = []
        while (cut := self._next_cut()) is not None:
            phrase, self._buf = self._buf[:cut].strip(), self._buf[cut:]
            if phrase:
                out.append(phrase)
                self._emitted += 1
        return out

    def flush(self) -> list[str]:
        phrase, self._buf = self._buf.strip(), ""
        return [phrase] if phrase else []

    def _next_cut(self) -> int | None:
        buf = self._buf
        if m := _SENTENCE_END.search(buf):
            return m.end()
        min_clause = self.first_min_chars if self._emitted == 0 else self.clause_min_chars
        for m in _CLAUSE_END.finditer(buf):
            if m.end() >= min_clause:
                return m.end()
        if len(buf) >= self.max_chars:
            space = buf.rfind(" ", 0, self.max_chars)
            return space + 1 if space > 0 else self.max_chars
        return None
