from __future__ import annotations

import base64
import itertools
import json
from urllib.parse import parse_qs, urlparse

import numpy as np
import pytest

from sprout.session import heard_text, looks_like_echo
from sprout.speech.chunker import PhraseChunker
from sprout.speech.deepgram import DeepgramSTT, parse_message
from sprout.speech.elevenlabs import ElevenLabsTTS, parse_alignment
from sprout.speech.endpointer import Endpointer, VadEvent
from sprout.speech.local import float_to_pcm16, resample
from sprout.speech.types import Alignment, SpeechStarted, Transcript, UtteranceEnd
from sprout.speech.visemes import VISEMES, alignment_to_visemes
from tests.conftest import frames, silence, tone


def uniform(text: str, ms: float = 60.0) -> Alignment:
    return Alignment(list(text), [i * ms for i in range(len(text))], [ms] * len(text))


# ------------------------------------------------------------------ chunker


def stream(chunker: PhraseChunker, text: str) -> list[str]:
    out: list[str] = []
    for i in range(0, len(text), 3):  # token-ish deltas
        out += chunker.feed(text[i : i + 3])
    return out + chunker.flush()


def test_chunker_cuts_first_phrase_early_at_a_comma() -> None:
    text = "Wow, that sounds like fun, let me think about what we could do next. Okay!"
    phrases = stream(PhraseChunker(), text)
    assert phrases == [
        "Wow, that sounds like fun,",  # not "Wow,": too short to sound natural alone
        "let me think about what we could do next.",
        "Okay!",
    ]


def test_chunker_later_phrases_wait_for_longer_clauses() -> None:
    phrases = stream(PhraseChunker(), "Hi. Cows say moo, ducks say quack, and sheep say baa.")
    assert phrases == ["Hi.", "Cows say moo, ducks say quack, and sheep say baa."]


def test_chunker_does_not_split_abbreviations() -> None:
    phrases = stream(PhraseChunker(), "Long ago. What did T. rex eat? Ask Dr. Bear. So do I. Yes!")
    assert phrases == ["Long ago.", "What did T. rex eat?", "Ask Dr. Bear.", "So do I.", "Yes!"]


def test_chunker_hard_wraps_runaway_text_on_a_space() -> None:
    phrases = stream(PhraseChunker(max_chars=30), "word " * 20)
    assert all(len(p) <= 30 for p in phrases)
    assert " ".join(phrases).split() == ["word"] * 20


# ------------------------------------------------------------------ visemes


def test_visemes_cover_letters_digraphs_and_end_at_rest() -> None:
    vis = alignment_to_visemes(uniform("the moon"))
    ids = [v.v for v in vis]
    assert ids[0] == "th" and "mbp" in ids and "u" in ids
    assert ids[-1] == "rest"
    assert all(v in VISEMES for v in ids)
    assert [v.t for v in vis] == sorted(v.t for v in vis)


def test_visemes_merge_flicker_and_repeats() -> None:
    vis = alignment_to_visemes(uniform("mmmm", ms=10.0))
    assert [v.v for v in vis] == ["mbp", "rest"]
    fast = alignment_to_visemes(uniform("abcdefgh", ms=15.0))
    durations = [b.t - a.t for a, b in itertools.pairwise(fast)]
    assert all(d >= 45.0 for d in durations[:-1])


def test_visemes_offset_and_pause() -> None:
    al = Alignment(list("hi. yo"), [0, 60, 120, 240, 300, 360], [60, 60, 120, 60, 60, 60])
    vis = alignment_to_visemes(al, offset_ms=1000)
    assert vis[0].t == 1000
    assert any(v.v == "rest" and 1100 <= v.t <= 1150 for v in vis)


def test_alignment_from_word_timings() -> None:
    al = Alignment.from_words([("hi", 0, 200), ("there", 300, 800)])
    assert al.text == "hi there"
    assert al.start_ms[0] == 0 and al.start_ms[1] == 100
    assert al.start_ms[3] == 300  # 't'
    assert al.dur_ms[2] == 100  # the gap


