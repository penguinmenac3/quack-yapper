from __future__ import annotations

import asyncio
import logging

import numpy as np

from quack_yapper.interfaces import AudioFrame, AudioPlayer
from quack_yapper.speech.player import SoundDeviceAudioPlayer

_SAMPLE_RATE = 22_050

logger = logging.getLogger(__name__)


class ThinkingSound:
    def __init__(
        self,
        player: AudioPlayer | None = None,
        interval_seconds: float = 1.4,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")
        self._player = player or SoundDeviceAudioPlayer()
        self._interval_seconds = interval_seconds
        self._task: asyncio.Task[None] | None = None
        self._frame = _thinking_frame()

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        task = self._task
        self._task = None
        await self._player.stop()
        if task is not None and not task.done():
            task.cancel()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)

    async def _run(self) -> None:
        try:
            while True:
                await self._player.play(_single_frame(self._frame))
                await asyncio.sleep(self._interval_seconds)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("Thinking sound playback is unavailable")


def _thinking_frame() -> AudioFrame:
    duration = 0.16
    samples = int(_SAMPLE_RATE * duration)
    time = np.arange(samples, dtype=np.float32) / _SAMPLE_RATE
    frequency = np.where(time < duration / 2, 440.0, 554.37)
    phase = 2 * np.pi * np.cumsum(frequency) / _SAMPLE_RATE
    envelope = np.sin(np.pi * np.arange(samples, dtype=np.float32) / samples) ** 2
    pcm = (np.sin(phase) * envelope * 0.08 * 32767).astype("<i2").tobytes()
    return AudioFrame(pcm=pcm, sample_rate=_SAMPLE_RATE)


async def _single_frame(frame: AudioFrame):
    yield frame
