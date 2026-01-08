# Sprout WebSocket protocol, v1

One WebSocket per conversation: `ws(s)://<host>/v1/session`.

Source of truth: [`server/src/sprout/protocol.py`](server/src/sprout/protocol.py) (pydantic models). The app mirrors it in [`app/lib/protocol/messages.dart`](app/lib/protocol/messages.dart).

## Frames

| Direction | Frame | Contents |
|---|---|---|
| client → server | text | JSON control message |
| client → server | binary | mic audio: raw PCM, signed 16-bit little-endian, mono, 16 kHz. Any chunk size; 20–100 ms is typical. |
| server → client | text | JSON control message |
| server → client | binary | `[u32 LE turn][PCM16LE mono 16 kHz]`: reply audio, prefixed with its turn number |

The turn prefix lets the app drop audio from a turn it has already interrupted, without waiting for the server to hear about it.

The mic streams **continuously**, including while Sprout is talking. That's what makes server-side barge-in possible, and it requires echo cancellation on the device.

## Session lifecycle

```
client                                  server
  ── session.start ──────────────────►    (must be the first message, within 5 s)
  ◄───────────────────── session.ready
  ◄──────────────── state: listening
  ══ mic audio ═════════════════════►
                                          ... utterance detected ...
  ◄──────────── transcript (final)
  ◄──────────────── state: thinking
  ◄──────────────────── agent.text      (caption, per phrase)
  ◄──────────────── state: speaking
  ◄──────────────────── tts.segment     (visemes for the audio that follows)
  ◄════════════════ [turn][pcm] ═════
  ── playback.started ───────────────►
  ── playback.progress (every ~250 ms)►
  ◄──────────────────────── tts.end
  ◄─────────────────── metrics.turn
  ── playback.done ──────────────────►
  ◄─────────────── state: listening
```

Close codes: `4400` bad or missing `session.start`, `4401` bad token, `1000` normal (including when Sprout ends the session after saying goodbye).

## Client → server

| `type` | Fields | Notes |
|---|---|---|
| `session.start` | `token`, `child_id` (`[A-Za-z0-9_-]{1,64}`), `mouth_sync` (`tuned`\|`baseline`), `client` (free-form string map), `v` | Must be first. |
| `text.input` | `text` | A typed utterance; skips STT. Used by the demo CLI. |
| `playback.started` | `turn`, `delay_ms` | First sample of a turn audible. `delay_ms` = first frame received → first sample played, measured on the device (no clock sync needed). |
| `playback.progress` | `turn`, `played_ms` | Playback position within the turn's audio. Lets the server work out what was heard if it detects the barge-in itself. |
| `playback.done` | `turn` | The turn's audio finished playing. |
| `interrupt` | `turn`, `played_ms` | The app's own VAD heard the child over Sprout and **already stopped playback**. `played_ms` is exact. |
| `feedback.rating` | `score` (1–5), `note` | Tester rating. Also available as `POST /v1/sessions/{id}/rating` for after the socket has closed. |
| `session.end` | | Clean shutdown; the server writes the session summary to memory. |

## Server → client

| `type` | Fields | Notes |
|---|---|---|
| `session.ready` | `session_id`, `child_name` (null if unknown), `sample_rate`, `mouth_sync`, `v` | |
| `state` | `state` (`listening`\|`thinking`\|`speaking`), `turn` | Raw conversation state. The app derives richer body language from it (see `presence.dart`). |
| `transcript` | `text`, `final` | Interim transcripts (`final: false`) while the child talks; one final per utterance. |
| `agent.text` | `turn`, `text` | Each phrase exactly as sent to TTS (after the safety filter). |
| `tts.segment` | `turn`, `start_ms`, `duration_ms`, `text`, `visemes: [{t, v}]` | Sent **before** the audio it describes. All times are ms from the start of the turn's audio, so they line up with the playback clock. |
| `tts.end` | `turn`, `total_ms` | No more audio for this turn. |
| `turn.interrupted` | `turn`, `heard_text`, `source` (`client`\|`server`) | `heard_text` is what the model will remember having said: cut at the last fully played word. |
| `lesson.update` | `lesson_id`, `title`, `step`, `total_steps`, `status` (`started`\|`progress`\|`completed`) | |
| `metrics.turn` | `turn`, `marks: {stage: ms}` | See [docs/LATENCY.md](docs/LATENCY.md). |
| `error` | `code`, `message` | `bad_start`, `unauthorized`, `bad_message`, `turn_failed`. |

## Visemes

`rest mbp fv th l wq o u e ai etc`. Mapped from graphemes, with digraphs first (`th sh ch oo ee ea ou ow ph wh`). Visemes shorter than 45 ms merge into their neighbour; punctuation becomes `rest` only if the pause is at least 90 ms. Every segment's list ends with a `rest`. See [`speech/visemes.py`](server/src/sprout/speech/visemes.py).

## Barge-in

Either side can detect it:

* **Client**: the local VAD (threshold raised ~10 dB and onset lengthened while playing, to reject echo) fires while audio is playing. The app stops playback immediately and sends `interrupt` with the exact `played_ms`.
* **Server**: while a turn is generating or still playing, an interim transcript arrives with at least `SPROUT_BARGE_IN_MIN_WORDS` words that are *not* mostly words Sprout is currently saying (echo check). `played_ms` comes from the last `playback.progress`, extrapolated in real time.

Then the server cancels the LLM stream and the TTS context, rewrites the conversation history so the assistant turn contains only `heard_text` + `…`, and sends `turn.interrupted`. If nothing was heard, the assistant turn is dropped and the child's next words are merged with their previous utterance, since they hadn't finished their thought.

## Versioning

`v` is sent in `session.start` and `session.ready`. Additive changes (new optional fields, new message types) don't bump it; clients ignore unknown types. Anything else is v2.
