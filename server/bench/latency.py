"""Turn latency: report what the server recorded, or measure a live round trip.

``report`` reads the per-turn marks every session writes to Redis
(``sprout:metrics:turns``) and prints percentiles per stage. Marks are
relative to the server's end-of-utterance decision; see sprout/metrics.py.

``run`` measures what a child actually experiences: it streams recorded
utterances (16 kHz mono WAV) into a session at real-time pace, followed by
silence, and times from the last sample of speech leaving the client to the
first reply audio frame arriving back. That includes endpointing silence,
network, STT, LLM, and TTS. Add the device's output latency (reported by the
app as client_play_delay) for mouth-to-ear.

    uv run python bench/latency.py report --providers cloud
    uv run python bench/latency.py run bench/utterances/*.wav --repeat 5
    uv run python bench/latency.py run --text "what's your favorite color" --repeat 20
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import time
import wave
from pathlib import Path

from redis.asyncio import Redis
from websockets.asyncio.client import ClientConnection, connect

SR = 16_000
FRAME_MS = 20
STAGES = (
    "llm_first_token",
    "first_phrase",
    "tts_first_audio",
    "first_audio_sent",
    "client_play_delay",
    "e2e",
)


def pct(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    s = sorted(values)
    k = (len(s) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def table(rows: dict[str, list[float]]) -> str:
    out = [f"{'stage':<20}{'n':>6}{'p50':>9}{'p90':>9}{'p95':>9}{'max':>9}"]
    for name, vals in rows.items():
        if not vals:
            continue
        out.append(
            f"{name:<20}{len(vals):>6}{pct(vals, 0.5):>9.0f}{pct(vals, 0.9):>9.0f}"
            f"{pct(vals, 0.95):>9.0f}{max(vals):>9.0f}"
        )
    return "\n".join(out)


async def report(args: argparse.Namespace) -> None:
    r = Redis.from_url(args.redis, decode_responses=True)
    entries = await r.xrevrange("sprout:metrics:turns", count=args.last)
    await r.aclose()
    rows: dict[str, list[float]] = {s: [] for s in STAGES}
    n = 0
    for _, f in entries:
        if args.providers and f.get("providers") != args.providers:
            continue
        if f.get("interrupted") == "1" and not args.include_interrupted:
            continue
        n += 1
        for s in STAGES:
            if s in f:
                rows[s].append(float(f[s]))
    if not n:
        print("no turns recorded yet (run some sessions first)")
        return
    print(f"{n} turns, ms since end of utterance\n")
    print(table(rows))


async def _session(url: str, token: str) -> ClientConnection:
    ws = await connect(url, max_size=2**22)
    await ws.send(json.dumps({"type": "session.start", "token": token, "child_id": "bench"}))
    while True:
        msg = await ws.recv()
        if isinstance(msg, str) and json.loads(msg)["type"] == "session.ready":
            return ws


async def _await_reply_audio(ws: ClientConnection, after_turn: int) -> tuple[int, float]:
    while True:
        msg = await ws.recv()
        if isinstance(msg, bytes):
            turn = int.from_bytes(msg[:4], "little")
            if turn > after_turn:
                return turn, time.perf_counter()


async def _drain_turn(ws: ClientConnection, turn: int) -> None:
    while True:
        msg = await ws.recv()
        if isinstance(msg, str):
            m = json.loads(msg)
            if m["type"] == "tts.end" and m["turn"] == turn:
                await ws.send(json.dumps({"type": "playback.done", "turn": turn}))
                return


def _read_wav(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (SR, 1, 2):
            raise SystemExit(f"{path}: need 16 kHz mono 16-bit PCM WAV")
        return w.readframes(w.getnframes())


async def run(args: argparse.Namespace) -> None:
    ws = await _session(args.url, args.token)
    frame = SR * FRAME_MS // 1000 * 2
    silence = bytes(frame)
    results: list[float] = []
    turn = 0
    inputs: list[str | Path] = [Path(p) for p in args.wavs] or [args.text]
    for _ in range(args.repeat):
        for item in inputs:
            if isinstance(item, Path):
                pcm = _read_wav(item)
                for i in range(0, len(pcm), frame):
                    await ws.send(pcm[i : i + frame])
                    await asyncio.sleep(FRAME_MS / 1000)
                t_end = time.perf_counter()
                waiter = asyncio.create_task(_await_reply_audio(ws, turn))
                while not waiter.done():  # keep the mic "open" with silence, like the app
                    await ws.send(silence)
                    await asyncio.sleep(FRAME_MS / 1000)
                turn, t_audio = waiter.result()
            else:
                t_end = time.perf_counter()
                await ws.send(json.dumps({"type": "text.input", "text": item}))
                turn, t_audio = await _await_reply_audio(ws, turn)
            rt = (t_audio - t_end) * 1000
            results.append(rt)
            print(f"turn {turn:>3}: {rt:6.0f} ms  ({item})")
            await _drain_turn(ws, turn)
    await ws.close()
    print(
        f"\nround trip, end of speech -> first reply audio (n={len(results)}): "
        f"p50 {pct(results, 0.5):.0f} ms, p95 {pct(results, 0.95):.0f} ms, "
        f"mean {statistics.fmean(results):.0f} ms"
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("report")
    rp.add_argument(
        "--redis", default=os.environ.get("SPROUT_REDIS_URL", "redis://localhost:6379/0")
    )
    rp.add_argument("--providers", choices=["cloud", "local", "fake"])
    rp.add_argument("--last", type=int, default=1000)
    rp.add_argument("--include-interrupted", action="store_true")
    rn = sub.add_parser("run")
    rn.add_argument("wavs", nargs="*")
    rn.add_argument("--text", default="what is your favorite animal")
    rn.add_argument("--repeat", type=int, default=5)
    rn.add_argument("--url", default=os.environ.get("SPROUT_URL", "ws://localhost:8000/v1/session"))
    rn.add_argument("--token", default=os.environ.get("SPROUT_API_TOKEN", "dev-token"))
    args = ap.parse_args()
    asyncio.run(report(args) if args.cmd == "report" else run(args))


if __name__ == "__main__":
    main()
