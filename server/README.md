# Sprout server

FastAPI + asyncio. One WebSocket per conversation at `/v1/session` ([protocol](../PROTOCOL.md)), Redis for memory and metrics.

## Run

```bash
uv sync                                   # Python 3.12; uv fetches it if needed
docker compose -f ../docker-compose.yml up -d redis
uv run sprout                             # http://localhost:8000, SPROUT_PROVIDERS=fake by default
```

Configuration is environment variables (or `.env`), see [`.env.example`](.env.example) and [`src/sprout/config.py`](src/sprout/config.py).

| Variable | Default | |
|---|---|---|
| `SPROUT_PROVIDERS` | `fake` | `cloud` \| `local` \| `fake` |
| `SPROUT_API_TOKEN` | `dev-token` | shared by the app and the parent endpoints |
| `SPROUT_REDIS_URL` | `redis://localhost:6379/0` | |
| `DEEPGRAM_API_KEY`, `ELEVENLABS_API_KEY`, `ANTHROPIC_API_KEY` | | required for `cloud`; startup fails with a clear message if missing |
| `SPROUT_ANTHROPIC_MODEL` | `claude-haiku-4-5` | |
| `SPROUT_ELEVENLABS_VOICE_ID` / `_MODEL` | a stock voice / `eleven_flash_v2_5` | |
| `SPROUT_DEEPGRAM_ENDPOINTING_MS` | `300` | silence before end of utterance; see docs/LATENCY.md |
| `SPROUT_BARGE_IN_MIN_WORDS` | `1` | server-side barge-in threshold |

### Local providers

```bash
uv sync --extra local                     # faster-whisper, Kokoro (pulls torch)
ollama pull llama3.1:8b && ollama serve
SPROUT_PROVIDERS=local uv run sprout
```

Kokoro's English pipeline uses espeak-ng as a fallback for unknown words (`brew install espeak-ng` / `apt install espeak-ng`). The first run downloads model weights.

## HTTP endpoints

| | |
|---|---|
| `GET /healthz` | Redis ping + active provider set |
| `WS /v1/session` | the conversation |
| `POST /v1/sessions/{id}/rating` | `{"score": 1-5}`, bearer token. Post-session rating after the socket closed |
| `GET /v1/parent/children/{id}` | everything stored about a child, bearer token |
| `DELETE /v1/parent/children/{id}` | forget a child entirely, bearer token |

## Develop

```bash
uv run pytest                 # all offline: fake providers + fakeredis
uv run ruff check . && uv run ruff format --check . && uv run mypy
uv run python scripts/demo_cli.py [--scripted]
uv run python bench/latency.py report
uv run python bench/naturalness.py
```

Dependencies are locked against the package index as of early January 2026 (`[tool.uv] exclude-newer`), so `uv.lock` is reproducible.

## Adding a provider

Implement the protocol in [`speech/types.py`](src/sprout/speech/types.py) (`STT`/`STTStream` or `TTS`/`TTSStream`) or [`agent/llm.py`](src/sprout/agent/llm.py) (`LLM`), and add a branch in [`providers.py`](src/sprout/providers.py). For mouth-sync, a TTS should return per-character timings (`Alignment`). If it only has word timings, `Alignment.from_words` spreads them over characters.
