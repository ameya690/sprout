# Sprout 🌱

**A real-time voice companion for kids.** A child talks, and a hand-drawn seedling character talks back: it remembers their name and what they like, plays short learning games, and lets them interrupt it mid-sentence the way kids actually talk.

```
Flutter app  ──── one WebSocket ────  Python server  ──┬── Deepgram   (streaming STT)
  mic (PCM16, echo-cancelled)  ───►                    ├── Claude     (agent + tools)
  speaker + mouth-sync         ◄───  audio + visemes   ├── ElevenLabs (streaming TTS)
                                                       └── Redis      (memory, metrics)
```

* **Streaming STT → agent → TTS over a single WebSocket**, full duplex, with **barge-in**: the child can talk over Sprout and it stops within a frame, then remembers only the words the child actually heard.
* **Agent with tool calls and Redis memory**: Sprout recalls a child's name, interests, and lesson progress across sessions.
* **Mouth-sync and listening states tuned so pauses feel intentional**: visemes from TTS character timestamps, driven by the audio playback clock, plus body language with timing chosen so silence reads as thought rather than lag. Includes the A/B harness (tuned vs a loudness-flap baseline) used to rate naturalness.

> **No API keys? Everything still runs.** `SPROUT_PROVIDERS=fake` swaps in deterministic offline STT/TTS/LLM so the whole loop, tests, and demo work without keys. `local` runs faster-whisper + Kokoro + Ollama on your machine. `cloud` is the real thing.

---

## Architecture

```mermaid
flowchart LR
  subgraph App["Flutter app"]
    MIC[Mic<br/>record, AEC on] --> VAD[Local VAD]
    VAD -- "child talks over Sprout" --> BARGE[stop playback<br/>send interrupt]
    PLAYER[PCM player<br/>playback clock] --> MOUTH[Viseme driver]
    MOUTH --> CHAR[CustomPainter<br/>Sprout]
    PRES[Presence machine] --> CHAR
  end

  subgraph Server["FastAPI /v1/session"]
    STT[STT stream] --> EOU{end of<br/>utterance}
    EOU --> AGENT[Agent<br/>tool loop]
    AGENT -- text deltas --> CHUNK[Phrase chunker] --> SAFE[Safety filter] --> TTS[TTS stream]
    TTS -- audio + char timings --> VIS[Visemes]
    AGENT <-- tools --> MEM[(Redis)]
  end

  MIC == "PCM16 16 kHz" ==> STT
  VIS == "tts.segment + [turn][PCM16]" ==> PLAYER
  BARGE -. interrupt + played_ms .-> AGENT
```

One turn, including a barge-in:

```mermaid
sequenceDiagram
  participant K as Child / App
  participant S as Server
  participant D as Deepgram
  participant L as Claude
  participant E as ElevenLabs
  K->>S: mic audio (continuous, even while Sprout talks)
  S->>D: audio
  D-->>S: speech_final "can you teach me something"
  S->>L: stream (system prompt rebuilt from Redis memory)
  L-->>S: tool_use start_lesson
  S->>S: run tool (Redis), continue stream
  L-->>S: "Let's play! Some dinosaurs ate plants..."
  S->>E: first phrase as soon as it's a phrase
  E-->>S: audio + character timestamps
  S-->>K: tts.segment (visemes), then [turn][pcm]
  K->>K: play; mouth follows playback clock
  Note over K: child starts talking
  K->>K: local VAD: stop audio now
  K->>S: interrupt {turn, played_ms: 1310}
  S->>L: cancel
  S->>E: close_context
  S->>S: history := only what was heard ("Let's play! Some…")
  S-->>K: turn.interrupted {heard_text}
```

Design notes worth reading in the code:

