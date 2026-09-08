from __future__ import annotations

import asyncio
from collections.abc import Callable

from quack_yapper.interfaces import AudioSource, StreamingTranscriber, TextStream
from quack_yapper.speech.endpoint import SilenceEndpoint


class EndpointedUserTurnSource:
    def __init__(
        self,
        audio_source_factory: Callable[[Callable[[float], None]], AudioSource],
        transcriber: StreamingTranscriber,
        silence_seconds: float = 1.2,
        speech_threshold: float = 0.03,
        level_callback: Callable[[float], None] | None = None,
    ) -> None:
        self._audio_source_factory = audio_source_factory
        self._transcriber = transcriber
        self._silence_seconds = silence_seconds
        self._speech_threshold = speech_threshold
        self._level_callback = level_callback
        self._source: AudioSource | None = None

    def capture_turn(self) -> TextStream:
        return self._capture_turn()

    async def _capture_turn(self) -> TextStream:
        if self._source is not None:
            raise RuntimeError("user turn capture is already active")
        loop = asyncio.get_running_loop()
        endpoint = SilenceEndpoint(self._silence_seconds, self._speech_threshold)
        endpoint_reached = asyncio.Event()

        def on_level(level: float) -> None:
            if self._level_callback is not None:
                self._level_callback(level)
            if endpoint.feed(level):
                loop.call_soon_threadsafe(endpoint_reached.set)

        source = self._audio_source_factory(on_level)
        self._source = source

        async def stop_at_endpoint() -> None:
            await endpoint_reached.wait()
            await source.stop()

        endpoint_task = asyncio.create_task(stop_at_endpoint())
        try:
            async for text in self._transcriber.transcribe(source.capture()):
                yield text
        finally:
            if not endpoint_task.done():
                endpoint_task.cancel()
            await asyncio.gather(endpoint_task, return_exceptions=True)
            try:
                await source.stop()
            finally:
                if self._source is source:
                    self._source = None

    async def stop(self) -> None:
        if self._source is not None:
            await self._source.stop()
