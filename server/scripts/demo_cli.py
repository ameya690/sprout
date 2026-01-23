"""Talk to a running Sprout server from the terminal, no app or mic needed.

Typed lines are sent as text.input; audio is "played" by a simulated speaker
that reports playback progress in real time, exactly like the app does, so
barge-in and latency reporting behave as they would on a device.

    uv run python scripts/demo_cli.py                 # interactive
    uv run python scripts/demo_cli.py --scripted      # canned conversation incl. a barge-in

Interactive commands:  /interrupt   /rate N   /quit
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import sys
import time
from typing import Any

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

SR = 16_000
SPEAKER_LATENCY_MS = 25.0  # a typical output buffer on a phone

DIM, BOLD, GREEN, CYAN, YELLOW, RED, RESET = (
    "\033[2m", "\033[1m", "\033[32m", "\033[36m", "\033[33m", "\033[31m", "\033[0m",
)  # fmt: skip


def say(prefix: str, text: str, color: str = "") -> None:
    print(f"{color}{prefix}{RESET} {text}", flush=True)


class SimulatedSpeaker:
    """Plays each turn's audio in wall-clock time and reports progress to the server."""

    def __init__(self, ws: ClientConnection) -> None:
        self.ws = ws
        self.turn = 0
        self.received_ms = 0.0
        self.started_at: float | None = None
        self.task: asyncio.Task[None] | None = None
        self.generation_done = False
        self.idle = asyncio.Event()
        self.idle.set()
        self.started = asyncio.Event()  # cleared per line; set when its reply starts

    def on_audio(self, turn: int, pcm: bytes) -> None:
        if turn != self.turn:
            if turn < self.turn:
                return  # stale audio from an interrupted turn
            self.turn, self.received_ms, self.started_at = turn, 0.0, None
            self.generation_done = False
            self.idle.clear()
            self.started.set()
            self.task = asyncio.create_task(self._play(turn))
        self.received_ms += len(pcm) / 2 / SR * 1000

    def played_ms(self) -> float:
        if self.started_at is None:
            return 0.0
        return min(self.received_ms, (time.perf_counter() - self.started_at) * 1000)

    def playing(self) -> bool:
        return self.task is not None and not self.task.done()

    async def stop(self) -> float:
        played = self.played_ms()
        if self.task:
            self.task.cancel()
        self.idle.set()
        return played

    async def _play(self, turn: int) -> None:
        await asyncio.sleep(SPEAKER_LATENCY_MS / 1000)
        self.started_at = time.perf_counter()
        await self._send({"type": "playback.started", "turn": turn, "delay_ms": SPEAKER_LATENCY_MS})
        while not (self.generation_done and self.played_ms() >= self.received_ms):
            await asyncio.sleep(0.25)
            played = self.played_ms()
            await self._send({"type": "playback.progress", "turn": turn, "played_ms": played})
        await self._send({"type": "playback.done", "turn": turn})
        self.idle.set()

    async def _send(self, msg: dict[str, Any]) -> None:
        with contextlib.suppress(Exception):
            await self.ws.send(json.dumps(msg))


class Tally:
    turns = 0
    errors = 0


async def reader(
    ws: ClientConnection, spk: SimulatedSpeaker, done: asyncio.Event, tally: Tally
) -> None:
    async for raw in ws:
        if isinstance(raw, bytes):
            turn = int.from_bytes(raw[:4], "little")
            spk.on_audio(turn, raw[4:])
            continue
        msg = json.loads(raw)
        match msg["type"]:
            case "session.ready":
                who = msg["child_name"] or "(new child)"
                say("●", f"connected: session {msg['session_id']}, child {who}", DIM)
            case "state":
                say("  ·", msg["state"], DIM)
            case "transcript" if msg["final"]:
                say("  kid ›", msg["text"], BOLD)
            case "agent.text":
                say("  sprout ›", msg["text"], GREEN)
            case "tts.end":
                if msg["turn"] == spk.turn:
                    spk.generation_done = True
            case "lesson.update":
                bar = f"{msg['step']}/{msg['total_steps']}"
                say("  📚", f"{msg['title']} [{bar}] {msg['status']}", CYAN)
            case "turn.interrupted":
                heard = msg["heard_text"] or "(nothing yet)"
                say("  ✋", f"interrupted ({msg['source']}); child heard: {heard!r}", YELLOW)
            case "metrics.turn":
                tally.turns += 1
                m = msg["marks"]
                keys = ("llm_first_token", "tts_first_audio", "first_audio_sent", "e2e")
                parts = [f"{k}={m[k]:.0f}ms" for k in keys if k in m]
                say("  ⏱ ", " ".join(parts), DIM)
            case "error":
                tally.errors += 1
                say("  !", f"{msg['code']}: {msg['message']}", RED)
    done.set()


