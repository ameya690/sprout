"""Provider-neutral speech types. Every STT/TTS adapter speaks these."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Protocol

# ---------------------------------------------------------------- STT


@dataclass(frozen=True, slots=True)
class SpeechStarted:
    """Voice activity began. Fires before any words are recognised."""


@dataclass(frozen=True, slots=True)
class Transcript:
    text: str
    is_final: bool  # this span of audio won't be revised
    speech_final: bool = False  # ...and the speaker has stopped (endpoint)


@dataclass(frozen=True, slots=True)
class UtteranceEnd:
    """Backstop end-of-utterance from word timing gaps (noisy rooms, no clean silence)."""


STTEvent = SpeechStarted | Transcript | UtteranceEnd


class STTStream(Protocol):
    async def send_audio(self, pcm: bytes) -> None: ...
    def events(self) -> AsyncIterator[STTEvent]: ...
    async def aclose(self) -> None: ...


class STT(Protocol):
    async def open_stream(self, sample_rate: int) -> STTStream: ...


# ---------------------------------------------------------------- TTS


@dataclass(slots=True)
class Alignment:
    """Per-character timing, in ms, relative to the start of the chunk it came with."""

    chars: list[str] = field(default_factory=list)
    start_ms: list[float] = field(default_factory=list)
    dur_ms: list[float] = field(default_factory=list)

    def shifted(self, offset_ms: float) -> Alignment:
        return Alignment(
            list(self.chars), [s + offset_ms for s in self.start_ms], list(self.dur_ms)
        )

    @property
    def text(self) -> str:
        return "".join(self.chars)

    @classmethod
    def from_words(cls, words: list[tuple[str, float, float]]) -> Alignment:
        """Spread word-level timings (text, start_ms, end_ms) evenly over their letters.

        Kokoro and Whisper-style engines give word timestamps, not character ones;
        this lets them drive the same viseme pipeline as ElevenLabs.
        """
        out = cls()
        for i, (word, start, end) in enumerate(words):
            if i:
                prev_end = words[i - 1][2]
                out.chars.append(" ")
                out.start_ms.append(prev_end)
                out.dur_ms.append(max(0.0, start - prev_end))
            n = max(1, len(word))
            step = max(0.0, end - start) / n
            for j, ch in enumerate(word):
                out.chars.append(ch)
                out.start_ms.append(start + j * step)
                out.dur_ms.append(step)
        return out


@dataclass(frozen=True, slots=True)
class AudioChunk:
    pcm: bytes  # PCM16LE mono at the session sample rate
    alignment: Alignment | None = None


class TTSStream(Protocol):
    """One spoken reply. Text goes in incrementally; audio comes out as it's ready."""

    async def send_text(self, text: str) -> None: ...
    async def finish(self) -> None: ...
    async def cancel(self) -> None: ...
    def audio(self) -> AsyncIterator[AudioChunk]: ...


class TTS(Protocol):
    async def open_stream(self, context_id: str) -> TTSStream: ...
    async def aclose(self) -> None: ...


def pcm_ms(pcm: bytes, sample_rate: int) -> float:
    return len(pcm) / 2 / sample_rate * 1000.0
