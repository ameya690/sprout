"""Builds the STT / TTS / LLM trio selected by SPROUT_PROVIDERS."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from sprout.agent.llm import LLM
from sprout.config import ProviderSet, Settings
from sprout.speech.types import STT, TTS


class MissingKeyError(RuntimeError):
    pass


@dataclass
class Providers:
    stt: STT
    # TTS holds a per-conversation socket (ElevenLabs), so one per session.
    make_tts: Callable[[], TTS]
    llm: LLM


def _key(value: object, name: str) -> str:
    secret = getattr(value, "get_secret_value", None)
    if secret is None:
        raise MissingKeyError(
            f"{name} is not set. Export it, or run with SPROUT_PROVIDERS=fake (offline) "
            "or SPROUT_PROVIDERS=local (faster-whisper + Kokoro + Ollama)."
        )
    return str(secret())


def build_providers(s: Settings) -> Providers:
    match s.providers:
        case ProviderSet.cloud:
            from sprout.agent.anthropic_llm import AnthropicLLM
            from sprout.speech.deepgram import DeepgramSTT
            from sprout.speech.elevenlabs import ElevenLabsTTS

            dg, el, an = (
                _key(s.deepgram_api_key, "DEEPGRAM_API_KEY"),
                _key(s.elevenlabs_api_key, "ELEVENLABS_API_KEY"),
                _key(s.anthropic_api_key, "ANTHROPIC_API_KEY"),
            )
            return Providers(
                stt=DeepgramSTT(
                    dg, s.deepgram_model, s.deepgram_endpointing_ms, s.deepgram_utterance_end_ms
                ),
                make_tts=lambda: ElevenLabsTTS(
                    el, s.elevenlabs_voice_id, s.elevenlabs_model, s.sample_rate
                ),
                llm=AnthropicLLM(an, s.anthropic_model, s.llm_max_tokens),
            )
        case ProviderSet.local:
            from sprout.agent.ollama_llm import OllamaLLM
            from sprout.speech.local import KokoroTTS, WhisperSTT

            kokoro = KokoroTTS(s.kokoro_voice, s.sample_rate)  # loads the model once
            return Providers(
                stt=WhisperSTT(s.whisper_model, s.whisper_device),
                make_tts=lambda: kokoro,
                llm=OllamaLLM(s.ollama_url, s.ollama_model),
            )
        case ProviderSet.fake:
            from sprout.agent.fake_llm import FakeLLM
            from sprout.speech.fake import FakeSTT, FakeTTS

            # Small artificial delays so the demo shows realistic-looking timings.
            return Providers(
                stt=FakeSTT(),
                make_tts=lambda: FakeTTS(s.sample_rate, first_byte_delay_s=0.12),
                llm=FakeLLM(token_delay_s=0.01, first_token_delay_s=0.18),
            )
