from __future__ import annotations

import tempfile
import tomllib
import unittest
from pathlib import Path

from quack_yapper.config import AudioConfig, WhisperConfig, save_setup


class SaveSetupTests(unittest.TestCase):
    def test_updates_only_audio_and_whisper_sections(self) -> None:
        existing = """[audio]
input_device = "Webcam"

[ai_enhance]
api_key = "FAKE-KEY-FOR-TESTING"

[whisper]
model = "base"
device = "auto"

[ui]
theme = "dark"
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.toml"
            path.write_text(existing, encoding="utf-8")

            save_setup(
                AudioConfig(input_device='Headset "Primary"'),
                WhisperConfig(model="small", device="cuda"),
                path,
            )
            parsed = tomllib.loads(path.read_text(encoding="utf-8"))

            self.assertEqual(parsed["whisper"], {"model": "small", "device": "cuda"})
            self.assertEqual(parsed["audio"]["input_device"], 'Headset "Primary"')
            self.assertEqual(parsed["ai_enhance"]["api_key"], "FAKE-KEY-FOR-TESTING")
            self.assertEqual(parsed["ui"]["theme"], "dark")
            self.assertEqual([item.name for item in Path(temp_dir).iterdir()], [path.name])

    def test_adds_missing_whisper_section(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.toml"
            path.write_text('[audio]\ninput_device = ""\n', encoding="utf-8")

            save_setup(
                AudioConfig(input_device="Webcam"),
                WhisperConfig(model="tiny", device="cpu"),
                path,
            )

            self.assertEqual(
                tomllib.loads(path.read_text(encoding="utf-8"))["whisper"],
                {"model": "tiny", "device": "cpu"},
            )

    def test_rejects_unsafe_setup_results(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.toml"
            with self.assertRaisesRegex(ValueError, "safe model name"):
                save_setup(AudioConfig(), WhisperConfig(model="../../escape", device="cpu"), path)
            with self.assertRaisesRegex(ValueError, "cpu or cuda"):
                save_setup(AudioConfig(), WhisperConfig(model="base", device="auto"), path)


if __name__ == "__main__":
    unittest.main()
