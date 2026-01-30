# Latency

What a child experiences is the gap between *they stop talking* and *Sprout starts talking*. In conversation, gaps over about a second start to feel like the other side didn't hear you. This doc covers where that time goes, what the design does about each part, and how to measure it.

## Where the time goes

```
child stops ─┬─ endpointing silence ──┬─ STT final ─┬─ LLM first token ─┬─ first phrase ─┬─ TTS first audio ─┬─ network ─┬─ device output
             │  (deliberate wait)     │             │                   │                │                   │           │
             └──────────── before eou ┘└────────────────────────── server marks (metrics.turn) ──────────────┘└─ client ─┘
```

| Stage | Lever in this codebase |
|---|---|
| Endpointing silence | `SPROUT_DEEPGRAM_ENDPOINTING_MS` (300 by default). The biggest single knob, and a trade-off: kids pause mid-sentence, so lower values cut them off. `utterance_end_ms` is a backstop for noisy rooms. |
| STT finalisation | Deepgram streaming with interim results: the final for the last words arrives right after the endpoint. |
| LLM time to first token | Small, fast model by default (`claude-haiku-4-5`), short `max_tokens`, system prompt marked cacheable (stable for the session). The memory block is rebuilt each turn from Redis (~1 ms). |
| First phrase | `PhraseChunker` cuts the first phrase at the first comma after ~12 characters instead of waiting for a sentence. Later phrases wait for longer clauses, which sound better. |
| TTS time to first audio | ElevenLabs Flash over a **persistent** multi-context WebSocket: no per-reply handshake. Each phrase is sent with `flush`. Raw `pcm_16000` means no decoder on the device. |
| Tool calls | A tool round trip is a second LLM call before any speech. The prompt asks the model to speak in the same turn as tool calls, and tool execution is Redis-only (sub-millisecond). |
| Device output | Small native buffer in the player (`thresholdMs` 60 + `feedMs` 40), and no decoding step. |

## What gets recorded

Every turn writes its marks to the Redis stream `sprout:metrics:turns` and sends them to the client as `metrics.turn`. All are ms since **eou**, the moment the server decided the child had finished (see `sprout/metrics.py`):

| Mark | Meaning |
|---|---|
| `llm_first_token` | first text or tool call from the model |
| `first_phrase` | first phrase handed to TTS |
| `tts_first_audio` | first audio chunk back from TTS |
| `first_audio_sent` | first audio frame written to the socket |
| `client_play_delay` | measured on the device: first frame received → first sample played |
| `e2e` | `first_audio_sent + client_play_delay` |

Interrupted turns are tagged `interrupted=1` and excluded from reports by default.

```bash
uv run python bench/latency.py report --providers cloud
```

## Measuring the full round trip

The server marks start at eou, so they **exclude the endpointing silence and the uplink**. For the number a child would feel, use `bench/latency.py run` with recorded utterances (16 kHz mono WAV). It streams each file at real-time pace, keeps the "mic" open with silence afterwards, and times from the last sample of speech leaving the client to the first reply audio frame arriving:

```bash
uv run python bench/latency.py run recordings/*.wav --repeat 5
```

Add `client_play_delay` from the device report for mouth-to-ear. Measure from the network you care about (home Wi-Fi to your deployment region), not localhost.

## Things that look like latency but aren't

* **Thinking-face flicker.** A fast reply that briefly shows "thinking" feels *slower* than one that doesn't. The app shows thinking only after 300 ms (`PresenceMachine.thinkingDelayMs`).
* **Lip-sync lag.** Audio that plays on time with a mouth 100 ms late reads as delay. The mouth is driven by the playback clock (not network arrival) with a 40 ms visual lead.
