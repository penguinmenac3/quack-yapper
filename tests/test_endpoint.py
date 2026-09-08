from __future__ import annotations

import unittest

from quack_yapper.speech.endpoint import SilenceEndpoint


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
