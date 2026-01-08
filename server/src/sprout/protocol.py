"""Wire protocol for /v1/session. See PROTOCOL.md for the narrative version.

One WebSocket per conversation. Two kinds of frames:

* Text frames: JSON control messages, discriminated by ``type``.
* Binary frames: audio. Client -> server is raw PCM16LE mono at 16 kHz (mic).
  Server -> client is ``[u32 LE turn][PCM16LE mono 16 kHz]`` so the client can
  drop audio from a turn it has already interrupted without a round trip.
"""

from __future__ import annotations

import struct
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

PROTOCOL_VERSION = 1
AUDIO_HEADER = struct.Struct("<I")

MouthSync = Literal["tuned", "baseline"]
State = Literal["listening", "thinking", "speaking"]


class _Msg(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


# ---------------------------------------------------------------- client -> server


class SessionStart(_Msg):
    type: Literal["session.start"] = "session.start"
    v: int = PROTOCOL_VERSION
    token: str
    child_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    mouth_sync: MouthSync = "tuned"
    client: dict[str, str] = Field(default_factory=dict)


class TextInput(_Msg):
    """A typed utterance. Bypasses STT; used by the demo CLI and accessibility mode."""

    type: Literal["text.input"] = "text.input"
    text: str = Field(min_length=1, max_length=500)


class PlaybackStarted(_Msg):
    """First sample of a turn hit the speaker.

    ``delay_ms`` is measured on the client (first audio frame received -> first
    sample played), so no clock sync is needed to get end-to-end latency.
    """

    type: Literal["playback.started"] = "playback.started"
    turn: int
    delay_ms: float


class PlaybackProgress(_Msg):
    type: Literal["playback.progress"] = "playback.progress"
    turn: int
    played_ms: float


class PlaybackDone(_Msg):
    type: Literal["playback.done"] = "playback.done"
    turn: int


class Interrupt(_Msg):
    """Client-side VAD heard the child talk over Sprout and already stopped playback."""

    type: Literal["interrupt"] = "interrupt"
    turn: int
    played_ms: float


class Rating(_Msg):
    """Post-session tester rating, used for the baseline-vs-tuned naturalness study."""

    type: Literal["feedback.rating"] = "feedback.rating"
    score: int = Field(ge=1, le=5)
    note: str = Field(default="", max_length=500)


class SessionEnd(_Msg):
    type: Literal["session.end"] = "session.end"


ClientMessage = Annotated[
    SessionStart
    | TextInput
    | PlaybackStarted
    | PlaybackProgress
    | PlaybackDone
    | Interrupt
    | Rating
    | SessionEnd,
    Field(discriminator="type"),
]
client_message: TypeAdapter[ClientMessage] = TypeAdapter(ClientMessage)


# ---------------------------------------------------------------- server -> client


class SessionReady(_Msg):
    type: Literal["session.ready"] = "session.ready"
    v: int = PROTOCOL_VERSION
    session_id: str
    child_name: str | None
    sample_rate: int
    mouth_sync: MouthSync


class StateChange(_Msg):
    type: Literal["state"] = "state"
    state: State
    turn: int


class TranscriptMsg(_Msg):
    type: Literal["transcript"] = "transcript"
    text: str
    final: bool


class AgentText(_Msg):
    """Caption text for the parent view. Only text that will be spoken is sent."""

    type: Literal["agent.text"] = "agent.text"
    turn: int
    text: str


class Viseme(_Msg):
    t: float  # ms from the start of this turn's audio
    v: str  # viseme id, see speech/visemes.py


class SpeechSegment(_Msg):
    """Sent just before the audio it describes. Times are relative to turn audio start."""

    type: Literal["tts.segment"] = "tts.segment"
    turn: int
    start_ms: float
    duration_ms: float
    text: str
    visemes: list[Viseme]


class SpeechEnd(_Msg):
    type: Literal["tts.end"] = "tts.end"
    turn: int
    total_ms: float


class TurnInterrupted(_Msg):
    type: Literal["turn.interrupted"] = "turn.interrupted"
    turn: int
    heard_text: str
    source: Literal["client", "server"]


class LessonUpdate(_Msg):
    type: Literal["lesson.update"] = "lesson.update"
    lesson_id: str
    title: str
    step: int
    total_steps: int
    status: Literal["started", "progress", "completed"]


class TurnMetrics(_Msg):
    type: Literal["metrics.turn"] = "metrics.turn"
    turn: int
    marks: dict[str, float]


class ErrorMsg(_Msg):
    type: Literal["error"] = "error"
    code: str
    message: str


ServerMessage = (
    SessionReady
    | StateChange
    | TranscriptMsg
    | AgentText
    | SpeechSegment
    | SpeechEnd
    | TurnInterrupted
    | LessonUpdate
    | TurnMetrics
    | ErrorMsg
)


def pack_audio(turn: int, pcm: bytes) -> bytes:
    return AUDIO_HEADER.pack(turn) + pcm


def unpack_audio(frame: bytes) -> tuple[int, bytes]:
    (turn,) = AUDIO_HEADER.unpack_from(frame)
    return turn, frame[AUDIO_HEADER.size :]