async def scripted(ws: ClientConnection, spk: SimulatedSpeaker) -> None:
    async def turn(text: str, listen_s: float | None = None) -> None:
        """Say a line, then let Sprout finish (or cut in after listen_s of its reply)."""
        spk.started.clear()
        await ws.send(json.dumps({"type": "text.input", "text": text}))
        await spk.started.wait()
        if listen_s is None:
            await spk.idle.wait()
            await asyncio.sleep(0.6)  # a child's natural pause before answering
            return
        await asyncio.sleep(listen_s)
        played = await spk.stop()  # talk over Sprout mid-sentence, as kids do
        await ws.send(json.dumps({"type": "interrupt", "turn": spk.turn, "played_ms": played}))
        await asyncio.sleep(0.4)

    await turn("hi! my name is Maya")
    await turn("I love dinosaurs")
    await turn("can you teach me something", listen_s=1.3)
    await turn("meat")
    await ws.send(json.dumps({"type": "feedback.rating", "score": 5}))
    await turn("goodbye Sprout")  # Sprout ends the session after its goodbye


async def interactive(ws: ClientConnection, spk: SimulatedSpeaker) -> None:
    loop = asyncio.get_running_loop()

    async def interrupt() -> None:
        played = await spk.stop()
        await ws.send(json.dumps({"type": "interrupt", "turn": spk.turn, "played_ms": played}))

    while True:
        line = (await loop.run_in_executor(None, sys.stdin.readline)).strip()
        if not line:
            continue
        if line == "/quit":
            await ws.send(json.dumps({"type": "session.end"}))
            return
        if line == "/interrupt":
            await interrupt()
        elif line.startswith("/rate "):
            await ws.send(json.dumps({"type": "feedback.rating", "score": int(line.split()[1])}))
        else:
            if spk.playing():  # typing over Sprout counts as talking over it
                await interrupt()
            await ws.send(json.dumps({"type": "text.input", "text": line}))


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--url", default=os.environ.get("SPROUT_URL", "ws://localhost:8000/v1/session"))
    ap.add_argument("--token", default=os.environ.get("SPROUT_API_TOKEN", "dev-token"))
    ap.add_argument("--child", default="demo-child")
    ap.add_argument("--mouth-sync", choices=["tuned", "baseline"], default="tuned")
    ap.add_argument("--scripted", action="store_true")
    args = ap.parse_args()

    async with connect(args.url, max_size=2**22) as ws:
        start = {
            "type": "session.start",
            "token": args.token,
            "child_id": args.child,
            "mouth_sync": args.mouth_sync,
            "client": {"platform": "demo-cli"},
        }
        await ws.send(json.dumps(start))
        spk = SimulatedSpeaker(ws)
        done = asyncio.Event()
        tally = Tally()
        read = asyncio.create_task(reader(ws, spk, done, tally))
        driver = scripted(ws, spk) if args.scripted else interactive(ws, spk)
        with contextlib.suppress(ConnectionClosed):
            await driver
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(done.wait(), timeout=6)
        read.cancel()
    if args.scripted and (tally.errors or tally.turns < 5):
        # Used as a smoke test in CI.
        say("✗", f"scripted run incomplete: {tally.turns} turns, {tally.errors} errors", RED)
        sys.exit(1)


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
