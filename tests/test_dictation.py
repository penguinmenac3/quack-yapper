from __future__ import annotations

import asyncio
import unittest

from quack_yapper.dictation import DictationController
from quack_yapper.interfaces import AudioFrame

_FRAME = AudioFrame(pcm=b"\x00\x00", sample_rate=16_000)


class _AudioSource:
    def __init__(self) -> None:
        self.stopped = False
        self.release = asyncio.Event()

    async def capture(self):
        yield _FRAME
        await self.release.wait()
        yield _FRAME

    async def stop(self) -> None:
        self.stopped = True
        self.release.set()


class _FailingAudioSource(_AudioSource):
    async def stop(self) -> None:
        raise RuntimeError("stop failed")


class _Transcriber:
    async def transcribe(self, audio):
        index = 0
        async for _frame in audio:
            yield ("first ", "second")[index]
            index += 1


class _InvalidTranscriber:
    async def transcribe(self, _audio):
        yield ""


class DictationControllerTests(unittest.IsolatedAsyncioTestCase):
    async def test_streams_and_collects_stable_text(self) -> None:
        source = _AudioSource()
        controller = DictationController(source, _Transcriber())

        async def collect():
            return [text async for text in controller.run()]

        task = asyncio.create_task(collect())
        await asyncio.sleep(0)
        self.assertTrue(controller.active)
        await controller.stop()

        self.assertEqual(await task, ["first ", "second"])
        self.assertEqual(controller.transcript, "first second")
        self.assertFalse(controller.active)
        self.assertTrue(source.stopped)

    async def test_rejects_a_second_active_run(self) -> None:
        source = _AudioSource()
        controller = DictationController(source, _Transcriber())
        first_stream = controller.run()
        await anext(first_stream)

        with self.assertRaisesRegex(RuntimeError, "already active"):
            await anext(controller.run())

        await first_stream.aclose()

    async def test_stops_audio_when_consumer_cancels(self) -> None:
        source = _AudioSource()
        controller = DictationController(source, _Transcriber())
        stream = controller.run()
        self.assertEqual(await anext(stream), "first ")

        await stream.aclose()

        self.assertTrue(source.stopped)
        self.assertFalse(controller.active)

    async def test_rejects_invalid_transcriber_output(self) -> None:
        source = _AudioSource()
        controller = DictationController(source, _InvalidTranscriber())

        with self.assertRaisesRegex(TypeError, "non-empty strings"):
            _ = [text async for text in controller.run()]

        self.assertTrue(source.stopped)
        self.assertFalse(controller.active)

    async def test_clears_active_state_when_audio_stop_fails(self) -> None:
        controller = DictationController(_FailingAudioSource(), _Transcriber())
        stream = controller.run()
        self.assertEqual(await anext(stream), "first ")

        with self.assertRaisesRegex(RuntimeError, "stop failed"):
            await stream.aclose()

        self.assertFalse(controller.active)


if __name__ == "__main__":
    unittest.main()
