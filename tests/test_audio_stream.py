from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from threading import Event

import numpy as np

from quack_yapper.speech.audio import (
    AudioCaptureError,
    AudioCaptureOverflow,
    SoundDeviceAudioSource,
    _DiskAudioSpool,
    _Pcm16MonoResampler,
)


class Pcm16MonoResamplerTests(unittest.TestCase):
    def test_converts_48_khz_audio_to_16_khz(self) -> None:
        resampler = _Pcm16MonoResampler(48_000)
        pcm = np.arange(48_000, dtype="<i2").tobytes()

        frames = (*resampler.convert(pcm), *resampler.flush())

        self.assertEqual({frame.sample_rate for frame in frames}, {16_000})
        self.assertEqual(sum(len(frame.pcm) for frame in frames), 16_000 * 2)


class _BlockingConverter:
    def __init__(self) -> None:
        self.started = Event()
        self.release = Event()

    def convert(self, _pcm: bytes):
        self.started.set()
        self.release.wait()
        return ()

    def flush(self):
        return ()


class _FailingConverter:
    def convert(self, _pcm: bytes):
        raise RuntimeError("decoder internals")

    def flush(self):
        return ()


class DiskAudioSpoolTests(unittest.IsolatedAsyncioTestCase):
    async def test_spools_resampled_audio_to_disk_in_order(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            spool = _DiskAudioSpool(48_000, temp_dir=Path(temp_dir))
            spool.submit(b"\x00\x00" * 24_000)
            spool.submit(b"\x01\x00" * 24_000)

            await spool.finish()
            frames = [frame async for frame in spool.frames()]
            spool.cleanup()

            self.assertEqual(sum(len(frame.pcm) for frame in frames), 16_000 * 2)
            self.assertEqual(list(Path(temp_dir).iterdir()), [])

    async def test_fails_instead_of_dropping_when_handoff_overflows(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            converter = _BlockingConverter()
            spool = _DiskAudioSpool(
                16_000,
                max_pending_frames=1,
                temp_dir=Path(temp_dir),
                converter=converter,
            )
            spool.submit(b"\x00\x00")
            await asyncio.to_thread(converter.started.wait)
            spool.submit(b"\x00\x00")

            with self.assertRaisesRegex(AudioCaptureOverflow, "could not preserve"):
                spool.submit(b"\x00\x00")

            converter.release.set()
            await spool.finish()
            with self.assertRaises(AudioCaptureOverflow):
                _ = [frame async for frame in spool.frames()]
            spool.cleanup()

    async def test_conversion_failure_finishes_without_deadlock(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            spool = _DiskAudioSpool(
                16_000,
                max_pending_frames=1,
                temp_dir=Path(temp_dir),
                converter=_FailingConverter(),
            )
            with self.assertLogs("quack_yapper.speech.audio", level="ERROR"):
                spool.submit(b"\x00\x00")
                await asyncio.wait_for(spool.finish(), timeout=1)

            with self.assertRaisesRegex(AudioCaptureError, "audio processing failed"):
                _ = [frame async for frame in spool.frames()]
            spool.cleanup()


class _FakeInputStream:
    started = Event()
    options = {}
    status = None

    def __init__(self, callback, **options) -> None:
        self._callback = callback
        self.options = options
        type(self).options = options

    def start(self) -> None:
        self._callback(np.zeros((48_000, 1), dtype="<i2"), 48_000, None, self.status)
        self.started.set()

    def stop(self) -> None:
        pass

    def close(self) -> None:
        pass


class _InputOverflowStatus:
    def __bool__(self) -> bool:
        return True

    def __str__(self) -> str:
        return "input overflow"


class _OverflowInputStream(_FakeInputStream):
    status = _InputOverflowStatus()


class SoundDeviceAudioSourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_streams_canonical_audio_and_flushes_on_stop(self) -> None:
        _FakeInputStream.started.clear()
        levels: list[float] = []
        with tempfile.TemporaryDirectory() as temp_dir:
            source = SoundDeviceAudioSource(
                input_sample_rate=48_000,
                temp_dir=Path(temp_dir),
                level_callback=levels.append,
                stream_factory=_FakeInputStream,
            )

            async def collect():
                return [frame async for frame in source.capture()]

            task = asyncio.create_task(collect())
            await asyncio.to_thread(_FakeInputStream.started.wait)
            await source.stop()
            frames = await task

            self.assertEqual({frame.sample_rate for frame in frames}, {16_000})
            self.assertEqual(sum(len(frame.pcm) for frame in frames), 16_000 * 2)
            self.assertEqual(levels, [0.0])
            self.assertEqual(_FakeInputStream.options["latency"], "high")
            self.assertEqual(list(Path(temp_dir).iterdir()), [])

    async def test_recovers_from_portaudio_input_overflow_flag(self) -> None:
        _OverflowInputStream.started.clear()
        with tempfile.TemporaryDirectory() as temp_dir:
            source = SoundDeviceAudioSource(
                input_sample_rate=48_000,
                temp_dir=Path(temp_dir),
                stream_factory=_OverflowInputStream,
            )

            async def collect():
                return [frame async for frame in source.capture()]

            with self.assertLogs("quack_yapper.speech.audio", level="WARNING"):
                task = asyncio.create_task(collect())
                await asyncio.to_thread(_OverflowInputStream.started.wait)
                await source.stop()
                frames = await task

            self.assertEqual(sum(len(frame.pcm) for frame in frames), 16_000 * 2)


if __name__ == "__main__":
    unittest.main()
