from __future__ import annotations

import asyncio
import unittest

from quack_yapper.interfaces import AudioFrame
from quack_yapper.speech.turns import (
    ContinuousForceInterruption,
    ContinuousPause,
    ContinuousSpeechStarted,
    ContinuousText,
    ContinuousUserTurnSource,
    EndpointedUserTurnSource,
    _audio_after_speech,
)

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


class _FiniteAudioSource:
    def __init__(self) -> None:
        high = AudioFrame((10_000).to_bytes(2, "little", signed=True) * 1_600, 16_000)
        quiet = AudioFrame(b"\x00\x00" * 1_600, 16_000)
        self.frames = [high] * 3 + [quiet] * 5 + [high] * 3 + [quiet] * 5
        self.stop_calls = 0

    async def capture(self):
        for frame in self.frames:
            yield frame
            await asyncio.sleep(0)

    async def stop(self) -> None:
        self.stop_calls += 1


class _SegmentTranscriber:
    def __init__(self) -> None:
        self.calls = 0

    async def transcribe(self, audio):
        self.calls += 1
        async for _frame in audio:
            pass
        yield f"segment {self.calls}"


class ContinuousUserTurnSourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_escalates_after_long_speech_over_playback(self) -> None:
        source = _FiniteAudioSource()
        high = AudioFrame((10_000).to_bytes(2, "little", signed=True) * 1_600, 16_000)
        quiet = AudioFrame(b"\x00\x00" * 1_600, 16_000)
        source.frames = [high] * 20 + [quiet] * 5
        turns = ContinuousUserTurnSource(
            lambda _callback: source,
            _SegmentTranscriber(),
            silence_seconds=0.4,
            interruption_active_provider=lambda: True,
        )

        events = [event async for event in turns.events()]

        self.assertEqual(
            sum(isinstance(event, ContinuousForceInterruption) for event in events),
            1,
        )

    async def test_segments_two_turns_without_restarting_hardware_capture(self) -> None:
        source = _FiniteAudioSource()
        transcriber = _SegmentTranscriber()
        turns = ContinuousUserTurnSource(
            lambda _callback: source,
            transcriber,
            silence_seconds=0.4,
        )

        events = [event async for event in turns.events()]

        self.assertEqual(
            events,
            [
                ContinuousSpeechStarted(),
                ContinuousText("segment 1"),
                ContinuousPause(),
                ContinuousSpeechStarted(),
                ContinuousText("segment 2"),
                ContinuousPause(),
            ],
        )
        self.assertEqual(transcriber.calls, 2)
        self.assertEqual(source.stop_calls, 1)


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
