from __future__ import annotations

import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from quack_yapper.config import (
    AgentConfig,
    AudioConfig,
    Config,
    TTSConfig,
    WhisperConfig,
    load,
    save_agent_config,
    save_speech_config,
    save_tts_config,
)


class HotkeyConfigTests(unittest.TestCase):
    def test_has_separate_dictation_and_call_defaults(self) -> None:
        config = Config()

        self.assertEqual(config.hotkeys.toggle_recording, "ctrl+shift+z")
        self.assertEqual(config.hotkeys.toggle_call, "ctrl+shift+a")
        self.assertEqual(config.agent.model, "")
        self.assertEqual(config.tts.voice, "michael")
        self.assertEqual(config.conversation.end_of_turn_silence_seconds, 0.45)


class LoadWorkerConfigTests(unittest.TestCase):
    def test_uses_configured_project_roots(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.toml"
            path.write_text('[workers]\nproject_roots = ["C:/Code", "D:/Projects"]\n', encoding="utf-8")

            with patch("quack_yapper.config.CONFIG_FILE", path):
                config = load()

            self.assertEqual(config.workers.project_roots, ("C:/Code", "D:/Projects"))


class LoadTTSConfigTests(unittest.TestCase):
    def test_migrates_obsolete_piper_voice_to_pocket_default(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.toml"
            path.write_text('[tts]\nvoice = "en_US-bryce-medium"\n', encoding="utf-8")

            with patch("quack_yapper.config.CONFIG_FILE", path):
                config = load()

            self.assertEqual(config.tts.voice, "michael")


class SaveAgentConfigTests(unittest.TestCase):
    def test_updates_only_agent_model(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.toml"
            path.write_text('[audio]\ninput_device = "Webcam"\n', encoding="utf-8")

            save_agent_config(AgentConfig("nexus/claude-haiku-4.5"), path)
            parsed = tomllib.loads(path.read_text(encoding="utf-8"))

            self.assertEqual(parsed["agent"]["model"], "nexus/claude-haiku-4.5")
            self.assertEqual(parsed["audio"]["input_device"], "Webcam")

    def test_rejects_multiline_model(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with self.assertRaisesRegex(ValueError, "single-line"):
                save_agent_config(AgentConfig("model\ninjected"), Path(temp_dir) / "config.toml")


class SaveTTSConfigTests(unittest.TestCase):
    def test_updates_only_voice(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.toml"
            path.write_text('[audio]\ninput_device = "Webcam"\n', encoding="utf-8")

            save_tts_config(TTSConfig("de_DE-test-medium"), path)
            parsed = tomllib.loads(path.read_text(encoding="utf-8"))

            self.assertEqual(parsed["tts"]["voice"], "de_DE-test-medium")
            self.assertEqual(parsed["audio"]["input_device"], "Webcam")


class SaveSetupTests(unittest.TestCase):
    def test_updates_only_audio_and_whisper_sections(self) -> None:
        existing = """[audio]
input_device = "Webcam"

[legacy]
setting = "preserved"

[whisper]
model = "base"
device = "auto"

[ui]
theme = "dark"
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.toml"
            path.write_text(existing, encoding="utf-8")

            save_speech_config(
                AudioConfig(input_device='Headset "Primary"'),
                WhisperConfig(model="small", device="cuda"),
                path,
            )
            parsed = tomllib.loads(path.read_text(encoding="utf-8"))

            self.assertEqual(parsed["whisper"], {"model": "small", "device": "cuda"})
            self.assertEqual(parsed["audio"]["input_device"], 'Headset "Primary"')
            self.assertEqual(parsed["legacy"]["setting"], "preserved")
            self.assertEqual(parsed["ui"]["theme"], "dark")
            self.assertEqual([item.name for item in Path(temp_dir).iterdir()], [path.name])

    def test_adds_missing_whisper_section(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.toml"
            path.write_text('[audio]\ninput_device = ""\n', encoding="utf-8")

            save_speech_config(
                AudioConfig(input_device="Webcam"),
                WhisperConfig(model="tiny", device="cpu"),
                path,
            )

            self.assertEqual(
                tomllib.loads(path.read_text(encoding="utf-8"))["whisper"],
                {"model": "tiny", "device": "cpu"},
            )

    @patch("quack_yapper.config.time.sleep")
    @patch("quack_yapper.config.os.replace", side_effect=[PermissionError, None])
    def test_retries_transient_windows_file_lock(self, replace, sleep) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.toml"
            path.write_text("", encoding="utf-8")

            save_speech_config(AudioConfig(), WhisperConfig(model="base", device="cpu"), path)

            self.assertEqual(replace.call_count, 2)
            sleep.assert_called_once_with(0.05)

    def test_rejects_unsafe_setup_results(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.toml"
            with self.assertRaisesRegex(ValueError, "safe model name"):
                save_speech_config(AudioConfig(), WhisperConfig(model="../../escape", device="cpu"), path)
            with self.assertRaisesRegex(ValueError, "cpu or cuda"):
                save_speech_config(AudioConfig(), WhisperConfig(model="base", device="auto"), path)


if __name__ == "__main__":
    unittest.main()
