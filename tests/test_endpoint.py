from __future__ import annotations

import unittest

from quack_yapper.speech.endpoint import BargeInDetector, SilenceEndpoint


class BargeInDetectorTests(unittest.TestCase):
    def test_rejects_calibrated_echo_and_accepts_louder_speech(self) -> None:
        detector = BargeInDetector(hold_seconds=0.2, echo_smoothing=1.0)

        self.assertFalse(
            detector.feed(
                0.2,
                output_level=0.5,
                interruption_active=True,
                calibration_active=True,
                now=0.0,
            )
        )
        self.assertFalse(detector.feed(0.2, output_level=0.5, interruption_active=True, now=0.5))
        self.assertFalse(detector.feed(0.6, output_level=0.5, interruption_active=True, now=1.0))
        self.assertFalse(detector.feed(0.6, output_level=0.5, interruption_active=True, now=1.1))
        self.assertTrue(detector.feed(0.6, output_level=0.5, interruption_active=True, now=1.21))

    def test_sensitive_continuation_mode_still_rejects_calibrated_cue_echo(self) -> None:
        detector = BargeInDetector(hold_seconds=0.1, echo_smoothing=1.0)
        detector.feed(0.1, 0.5, False, calibration_active=True, now=0.0)

        self.assertFalse(detector.feed(0.1, 0.5, False, now=1.0))
        self.assertFalse(detector.feed(0.3, 0.5, False, now=2.0))
        self.assertTrue(detector.feed(0.3, 0.5, False, now=2.11))

    def test_uses_rolling_peak_fractions_for_activation_and_sustain(self) -> None:
        detector = BargeInDetector(hold_seconds=0.2)
        detector.feed(1.0, 0.0, interruption_active=False, now=0.0)
        detector.reset()

        self.assertFalse(detector.feed(0.3, 0.0, interruption_active=True, now=1.0))
        self.assertFalse(detector.feed(0.5, 0.0, interruption_active=True, now=2.0))
        self.assertTrue(detector.feed(0.25, 0.0, interruption_active=True, now=2.21))

    def test_requires_more_volume_during_spoken_response_than_normal_listening(self) -> None:
        interrupting = BargeInDetector(hold_seconds=0.1)
        listening = BargeInDetector(hold_seconds=0.1)

        self.assertFalse(interrupting.feed(0.05, 0.0, interruption_active=True, now=0.0))
        self.assertFalse(interrupting.feed(0.05, 0.0, interruption_active=True, now=0.2))
        self.assertFalse(listening.feed(0.05, 0.0, interruption_active=False, now=0.0))
        self.assertTrue(listening.feed(0.05, 0.0, interruption_active=False, now=0.1))


class SilenceEndpointTests(unittest.TestCase):
    def test_ends_only_after_speech_followed_by_long_silence(self) -> None:
        endpoint = SilenceEndpoint(silence_seconds=1.2, speech_threshold=0.03)

        self.assertFalse(endpoint.feed(0.0, now=0.0))
        self.assertFalse(endpoint.feed(0.5, now=1.0))
        self.assertFalse(endpoint.feed(0.0, now=2.1))
        self.assertTrue(endpoint.feed(0.0, now=2.2))
        self.assertFalse(endpoint.feed(0.0, now=3.0))

    def test_speech_resets_silence_timer(self) -> None:
        endpoint = SilenceEndpoint(silence_seconds=1.0)

        endpoint.feed(0.5, now=0.0)
        endpoint.feed(0.5, now=0.8)

        self.assertFalse(endpoint.feed(0.0, now=1.1))
        self.assertTrue(endpoint.feed(0.0, now=1.8))


if __name__ == "__main__":
    unittest.main()
