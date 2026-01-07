"""Runtime configuration, read from the environment (or a .env file)."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class ProviderSet(StrEnum):
    cloud = "cloud"  # Deepgram + ElevenLabs + Claude
    local = "local"  # faster-whisper + Kokoro + Ollama (pip install '.[local]')
    fake = "fake"  # deterministic, offline; used by tests and the demo CLI


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SPROUT_", env_file=".env", extra="ignore")

    providers: ProviderSet = ProviderSet.fake
    api_token: SecretStr = SecretStr("dev-token")
    redis_url: str = "redis://localhost:6379/0"

    # Audio on the wire, both directions: raw PCM, signed 16-bit little-endian, mono.
    sample_rate: int = 16_000

    # --- Deepgram (streaming STT) ---
    deepgram_api_key: SecretStr | None = Field(default=None, validation_alias="DEEPGRAM_API_KEY")
    deepgram_model: str = "nova-3"
    # Silence (ms) before Deepgram marks speech_final. The single biggest lever on
    # perceived latency: lower is snappier but cuts off kids who pause mid-thought.
    deepgram_endpointing_ms: int = 300
    deepgram_utterance_end_ms: int = 1000

    # --- ElevenLabs (streaming TTS, multi-context WebSocket) ---
    elevenlabs_api_key: SecretStr | None = Field(
        default=None, validation_alias="ELEVENLABS_API_KEY"
    )
    elevenlabs_voice_id: str = "pNInz6obpgDQGcFmaJgB"
    elevenlabs_model: str = "eleven_flash_v2_5"

    # --- Anthropic (agent LLM) ---
    anthropic_api_key: SecretStr | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
    anthropic_model: str = "claude-haiku-4-5"
    llm_max_tokens: int = 300

    # --- Local providers ---
    whisper_model: str = "small.en"
    whisper_device: str = "auto"
    kokoro_voice: str = "af_heart"
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1:8b"

    # --- Conversation behaviour ---
    # A barge-in from server-side VAD only counts once the interim transcript has
    # at least this many words; coughs and "mm" shouldn't stop Sprout mid-sentence.
    barge_in_min_words: int = 1
    session_ttl_s: int = 60 * 60
    history_turns: int = 12
    summaries_kept: int = 5


@lru_cache
def get_settings() -> Settings:
    return Settings()
