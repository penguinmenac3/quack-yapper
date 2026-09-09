from __future__ import annotations

import asyncio
from threading import Lock
from typing import Any

import sounddevice as sd

from quack_yapper.interfaces import AudioStream


class AudioPlaybackError(RuntimeError):
    pass


class SoundDeviceAudioPlayer:
    def __init__(self, stream_factory: Any = sd.RawOutputStream) -> None:
        self._stream_factory = stream_factory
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
            await asyncio.to_thread(stream.write, first.pcm)
            async for frame in iterator:
                if (
                    frame.sample_rate != first.sample_rate
                    or frame.channels != first.channels
                    or frame.sample_width != first.sample_width
                ):
                    raise AudioPlaybackError("audio format changed during playback")
                await asyncio.to_thread(stream.write, frame.pcm)
            completed = True
        finally:
            with self._lock:
                owned = self._stream is stream
                if owned:
                    self._stream = None
            if owned:
                await asyncio.to_thread(_close_stream, stream, not completed)

    async def stop(self) -> None:
        with self._lock:
            stream = self._stream
            self._stream = None
        if stream is not None:
            await asyncio.to_thread(_close_stream, stream, True)


def _close_stream(stream: Any, abort: bool) -> None:
    try:
        if abort:
            stream.abort()
        else:
            stream.stop()
    finally:
        stream.close()
