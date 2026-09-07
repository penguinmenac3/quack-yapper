from __future__ import annotations

import unittest
from unittest.mock import patch

from quack_yapper.composition import SetupRequiredError, configured_dictation
from quack_yapper.config import Config
from quack_yapper.streaming_transcribe import FasterWhisperSettings


class ConfiguredDictationTests(unittest.TestCase):
    def test_requires_setup_device(self) -> None:
        with self.assertRaisesRegex(SetupRequiredError, "quack-yapper setup"):
            configured_dictation(Config())

    @patch("quack_yapper.composition.device_name_to_index", return_value=None)
    def test_requires_available_configured_microphone(self, _resolve) -> None:
        config = Config()
        config.whisper.device = "cpu"
        config.audio.input_device = "Missing"

        with self.assertRaisesRegex(SetupRequiredError, "microphone is unavailable"):
            configured_dictation(config)

    @patch("quack_yapper.composition.DictationController")
    @patch("quack_yapper.composition.FasterWhisperStreamingTranscriber")
    @patch("quack_yapper.composition.SoundDeviceAudioSource")
    @patch("quack_yapper.composition.device_name_to_index", return_value=7)
    def test_composes_configured_implementations(self, _resolve, source_type, transcriber_type, controller_type) -> None:
        config = Config()
        config.audio.input_device = "Headset"
        config.whisper.model = "small"
        config.whisper.device = "cuda"

        controller = configured_dictation(config)

        source_type.assert_called_once_with(device=7, level_callback=None)
        transcriber_type.assert_called_once_with(FasterWhisperSettings(model="small", device="cuda"))
        controller_type.assert_called_once_with(source_type.return_value, transcriber_type.return_value)
        self.assertIs(controller, controller_type.return_value)


if __name__ == "__main__":
    unittest.main()
