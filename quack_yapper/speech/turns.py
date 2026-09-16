from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from quack_yapper.interfaces import AudioFrame, AudioSource, StreamingTranscriber, TextStream
from quack_yapper.speech.endpoint import BargeInDetector, SilenceEndpoint

_END = object()


class EndpointedUserTurnSource:
    def __init__(
        self,
        audio_source_factory: Callable[[Callable[[float], None]], AudioSource],
        transcriber: StreamingTranscriber,
        silence_seconds: float = 1.2,
        speech_threshold: float = 0.03,
        level_callback: Callable[[float], None] | None = None,
        output_level_provider: Callable[[], float] = lambda: 0.0,
        interruption_active_provider: Callable[[], bool] = lambda: False,
        calibration_active_provider: Callable[[], bool] = lambda: False,
        pre_roll_seconds: float = 0.3,
        barge_in_hold_seconds: float = 0.12,
    ) -> None:
        self._audio_source_factory = audio_source_factory
        self._transcriber = transcriber
        self._silence_seconds = silence_seconds
        self._speech_threshold = speech_threshold
        self._level_callback = level_callback
        self._output_level_provider = output_level_provider
        self._interruption_active_provider = interruption_active_provider
        self._calibration_active_provider = calibration_active_provider
        self._pre_roll_seconds = pre_roll_seconds
        self._barge_in = BargeInDetector(
            speech_threshold=self._speech_threshold,
            hold_seconds=barge_in_hold_seconds,
        )
        self._source: AudioSource | None = None
        self._capture_task: asyncio.Task[None] | None = None
        self._text: asyncio.Queue[str | Exception | object] | None = None
        self._speech_started: asyncio.Event | None = None
        self._capture_ready: asyncio.Event | None = None

    async def prepare_turn(self) -> None:
        if self._capture_task is None:
            self._text = asyncio.Queue()
            self._speech_started = asyncio.Event()
            self._capture_ready = asyncio.Event()
            self._capture_task = asyncio.create_task(self._capture())
        await self._capture_ready.wait()

    async def wait_for_speech(self) -> None:
        await self.prepare_turn()
        await self._speech_started.wait()

    def capture_turn(self) -> TextStream:
        return self._capture_turn()

    async def _capture_turn(self) -> TextStream:
        await self.prepare_turn()
        task = self._capture_task
        text = self._text
        try:
            while True:
                item = await text.get()
                if item is _END:
                    break
                if isinstance(item, Exception):
                    raise item
                yield item
            await task
        finally:
            if self._capture_task is task:
                self._capture_task = None
                self._text = None
                self._speech_started = None
                self._capture_ready = None

    async def _capture(self) -> None:
        loop = asyncio.get_running_loop()
        endpoint = SilenceEndpoint(self._silence_seconds, self._speech_threshold)
        self._barge_in.reset()
        endpoint_reached = asyncio.Event()
        speech_started = self._speech_started
        capture_ready = self._capture_ready
        text = self._text

        def on_level(level: float) -> None:
            if not capture_ready.is_set():
                loop.call_soon_threadsafe(capture_ready.set)
            if self._level_callback is not None:
                self._level_callback(level)
            speech_detected = (
                not speech_started.is_set()
                and self._barge_in.feed(
                    level,
                    self._output_level_provider(),
                    self._interruption_active_provider(),
                    self._calibration_active_provider(),
                )
            )
            if speech_detected:
                endpoint.feed(level)
                loop.call_soon_threadsafe(speech_started.set)
            if speech_started.is_set() and endpoint.feed(level):
                loop.call_soon_threadsafe(endpoint_reached.set)

        source = self._audio_source_factory(on_level)
        self._source = source

        async def stop_at_endpoint() -> None:
            await endpoint_reached.wait()
            await source.stop()

        endpoint_task = asyncio.create_task(stop_at_endpoint())
        try:
            async for chunk in self._transcriber.transcribe(
                _audio_after_speech(
                    source.capture(),
                    speech_started,
                    self._pre_roll_seconds,
                    self._calibration_active_provider,
                )
            ):
                await text.put(chunk)
        except Exception as exc:
            await text.put(exc)
        finally:
            if not endpoint_task.done():
                endpoint_task.cancel()
            await asyncio.gather(endpoint_task, return_exceptions=True)
            try:
                await source.stop()
            finally:
                if self._source is source:
                    self._source = None
                capture_ready.set()
                await text.put(_END)

    async def stop(self) -> None:
        source = self._source
        task = self._capture_task
        if source is not None:
            await source.stop()
        if task is not None and task is not asyncio.current_task():
            await asyncio.gather(task, return_exceptions=True)


