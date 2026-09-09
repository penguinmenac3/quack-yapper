from __future__ import annotations

import asyncio
import unittest

from quack_yapper.speech.cues import ThinkingSound


class _Player:
    def __init__(self) -> None:
        self.frames = []
        self.played = asyncio.Event()
        self.stopped = False

    async def play(self, audio) -> None:
        self.frames.extend([frame async for frame in audio])
        self.played.set()

    async def stop(self) -> None:
        self.stopped = True


class ThinkingSoundTests(unittest.IsolatedAsyncioTestCase):
    async def test_repeats_until_stopped(self) -> None:
        player = _Player()
        sound = ThinkingSound(player, interval_seconds=0.01)

        await sound.start()
        await player.played.wait()
        await sound.stop()

        self.assertEqual(len(player.frames), 1)
        self.assertTrue(player.stopped)


if __name__ == "__main__":
    unittest.main()
