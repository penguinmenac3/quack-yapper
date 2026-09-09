from __future__ import annotations

import asyncio
import unittest

from quack_yapper.interfaces import AudioFrame
from quack_yapper.speech.output import SpeechOutput

_FRAME = AudioFrame(b"\x00\x00", 22_050)


class _Synthesizer:
    def __init__(self) -> None:
        self.text = []
        self.preloaded = False
        self.interrupted = False
        self.closed = False

    async def preload(self) -> None:
        self.preloaded = True

    async def synthesize(self, text):
        async for chunk in text:
            self.text.append(chunk)
            yield _FRAME

    async def interrupt(self) -> None:
        self.interrupted = True

    async def close(self) -> None:
        self.closed = True


class _Player:
    def __init__(self) -> None:
        self.frames = []
        self.stopped = False

    async def play(self, audio) -> None:
        self.frames = [frame async for frame in audio]

    async def stop(self) -> None:
        self.stopped = True


class _BlockingPlayer(_Player):
    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()

    async def play(self, audio) -> None:
        async for frame in audio:
            self.frames.append(frame)
            self.started.set()
            await asyncio.Event().wait()


class SpeechOutputTests(unittest.IsolatedAsyncioTestCase):
    async def test_streams_text_through_synthesis_and_playback(self) -> None:
        synthesizer = _Synthesizer()
        player = _Player()
        output = SpeechOutput(synthesizer, player)

        await output.preload()
        await output.append("Hello ")
        await output.append("world.")
        await output.finish_response()
        await output.close()

        self.assertTrue(synthesizer.preloaded)
        self.assertEqual(synthesizer.text, ["Hello ", "world."])
        self.assertEqual(player.frames, [_FRAME, _FRAME])
        self.assertTrue(synthesizer.closed)
        self.assertTrue(player.stopped)

    async def test_interrupt_resets_synthesizer_and_allows_next_response(self) -> None:
        synthesizer = _Synthesizer()
        player = _Player()
        output = SpeechOutput(synthesizer, player)

        await output.append("old response")
        await asyncio.sleep(0)
        await output.interrupt()
        await output.append("new response")
        await output.finish_response()

        self.assertTrue(synthesizer.interrupted)
        self.assertIn("new response", synthesizer.text)

    async def test_stop_interrupts_response_finishing_cleanly(self) -> None:
        player = _BlockingPlayer()
        output = SpeechOutput(_Synthesizer(), player)
        await output.append("Hello.")
        finish = asyncio.create_task(output.finish_response())
        await player.started.wait()

        await output.stop()
        await finish

        self.assertTrue(player.stopped)


if __name__ == "__main__":
    unittest.main()