| Where | What |
|---|---|
| [`server/src/sprout/session.py`](server/src/sprout/session.py) | The turn loop: full duplex, cancellation, barge-in from either side, echo rejection, **history rewritten to what was actually heard** |
| [`server/src/sprout/speech/chunker.py`](server/src/sprout/speech/chunker.py) | Cutting LLM deltas into TTS phrases: aggressive first cut for time-to-first-audio |
| [`server/src/sprout/speech/elevenlabs.py`](server/src/sprout/speech/elevenlabs.py) | Multi-context WebSocket: one socket per conversation, one context per reply, closed on barge-in |
| [`server/src/sprout/agent/agent.py`](server/src/sprout/agent/agent.py) | Tool loop that only ever appends API-valid history, so cancelling mid-turn is safe |
| [`server/src/sprout/memory/store.py`](server/src/sprout/memory/store.py) | Redis key layout for profile, facts, lessons, summaries, metrics |
| [`app/lib/audio/player.dart`](app/lib/audio/player.dart) + [`playback_clock.dart`](app/lib/audio/playback_clock.dart) | Pull-model PCM playback and the clock the mouth is drawn against |
| [`app/lib/character/mouth_driver.dart`](app/lib/character/mouth_driver.dart) | Tuned viseme driver (lead, asymmetric easing, bilabial closure, pause detection) vs the amplitude baseline |
| [`app/lib/conversation/presence.dart`](app/lib/conversation/presence.dart) | Listening / attentive / thinking / speaking / settling, with the timing that makes pauses feel deliberate |

## Quick start (no keys)

```bash
docker compose up --build              # Redis + API with SPROUT_PROVIDERS=fake
cd server && uv sync
uv run python scripts/demo_cli.py --scripted
```

The demo client types instead of speaking and simulates a speaker that reports playback progress, exactly as the app does:

```
● connected: session b965862b76ad4e02, child (new child)
  kid › hi! my name is Maya
  sprout › Hi Maya!
  sprout › What a lovely name.
  sprout › What do you like to do?
  kid › I love dinosaurs
  sprout › Ooh, dinosaurs!
  sprout › That's so cool.
  sprout › Which one is your favorite?
  kid › can you teach me something
  📚 Dinosaur detectives [0/4] started
  sprout › Let's play!
  sprout › Some dinosaurs ate plants and some ate meat.
  sprout › What did T. rex eat?
  ✋ interrupted (client); child heard: "Let's play! Some"
  kid › meat
  📚 Dinosaur detectives [1/4] progress
  sprout › Great job!
  sprout › What do we call the bones and prints dinosaurs left in rocks?
  kid › goodbye Sprout
  sprout › Bye bye, Maya!
  sprout › Talk soon.
```

Run it again with the same `--child` and Sprout greets Maya by name, asks about dinosaurs, and the lesson resumes at step 2: that's Redis memory across sessions. The fake LLM is a pattern matcher, not a model; it exists to exercise every code path (each tool, multi-round tool use, interruption) deterministically. Per-turn latency lines (`⏱`) are printed too, but with fake providers they only reflect fixed artificial delays.

Interactive: `uv run python scripts/demo_cli.py` and type; typing while Sprout "speaks" interrupts it.

## Running with real providers

```bash
cp server/.env.example server/.env
# SPROUT_PROVIDERS=cloud, plus DEEPGRAM_API_KEY, ELEVENLABS_API_KEY, ANTHROPIC_API_KEY
docker compose up --build
```

| Set | STT | LLM | TTS | Notes |
|---|---|---|---|---|
| `cloud` | Deepgram `nova-3` live, 300 ms endpointing, VAD events | Claude `claude-haiku-4-5`, streaming tool use | ElevenLabs `eleven_flash_v2_5`, multi-context WS, `pcm_16000` + alignment | The latency target |
| `local` | faster-whisper `small.en` + energy endpointer | Ollama (`llama3.1:8b`, tool calling) | Kokoro (word timestamps → visemes) | `uv sync --extra local`; noticeably slower turns |
| `fake` | energy VAD + scripted transcripts | rule-based | tone + exact alignment | tests, demo, CI |

