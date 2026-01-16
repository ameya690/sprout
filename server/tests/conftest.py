from __future__ import annotations

import json
import math
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import fakeredis
import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession

from sprout.agent.fake_llm import FakeLLM
from sprout.app import create_app
from sprout.config import ProviderSet, Settings
from sprout.memory.store import MemoryStore
from sprout.protocol import unpack_audio
from sprout.providers import Providers
from sprout.speech.fake import FakeSTT, FakeTTS

TOKEN = "test-token"
SR = 16_000


@pytest.fixture
def redis() -> fakeredis.FakeAsyncRedis:
    return fakeredis.FakeAsyncRedis(decode_responses=True)


@pytest.fixture
def memory(redis: fakeredis.FakeAsyncRedis) -> MemoryStore:
    return MemoryStore(redis)


@pytest.fixture
def settings() -> Settings:
    return Settings(providers=ProviderSet.fake, api_token=TOKEN, barge_in_min_words=1)


@dataclass
class Fakes:
    stt: FakeSTT = field(default_factory=FakeSTT)
    tts: FakeTTS = field(default_factory=FakeTTS)
    llm: FakeLLM = field(default_factory=FakeLLM)

    def providers(self) -> Providers:
        return Providers(stt=self.stt, make_tts=lambda: self.tts, llm=self.llm)


@pytest.fixture
def fakes() -> Fakes:
    return Fakes()


@pytest.fixture
def client(
    settings: Settings, fakes: Fakes, redis: fakeredis.FakeAsyncRedis
) -> Iterator[TestClient]:
    app = create_app(settings, providers=fakes.providers(), redis=redis)
    with TestClient(app) as c:
        yield c


@dataclass
class Received:
    messages: list[dict[str, Any]] = field(default_factory=list)
    audio: dict[int, bytearray] = field(default_factory=dict)

    def of(self, type_: str) -> list[dict[str, Any]]:
        return [m for m in self.messages if m["type"] == type_]


class Conversation:
    """Thin synchronous driver over the TestClient WebSocket."""

    def __init__(self, ws: WebSocketTestSession) -> None:
        self.ws = ws
        self.rx = Received()

    def start(self, child_id: str = "kid1", mouth_sync: str = "tuned") -> dict[str, Any]:
        self.send(
            {
                "type": "session.start",
                "token": TOKEN,
                "child_id": child_id,
                "mouth_sync": mouth_sync,
            }
        )
        return self.until("session.ready")

    def send(self, msg: dict[str, Any]) -> None:
        self.ws.send_text(json.dumps(msg))

    def say(self, text: str) -> None:
        self.send({"type": "text.input", "text": text})

    def until(self, type_: str, **match: Any) -> dict[str, Any]:
        while True:
            raw = self.ws.receive()
            if raw.get("bytes") is not None:
                turn, pcm = unpack_audio(raw["bytes"])
                self.rx.audio.setdefault(turn, bytearray()).extend(pcm)
                continue
            if raw["type"] == "websocket.close":
                raise AssertionError(f"socket closed while waiting for {type_}")
            msg = json.loads(raw["text"])
            self.rx.messages.append(msg)
            if msg["type"] == type_ and all(msg.get(k) == v for k, v in match.items()):
                return msg

    def turn(self, text: str) -> dict[str, Any]:
        """Say something, wait for the reply, and report it fully played.

        Behaves like a client that plays audio instantly. Without the
        playback.done, the server would (correctly) treat the next message as
        the child talking over a reply that is still playing.
        """
        self.say(text)
        end = self.until("tts.end")
        self.send({"type": "playback.done", "turn": end["turn"]})
        self.until("metrics.turn", turn=end["turn"])
        return end

    def spoken(self, turn: int) -> str:
        return " ".join(m["text"] for m in self.rx.of("agent.text") if m["turn"] == turn)


def tone(ms: float, amplitude: float = 0.3) -> bytes:
    n = int(SR * ms / 1000)
    t = np.arange(n) / SR
    return (amplitude * np.sin(2 * math.pi * 300 * t) * 32767).astype("<i2").tobytes()


def silence(ms: float) -> bytes:
    return bytes(int(SR * ms / 1000) * 2)


def frames(pcm: bytes, frame_ms: float = 20) -> list[bytes]:
    step = int(SR * frame_ms / 1000) * 2
    return [pcm[i : i + step] for i in range(0, len(pcm), step)]
