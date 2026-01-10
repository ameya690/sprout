"""A small energy-based voice activity detector with hangover.

Used where the STT engine doesn't do endpointing itself (faster-whisper, and the
fake STT). Deepgram has its own, better VAD; this is the offline stand-in.
Feed 10-30 ms frames; it reports transitions.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

import numpy as np


class VadEvent(Enum):
    START = "start"
    END = "end"


@dataclass
class Endpointer:
    sample_rate: int = 16_000
    # dBFS. Kids' mics are close and loud; a quiet room sits around -60.
    threshold_db: float = -42.0
    start_ms: float = 90.0  # voiced audio needed to call it speech (rejects clicks)
    end_ms: float = 300.0  # silence needed to call the utterance over

    def __post_init__(self) -> None:
        self.in_speech = False
        self._voiced_ms = 0.0
        self._silence_ms = 0.0

    def reset(self) -> None:
        self.__post_init__()

    @staticmethod
    def level_db(pcm: bytes) -> float:
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        if samples.size == 0:
            return -120.0
        rms = float(np.sqrt(np.mean(samples * samples))) / 32768.0
        return float(20.0 * np.log10(max(rms, 1e-6)))

    def process(self, pcm: bytes) -> VadEvent | None:
        frame_ms = len(pcm) / 2 / self.sample_rate * 1000.0
        voiced = self.level_db(pcm) > self.threshold_db
        if not self.in_speech:
            self._voiced_ms = self._voiced_ms + frame_ms if voiced else 0.0
            if self._voiced_ms >= self.start_ms:
                self.in_speech, self._silence_ms = True, 0.0
                return VadEvent.START
        else:
            self._silence_ms = 0.0 if voiced else self._silence_ms + frame_ms
            if self._silence_ms >= self.end_ms:
                self.in_speech, self._voiced_ms = False, 0.0
                return VadEvent.END
        return None