# ------------------------------------------------------------------ barge-in helpers


def test_heard_text_cuts_at_word_boundary() -> None:
    al = uniform("Cows say moo. Ducks say quack.", ms=50)
    assert heard_text(al, 0) == ""
    assert heard_text(al, 160) == ""  # "Cow" of "Cows"
    assert heard_text(al, 175) == "Cows"  # midpoint of the "s" has played
    assert heard_text(al, 400) == "Cows say"
    assert heard_text(al, 10_000) == "Cows say moo. Ducks say quack."


def test_echo_detection() -> None:
    spoken = "Cows say moo, ducks say quack!"
    assert looks_like_echo("ducks say", spoken)
    assert not looks_like_echo("wait stop", spoken)
    assert not looks_like_echo("", spoken)


# ------------------------------------------------------------------ endpointer


def test_endpointer_detects_start_and_end() -> None:
    vad = Endpointer()
    events = [vad.process(f) for f in frames(silence(200) + tone(300) + silence(400))]
    fired = [e for e in events if e]
    assert fired == [VadEvent.START, VadEvent.END]


def test_endpointer_ignores_clicks() -> None:
    vad = Endpointer()
    events = [vad.process(f) for f in frames(tone(40) + silence(300))]
    assert not any(events)


# ------------------------------------------------------------------ Deepgram


def test_deepgram_url_carries_latency_settings() -> None:
    q = parse_qs(urlparse(DeepgramSTT("k", "nova-3", 300, 1000).url(16_000)).query)
    assert q["model"] == ["nova-3"] and q["encoding"] == ["linear16"]
    assert q["endpointing"] == ["300"] and q["vad_events"] == ["true"]
    assert q["interim_results"] == ["true"]


def test_deepgram_messages() -> None:
    assert parse_message({"type": "SpeechStarted", "timestamp": 1.2}) == SpeechStarted()
    assert parse_message({"type": "UtteranceEnd"}) == UtteranceEnd()
    results = {
        "type": "Results",
        "is_final": True,
        "speech_final": True,
        "channel": {"alternatives": [{"transcript": "i like dogs", "confidence": 0.98}]},
    }
    assert parse_message(results) == Transcript("i like dogs", is_final=True, speech_final=True)
    assert parse_message({"type": "Metadata"}) is None


# ------------------------------------------------------------------ ElevenLabs


def test_elevenlabs_url_and_rate_validation() -> None:
    url = ElevenLabsTTS("k", "voice123", "eleven_flash_v2_5", 16_000).url()
    assert "/voice123/multi-stream-input" in url
    q = parse_qs(urlparse(url).query)
    assert q["output_format"] == ["pcm_16000"] and q["model_id"] == ["eleven_flash_v2_5"]
    with pytest.raises(ValueError):
        ElevenLabsTTS("k", "v", "m", 8_000)


def test_elevenlabs_alignment_parsing() -> None:
    msg = json.loads(
        json.dumps(
            {
                "audio": base64.b64encode(b"\x00\x00").decode(),
                "normalizedAlignment": {
                    "chars": ["H", "i"],
                    "charStartTimesMs": [0, 70],
                    "charDurationsMs": [70, 90],
                },
                "contextId": "abc",
            }
        )
    )
    al = parse_alignment(msg)
    assert al is not None and al.text == "Hi" and al.dur_ms == [70.0, 90.0]
    assert parse_alignment({"audio": ""}) is None


# ------------------------------------------------------------------ local helpers


def test_resample_and_pcm_conversion() -> None:
    x = np.sin(np.linspace(0, 20, 24_000)).astype(np.float32)
    y = resample(x, 24_000, 16_000)
    assert y.size == 16_000
    pcm = float_to_pcm16(np.array([0.0, 1.0, -1.0, 2.0], dtype=np.float32))
    assert np.frombuffer(pcm, "<i2").tolist() == [0, 32767, -32767, 32767]
