from __future__ import annotations

import unittest

from quack_yapper.interfaces import AudioFrame
from quack_yapper.speech.player import SoundDeviceAudioPlayer


class _Stream:
    def __init__(self, **options) -> None:
        self.options = options
        self.writes = []
        self.started = False
        self.stopped = False
        self.aborted = False
        self.closed = False

    def start(self) -> None:
        self.started = True

    def write(self, pcm: bytes) -> None:
        self.writes.append(pcm)

    def stop(self) -> None:
        self.stopped = True

    def abort(self) -> None:
        self.aborted = True

    def close(self) -> None:
        self.closed = True


async def _audio(*frames: AudioFrame):
    for frame in frames:
        yield frame


class SoundDeviceAudioPlayerTests(unittest.IsolatedAsyncioTestCase):
    async def test_plays_pcm_stream_to_completion(self) -> None:
        streams = []

        def factory(**options):
            stream = _Stream(**options)
            streams.append(stream)
            return stream

        levels = []
        player = SoundDeviceAudioPlayer(factory, level_callback=levels.append)
        frames = (
            AudioFrame(b"\x00\x00", 22_050),
            AudioFrame(b"\x01\x00", 22_050),
        )

        await player.play(_audio(*frames))

        self.assertEqual(streams[0].writes, [b"\x00\x00", b"\x01\x00"])
        self.assertTrue(streams[0].stopped)
        self.assertTrue(streams[0].closed)
        self.assertGreater(max(levels), 0)
        self.assertEqual(levels[-1], 0.0)

    async def test_rejects_format_changes(self) -> None:
        stream = _Stream()
        player = SoundDeviceAudioPlayer(lambda **_options: stream)

        with self.assertRaisesRegex(Exception, "format changed"):
            await player.play(
                _audio(
                    AudioFrame(b"\x00\x00", 22_050),
                    AudioFrame(b"\x00\x00", 16_000),
                )
            )

        self.assertTrue(stream.aborted)


if __name__ == "__main__":
    unittest.main()
