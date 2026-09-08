from __future__ import annotations

from time import monotonic


class SilenceEndpoint:
    def __init__(self, silence_seconds: float = 1.2, speech_threshold: float = 0.03) -> None:
        if silence_seconds <= 0:
            raise ValueError("silence_seconds must be positive")
        if not 0 <= speech_threshold <= 1:
            raise ValueError("speech_threshold must be between zero and one")
        self._silence_seconds = silence_seconds
        self._speech_threshold = speech_threshold
        self._last_speech_at: float | None = None
        self._ended = False

    def feed(self, level: float, now: float | None = None) -> bool:
        if self._ended:
            return False
        now = monotonic() if now is None else now
        if level >= self._speech_threshold:
            self._last_speech_at = now
            return False
        if self._last_speech_at is not None and now - self._last_speech_at >= self._silence_seconds:
            self._ended = True
            return True
        return False
