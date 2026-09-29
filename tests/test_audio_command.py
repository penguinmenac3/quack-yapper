from __future__ import annotations

import io
import tempfile
from contextlib import redirect_stderr
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from quack_yapper.commands.audio import (
    _assign_speaker_voices,
    _progress_bar,
    _read_transcript,
    _speaker_voices,
    _tts_chunks,
    _write_audio,
    build_parser,
    parse_transcript,
)
from quack_yapper.interfaces import AudioFrame


class AudioCommandTests(unittest.TestCase):
    def test_parses_speaker_transcript(self) -> None:
        self.assertEqual(
            parse_transcript("Professor: Welcome.\n\nStudent: Thanks."),
            [("Professor", "Welcome."), ("Student", "Thanks.")],
        )

    def test_ignores_markdown_frontmatter_and_headings(self) -> None:
        transcript = "---\ntitle: Lecture\n---\n\n# Introduction\nProfessor: Welcome.\n"
        self.assertEqual(parse_transcript(transcript), [("Professor", "Welcome.")])

    def test_rejects_unlabeled_lines(self) -> None:
        with self.assertRaisesRegex(ValueError, "line 1"):
            parse_transcript("Welcome.")

    def test_writes_wav(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "lecture.wav"
            _write_audio([AudioFrame(b"\x01\x00\x02\x00", 24_000)], output)
            with wave.open(str(output), "rb") as source:
                self.assertEqual(source.getframerate(), 24_000)
                self.assertEqual(source.readframes(2), b"\x01\x00\x02\x00")

    def test_keeps_short_paragraphs_together(self) -> None:
        text = "First sentence. Second sentence."
        self.assertEqual(list(_tts_chunks(text, lambda value: len(value))), [text])

    def test_splits_long_turns_at_sentence_borders_then_halves(self) -> None:
        text = " ".join(f"Sentence {index} has several words today." for index in range(8))
        chunks = list(_tts_chunks(text, lambda value: len(value.split())))
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(". " not in chunk[-2:] for chunk in chunks[:-1]))
        self.assertTrue(all(len(chunk) < len(text) for chunk in chunks))

    def test_progress_bar_reaches_100_percent(self) -> None:
        output = io.StringIO()
        with redirect_stderr(output):
            progress = _progress_bar(10)
            progress(10)
        self.assertIn("100%", output.getvalue())

    def test_accepts_stdin_input_marker(self) -> None:
        args = build_parser().parse_args(["-"])
        self.assertEqual(args.transcript, "-")
        self.assertIsNone(args.output)

    def test_reads_stdin(self) -> None:
        with patch(
            "quack_yapper.commands.audio.sys.stdin",
            io.StringIO("Professor: Hello."),
        ):
            self.assertEqual(_read_transcript("-"), "Professor: Hello.")

    def test_output_file_is_optional_for_playback(self) -> None:
        args = build_parser().parse_args(["lecture.md"])
        self.assertIsNone(args.output)

    def test_maps_speaker_voices(self) -> None:
        self.assertEqual(
            _speaker_voices(["Professor=george", "Student=anna"]),
            {"Professor": "george", "Student": "anna"},
        )

    def test_assigns_distinct_default_speaker_voices(self) -> None:
        turns = [(name, "Hello.") for name in ("A", "B", "C", "D", "E")]
        voices = _assign_speaker_voices(turns, {}, "michael", use_defaults=True)
        self.assertEqual(
            [voices[name] for name, _ in turns[:4]],
            ["vera", "michael", "mary", "paul"],
        )
        self.assertEqual(len(set(voices.values())), 5)


if __name__ == "__main__":
    unittest.main()
