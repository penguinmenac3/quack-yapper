from __future__ import annotations

import asyncio
import unittest

from quack_yapper.interfaces import AudioFrame
from quack_yapper.speech.turns import EndpointedUserTurnSource

_FRAME = AudioFrame(pcm=b"\x00\x00", sample_rate=16_000)


class _AudioSource:
    def __init__(self) -> None:
        self.stopped = asyncio.Event()

    async def capture(self):
        yield _FRAME
        await self.stopped.wait()

    async def stop(self) -> None:
        self.stopped.set()


class _Transcriber:
    async def transcribe(self, audio):
        async for _frame in audio:
            yield "hello"


class EndpointedUserTurnSourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_finishes_turn_after_speech_and_silence(self) -> None:
        source = _AudioSource()
        callbacks = []
        levels = []
        turns = EndpointedUserTurnSource(
            lambda callback: callbacks.append(callback) or source,
            _Transcriber(),
            silence_seconds=0.01,
            level_callback=levels.append,
        )

        task = asyncio.create_task(_collect(turns.capture_turn()))
        await asyncio.sleep(0)
        callbacks[0](0.5)
        await asyncio.sleep(0.02)
        callbacks[0](0.0)

        self.assertEqual(await asyncio.wait_for(task, 1), ["hello"])
        self.assertEqual(levels, [0.5, 0.0])
        self.assertTrue(source.stopped.is_set())


async def _collect(stream):
    return [item async for item in stream]


if __name__ == "__main__":
    unittest.main()
