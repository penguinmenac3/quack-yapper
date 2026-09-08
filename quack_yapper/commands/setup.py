from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import perf_counter

import numpy as np

from quack_yapper.config import AudioConfig, Config, WhisperConfig, load, save_speech_config
from quack_yapper.interfaces import AudioFrame, AudioSource
from quack_yapper.speech.audio import SoundDeviceAudioSource
from quack_yapper.speech.devices import list_input_devices
from quack_yapper.speech.transcriber import FasterWhisperSettings, FasterWhisperStreamingTranscriber

_MODELS = ("tiny", "base", "small", "large-v3-turbo", "large-v3")
_DEFAULT_SAMPLE_SECONDS = 30.0
_DEFAULT_MAX_REALTIME_FACTOR = 0.8
_READING_PASSAGE = (
    "Today I want to test how accurately Quack Yapper follows natural speech. "
    "I may pause briefly, change my pace, and continue without starting a new sentence. "
    "The system should recognize ordinary words, technical terms like asynchronous processing "
    "and transcription, and numbers such as sixteen, forty-two, and twenty twenty-six. "
    "When this short passage ends, the recording should stop and the benchmark can compare "
    "speed and clarity across the available models."
)


class SetupError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class SetupSelection:
    model: str
    device: str
    realtime_factor: float
    transcript: str


@dataclass(frozen=True, slots=True)
class BenchmarkResult:
    realtime_factor: float
    transcript: str


@dataclass(frozen=True, slots=True)
class PrefixAccuracy:
    accuracy: float
    reference_words: int
    total_reference_words: int


Benchmark = Callable[[tuple[AudioFrame, ...], str, str], Awaitable[BenchmarkResult]]


async def run_setup(
    sample_seconds: float = _DEFAULT_SAMPLE_SECONDS,
    max_realtime_factor: float = _DEFAULT_MAX_REALTIME_FACTOR,
    output: Callable[[str], None] = print,
    audio_source: AudioSource | None = None,
    devices: tuple[str, ...] | None = None,
    benchmark: Benchmark | None = None,
    config: Config | None = None,
    input_devices: list[tuple[int, str]] | None = None,
    input_fn: Callable[[str], str] = input,
    save_config: Callable[[AudioConfig, WhisperConfig], None] = save_speech_config,
) -> SetupSelection:
    if sample_seconds <= 0:
        raise ValueError("sample_seconds must be positive")
    if not 0 < max_realtime_factor <= 1:
        raise ValueError("max_realtime_factor must be between zero and one")
    config = config or load()
    selected_device_name: str | None = None
    if audio_source is None:
        device_index, selected_device_name = _select_input_device(
            input_devices if input_devices is not None else list_input_devices(),
            config.audio.input_device,
            input_fn,
            output,
        )
        source = SoundDeviceAudioSource(device=device_index)
    else:
        source = audio_source
    output(f"Read the following passage aloud. Recording lasts {sample_seconds:g} seconds:\n\n{_READING_PASSAGE}")
    output("START")
    try:
        sample = await _record_sample(source, sample_seconds)
    finally:
        output("STOP")
    if not _contains_speech(sample):
        raise SetupError("the microphone sample did not contain enough speech")
    selection = await _select_configuration(
        sample,
        devices if devices is not None else _available_devices(),
        max_realtime_factor,
        benchmark if benchmark is not None else _benchmark,
        output,
    )
    if selected_device_name is not None:
        config.audio.input_device = selected_device_name
    config.whisper.model = selection.model
    config.whisper.device = selection.device
    save_config(config.audio, config.whisper)
    output(
        f"Selected {selection.model} on {selection.device} "
        f"({selection.realtime_factor:.2f}x real time)."
    )
    return selection


async def _select_configuration(
    sample: tuple[AudioFrame, ...],
    devices: tuple[str, ...],
    max_realtime_factor: float,
    benchmark: Benchmark,
    output: Callable[[str], None] = print,
) -> SetupSelection:
    best: SetupSelection | None = None
    for device in devices:
        for model in _MODELS:
            output(f"Testing {model} on {device}...")
            try:
                result = await benchmark(sample, model, device)
            except Exception as exc:
                output(f"{model} on {device} is unavailable: {_failure_reason(exc, device)}")
                break
            accuracy = _prefix_accuracy(_READING_PASSAGE, result.transcript)
            output(f"Transcript ({model} on {device}):\n{result.transcript or '[no text]'}")
            output(
                f"Word accuracy: {accuracy.accuracy:.1%} against the first "
                f"{accuracy.reference_words} of {accuracy.total_reference_words} reference words."
            )
            if result.realtime_factor > max_realtime_factor:
                output(f"{model} on {device} is too slow ({result.realtime_factor:.2f}x).")
                break
            candidate = SetupSelection(model, device, result.realtime_factor, result.transcript)
            if best is None or _is_better(candidate, best):
                best = candidate
            output(f"{model} on {device} passed ({result.realtime_factor:.2f}x).")
        if best is not None and best.model == _MODELS[-1]:
            break
    if best is None:
        raise SetupError("no tested transcription model was fast enough")
    return best


