"""Deterministic, offline STT and TTS.

They behave like the real streaming providers at the interface level (VAD
events, interim + final transcripts, chunked audio with character alignment),
so the whole loop, including barge-in, runs in tests and the demo CLI without
keys. They make no attempt to recognise or synthesise actual speech.
"""

from __future__ import annotations

import asyncio
import math
from collections import deque
from collections.abc import AsyncIterator, Iterable

import numpy as np

from sprout.speech.endpointer import Endpointer, VadEvent
from sprout.speech.types import (
    Alignment,
    AudioChunk,
    SpeechStarted,
    STTEvent,
    Transcript,
)

_CLOSE = object()


class FakeSTTStream:
    """Energy VAD over the incoming audio; each utterance 'recognises' the next scripted line."""

    def __init__(self, sample_rate: int, script: deque[str]) -> None:
        self._vad = Endpointer(sample_rate=sample_rate)
        self._script = script
        self._q: asyncio.Queue[STTEvent | object] = asyncio.Queue()
        self._voiced_ms = 0.0
        self._interim_sent = False
        self._sample_rate = sample_rate

    async def send_audio(self, pcm: bytes) -> None:
        ev = self._vad.process(pcm)
        if ev is VadEvent.START:
            self._voiced_ms, self._interim_sent = 0.0, False
            self._q.put_nowait(SpeechStarted())
        if self._vad.in_speech:
            self._voiced_ms += len(pcm) / 2 / self._sample_rate * 1000.0
            if not self._interim_sent and self._voiced_ms > 250 and self._script:
                first_word = self._script[0].split()[0]
                self._q.put_nowait(Transcript(first_word, is_final=False))
                self._interim_sent = True
        if ev is VadEvent.END:
            text = self._script.popleft() if self._script else ""
            self._q.put_nowait(Transcript(text, is_final=True, speech_final=True))

    async def events(self) -> AsyncIterator[STTEvent]:
        while (item := await self._q.get()) is not _CLOSE:
            assert isinstance(item, SpeechStarted | Transcript)
            yield item

    async def aclose(self) -> None:
        self._q.put_nowait(_CLOSE)


class FakeSTT:
    def __init__(self, script: Iterable[str] = ()) -> None:
        self.script: deque[str] = deque(script)

    async def open_stream(self, sample_rate: int) -> FakeSTTStream:
        return FakeSTTStream(sample_rate, self.script)


class FakeTTSStream:
    """Renders each phrase as a soft tone, ~65 ms per character, with exact alignment."""

    def __init__(
        self, sample_rate: int, ms_per_char: float, first_byte_delay_s: float, chunk_ms: float
    ) -> None:
        self._sr = sample_rate
        self._ms_per_char = ms_per_char
        self._delay = first_byte_delay_s
        self._chunk_ms = chunk_ms
        self._q: asyncio.Queue[AudioChunk | object] = asyncio.Queue()
        self._first = True
        self.cancelled = False
        self.sent: list[str] = []

    async def send_text(self, text: str) -> None:
        if self.cancelled:
            return
        self.sent.append(text)
        if self._first and self._delay:
            await asyncio.sleep(self._delay)
        self._first = False
        text = text if text.endswith(" ") else text + " "
        per_chunk = max(1, int(self._chunk_ms / self._ms_per_char))
        for i in range(0, len(text), per_chunk):
            part = text[i : i + per_chunk]
            n = len(part)
            al = Alignment(
                chars=list(part),
                start_ms=[k * self._ms_per_char for k in range(n)],
                dur_ms=[self._ms_per_char] * n,
            )
            self._q.put_nowait(AudioChunk(pcm=self._tone(n * self._ms_per_char), alignment=al))

    async def finish(self) -> None:
        self._q.put_nowait(_CLOSE)

    async def cancel(self) -> None:
        self.cancelled = True
        self._q.put_nowait(_CLOSE)

    async def audio(self) -> AsyncIterator[AudioChunk]:
        while (item := await self._q.get()) is not _CLOSE:
            assert isinstance(item, AudioChunk)
            yield item

    def _tone(self, ms: float) -> bytes:
        n = int(self._sr * ms / 1000)
        t = np.arange(n) / self._sr
        wave = 0.08 * np.sin(2 * math.pi * 220.0 * t) * (0.6 + 0.4 * np.sin(2 * math.pi * 3.0 * t))
        return (wave * 32767).astype("<i2").tobytes()


class FakeTTS:
    def __init__(
        self,
        sample_rate: int = 16_000,
        ms_per_char: float = 65.0,
        first_byte_delay_s: float = 0.0,
        chunk_ms: float = 400.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.ms_per_char = ms_per_char
        self.first_byte_delay_s = first_byte_delay_s
        self.chunk_ms = chunk_ms
        self.streams: list[FakeTTSStream] = []

    async def open_stream(self, context_id: str) -> FakeTTSStream:
        s = FakeTTSStream(
            self.sample_rate, self.ms_per_char, self.first_byte_delay_s, self.chunk_ms
        )
        self.streams.append(s)
        return s

    async def aclose(self) -> None:
        return None