All three implement the same small protocols (`speech/types.py`, `agent/llm.py`), so the session code doesn't know which it's talking to. Model IDs and voice are env-configurable; see [`server/.env.example`](server/.env.example).

## The app

```bash
cd app
./tool/bootstrap.sh          # generates ios/ + android/, patches mic permissions
flutter run --dart-define=SPROUT_URL=ws://10.0.2.2:8000/v1/session   # Android emulator
```

iOS and Android only: it needs a real microphone with echo cancellation. See [`app/README.md`](app/README.md) for device setup and dart-defines (`SPROUT_MOUTH_SYNC=tuned|baseline|ab`, `SPROUT_DEBUG=true` for an on-screen latency line).

## Measuring it

No benchmark results are committed: latency depends on keys, region, network and device, and naturalness on who's rating. The repo ships the instrumentation to produce both.

**Latency** ([`docs/LATENCY.md`](docs/LATENCY.md)). Every turn records stage marks to a Redis stream (end of utterance → LLM first token → first phrase → TTS first audio → first byte sent → client playback start). Then:

```bash
uv run python bench/latency.py report --providers cloud    # p50/p90/p95 per stage
uv run python bench/latency.py run my_utterances/*.wav     # client-observed round trip from real audio
```

**Naturalness** ([`docs/NATURALNESS.md`](docs/NATURALNESS.md)). The app assigns each session a mouth-sync arm (`tuned` or `baseline`) at random, and testers rate "how natural did Sprout feel?" (1–5) afterwards, blind to the arm. `bench/naturalness.py` reports per-arm means, the share rated natural (4–5), and tuned/baseline ratios with bootstrap CIs.

## Tests

```bash
cd server && uv run pytest        # units + WebSocket end-to-end, on fakes + fakeredis
cd app && flutter test            # protocol, viseme timeline/driver, playback clock, presence, VAD, controller, widget
```

The server suite drives the real `/v1/session` endpoint: full turns, memory across sessions, lessons, client and server barge-in (from synthetic mic audio), echo rejection, safety, parent endpoints. CI also builds the Docker image and runs the scripted demo against it as a smoke test, and builds an Android debug APK.

## Repository layout

```
server/
  src/sprout/
    session.py        turn loop, barge-in, heard-text, metrics
    protocol.py       wire messages (pydantic), audio framing
    agent/            LLM protocol + Claude / Ollama / fake, tools, prompts, tool loop
    speech/           STT/TTS protocols + Deepgram / ElevenLabs / local / fake, chunker, visemes
    memory/           Redis store, session summaries
    lessons/          curriculum (JSON) and lesson picking
    safety.py         output filter before TTS
  scripts/demo_cli.py
  bench/              latency + naturalness analysis
app/
  lib/audio/          mic (record), PCM player + playback clock, local VAD
  lib/character/      visemes, mouth drivers, animator, CustomPainter
  lib/conversation/   controller, presence state machine
  lib/net/ lib/protocol/ lib/ui/
PROTOCOL.md           the WebSocket protocol
docs/                 LATENCY.md, NATURALNESS.md
```

## What this isn't

* **Not production auth.** One shared token (`SPROUT_API_TOKEN`) for the app and the parent endpoints. A real deployment needs per-family accounts, and verifiable parental consent before storing anything about a child (COPPA/GDPR-K).
* **Not a content-safety system.** Guardrails live in the system prompt; `safety.py` is a last-line keyword/pattern filter before audio. A real product needs a proper moderation layer on both the child's input and Sprout's output, plus human review.
* **Data handling is minimal by design**: no audio is stored; per-child memory is a handful of facts the model chose to save, bounded in size, viewable and deletable by a parent (`GET`/`DELETE /v1/parent/children/{id}`).

## License

MIT. See [LICENSE](LICENSE).

---

*Sprout was originally built in January 2026; that repository was lost, and this is a reconstruction of it.*
