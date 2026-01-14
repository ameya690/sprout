"""Per-turn latency marks.

All marks are milliseconds since ``eou``: the moment the server decided the
child had finished speaking (Deepgram ``speech_final``/``UtteranceEnd``, the
local endpointer, or a typed message arriving). Note what that excludes: the
endpointing silence itself (``SPROUT_DEEPGRAM_ENDPOINTING_MS``) happens before
``eou``. bench/latency.py measures the full client-observed round trip,
including endpointing and network, from recorded audio.

    eou                 0
    llm_first_token     first text or tool call from the model
    first_phrase        first phrase handed to TTS
    tts_first_audio     first audio chunk back from TTS
    first_audio_sent    first audio frame written to the socket
    client_play_delay   (client-reported) frame received -> first sample played
    e2e                 first_audio_sent + client_play_delay
"""

from __future__ import annotations

import time


class TurnTimer:
    def __init__(self, turn: int) -> None:
        self.turn = turn
        self._t0 = time.perf_counter()
        self.marks: dict[str, float] = {"eou": 0.0}

    def mark(self, name: str) -> None:
        if name not in self.marks:
            self.marks[name] = round((time.perf_counter() - self._t0) * 1000.0, 1)

    def add_client_delay(self, delay_ms: float) -> None:
        self.marks["client_play_delay"] = round(delay_ms, 1)
        if "first_audio_sent" in self.marks:
            self.marks["e2e"] = round(self.marks["first_audio_sent"] + delay_ms, 1)

    def since_start_ms(self) -> float:
        return (time.perf_counter() - self._t0) * 1000.0
