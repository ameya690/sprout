"""Deepgram live transcription over a raw WebSocket.

We talk to the socket directly rather than through the SDK: the handful of
messages we need are stable, and it keeps every latency-relevant knob visible.
Docs: https://developers.deepgram.com/docs/live-streaming-audio
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from urllib.parse import urlencode

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from sprout.speech.types import SpeechStarted, STTEvent, Transcript, UtteranceEnd

log = logging.getLogger(__name__)

URL = "wss://api.deepgram.com/v1/listen"
KEEPALIVE_S = 4.0  # Deepgram closes idle sockets after ~10 s without audio


class DeepgramStream:
    def __init__(self, ws: ClientConnection) -> None:
        self._ws = ws
        self._last_send = asyncio.get_running_loop().time()
        self._keepalive = asyncio.create_task(self._keepalive_loop())

    async def send_audio(self, pcm: bytes) -> None:
        self._last_send = asyncio.get_running_loop().time()
        await self._ws.send(pcm)

    async def events(self) -> AsyncIterator[STTEvent]:
        try:
            async for raw in self._ws:
                if isinstance(raw, bytes):
                    continue
                ev = parse_message(json.loads(raw))
                if ev is not None:
                    yield ev
        except ConnectionClosed as e:
            log.info("deepgram closed: %s", e)

    async def aclose(self) -> None:
        self._keepalive.cancel()
        with contextlib.suppress(ConnectionClosed):
            await self._ws.send(json.dumps({"type": "CloseStream"}))
        await self._ws.close()

    async def _keepalive_loop(self) -> None:
        loop = asyncio.get_running_loop()
        with contextlib.suppress(ConnectionClosed):
            while True:
                await asyncio.sleep(KEEPALIVE_S / 2)
                if loop.time() - self._last_send > KEEPALIVE_S:
                    await self._ws.send(json.dumps({"type": "KeepAlive"}))


def parse_message(msg: dict[str, object]) -> STTEvent | None:
    match msg.get("type"):
        case "SpeechStarted":
            return SpeechStarted()
        case "UtteranceEnd":
            return UtteranceEnd()
        case "Results":
            channel = msg.get("channel")
            alts = channel.get("alternatives", []) if isinstance(channel, dict) else []
            text = alts[0].get("transcript", "") if alts else ""
            return Transcript(
                text=str(text),
                is_final=bool(msg.get("is_final")),
                speech_final=bool(msg.get("speech_final")),
            )
        case _:
            return None  # Metadata, warnings


class DeepgramSTT:
    def __init__(
        self, api_key: str, model: str, endpointing_ms: int, utterance_end_ms: int
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._endpointing_ms = endpointing_ms
        self._utterance_end_ms = utterance_end_ms

    def url(self, sample_rate: int) -> str:
        params = {
            "model": self._model,
            "encoding": "linear16",
            "sample_rate": sample_rate,
            "channels": 1,
            "language": "en-US",
            "smart_format": "true",
            "interim_results": "true",  # needed for barge-in word counts + utterance_end
            "endpointing": self._endpointing_ms,
            "utterance_end_ms": self._utterance_end_ms,
            "vad_events": "true",  # SpeechStarted: earliest barge-in signal
        }
        return f"{URL}?{urlencode(params)}"

    async def open_stream(self, sample_rate: int) -> DeepgramStream:
        ws = await connect(
            self.url(sample_rate),
            additional_headers={"Authorization": f"Token {self._api_key}"},
            max_size=2**20,
        )
        return DeepgramStream(ws)
