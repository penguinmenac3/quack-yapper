from __future__ import annotations

import unittest

from quack_yapper.config import Config
from quack_yapper.interfaces import AudioFrame
from quack_yapper.commands.setup import (
    BenchmarkResult,
    SetupError,
    _failure_reason,
    _prefix_accuracy,
    _select_configuration,
    _select_input_device,
    run_setup,
)

_SAMPLE = (
    AudioFrame(pcm=(b"\xff\x7f" * 16_000), sample_rate=16_000),
)


class _AudioSource:
    def __init__(self, sample: tuple[AudioFrame, ...] = _SAMPLE) -> None:
        self._sample = sample
        self.stopped = False

    async def capture(self):
        for frame in self._sample:
            yield frame

    async def stop(self) -> None:
        self.stopped = True


class InputDeviceSelectionTests(unittest.TestCase):
    def test_uses_configured_microphone_as_default(self) -> None:
        messages: list[str] = []

        selected = _select_input_device(
            [(3, "Webcam"), (7, "Headset")],
            "Headset",
            lambda prompt: "",
            messages.append,
        )

        self.assertEqual(selected, (7, "Headset"))
        self.assertTrue(any("Headset (current)" in message for message in messages))

    def test_reprompts_until_selection_is_valid(self) -> None:
        responses = iter(["wrong", "3", "1"])
        messages: list[str] = []

        selected = _select_input_device(
            [(3, "Webcam"), (7, "Headset")],
            "Missing device",
            lambda prompt: next(responses),
            messages.append,
        )

        self.assertEqual(selected, (3, "Webcam"))
        self.assertEqual(sum("Enter a number" in message for message in messages), 2)

    def test_fails_without_input_devices(self) -> None:
        with self.assertRaisesRegex(SetupError, "no input devices"):
            _select_input_device([], "", lambda prompt: "", lambda text: None)


class SetupDiagnosticsTests(unittest.TestCase):
    def test_scores_transcript_against_matching_reference_prefix(self) -> None:
        result = _prefix_accuracy("one two three four five", "one two tree")

        self.assertAlmostEqual(result.accuracy, 2 / 3)
        self.assertEqual(result.reference_words, 3)
        self.assertEqual(result.total_reference_words, 5)

    def test_explains_missing_cuda_runtime_without_exposing_exception_details(self) -> None:
        error = RuntimeError("Library cublas64_12.dll is not found at C:/internal/path")

        self.assertEqual(
            _failure_reason(error, "cuda"),
            "the required CUDA 12 cuBLAS runtime is missing",
        )


class SetupSelectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_selects_largest_realtime_model_across_devices(self) -> None:
        factors = {
            ("tiny", "cuda"): 0.2,
            ("base", "cuda"): 0.4,
            ("small", "cuda"): 0.6,
            ("large-v3-turbo", "cuda"): 0.9,
            ("tiny", "cpu"): 0.3,
            ("base", "cpu"): 0.4,
            ("small", "cpu"): 0.5,
            ("large-v3-turbo", "cpu"): 0.7,
            ("large-v3", "cpu"): 0.9,
        }

        async def benchmark(_sample, model, device):
            return BenchmarkResult(factors[(model, device)], f"transcript from {model}")

        selection = await _select_configuration(_SAMPLE, ("cuda", "cpu"), 0.8, benchmark, lambda _text: None)

        self.assertEqual(selection.model, "large-v3-turbo")
        self.assertEqual(selection.device, "cpu")
        self.assertEqual(selection.realtime_factor, 0.7)

    async def test_stops_after_first_slow_model_on_each_device(self) -> None:
        calls: list[tuple[str, str]] = []

        async def benchmark(_sample, model, device):
            calls.append((model, device))
            return BenchmarkResult(0.9, "too slow")

        with self.assertRaisesRegex(SetupError, "no tested"):
            await _select_configuration(_SAMPLE, ("cuda", "cpu"), 0.8, benchmark, lambda _text: None)

        self.assertEqual(calls, [("tiny", "cuda"), ("tiny", "cpu")])

    async def test_run_setup_updates_existing_config(self) -> None:
        config = Config()
        source = _AudioSource()
        saved = []
        messages: list[str] = []

        async def benchmark(_sample, model, _device):
            factor = 0.5 if model == "tiny" else 0.9
            return BenchmarkResult(factor, "recognized setup passage")

        selection = await run_setup(
            sample_seconds=0.01,
            output=messages.append,
            audio_source=source,
            devices=("cpu",),
            benchmark=benchmark,
            config=config,
            save_config=lambda audio, whisper: saved.append((audio.input_device, whisper.model, whisper.device)),
        )

        self.assertEqual((selection.model, selection.device), ("tiny", "cpu"))
        self.assertEqual((config.whisper.model, config.whisper.device), ("tiny", "cpu"))
        self.assertEqual(saved, [("", "tiny", "cpu")])
        self.assertTrue(source.stopped)
        self.assertIn("Read the following passage", messages[0])
        self.assertEqual(messages[1:3], ["START", "STOP"])
        self.assertTrue(any("recognized setup passage" in message for message in messages))

    async def test_rejects_silent_sample(self) -> None:
        silent = (AudioFrame(pcm=b"\x00\x00" * 16_000, sample_rate=16_000),)

        with self.assertRaisesRegex(SetupError, "enough speech"):
            await run_setup(
                sample_seconds=0.01,
                output=lambda _text: None,
                audio_source=_AudioSource(silent),
                devices=("cpu",),
                benchmark=lambda *_args: None,
                config=Config(),
                save_config=lambda _audio, _whisper: None,
            )


if __name__ == "__main__":
    unittest.main()
