from __future__ import annotations

import asyncio
import unittest
from threading import Event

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


class _BlockingStream(_Stream):
    def __init__(self) -> None:
        super().__init__()
        self.write_started = Event()
        self.release_write = Event()

    def write(self, pcm: bytes) -> None:
        self.write_started.set()
        self.release_write.wait()
        if self.closed:
            raise RuntimeError("stream closed during write")
        super().write(pcm)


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

    async def test_stop_waits_for_active_write_before_closing_stream(self) -> None:
        stream = _BlockingStream()
        player = SoundDeviceAudioPlayer(lambda **_options: stream)
        playback = asyncio.create_task(
            player.play(_audio(AudioFrame(b"\x00\x00", 22_050)))
        )
        await asyncio.to_thread(stream.write_started.wait)

        stopping = asyncio.create_task(player.stop())
        await asyncio.sleep(0.01)
        self.assertFalse(stream.closed)
        stream.release_write.set()

        await stopping
        await playback
        self.assertTrue(stream.aborted)
        self.assertTrue(stream.closed)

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
