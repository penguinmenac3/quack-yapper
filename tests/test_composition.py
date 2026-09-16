from __future__ import annotations

import unittest
from unittest.mock import patch

from quack_yapper.composition import SetupRequiredError, configured_call, configured_dictation
from quack_yapper.config import Config
from quack_yapper.speech.transcriber import FasterWhisperSettings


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

    @patch("quack_yapper.composition.CallController")
    @patch("quack_yapper.composition.EndpointedUserTurnSource")
    @patch("quack_yapper.composition.SoundDeviceAudioSource")
    @patch("quack_yapper.composition.device_name_to_index", return_value=7)
    def test_composes_configured_call(self, _resolve, source_type, turns_type, controller_type) -> None:
        config = Config()
        config.audio.input_device = "Headset"
        config.whisper.device = "cuda"
        transcriber = object()
        agent = object()
        conversation = object()
        levels = []
        output_level = lambda: 0.5
        interruption_active = lambda: True
        calibration_active = lambda: False

        controller = configured_call(
            config,
            transcriber,
            agent,
            conversation,
            levels.append,
            output_level,
            interruption_active,
            calibration_active,
        )

        source_factory = turns_type.call_args.args[0]
        callback = lambda level: None
        self.assertIs(source_factory(callback), source_type.return_value)
        source_type.assert_called_once_with(device=7, level_callback=callback)
        turns_type.assert_called_once_with(
            source_factory,
            transcriber,
            silence_seconds=0.45,
            level_callback=levels.append,
            output_level_provider=output_level,
            interruption_active_provider=interruption_active,
            calibration_active_provider=calibration_active,
        )
        controller_type.assert_called_once_with(turns_type.return_value, agent, conversation)
        self.assertIs(controller, controller_type.return_value)


if __name__ == "__main__":
    unittest.main()
