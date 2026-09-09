from __future__ import annotations

import asyncio
import io
import tempfile
import unittest
import wave
from pathlib import Path

from quack_yapper.speech.piper import PiperSettings, PiperSpeechSynthesizer, _phrases, _wav_frames


def _wav(samples: int = 100) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(22_050)
        target.writeframes(b"\x00\x00" * samples)
    return output.getvalue()


class _Server:
    def __init__(self) -> None:
        self.phrases = []
        self.started = False
        self.start_calls = 0
        self.stopped = False

    async def start(self) -> None:
        self.started = True
        self.start_calls += 1

    async def synthesize(self, text: str) -> bytes:
        self.phrases.append(text)
        return _wav()

    async def stop(self) -> None:
        self.stopped = True


class _LargeServer(_Server):
    async def synthesize(self, text: str) -> bytes:
        self.phrases.append(text)
        return _wav(2_048 * 40)


async def _text(*chunks: str):
    for chunk in chunks:
        yield chunk


class PhraseSegmentationTests(unittest.IsolatedAsyncioTestCase):
    async def test_flushes_complete_sentences_and_final_text(self) -> None:
        phrases = [phrase async for phrase in _phrases(_text("Hello", " world. Next phrase"), 1, 180)]

        self.assertEqual(phrases, ["Hello world.", "Next phrase"])

    async def test_strips_markdown_markers_before_synthesis(self) -> None:
        phrases = [
            phrase
            async for phrase in _phrases(
                _text("We **made** our `own` solution."),
                1,
                180,
            )
        ]

        self.assertEqual(phrases, ["We made our own solution."])

    async def test_does_not_split_common_abbreviations(self) -> None:
        phrases = [
            phrase
            async for phrase in _phrases(
                _text("Dr. Smith tested it. Everything worked."),
                1,
                180,
            )
        ]

        self.assertEqual(phrases, ["Dr. Smith tested it.", "Everything worked."])

    async def test_flushes_partial_text_after_timeout(self) -> None:
        async def delayed():
            yield "Speak this now"
            await asyncio.sleep(0.05)

        phrases = [phrase async for phrase in _phrases(delayed(), 0.01, 180)]

        self.assertEqual(phrases, ["Speak this now"])


class PiperSpeechSynthesizerTests(unittest.IsolatedAsyncioTestCase):
    async def test_closes_when_cancelled_with_full_audio_queue(self) -> None:
        server = _LargeServer()
        with tempfile.TemporaryDirectory() as temp_dir:
            synthesizer = PiperSpeechSynthesizer(
                PiperSettings("test-voice", voices_dir=Path(temp_dir)),
                server=server,
            )
            audio = synthesizer.synthesize(_text("A long phrase."))
            await anext(audio)
            await asyncio.sleep(0.01)

            await asyncio.wait_for(audio.aclose(), timeout=1)

    async def test_synthesizes_phrases_into_pcm_frames(self) -> None:
        server = _Server()
        with tempfile.TemporaryDirectory() as temp_dir:
            synthesizer = PiperSpeechSynthesizer(
                PiperSettings("test-voice", voices_dir=Path(temp_dir)),
                server=server,
            )

            await synthesizer.preload()
            frames = [frame async for frame in synthesizer.synthesize(_text("First. ", "Second."))]
            await synthesizer.interrupt()
            await synthesizer.close()

        self.assertTrue(server.started)
        self.assertEqual(server.start_calls, 2)
        self.assertEqual(server.phrases, ["First.", "Second."])
        self.assertEqual(sum(len(frame.pcm) for frame in frames), 400)
        self.assertEqual({frame.sample_rate for frame in frames}, {22_050})
        self.assertTrue(server.stopped)


class WavFrameTests(unittest.TestCase):
    def test_rejects_invalid_wav(self) -> None:
        with self.assertRaisesRegex(Exception, "invalid audio"):
            _wav_frames(b"not a wav")


if __name__ == "__main__":
    unittest.main()
