from __future__ import annotations

import asyncio

from quack_yapper.interfaces import AudioPlayer, StreamingSpeechSynthesizer

_END = object()


class SpeechOutput:
    def __init__(
        self,
        synthesizer: StreamingSpeechSynthesizer,
        player: AudioPlayer,
    ) -> None:
        self._synthesizer = synthesizer
        self._player = player
        self._text: asyncio.Queue[str | object] | None = None
        self._playback: asyncio.Task[None] | None = None

    async def preload(self) -> None:
        preload = getattr(self._synthesizer, "preload", None)
        if preload is not None:
            await preload()

    async def start_response(self) -> None:
        if self._playback is not None:
            raise RuntimeError("speech response is already active")
        self._text = asyncio.Queue(maxsize=128)
        queue = self._text

        async def text_stream():
            while True:
                item = await queue.get()
                if item is _END:
                    return
                yield item

        self._playback = asyncio.create_task(
            self._player.play(self._synthesizer.synthesize(text_stream()))
        )

    async def append(self, text: str) -> None:
        if self._text is None:
            await self.start_response()
        await self._text.put(text)

    async def finish_response(self) -> None:
        if self._playback is None or self._text is None:
            return
        playback = self._playback
        text = self._text
        await text.put(_END)
        try:
            await playback
        except asyncio.CancelledError:
            return
        finally:
            if self._playback is playback:
                self._text = None
                self._playback = None

    async def stop(self) -> None:
        playback = self._playback
        self._text = None
        self._playback = None
        await self._player.stop()
        if playback is not None and not playback.done():
            playback.cancel()
        if playback is not None:
            await asyncio.gather(playback, return_exceptions=True)

    async def close(self) -> None:
        await self.stop()
        close = getattr(self._synthesizer, "close", None)
        if close is not None:
            await close()
