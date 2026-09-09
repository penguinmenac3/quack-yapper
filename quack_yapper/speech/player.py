from __future__ import annotations

import asyncio
from collections.abc import Callable
from threading import Lock
from typing import Any

import numpy as np
import sounddevice as sd

from quack_yapper.interfaces import AudioStream


class AudioPlaybackError(RuntimeError):
    pass


class SoundDeviceAudioPlayer:
    def __init__(
        self,
        stream_factory: Any = sd.RawOutputStream,
        level_callback: Callable[[float], None] | None = None,
    ) -> None:
        self._stream_factory = stream_factory
        self._level_callback = level_callback
        self._stream: Any | None = None
        self._lock = Lock()

    async def play(self, audio: AudioStream, /) -> None:
        iterator = aiter(audio)
        try:
            first = await anext(iterator)
        except StopAsyncIteration:
            return
        if first.sample_width != 2:
            raise AudioPlaybackError("playback requires PCM16 audio")
        with self._lock:
            if self._stream is not None:
                raise RuntimeError("audio playback is already active")
        stream = self._stream_factory(
            samplerate=first.sample_rate,
            channels=first.channels,
            dtype="int16",
            latency="low",
        )
        with self._lock:
            self._stream = stream
        completed = False
        try:
            stream.start()
            self._emit_level(first.pcm)
            await asyncio.to_thread(stream.write, first.pcm)
            async for frame in iterator:
                if (
                    frame.sample_rate != first.sample_rate
                    or frame.channels != first.channels
                    or frame.sample_width != first.sample_width
                ):
                    raise AudioPlaybackError("audio format changed during playback")
                self._emit_level(frame.pcm)
                await asyncio.to_thread(stream.write, frame.pcm)
            completed = True
        finally:
            with self._lock:
                owned = self._stream is stream
                if owned:
                    self._stream = None
            if owned:
                await asyncio.to_thread(_close_stream, stream, not completed)
            self._notify_level(0.0)

    async def stop(self) -> None:
        with self._lock:
            stream = self._stream
            self._stream = None
        if stream is not None:
            await asyncio.to_thread(_close_stream, stream, True)
        self._notify_level(0.0)

    def _emit_level(self, pcm: bytes) -> None:
        values = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        self._notify_level(min(float(np.sqrt(np.mean(values**2))) / 0.1, 1.0))

    def _notify_level(self, level: float) -> None:
        if self._level_callback is None:
            return
        try:
            self._level_callback(level)
        except Exception:
            pass


def _close_stream(stream: Any, abort: bool) -> None:
    try:
        if abort:
            stream.abort()
        else:
            stream.stop()
    finally:
        stream.close()
