"""One conversation: mic audio in, Sprout's voice out, over a single WebSocket.

    client mic ──► STT stream ──► end of utterance ──► Agent (LLM + tools)
                                                         │ text deltas
                                                         ▼
    client spk ◄── audio + visemes ◄── TTS stream ◄── phrase chunker ◄── safety

The mic keeps streaming while Sprout talks (full duplex), which is what makes
barge-in possible. A turn can be interrupted two ways:

* client: the app's own VAD hears the child over Sprout, stops playback
  instantly, and sends ``interrupt`` with exactly how much audio was played;
* server: the STT reports speech (with at least one recognised word, and not
  an echo of Sprout's own voice) while a turn is generating or still playing.

Either way the LLM and TTS work is cancelled and the conversation history is
rewritten so the assistant message contains only what the child actually heard,
cut at a word boundary. The model then knows it was cut off and where.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import Literal, Protocol

from pydantic import BaseModel, ValidationError

from sprout import safety
from sprout.agent.agent import Agent, FirstToken
from sprout.agent.llm import Message, append_user_text
from sprout.agent.prompts import build_system_prompt
from sprout.agent.tools import ToolExecutor
from sprout.config import Settings
from sprout.lessons.curriculum import Curriculum
from sprout.memory.store import MemoryStore
from sprout.memory.summary import summarize
from sprout.metrics import TurnTimer
from sprout.protocol import (
    AgentText,
    ErrorMsg,
    Interrupt,
    PlaybackDone,
    PlaybackProgress,
    PlaybackStarted,
    Rating,
    SessionEnd,
    SessionReady,
    SessionStart,
    SpeechEnd,
    SpeechSegment,
    StateChange,
    TextInput,
    TranscriptMsg,
    TurnInterrupted,
    TurnMetrics,
    client_message,
    pack_audio,
)
from sprout.providers import Providers
from sprout.speech.chunker import PhraseChunker
from sprout.speech.types import (
    TTS,
    Alignment,
    SpeechStarted,
    STTStream,
    Transcript,
    TTSStream,
    UtteranceEnd,
    pcm_ms,
)
from sprout.speech.visemes import alignment_to_visemes

log = logging.getLogger(__name__)

START_TIMEOUT_S = 5.0
CLOSE_UNAUTHORIZED = 4401
CLOSE_BAD_START = 4400


class Transport(Protocol):
    async def send_text(self, data: str) -> None: ...
    async def send_bytes(self, data: bytes) -> None: ...
    async def receive(self) -> str | bytes | None: ...  # None once the peer is gone
    async def close(self, code: int = 1000) -> None: ...


@dataclass
class Turn:
    n: int
    timer: TurnTimer
    history_mark: int  # len(history) once the child's message is in
    task: asyncio.Task[None] | None = None
    tts: TTSStream | None = None
    alignment: Alignment = field(default_factory=Alignment)  # absolute ms in turn audio
    spoken: list[str] = field(default_factory=list)
    audio_ms: float = 0.0
    first_audio_at: float | None = None  # loop time
    played_ms: float | None = None  # last client-reported playback position
    played_reported_at: float = 0.0
    generation_done: bool = False
    playback_done: bool = False
    interrupted: bool = False
    safety_blocked: bool = False
    finished: bool = False
    back_to_listening: bool = False


def heard_text(al: Alignment, played_ms: float) -> str:
    """The prefix of what Sprout said that had actually been played, cut at a word boundary.

    A character counts once its midpoint has played. A word cut off midway is
    dropped: the child didn't hear it, and neither should the model think so.
    """
    n = 0
    for start, dur in zip(al.start_ms, al.dur_ms, strict=True):
        if start + dur / 2 > played_ms:
            break
        n += 1
    text = "".join(al.chars[:n])
    if n < len(al.chars) and not al.chars[n].isspace() and not text.endswith(" "):
        text = text[: text.rfind(" ") + 1] if " " in text else ""
    return text.strip()


_WORD = re.compile(r"[a-z']+")


def looks_like_echo(heard: str, spoken: str) -> bool:
    """Is this interim transcript just the mic picking up Sprout's own voice?

    Echo cancellation on the device catches most of it; this catches the rest
    (cheap tablets, external speakers) by checking whether the recognised words
    are words Sprout is saying right now.
    """
    words = _WORD.findall(heard.lower())
    if not words:
        return False
    said = set(_WORD.findall(spoken.lower()))
    return sum(w in said for w in words) / len(words) >= 0.7


class Session:
    def __init__(
        self,
        transport: Transport,
        providers: Providers,
        memory: MemoryStore,
        settings: Settings,
        curriculum: Curriculum,
    ) -> None:
        self.t = transport
        self.providers = providers
        self.memory = memory
        self.settings = settings
        self.curriculum = curriculum
        self.session_id = uuid.uuid4().hex[:16]
        self.history: list[Message] = []
        self.child_id = ""
        self.mouth_sync: Literal["tuned", "baseline"] = "tuned"
        self.turn: Turn | None = None
        self._turn_counter = 0
        self._pending = ""  # final transcript fragments of the utterance in progress
        self._stt: STTStream | None = None
        self._tts: TTS | None = None
        self._tools: ToolExecutor | None = None
        self._send_lock = asyncio.Lock()
        self._closed = asyncio.Event()
        self._bg: set[asyncio.Task[None]] = set()

    # ------------------------------------------------------------------ I/O

    async def send(self, msg: BaseModel) -> None:
        async with self._send_lock:
            await self.t.send_text(msg.model_dump_json())

    async def send_audio(self, turn: int, pcm: bytes) -> None:
        async with self._send_lock:
            await self.t.send_bytes(pack_audio(turn, pcm))

    def _spawn(self, coro: Awaitable[None]) -> None:
        async def wrap() -> None:
            await coro

        task = asyncio.create_task(wrap())
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    # ------------------------------------------------------------------ lifecycle

    async def run(self) -> None:
        start = await self._handshake()
        if start is None:
            return
        self.child_id = start.child_id
        self.mouth_sync = start.mouth_sync
        profile = await self.memory.start_session(
            self.child_id, self.session_id, self.settings.session_ttl_s, self.mouth_sync
        )
        self._tools = ToolExecutor(self.memory, self.curriculum, self.child_id)
        self._stt = await self.providers.stt.open_stream(self.settings.sample_rate)
        self._tts = self.providers.make_tts()
        await self.send(
            SessionReady(
                session_id=self.session_id,
                child_name=profile.name,
                sample_rate=self.settings.sample_rate,
                mouth_sync=self.mouth_sync,
            )
        )
        await self.send(StateChange(state="listening", turn=0))
        log.info("session %s started child=%s", self.session_id, self.child_id)

        recv = asyncio.create_task(self._recv_loop())
        stt = asyncio.create_task(self._stt_loop())
        closed = asyncio.create_task(self._closed.wait())
        try:
            await asyncio.wait({recv, stt, closed}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (recv, stt, closed):
                task.cancel()
            await asyncio.shield(self._teardown())

    async def _handshake(self) -> SessionStart | None:
        try:
            raw = await asyncio.wait_for(self.t.receive(), START_TIMEOUT_S)
            if not isinstance(raw, str):
                raise ValueError("expected session.start")
            msg = client_message.validate_json(raw)
            if not isinstance(msg, SessionStart):
                raise ValueError("expected session.start")
        except (TimeoutError, ValueError, ValidationError) as e:
            await self.send(ErrorMsg(code="bad_start", message=str(e)[:200]))
            await self.t.close(CLOSE_BAD_START)
            return None
        expected = self.settings.api_token.get_secret_value()
        if not hmac.compare_digest(msg.token.encode(), expected.encode()):
            await self.send(ErrorMsg(code="unauthorized", message="bad token"))
            await self.t.close(CLOSE_UNAUTHORIZED)
            return None
        return msg

    async def _teardown(self) -> None:
        if self.turn and self.turn.task and not self.turn.task.done():
            self.turn.task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self.turn.task
        for task in list(self._bg):
            task.cancel()
        if self._stt:
            with contextlib.suppress(Exception):
                await self._stt.aclose()
        if self._tts:
            with contextlib.suppress(Exception):
                await self._tts.aclose()
        if self.child_id and self.history:
            try:
                await self.memory.save_history(
                    self.session_id, self.history, self.settings.session_ttl_s
                )
                summary = await asyncio.wait_for(
                    summarize(self.providers.llm, self.history), timeout=15.0
                )
                if summary:
                    await self.memory.add_summary(
                        self.child_id, summary, self.settings.summaries_kept
                    )
            except Exception:
                log.exception("session %s: teardown persistence failed", self.session_id)
        log.info("session %s closed after %d turns", self.session_id, self._turn_counter)

    # ------------------------------------------------------------------ inbound

    async def _recv_loop(self) -> None:
        while (data := await self.t.receive()) is not None:
            if isinstance(data, bytes):
                if self._stt is not None:
                    await self._stt.send_audio(data)
                continue
            try:
                msg = client_message.validate_json(data)
            except ValidationError as e:
                await self.send(ErrorMsg(code="bad_message", message=str(e)[:200]))
                continue
            if isinstance(msg, SessionEnd):
                return
            await self._on_client_message(msg)

    async def _on_client_message(self, msg: BaseModel) -> None:
        turn = self.turn
        match msg:
            case TextInput(text=text):
                await self._on_utterance(text)
            case PlaybackStarted(turn=n, delay_ms=delay) if turn and turn.n == n:
                turn.timer.add_client_delay(delay)
            case PlaybackProgress(turn=n, played_ms=played) if turn and turn.n == n:
                turn.played_ms = max(turn.played_ms or 0.0, played)
                turn.played_reported_at = asyncio.get_running_loop().time()
            case PlaybackDone(turn=n) if turn and turn.n == n:
                turn.playback_done = True
                turn.played_ms = turn.audio_ms
                if turn.generation_done:
                    await self._back_to_listening(turn)
            case Interrupt(turn=n, played_ms=played) if turn and turn.n == n:
                await self._barge_in("client", played)
            case Rating(score=score, note=note):
                await self.memory.record_rating(
                    {
                        "session": self.session_id,
                        "child": self.child_id,
                        "mouth_sync": self.mouth_sync,
                        "score": score,
                        "note": note,
                        "turns": self._turn_counter,
                    }
                )
            case _:
                pass  # stale playback reports for an older turn

    async def _stt_loop(self) -> None:
        assert self._stt is not None
        async for ev in self._stt.events():
            match ev:
                case SpeechStarted():
                    pass  # too early to act on alone: coughs, chairs, Sprout's own echo
                case Transcript(text=text, is_final=is_final, speech_final=speech_final):
                    text = text.strip()
                    if text and not is_final:
                        await self.send(
                            TranscriptMsg(text=f"{self._pending} {text}".strip(), final=False)
                        )
                    if text and self._busy():
                        await self._maybe_barge_in(text)
                    if is_final and text:
                        self._pending = f"{self._pending} {text}".strip()
                    if speech_final and self._pending:
                        await self._on_utterance(self._pending)
                case UtteranceEnd():
                    if self._pending:
                        await self._on_utterance(self._pending)

    async def _maybe_barge_in(self, interim: str) -> None:
        turn = self.turn
        if turn is None:
            return
        words = len(f"{self._pending} {interim}".split())
        if words < self.settings.barge_in_min_words:
            return
        if looks_like_echo(interim, " ".join(turn.spoken)):
            log.debug("ignoring echo: %r", interim)
            return
        await self._barge_in("server")

    # ------------------------------------------------------------------ turns

    def _played_ms(self, turn: Turn) -> float:
        loop_now = asyncio.get_running_loop().time()
        if turn.played_ms is not None:
            since = (loop_now - turn.played_reported_at) * 1000.0 if not turn.playback_done else 0
            return min(turn.audio_ms, turn.played_ms + since)
        if turn.first_audio_at is None:
            return 0.0
        # No client reports (e.g. a minimal client): assume real-time playback.
        return min(turn.audio_ms, (loop_now - turn.first_audio_at) * 1000.0)

    def _busy(self) -> bool:
        turn = self.turn
        if turn is None or turn.interrupted:
            return False
        if not turn.generation_done:
            return True
        return not turn.playback_done and self._played_ms(turn) < turn.audio_ms - 50.0

    async def _on_utterance(self, text: str) -> None:
        self._pending = ""
        if self._busy():
            await self._barge_in("server")
        if self.turn and not self.turn.finished:
            await self._finish_turn(self.turn)  # played out, but no playback.done yet
        self._turn_counter += 1
        await self.send(TranscriptMsg(text=text, final=True))
        append_user_text(self.history, text)
        turn = Turn(
            n=self._turn_counter,
            timer=TurnTimer(self._turn_counter),
            history_mark=len(self.history),
        )
        self.turn = turn
        turn.task = asyncio.create_task(self._respond(turn))

    async def _respond(self, turn: Turn) -> None:
        assert self._tts is not None and self._tools is not None
        try:
            await self.send(StateChange(state="thinking", turn=turn.n))
            system = await self._system_prompt()
            tts = await self._tts.open_stream(f"{self.session_id}-{turn.n}")
            turn.tts = tts
            async with asyncio.TaskGroup() as tg:
                tg.create_task(self._pump_audio(turn, tts))
                await self._pump_text(turn, tts, system)
            turn.generation_done = True
            await self.send(SpeechEnd(turn=turn.n, total_ms=round(turn.audio_ms, 1)))
            if turn.safety_blocked:
                self._rewrite_history(turn, " ".join(turn.spoken))
            remaining = max(0.0, turn.audio_ms - self._played_ms(turn))
            self._spawn(self._listening_after(turn, remaining / 1000.0 + 0.3))
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.exception("turn %d failed", turn.n)
            turn.generation_done = True
            self._rewrite_history(turn, "")
            await self.send(ErrorMsg(code="turn_failed", message=type(e).__name__))
            await self._back_to_listening(turn)

    async def _pump_text(self, turn: Turn, tts: TTSStream, system: str) -> None:
        assert self._tools is not None
        chunker = PhraseChunker()
        agent = Agent(self.providers.llm, self._tools)
        async with aclosing(agent.run(system, self.history)) as events:
            async for ev in events:
                await self._flush_tool_effects()
                if isinstance(ev, FirstToken):
                    turn.timer.mark("llm_first_token")
                    continue
                for phrase in chunker.feed(ev.text):
                    if not await self._speak(turn, tts, phrase):
                        await tts.finish()
                        return
        await self._flush_tool_effects()
        for phrase in chunker.flush():
            if not await self._speak(turn, tts, phrase):
                break
        await tts.finish()

    async def _speak(self, turn: Turn, tts: TTSStream, phrase: str) -> bool:
        verdict = safety.check(phrase)
        if not verdict.ok:
            log.warning("safety: %s in turn %d", verdict.reason, turn.n)
            turn.safety_blocked = True
        if verdict.text:
            turn.timer.mark("first_phrase")
            turn.spoken.append(verdict.text)
            await self.send(AgentText(turn=turn.n, text=verdict.text))
            await tts.send_text(verdict.text)
        return verdict.ok

    async def _pump_audio(self, turn: Turn, tts: TTSStream) -> None:
        sr = self.settings.sample_rate
        async for chunk in tts.audio():
            if not chunk.pcm:
                continue
            turn.timer.mark("tts_first_audio")
            if turn.first_audio_at is None:
                await self.send(StateChange(state="speaking", turn=turn.n))
            dur = pcm_ms(chunk.pcm, sr)
            text, visemes = "", []
            if chunk.alignment and chunk.alignment.chars:
                shifted = chunk.alignment.shifted(turn.audio_ms)
                turn.alignment.chars += shifted.chars
                turn.alignment.start_ms += shifted.start_ms
                turn.alignment.dur_ms += shifted.dur_ms
                text = shifted.text
                visemes = alignment_to_visemes(chunk.alignment, offset_ms=turn.audio_ms)
            await self.send(
                SpeechSegment(
                    turn=turn.n,
                    start_ms=round(turn.audio_ms, 1),
                    duration_ms=round(dur, 1),
                    text=text,
                    visemes=visemes,
                )
            )
            await self.send_audio(turn.n, chunk.pcm)
            if turn.first_audio_at is None:
                turn.first_audio_at = asyncio.get_running_loop().time()
                turn.timer.mark("first_audio_sent")
            turn.audio_ms += dur

    async def _flush_tool_effects(self) -> None:
        assert self._tools is not None
        effects = self._tools.effects
        while effects.lesson_updates:
            await self.send(effects.lesson_updates.pop(0))

    async def _barge_in(
        self, source: Literal["client", "server"], played_ms: float | None = None
    ) -> None:
        turn = self.turn
        if turn is None or turn.interrupted or not self._busy():
            return
        turn.interrupted = True  # set first: client and server may race to here
        played = played_ms if played_ms is not None else self._played_ms(turn)
        if turn.task and not turn.task.done():
            turn.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await turn.task
        if turn.tts:
            await turn.tts.cancel()
        heard = heard_text(turn.alignment, played)
        self._rewrite_history(turn, f"{heard}…" if heard else "")
        turn.timer.mark("interrupted")
        log.info("turn %d interrupted by %s at %.0f ms: heard %r", turn.n, source, played, heard)
        await self.send(TurnInterrupted(turn=turn.n, heard_text=heard, source=source))
        await self._back_to_listening(turn)

    def _rewrite_history(self, turn: Turn, assistant_text: str) -> None:
        """Replace whatever the agent appended this turn with what was actually said/heard.

        Tool side effects (memory writes) already happened and are reflected in the
        next turn's system prompt, so dropping the tool_use/tool_result pairs here
        loses nothing.
        """
        del self.history[turn.history_mark :]
        if assistant_text:
            self.history.append({"role": "assistant", "content": assistant_text})

    async def _finish_turn(self, turn: Turn) -> None:
        if turn.finished:
            return
        turn.finished = True
        await self.send(TurnMetrics(turn=turn.n, marks=turn.timer.marks))
        await self.memory.record_turn(
            {
                "session": self.session_id,
                "turn": turn.n,
                "providers": self.settings.providers.value,
                "mouth_sync": self.mouth_sync,
                "interrupted": int(turn.interrupted),
                "audio_ms": round(turn.audio_ms, 1),
                **turn.timer.marks,
            }
        )
        await self.memory.save_history(self.session_id, self.history, self.settings.session_ttl_s)
        assert self._tools is not None
        if self._tools.effects.end_requested and not turn.interrupted:
            remaining = max(0.0, turn.audio_ms - self._played_ms(turn)) / 1000.0
            self._spawn(self._close_after(remaining + 1.0))

    async def _back_to_listening(self, turn: Turn) -> None:
        """End of a turn's life: played out, interrupted, or failed. Persists its metrics."""
        if turn.back_to_listening:
            return
        turn.back_to_listening = True
        if turn is self.turn:
            await self.send(StateChange(state="listening", turn=turn.n))
        await self._finish_turn(turn)

    async def _listening_after(self, turn: Turn, delay_s: float) -> None:
        """Fallback for clients that don't report playback.done."""
        await asyncio.sleep(delay_s)
        await self._back_to_listening(turn)

    async def _close_after(self, delay_s: float) -> None:
        await asyncio.sleep(delay_s)
        with contextlib.suppress(Exception):
            await self.t.close(1000)
        self._closed.set()

    async def _system_prompt(self) -> str:
        # Rebuilt every turn: memory written by tools last turn is visible this turn.
        cid = self.child_id
        profile, facts, summaries, lessons = await asyncio.gather(
            self.memory.get_profile(cid),
            self.memory.get_facts(cid),
            self.memory.get_summaries(cid, self.settings.summaries_kept),
            self.memory.all_lessons(cid),
        )
        return build_system_prompt(profile, facts, summaries, lessons, self.curriculum)


SessionFactory = Callable[[Transport], Session]
