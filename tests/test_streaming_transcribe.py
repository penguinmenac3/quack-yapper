from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from quack_yapper.interfaces import AudioFrame
from quack_yapper.streaming_transcribe import (
    FasterWhisperSettings,
    FasterWhisperStreamingTranscriber,
)

_SAMPLES_PER_SECOND = 16_000


class _FakeModel:
    def __init__(self, outputs: list[list[tuple[str, float]]]) -> None:
        self._outputs = iter(outputs)
        self.calls = []

    def transcribe(self, samples, **options):
        self.calls.append((len(samples), options))
        words = [SimpleNamespace(word=text, end=end) for text, end in next(self._outputs)]
        return iter([SimpleNamespace(words=words)]), None


async def _audio(seconds: int, sample_rate: int = _SAMPLES_PER_SECOND):
    pcm = b"\x00\x00" * sample_rate
    for _ in range(seconds):
        await asyncio.sleep(0)
        yield AudioFrame(pcm=pcm, sample_rate=sample_rate)


class FasterWhisperSettingsTests(unittest.TestCase):
    def test_requires_an_explicit_setup_device(self) -> None:
        with self.assertRaisesRegex(ValueError, "cpu or cuda"):
            FasterWhisperSettings(device="auto")

    def test_rejects_invalid_vad_settings(self) -> None:
        with self.assertRaisesRegex(ValueError, "vad_threshold"):
            FasterWhisperSettings(vad_threshold=1.1)
        with self.assertRaisesRegex(ValueError, "VAD durations"):
            FasterWhisperSettings(speech_pad_ms=-1)

    def test_rejects_overlap_without_room_for_progress(self) -> None:
        with self.assertRaisesRegex(ValueError, "less than half"):
            FasterWhisperSettings(window_seconds=4, overlap_seconds=2)


class FasterWhisperStreamingTranscriberTests(unittest.IsolatedAsyncioTestCase):
    async def test_preload_warms_model_and_vad(self) -> None:
        transcriber = FasterWhisperStreamingTranscriber(FasterWhisperSettings(), model=_FakeModel([]))

        with patch.object(transcriber, "_warm_vad") as warm_vad:
            await transcriber.preload()

        warm_vad.assert_called_once_with()

    async def test_emits_only_stable_words_across_overlapping_windows(self) -> None:
        model = _FakeModel(
            [
                [(" One ", 1.0), ("two ", 3.0), ("tail ", 3.8)],
                [("tail ", 0.8), ("three ", 2.0), ("last.", 3.8)],
                [("last.", 0.8)],
            ]
        )
        transcriber = FasterWhisperStreamingTranscriber(
            FasterWhisperSettings(window_seconds=4, overlap_seconds=0.5),
            model=model,
        )

        chunks = [chunk async for chunk in transcriber.transcribe(_audio(7))]

        self.assertEqual(chunks, ["One two ", "tail three ", "last."])
        self.assertEqual("".join(chunks), "One two tail three last.")
        self.assertTrue(all(options["vad_filter"] for _, options in model.calls))
        self.assertEqual(model.calls[0][1]["vad_parameters"]["min_silence_duration_ms"], 300)

    async def test_decode_windows_do_not_grow_with_long_dictation(self) -> None:
        model = _FakeModel([[] for _ in range(7)])
        transcriber = FasterWhisperStreamingTranscriber(FasterWhisperSettings(), model=model)

        chunks = [chunk async for chunk in transcriber.transcribe(_audio(20))]

        self.assertEqual(chunks, [])
        self.assertEqual(len(model.calls), 7)
        self.assertTrue(all(sample_count <= 4 * _SAMPLES_PER_SECOND for sample_count, _ in model.calls))

    async def test_flushes_audio_shorter_than_one_window(self) -> None:
        model = _FakeModel([[("Complete.", 1.5)]])
        transcriber = FasterWhisperStreamingTranscriber(FasterWhisperSettings(), model=model)

        chunks = [chunk async for chunk in transcriber.transcribe(_audio(2))]

        self.assertEqual(chunks, ["Complete."])

    async def test_rejects_noncanonical_audio(self) -> None:
        transcriber = FasterWhisperStreamingTranscriber(FasterWhisperSettings(), model=_FakeModel([]))

        with self.assertRaisesRegex(ValueError, "mono 16 kHz PCM16"):
            _ = [chunk async for chunk in transcriber.transcribe(_audio(1, sample_rate=48_000))]


if __name__ == "__main__":
    unittest.main()
