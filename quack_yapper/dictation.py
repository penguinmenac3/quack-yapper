from __future__ import annotations

from quack_yapper.interfaces import AudioSource, StreamingTranscriber, TextStream


class DictationController:
    def __init__(self, audio_source: AudioSource, transcriber: StreamingTranscriber) -> None:
        self._audio_source = audio_source
        self._transcriber = transcriber
        self._active = False
        self._chunks: list[str] = []

    @property
    def active(self) -> bool:
        return self._active

    @property
    def transcript(self) -> str:
        return "".join(self._chunks)

    def run(self) -> TextStream:
        return self._run()

    async def _run(self) -> TextStream:
        if self._active:
            raise RuntimeError("dictation is already active")
        self._active = True
        self._chunks = []
        try:
            async for text in self._transcriber.transcribe(self._audio_source.capture()):
                if not isinstance(text, str) or not text:
                    raise TypeError("transcriber must emit non-empty strings")
                self._chunks.append(text)
                yield text
        finally:
            try:
                await self._audio_source.stop()
            finally:
                self._active = False

    async def stop(self) -> None:
        await self._audio_source.stop()
