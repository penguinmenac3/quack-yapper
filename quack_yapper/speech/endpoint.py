from __future__ import annotations

from collections import deque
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


class BargeInDetector:
    def __init__(
        self,
        speech_threshold: float = 0.03,
        minimum_interruption_level: float = 0.08,
        echo_margin: float = 2.0,
        hold_seconds: float = 0.15,
        history_seconds: float = 20.0,
        echo_smoothing: float = 0.15,
    ) -> None:
        if not 0 <= speech_threshold <= minimum_interruption_level <= 1:
            raise ValueError("speech thresholds must be ordered between zero and one")
        if echo_margin < 1:
            raise ValueError("echo_margin must be at least one")
        if hold_seconds < 0 or history_seconds <= 0:
            raise ValueError("timings must be valid")
        if not 0 < echo_smoothing <= 1:
            raise ValueError("echo_smoothing must be between zero and one")
        self._speech_threshold = speech_threshold
        self._minimum_interruption_level = minimum_interruption_level
        self._echo_margin = echo_margin
        self._hold_seconds = hold_seconds
        self._history_seconds = history_seconds
        self._echo_smoothing = echo_smoothing
        self._speech_levels: deque[tuple[float, float]] = deque()
        self._echo_transfer = 0.0
        self._candidate_since: float | None = None
        self._detected = False

    def reset(self) -> None:
        self._candidate_since = None
        self._detected = False

    def calibrate(self, microphone_level: float, output_level: float) -> None:
        if output_level < 0.05:
            return
        observed_transfer = min(microphone_level / output_level, 4.0)
        if self._echo_transfer == 0:
            self._echo_transfer = observed_transfer
        else:
            weight = self._echo_smoothing
            self._echo_transfer = (
                self._echo_transfer * (1 - weight) + observed_transfer * weight
            )

    def feed(
        self,
        microphone_level: float,
        output_level: float,
        interruption_active: bool,
        calibration_active: bool = False,
        now: float | None = None,
    ) -> bool:
        if self._detected:
            return False
        now = monotonic() if now is None else now
        self._trim_history(now)
        if calibration_active:
            self.calibrate(microphone_level, output_level)
            self._candidate_since = None
            return False

        recent_peak = max((level for _, level in self._speech_levels), default=0.0)
        predicted_echo = self._echo_transfer * output_level
        if interruption_active:
            activation = max(
                self._minimum_interruption_level,
                recent_peak * 0.4,
                predicted_echo * self._echo_margin,
            )
            sustain = max(
                self._minimum_interruption_level * 0.5,
                recent_peak * 0.2,
                predicted_echo * self._echo_margin,
            )
            if output_level > 0 and microphone_level < activation:
                self.calibrate(microphone_level, output_level)
        else:
            activation = max(
                self._speech_threshold,
                recent_peak * 0.4,
                predicted_echo * self._echo_margin,
            )
            sustain = max(
                self._speech_threshold * 0.5,
                recent_peak * 0.2,
                predicted_echo * self._echo_margin,
            )
            if output_level > 0 and microphone_level < activation:
                self.calibrate(microphone_level, output_level)
            if microphone_level >= activation:
                self._speech_levels.append((now, microphone_level))
        return self._candidate(microphone_level, activation, sustain, now)

    def _candidate(
        self,
        level: float,
        activation: float,
        sustain: float,
        now: float,
    ) -> bool:
        threshold = sustain if self._candidate_since is not None else activation
        if level < threshold:
            self._candidate_since = None
            return False
        if self._candidate_since is None:
            self._candidate_since = now
            return self._hold_seconds == 0
        if now - self._candidate_since < self._hold_seconds:
            return False
        self._detected = True
        self._speech_levels.append((now, level))
        return True

    def _trim_history(self, now: float) -> None:
        cutoff = now - self._history_seconds
        while self._speech_levels and self._speech_levels[0][0] < cutoff:
            self._speech_levels.popleft()
