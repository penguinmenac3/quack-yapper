from __future__ import annotations

from collections.abc import AsyncIterable, AsyncIterator
from dataclasses import dataclass
from typing import Protocol, TypeAlias


@dataclass(frozen=True, slots=True)
class AudioFrame:
    pcm: bytes
    sample_rate: int
    channels: int = 1
    sample_width: int = 2

    def __post_init__(self) -> None:
        if not isinstance(self.pcm, bytes) or not self.pcm:
            raise ValueError("pcm must be non-empty bytes")
        if self.sample_rate <= 0:
            raise ValueError("sample_rate must be positive")
        if self.channels <= 0:
            raise ValueError("channels must be positive")
        if self.sample_width <= 0:
            raise ValueError("sample_width must be positive")
        if len(self.pcm) % (self.channels * self.sample_width):
            raise ValueError("pcm must contain complete samples")


AudioStream: TypeAlias = AsyncIterable[AudioFrame]
TextStream: TypeAlias = AsyncIterator[str]


class AudioSource(Protocol):
    def capture(self) -> AsyncIterator[AudioFrame]:
        """Start capture and stream audio until stop completes."""
        ...

    async def stop(self) -> None:
        """Stop capture and finish the stream without dropping queued audio."""
        ...


class StreamingTranscriber(Protocol):
    def transcribe(self, audio: AudioStream, /) -> TextStream:
        """Consume mono 16 kHz PCM16 and emit stable strings for exact concatenation.

        Normal input completion flushes pending text. Cancellation may stop without flushing.
        """
        ...


class StreamingSpeechSynthesizer(Protocol):
    def synthesize(self, text: AsyncIterable[str], /) -> AsyncIterator[AudioFrame]:
        """Segment append-only text internally and emit audio while input continues.

        Normal input completion flushes pending speech. Cancellation may omit pending speech.
        """
        ...


class AudioPlayer(Protocol):
    async def play(self, audio: AudioStream, /) -> None:
        """Play the complete stream and return after its audio becomes inaudible."""
        ...

    async def stop(self) -> None:
        """Stop current and queued playback promptly."""
        ...
