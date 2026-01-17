"""ElevenLabs streaming TTS over the multi-context WebSocket.

One socket per conversation, one *context* per reply. On barge-in we close the
context instead of the socket, so the next reply doesn't pay a TLS + WebSocket
handshake (~150-250 ms) on top of everything else.

Each audio message carries ``alignment`` (character start times and durations,
relative to that chunk), which drives the mouth.
Docs: https://elevenlabs.io/docs/api-reference/text-to-speech/v-1-text-to-speech-voice-id-multi-stream-input
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlencode

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from sprout.speech.types import Alignment, AudioChunk

log = logging.getLogger(__name__)

_DONE = object()


def parse_alignment(msg: dict[str, Any]) -> Alignment | None:
    al = msg.get("normalizedAlignment") or msg.get("alignment")
    if not al:
        return None
    return Alignment(
        chars=list(al.get("chars", [])),
        start_ms=[float(x) for x in al.get("charStartTimesMs", [])],
        dur_ms=[float(x) for x in al.get("charDurationsMs", al.get("charsDurationsMs", []))],
    )


class ElevenLabsContext:
    def __init__(self, tts: ElevenLabsTTS, context_id: str) -> None:
        self._tts = tts
        self.context_id = context_id
        self.queue: asyncio.Queue[AudioChunk | object] = asyncio.Queue()
        self._opened = False
        self._closed = False

    async def send_text(self, text: str) -> None:
        if self._closed:
            return
        msg: dict[str, Any] = {"text": text + " ", "context_id": self.context_id}
        if not self._opened:
            msg["voice_settings"] = {"stability": 0.5, "similarity_boost": 0.8, "speed": 0.95}
            self._opened = True
        # Each phrase is complete; don't let the server wait for more text.
        msg["flush"] = True
        await self._tts.send(msg)

    async def finish(self) -> None:
        if self._closed:
            return
        await self._tts.send({"context_id": self.context_id, "close_context": True})
        self._closed = True

    async def cancel(self) -> None:
        if not self._closed:
            self._closed = True
            with contextlib.suppress(ConnectionClosed):
                await self._tts.send({"context_id": self.context_id, "close_context": True})
        self.queue.put_nowait(_DONE)

    async def audio(self) -> AsyncIterator[AudioChunk]:
        while (item := await self.queue.get()) is not _DONE:
            assert isinstance(item, AudioChunk)
            yield item


class ElevenLabsTTS:
    def __init__(self, api_key: str, voice_id: str, model: str, sample_rate: int) -> None:
        if sample_rate not in (16_000, 22_050, 24_000, 44_100):
            raise ValueError(f"unsupported pcm rate {sample_rate}")
        self._api_key = api_key
        self._voice_id = voice_id
        self._model = model
        self._sample_rate = sample_rate
        self._ws: ClientConnection | None = None
        self._reader: asyncio.Task[None] | None = None
        self._contexts: dict[str, ElevenLabsContext] = {}
        self._lock = asyncio.Lock()

    def url(self) -> str:
        params = {
            "model_id": self._model,
            "output_format": f"pcm_{self._sample_rate}",
            "auto_mode": "true",  # lowest latency when every send is a full phrase
            "inactivity_timeout": 180,
            "sync_alignment": "true",
        }
        return (
            f"wss://api.elevenlabs.io/v1/text-to-speech/{self._voice_id}"
            f"/multi-stream-input?{urlencode(params)}"
        )

    async def _ensure_connected(self) -> ClientConnection:
        async with self._lock:
            if self._ws is None:
                self._ws = await connect(
                    self.url(), additional_headers={"xi-api-key": self._api_key}, max_size=2**22
                )
                self._reader = asyncio.create_task(self._read_loop(self._ws))
            return self._ws

    async def send(self, msg: dict[str, Any]) -> None:
        ws = await self._ensure_connected()
        await ws.send(json.dumps(msg))

    async def open_stream(self, context_id: str) -> ElevenLabsContext:
        await self._ensure_connected()  # connect eagerly; first text shouldn't pay for it
        ctx = ElevenLabsContext(self, context_id)
        self._contexts[context_id] = ctx
        return ctx

    async def _read_loop(self, ws: ClientConnection) -> None:
        try:
            async for raw in ws:
                msg = json.loads(raw)
                ctx = self._contexts.get(msg.get("contextId") or msg.get("context_id") or "")
                if ctx is None:
                    continue
                if audio := msg.get("audio"):
                    ctx.queue.put_nowait(
                        AudioChunk(pcm=base64.b64decode(audio), alignment=parse_alignment(msg))
                    )
                if msg.get("isFinal") or msg.get("is_final"):
                    ctx.queue.put_nowait(_DONE)
                    self._contexts.pop(ctx.context_id, None)
        except ConnectionClosed as e:
            log.warning("elevenlabs socket closed: %s", e)
        finally:
            for ctx in self._contexts.values():
                ctx.queue.put_nowait(_DONE)
            self._contexts.clear()
            self._ws = None

    async def aclose(self) -> None:
        if self._ws is not None:
            with contextlib.suppress(ConnectionClosed):
                await self._ws.send(json.dumps({"close_socket": True}))
            await self._ws.close()
        if self._reader is not None:
            self._reader.cancel()
