"""Character timings -> mouth shapes.

The app draws one of a small set of mouth shapes (visemes). We map graphemes,
not phonemes: TTS engines hand us characters with timestamps, and for a cartoon
mouth the difference between a grapheme and phoneme mapping isn't visible
once the shapes are eased on the client. Digraphs that look different from
their letters ("th", "sh", "oo", "ee") are handled first.

The IDs here are part of the wire protocol; app/lib/character/viseme.dart
mirrors them.
"""

from __future__ import annotations

from sprout.protocol import Viseme
from sprout.speech.types import Alignment

REST = "rest"
VISEMES = ("rest", "mbp", "fv", "th", "l", "wq", "o", "u", "e", "ai", "etc")

_DIGRAPHS = {
    "th": "th",
    "sh": "wq",
    "ch": "wq",
    "oo": "u",
    "ou": "o",
    "ow": "o",
    "ee": "e",
    "ea": "e",
    "ph": "fv",
    "wh": "wq",
}
_LETTERS = {
    **dict.fromkeys("mbp", "mbp"),
    **dict.fromkeys("fv", "fv"),
    "l": "l",
    **dict.fromkeys("wqr", "wq"),
    "o": "o",
    "u": "u",
    **dict.fromkeys("eiy", "e"),
    "a": "ai",
    **dict.fromkeys("cdghjknstxz", "etc"),
}
_PAUSE = set(".,!?;:—-…")

# Anything shorter than this reads as flicker on a 60 Hz screen; fold it into
# its neighbour. Tuned by eye against recorded speech; see docs/NATURALNESS.md.
MIN_VISEME_MS = 45.0
# Punctuation earns a closed mouth only if the pause is at least this long.
MIN_REST_MS = 90.0


def _classify(text: str, i: int) -> tuple[str, int]:
    """Viseme for the grapheme at text[i] and how many chars it consumed."""
    pair = text[i : i + 2].lower()
    if len(pair) == 2 and pair in _DIGRAPHS:
        return _DIGRAPHS[pair], 2
    ch = text[i].lower()
    if ch in _PAUSE:
        return REST, 1
    if ch.isspace():
        return "", 1  # word gap: inherit, don't snap shut between words
    return _LETTERS.get(ch, "etc" if ch.isalpha() else ""), 1


def alignment_to_visemes(al: Alignment, offset_ms: float = 0.0) -> list[Viseme]:
    raw: list[tuple[float, float, str]] = []  # (start, end, viseme)
    text = al.text
    i = 0
    while i < len(al.chars):
        vis, n = _classify(text, i)
        start = al.start_ms[i]
        end = al.start_ms[i + n - 1] + al.dur_ms[i + n - 1]
        if vis == REST and end - start < MIN_REST_MS:
            vis = ""
        if vis:
            raw.append((start + offset_ms, end + offset_ms, vis))
        elif raw:
            # Extend the previous shape across a word gap or a short pause.
            s, _, v = raw[-1]
            raw[-1] = (s, end + offset_ms, v)
        i += n

    merged: list[tuple[float, float, str]] = []
    for start, end, vis in raw:
        if merged and (merged[-1][2] == vis or end - start < MIN_VISEME_MS):
            s, _, v = merged[-1]
            merged[-1] = (s, end, v)
        else:
            merged.append((start, end, vis))

    out = [Viseme(t=round(s, 1), v=v) for s, _, v in merged]
    if merged:
        out.append(Viseme(t=round(merged[-1][1], 1), v=REST))
    return out