def _select_input_device(
    devices: list[tuple[int, str]],
    configured_name: str,
    input_fn: Callable[[str], str],
    output: Callable[[str], None],
) -> tuple[int, str]:
    if not devices:
        raise SetupError("no input devices are available")
    default = next(
        (position for position, (_, name) in enumerate(devices, start=1) if name == configured_name),
        None,
    )
    output("Available microphones:")
    for position, (_, name) in enumerate(devices, start=1):
        output(f"  {position}. {name}{' (current)' if position == default else ''}")
    prompt = f"Select microphone [{default}]: " if default is not None else "Select microphone: "
    while True:
        try:
            response = input_fn(prompt).strip()
        except (EOFError, KeyboardInterrupt) as exc:
            raise SetupError("microphone selection was cancelled") from exc
        if not response and default is not None:
            position = default
        else:
            try:
                position = int(response)
            except ValueError:
                position = 0
        if 1 <= position <= len(devices):
            return devices[position - 1]
        output(f"Enter a number between 1 and {len(devices)}.")


async def _record_sample(source: AudioSource, seconds: float) -> tuple[AudioFrame, ...]:
    async def stop_later() -> None:
        await asyncio.sleep(seconds)
        await source.stop()

    stopper = asyncio.create_task(stop_later())
    try:
        return tuple([frame async for frame in source.capture()])
    finally:
        if not stopper.done():
            stopper.cancel()
        await asyncio.gather(stopper, return_exceptions=True)
        await source.stop()


def _contains_speech(sample: tuple[AudioFrame, ...]) -> bool:
    total_energy = 0.0
    total_samples = 0
    for frame in sample:
        values = np.frombuffer(frame.pcm, dtype="<i2").astype(np.float32) / 32768.0
        total_energy += float(np.dot(values, values))
        total_samples += values.size
    return total_samples > 0 and (total_energy / total_samples) ** 0.5 >= 0.005


def _available_devices() -> tuple[str, ...]:
    import ctranslate2

    try:
        return ("cuda", "cpu") if ctranslate2.get_cuda_device_count() > 0 else ("cpu",)
    except Exception:
        return ("cpu",)


async def _benchmark(sample: tuple[AudioFrame, ...], model: str, device: str) -> BenchmarkResult:
    settings = FasterWhisperSettings(model=model, device=device)
    transcriber = FasterWhisperStreamingTranscriber(settings)
    await transcriber.preload()

    async def replay():
        for frame in sample:
            yield frame

    started = perf_counter()
    transcript = "".join([text async for text in transcriber.transcribe(replay())])
    elapsed = perf_counter() - started
    audio_seconds = sum(
        len(frame.pcm) / (frame.sample_rate * frame.channels * frame.sample_width)
        for frame in sample
    )
    return BenchmarkResult(elapsed / audio_seconds, transcript)


def _prefix_accuracy(reference: str, transcript: str) -> PrefixAccuracy:
    reference_words = _words(reference)
    transcript_words = _words(transcript)
    if not reference_words or not transcript_words:
        return PrefixAccuracy(0.0, 0, len(reference_words))
    previous = list(range(len(transcript_words) + 1))
    distances: list[int] = []
    for reference_index, reference_word in enumerate(reference_words, start=1):
        current = [reference_index]
        for transcript_index, transcript_word in enumerate(transcript_words, start=1):
            current.append(
                min(
                    current[-1] + 1,
                    previous[transcript_index] + 1,
                    previous[transcript_index - 1] + (reference_word != transcript_word),
                )
            )
        distances.append(current[-1])
        previous = current
    prefix_length = min(
        range(1, len(reference_words) + 1),
        key=lambda length: (distances[length - 1], abs(length - len(transcript_words))),
    )
    errors = distances[prefix_length - 1]
    return PrefixAccuracy(
        accuracy=max(0.0, 1 - errors / prefix_length),
        reference_words=prefix_length,
        total_reference_words=len(reference_words),
    )


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.casefold())


def _failure_reason(error: Exception, device: str) -> str:
    message = str(error).casefold()
    if device == "cuda" and "cublas" in message:
        return "the required CUDA 12 cuBLAS runtime is missing"
    if device == "cuda" and "cudnn" in message:
        return "the required CUDA cuDNN runtime is missing"
    if "out of memory" in message:
        return "the device ran out of memory"
    return "model initialization or transcription failed"


def _is_better(candidate: SetupSelection, current: SetupSelection) -> bool:
    candidate_rank = _MODELS.index(candidate.model)
    current_rank = _MODELS.index(current.model)
    return candidate_rank > current_rank or (
        candidate_rank == current_rank and candidate.realtime_factor < current.realtime_factor
    )
