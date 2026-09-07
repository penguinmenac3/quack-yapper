from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from math import inf
from threading import Lock
from time import perf_counter
from typing import Any

import numpy as np

from quack_yapper.config import MODELS_DIR
from quack_yapper.interfaces import AudioFrame, AudioStream, TextStream

logger = logging.getLogger(__name__)

_SAMPLE_RATE = 16_000
_CHANNELS = 1
_SAMPLE_WIDTH = 2
_BYTES_PER_SAMPLE = _CHANNELS * _SAMPLE_WIDTH
_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


@dataclass(frozen=True, slots=True)
class FasterWhisperSettings:
    model: str = "base"
    device: str = "cpu"
    language: str | None = None
    beam_size: int = 1
    window_seconds: float = 4.0
    overlap_seconds: float = 0.5
    vad_threshold: float = 0.5
    min_silence_duration_ms: int = 300
    speech_pad_ms: int = 200

    def __post_init__(self) -> None:
        if not _MODEL_NAME.fullmatch(self.model):
            raise ValueError("model must be a safe model name")
        if self.device not in {"cpu", "cuda"}:
            raise ValueError("device must be cpu or cuda")
        if self.beam_size <= 0:
            raise ValueError("beam_size must be positive")
        if self.window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        if not 0 <= self.vad_threshold <= 1:
            raise ValueError("vad_threshold must be between zero and one")
        if self.min_silence_duration_ms < 0 or self.speech_pad_ms < 0:
            raise ValueError("VAD durations must not be negative")
        if (
            round(self.overlap_seconds * _SAMPLE_RATE) <= 0
            or round(self.window_seconds * _SAMPLE_RATE)
            <= 2 * round(self.overlap_seconds * _SAMPLE_RATE)
        ):
            raise ValueError("overlap_seconds must be positive and less than half the window")


@dataclass(frozen=True, slots=True)
class _TimedWord:
    text: str
    end: float


class FasterWhisperStreamingTranscriber:
    def __init__(self, settings: FasterWhisperSettings, model: Any | None = None) -> None:
        self._settings = settings
        self._model = model
        self._model_lock = Lock()
        self._decode_lock = Lock()

    async def preload(self) -> None:
        await asyncio.to_thread(self._get_model)
        await asyncio.to_thread(self._warm_vad)

    def transcribe(self, audio: AudioStream, /) -> TextStream:
        return self._transcribe(audio)

    async def _transcribe(self, audio: AudioStream) -> TextStream:
        window_samples = round(self._settings.window_seconds * _SAMPLE_RATE)
        overlap_samples = round(self._settings.overlap_seconds * _SAMPLE_RATE)
        advance_samples = window_samples - 2 * overlap_samples
        window_size = window_samples * _BYTES_PER_SAMPLE
        advance_size = advance_samples * _BYTES_PER_SAMPLE
        advance_seconds = advance_samples / _SAMPLE_RATE
        stable_offset = (window_samples - overlap_samples) / _SAMPLE_RATE
        buffer = bytearray()
        buffer_started_at = 0.0
        committed_through = 0.0
        emitted_text = False

        async for frame in audio:
            self._validate_frame(frame)
            buffer.extend(frame.pcm)

            while len(buffer) >= window_size:
                stable_through = buffer_started_at + stable_offset
                words = await self._decode(bytes(buffer[:window_size]))
                text = self._stable_text(words, buffer_started_at, committed_through, stable_through)
                if text and not emitted_text:
                    text = text.lstrip()
                if text:
                    emitted_text = True
                    yield text
                committed_through = stable_through
                del buffer[:advance_size]
                buffer_started_at += advance_seconds

        if buffer:
            words = await self._decode(bytes(buffer))
            text = self._stable_text(words, buffer_started_at, committed_through, inf)
            if text and not emitted_text:
                text = text.lstrip()
            if text:
                yield text

    async def _decode(self, pcm: bytes) -> tuple[_TimedWord, ...]:
        started = perf_counter()
        words = await asyncio.to_thread(self._decode_sync, pcm)
        logger.debug(
            "Decoded %.2fs of audio in %.2fs",
            len(pcm) / (_SAMPLE_RATE * _BYTES_PER_SAMPLE),
            perf_counter() - started,
        )
        return words

    def _get_model(self) -> Any:
        if self._model is None:
            with self._model_lock:
                if self._model is None:
                    self._model = self._load_model()
        return self._model

    def _load_model(self) -> Any:
        if self._settings.device == "cuda":
            from quack_yapper.cuda_runtime import configure_cuda_libraries

            configure_cuda_libraries(reexec_linux=False)
        import faster_whisper
        from faster_whisper import WhisperModel

        model_path = MODELS_DIR / self._settings.model
        if not model_path.exists():
            logger.info("Downloading Whisper model '%s' to %s", self._settings.model, model_path)
            MODELS_DIR.mkdir(parents=True, exist_ok=True)
            faster_whisper.download_model(self._settings.model, str(model_path))
        logger.info("Loading Whisper model '%s' on %s", self._settings.model, self._settings.device)
        return WhisperModel(
            str(model_path),
            device=self._settings.device,
            compute_type="float16" if self._settings.device == "cuda" else "int8",
        )

    def _warm_vad(self) -> None:
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        get_speech_timestamps(
            np.zeros(_SAMPLE_RATE, dtype=np.float32),
            VadOptions(
                threshold=self._settings.vad_threshold,
                min_silence_duration_ms=self._settings.min_silence_duration_ms,
                speech_pad_ms=self._settings.speech_pad_ms,
            ),
        )

    def _decode_sync(self, pcm: bytes) -> tuple[_TimedWord, ...]:
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        with self._decode_lock:
            segments, _ = self._get_model().transcribe(
                samples,
                beam_size=self._settings.beam_size,
                language=self._settings.language,
                word_timestamps=True,
                vad_filter=True,
                vad_parameters={
                    "threshold": self._settings.vad_threshold,
                    "min_silence_duration_ms": self._settings.min_silence_duration_ms,
                    "speech_pad_ms": self._settings.speech_pad_ms,
                },
            )
            return tuple(
                _TimedWord(word.word, float(word.end))
                for segment in segments
                for word in (segment.words or ())
                if word.word and word.end is not None
            )

    @staticmethod
    def _stable_text(
        words: tuple[_TimedWord, ...],
        window_started_at: float,
        committed_through: float,
        stable_through: float,
    ) -> str:
        return "".join(
            word.text
            for word in words
            if committed_through < window_started_at + word.end <= stable_through
        )

    @staticmethod
    def _validate_frame(frame: AudioFrame) -> None:
        if (
            frame.sample_rate != _SAMPLE_RATE
            or frame.channels != _CHANNELS
            or frame.sample_width != _SAMPLE_WIDTH
        ):
            raise ValueError("transcription requires mono 16 kHz PCM16 audio")