@dataclass(frozen=True, slots=True)
class ContinuousSpeechStarted:
    pass


@dataclass(frozen=True, slots=True)
class ContinuousText:
    text: str


@dataclass(frozen=True, slots=True)
class ContinuousPause:
    pass


@dataclass(frozen=True, slots=True)
class ContinuousForceInterruption:
    pass


ContinuousEvent = ContinuousSpeechStarted | ContinuousText | ContinuousPause | ContinuousForceInterruption


class ContinuousUserTurnSource:
    def __init__(
        self,
        audio_source_factory: Callable[[Callable[[float], None]], AudioSource],
        transcriber: StreamingTranscriber,
        silence_seconds: float = 0.45,
        speech_threshold: float = 0.03,
        level_callback: Callable[[float], None] | None = None,
        output_level_provider: Callable[[], float] = lambda: 0.0,
        interruption_active_provider: Callable[[], bool] = lambda: False,
        calibration_active_provider: Callable[[], bool] = lambda: False,
        pre_roll_seconds: float = 0.3,
    ) -> None:
        self._audio_source_factory = audio_source_factory
        self._transcriber = transcriber
        self._silence_seconds = silence_seconds
        self._speech_threshold = speech_threshold
        self._level_callback = level_callback
        self._output_level_provider = output_level_provider
        self._interruption_active_provider = interruption_active_provider
        self._calibration_active_provider = calibration_active_provider
        self._pre_roll_seconds = pre_roll_seconds
        self._barge_in = BargeInDetector(speech_threshold=speech_threshold)
        self._source: AudioSource | None = None
        self._capture_task: asyncio.Task[None] | None = None
        self._events: asyncio.Queue[ContinuousEvent | Exception | object] | None = None

    async def events(self):
        if self._capture_task is not None:
            raise RuntimeError("continuous capture is already active")
        self._events = asyncio.Queue()
        self._capture_task = asyncio.create_task(self._capture())
        try:
            while True:
                event = await self._events.get()
                if event is _END:
                    return
                if isinstance(event, Exception):
                    raise event
                yield event
        finally:
            await self.stop()
            self._events = None
            self._capture_task = None

    async def _capture(self) -> None:
        source = self._audio_source_factory(lambda _level: None)
        self._source = source
        events = self._events
        pre_roll: deque[AudioFrame] = deque()
        pre_roll_duration = 0.0
        segment: asyncio.Queue[AudioFrame | object] | None = None
        endpoint: SilenceEndpoint | None = None
        interruption_started_at: float | None = None
        force_interruption_sent = False
        elapsed = 0.0
        previous: asyncio.Task[None] | None = None
        processors: list[asyncio.Task[None]] = []
        try:
            async for frame in source.capture():
                duration = len(frame.pcm) / (
                    frame.sample_rate * frame.channels * frame.sample_width
                )
                elapsed += duration
                values = np.frombuffer(frame.pcm, dtype="<i2").astype(np.float32) / 32768.0
                level = min(float(np.sqrt(np.mean(values**2))) / 0.1, 1.0)
                if self._level_callback is not None:
                    self._level_callback(level)
                calibration = self._calibration_active_provider()
                speech_detected = self._barge_in.feed(
                    level,
                    self._output_level_provider(),
                    self._interruption_active_provider(),
                    calibration,
                    elapsed,
                )
                if segment is None:
                    if calibration:
                        pre_roll.clear()
                        pre_roll_duration = 0.0
                        continue
                    pre_roll.append(frame)
                    pre_roll_duration += duration
                    while pre_roll and pre_roll_duration > self._pre_roll_seconds:
                        removed = pre_roll.popleft()
                        pre_roll_duration -= len(removed.pcm) / (
                            removed.sample_rate * removed.channels * removed.sample_width
                        )
                    if not speech_detected:
                        continue
                    segment = asyncio.Queue()
                    while pre_roll:
                        await segment.put(pre_roll.popleft())
                    pre_roll_duration = 0.0
                    endpoint = SilenceEndpoint(self._silence_seconds, self._speech_threshold)
                    endpoint.feed(level, elapsed)
                    interruption_started_at = (
                        elapsed if self._interruption_active_provider() else None
                    )
                    force_interruption_sent = False
                    processor = asyncio.create_task(
                        self._process_segment(previous, segment, events)
                    )
                    processors.append(processor)
                    previous = processor
                    continue
                await segment.put(frame)
                if interruption_started_at is None and self._interruption_active_provider():
                    interruption_started_at = elapsed
                if (
                    interruption_started_at is not None
                    and not force_interruption_sent
                    and self._interruption_active_provider()
                    and elapsed - interruption_started_at >= 1.5
                ):
                    await events.put(ContinuousForceInterruption())
                    force_interruption_sent = True
                if endpoint.feed(level, elapsed):
                    await segment.put(_END)
                    segment = None
                    endpoint = None
                    interruption_started_at = None
                    force_interruption_sent = False
                    self._barge_in.reset()
                    pre_roll.clear()
                    pre_roll_duration = 0.0
            if segment is not None:
                await segment.put(_END)
            if processors:
                await asyncio.gather(*processors)
        except Exception as exc:
            await events.put(exc)
        finally:
            await source.stop()
            self._source = None
            await events.put(_END)

    async def _process_segment(
        self,
        previous: asyncio.Task[None] | None,
        frames: asyncio.Queue[AudioFrame | object],
        events: asyncio.Queue,
    ) -> None:
        if previous is not None:
            await previous
        await events.put(ContinuousSpeechStarted())

        async def audio():
            while True:
                frame = await frames.get()
                if frame is _END:
                    return
                yield frame

        async for text in self._transcriber.transcribe(audio()):
            await events.put(ContinuousText(text))
        await events.put(ContinuousPause())

    async def stop(self) -> None:
        source = self._source
        task = self._capture_task
        if source is not None:
            await source.stop()
        if task is not None and task is not asyncio.current_task():
            await asyncio.gather(task, return_exceptions=True)


async def _audio_after_speech(
    audio,
    speech_started: asyncio.Event,
    pre_roll_seconds: float,
    calibration_active_provider: Callable[[], bool] = lambda: False,
):
    pre_roll: deque[AudioFrame] = deque()
    buffered_seconds = 0.0
    async for frame in audio:
        if calibration_active_provider():
            pre_roll.clear()
            buffered_seconds = 0.0
            continue
        if speech_started.is_set():
            while pre_roll:
                yield pre_roll.popleft()
            yield frame
            continue
        pre_roll.append(frame)
        buffered_seconds += len(frame.pcm) / (
            frame.sample_rate * frame.channels * frame.sample_width
        )
        while pre_roll and buffered_seconds > pre_roll_seconds:
            removed = pre_roll.popleft()
            buffered_seconds -= len(removed.pcm) / (
                removed.sample_rate * removed.channels * removed.sample_width
            )
    if speech_started.is_set():
        while pre_roll:
            yield pre_roll.popleft()
