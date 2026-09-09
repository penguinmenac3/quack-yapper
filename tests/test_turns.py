from __future__ import annotations

import asyncio
import unittest

from quack_yapper.interfaces import AudioFrame
from quack_yapper.speech.turns import EndpointedUserTurnSource, _audio_after_speech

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
    async def test_preserves_audio_immediately_before_detected_speech(self) -> None:
        speech_started = asyncio.Event()

        async def audio():
            for value in range(1, 6):
                if value == 4:
                    speech_started.set()
                pcm = value.to_bytes(2, "little", signed=True) * 1_600
                yield AudioFrame(pcm=pcm, sample_rate=16_000)

        frames = [
            frame
            async for frame in _audio_after_speech(
                audio(),
                speech_started,
                pre_roll_seconds=0.21,
            )
        ]

        self.assertEqual([int.from_bytes(frame.pcm[:2], "little") for frame in frames], [2, 3, 4, 5])

    async def test_excludes_greeting_calibration_audio_from_user_pre_roll(self) -> None:
        speech_started = asyncio.Event()
        calibrating = True

        async def audio():
            nonlocal calibrating
            for value in range(1, 6):
                if value == 3:
                    calibrating = False
                if value == 4:
                    speech_started.set()
                pcm = value.to_bytes(2, "little", signed=True) * 1_600
                yield AudioFrame(pcm=pcm, sample_rate=16_000)

        frames = [
            frame
            async for frame in _audio_after_speech(
                audio(),
                speech_started,
                pre_roll_seconds=0.3,
                calibration_active_provider=lambda: calibrating,
            )
        ]

        self.assertEqual([int.from_bytes(frame.pcm[:2], "little") for frame in frames], [3, 4, 5])

    async def test_finishes_turn_after_speech_and_silence(self) -> None:
        source = _AudioSource()
        callbacks = []
        levels = []
        turns = EndpointedUserTurnSource(
            lambda callback: callbacks.append(callback) or source,
            _Transcriber(),
            silence_seconds=0.01,
            level_callback=levels.append,
            barge_in_hold_seconds=0,
        )

        task = asyncio.create_task(_collect(turns.capture_turn()))
        while not callbacks:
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
