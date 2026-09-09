from __future__ import annotations

from collections.abc import AsyncIterable, AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, TypeAlias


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


@dataclass(frozen=True, slots=True)
class ConversationMessage:
    role: Literal["user", "assistant"]
    content: str

    def __post_init__(self) -> None:
        if self.role not in {"user", "assistant"}:
            raise ValueError("role must be user or assistant")
        if not isinstance(self.content, str) or not self.content:
            raise ValueError("content must be a non-empty string")


@dataclass(frozen=True, slots=True)
class AgentText:
    text: str

    def __post_init__(self) -> None:
        if not isinstance(self.text, str) or not self.text:
            raise ValueError("text must be a non-empty string")


class ConversationAgent(Protocol):
    def respond(self, messages: Sequence[ConversationMessage], /) -> AsyncIterator[AgentText]: ...


class UserTurnSource(Protocol):
    async def prepare_turn(self) -> None: ...

    async def wait_for_speech(self) -> None: ...

    def capture_turn(self) -> TextStream: ...

    async def stop(self) -> None: ...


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
