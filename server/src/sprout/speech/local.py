"""Offline speech: faster-whisper for STT, Kokoro for TTS.

Install with ``uv sync --extra local``. Neither engine streams the way Deepgram
and ElevenLabs do, so this module adapts them:

* STT: our own endpointer decides when an utterance is over, then the buffered
  audio is transcribed in one shot on a worker thread. Latency is endpoint
  silence + decode time (``small.en`` on an M-series CPU: ~250-400 ms for a
  short child utterance), so expect noticeably slower turns than the cloud set.
* TTS: each phrase is synthesised on a worker thread; Kokoro's word timestamps
  are spread over characters so the mouth pipeline is identical.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import numpy as np

from sprout.speech.endpointer import Endpointer, VadEvent
from sprout.speech.types import (
    Alignment,
    AudioChunk,
    SpeechStarted,
    STTEvent,
    Transcript,
)

_DONE = object()
KOKORO_RATE = 24_000


def resample(audio: np.ndarray, src: int, dst: int) -> np.ndarray:
    """Linear-interpolation resampler. Good enough for speech at these rates."""
    if src == dst or audio.size == 0:
        return audio
    n_out = round(audio.size * dst / src)
    x_old = np.linspace(0.0, 1.0, num=audio.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
    out: np.ndarray = np.interp(x_new, x_old, audio).astype(np.float32)
    return out


def float_to_pcm16(audio: np.ndarray) -> bytes:
    return (np.clip(audio, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


# ---------------------------------------------------------------- STT


class WhisperStream:
    MAX_UTTERANCE_S = 15.0

    def __init__(self, model: Any, sample_rate: int) -> None:
        self._model = model
        self._sr = sample_rate
        self._vad = Endpointer(sample_rate=sample_rate, end_ms=350.0)
        self._buf = bytearray()
        self._preroll: list[bytes] = []  # keep the onset the VAD needed to decide
        self._q: asyncio.Queue[STTEvent | object] = asyncio.Queue()
        self._tasks: set[asyncio.Task[None]] = set()

    async def send_audio(self, pcm: bytes) -> None:
        ev = self._vad.process(pcm)
        if ev is VadEvent.START:
            self._q.put_nowait(SpeechStarted())
            self._buf = bytearray(b"".join(self._preroll))
        if self._vad.in_speech or ev is VadEvent.END:
            self._buf += pcm
        else:
            self._preroll = [*self._preroll[-9:], pcm]
        too_long = len(self._buf) / 2 / self._sr > self.MAX_UTTERANCE_S
        if ev is VadEvent.END or (self._vad.in_speech and too_long):
            audio, self._buf = bytes(self._buf), bytearray()
            task = asyncio.create_task(self._transcribe(audio))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _transcribe(self, pcm: bytes) -> None:
        audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        audio = resample(audio, self._sr, 16_000)

        def run() -> str:
            segments, _ = self._model.transcribe(
                audio, language="en", beam_size=1, vad_filter=False, without_timestamps=True
            )
            return " ".join(s.text.strip() for s in segments).strip()

        text = await asyncio.to_thread(run)
        self._q.put_nowait(Transcript(text, is_final=True, speech_final=True))

    async def events(self) -> AsyncIterator[STTEvent]:
        while (item := await self._q.get()) is not _DONE:
            assert isinstance(item, SpeechStarted | Transcript)
            yield item

    async def aclose(self) -> None:
        for t in self._tasks:
            t.cancel()
        self._q.put_nowait(_DONE)


class WhisperSTT:
    def __init__(self, model_name: str, device: str = "auto") -> None:
        from faster_whisper import WhisperModel

        self._model = WhisperModel(model_name, device=device, compute_type="default")

    async def open_stream(self, sample_rate: int) -> WhisperStream:
        return WhisperStream(self._model, sample_rate)


# ---------------------------------------------------------------- TTS


class KokoroStream:
    def __init__(self, pipeline: Any, voice: str, sample_rate: int) -> None:
        self._pipeline = pipeline
        self._voice = voice
        self._sr = sample_rate
        self._q: asyncio.Queue[AudioChunk | object] = asyncio.Queue()
        self._cancelled = False
        self._lock = asyncio.Lock()  # phrases must come out in order

    async def send_text(self, text: str) -> None:
        async with self._lock:
            if self._cancelled:
                return
            for chunk in await asyncio.to_thread(self._synth, text):
                if self._cancelled:
                    return
                self._q.put_nowait(chunk)

    def _synth(self, text: str) -> list[AudioChunk]:
        out: list[AudioChunk] = []
        for result in self._pipeline(text, voice=self._voice, speed=1.0):
            if result.audio is None:
                continue
            audio = resample(result.audio.cpu().numpy(), KOKORO_RATE, self._sr)
            words = [
                (t.text, t.start_ts * 1000.0, t.end_ts * 1000.0)
                for t in (result.tokens or [])
                if t.start_ts is not None and t.end_ts is not None
            ]
            out.append(
                AudioChunk(
                    pcm=float_to_pcm16(audio),
                    alignment=Alignment.from_words(words) if words else None,
                )
            )
        return out

    async def finish(self) -> None:
        async with self._lock:
            self._q.put_nowait(_DONE)

    async def cancel(self) -> None:
        self._cancelled = True
        self._q.put_nowait(_DONE)

    async def audio(self) -> AsyncIterator[AudioChunk]:
        while (item := await self._q.get()) is not _DONE:
            assert isinstance(item, AudioChunk)
            yield item


class KokoroTTS:
    def __init__(self, voice: str, sample_rate: int) -> None:
        from kokoro import KPipeline

        self._pipeline = KPipeline(lang_code="a")
        self._voice = voice
        self._sr = sample_rate

    async def open_stream(self, context_id: str) -> KokoroStream:
        return KokoroStream(self._pipeline, self._voice, self._sr)

    async def aclose(self) -> None:
        return None
