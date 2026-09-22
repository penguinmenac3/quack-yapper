from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable, AsyncIterator
from dataclasses import dataclass
from typing import Any

import numpy as np

from quack_yapper.interfaces import AudioFrame

_END = object()


class PocketTTSError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class PocketTTSSettings:
    voice: str = "michael"
    language: str = "english"


class PocketSpeechSynthesizer:
    def __init__(self, settings: PocketTTSSettings) -> None:
        self._settings = settings
        self._model: Any | None = None
        self._voice_states: dict[str, Any] = {}

    async def preload(self) -> None:
        if self._model is None:
            await asyncio.to_thread(self._load)

    def _load(self) -> None:
        try:
            from pocket_tts import TTSModel

            model = TTSModel.load_model(language=self._settings.language, quantize=True)
        except Exception as exc:
            raise PocketTTSError("Pocket TTS model or voice could not be loaded") from exc
        self._model = model
        self._voice_states[self._settings.voice] = model.get_state_for_audio_prompt(
            self._settings.voice
        )

    def text_token_count(self, text: str) -> int:
        if self._model is None:
            raise RuntimeError("Pocket TTS must be preloaded before counting tokens")
        tokens = self._model.flow_lm.conditioner.tokenizer(text).tokens[0]
        return len(tokens)

    async def stream_sentence(
        self, text: str, voice: str | None = None
    ) -> AsyncIterator[AudioFrame]:
        await self.preload()
        try:
            selected_voice = voice or self._settings.voice
            voice_state = self._voice_states.get(selected_voice)
            if voice_state is None:
                voice_state = await asyncio.to_thread(
                    self._model.get_state_for_audio_prompt, selected_voice
                )
                self._voice_states[selected_voice] = voice_state
            chunks = self._model.generate_audio_stream(voice_state, text)
            while (chunk := await asyncio.to_thread(_next_chunk, chunks)) is not _END:
                frame = _audio_frame(chunk, self._model.sample_rate)
                if frame is not None:
                    yield frame
        except Exception as exc:
            raise PocketTTSError("Pocket TTS speech synthesis failed") from exc

    async def synthesize_sentence(self, text: str) -> tuple[AudioFrame, ...]:
        return tuple([frame async for frame in self.stream_sentence(text)])

    def synthesize(self, text: AsyncIterable[str], /) -> AsyncIterator[AudioFrame]:
        return self._synthesize(text)

    async def _synthesize(self, text: AsyncIterable[str]) -> AsyncIterator[AudioFrame]:
        parts = [part async for part in text]
        if not parts:
            return
        async for frame in self.stream_sentence("".join(parts)):
            yield frame


def _next_chunk(chunks):
    try:
        return next(chunks)
    except StopIteration:
        return _END


def _audio_frame(audio, sample_rate: int) -> AudioFrame | None:
    samples = audio.detach().cpu().float().numpy().reshape(-1)
    if not len(samples):
        return None
    if not np.isfinite(samples).all():
        raise ValueError("Pocket TTS returned invalid audio")
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    return AudioFrame(pcm, sample_rate)
