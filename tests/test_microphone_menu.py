from __future__ import annotations

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from quack_yapper.config import Config
from quack_yapper.desktop.microphone_menu import MicrophoneMenu


class MicrophoneMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    @patch("quack_yapper.desktop.microphone_menu.list_input_devices")
    def test_lists_devices_and_marks_current_selection(self, list_devices) -> None:
        list_devices.return_value = [(2, "Webcam"), (7, "Headset")]
        config = Config()
        config.audio.input_device = "Headset"
        menu = MicrophoneMenu(config, lambda: False)

        menu.refresh()

        actions = {action.text(): action for action in menu.actions() if action.isCheckable()}
        self.assertEqual(set(actions), {"System default", "Webcam", "Headset"})
        self.assertTrue(actions["Headset"].isChecked())
        self.assertTrue(all(action.isEnabled() for action in actions.values()))

    @patch("quack_yapper.desktop.microphone_menu.list_input_devices")
    def test_disables_switching_while_busy(self, list_devices) -> None:
        list_devices.return_value = [(2, "Webcam")]
        menu = MicrophoneMenu(Config(), lambda: True)

        menu.refresh()

        self.assertTrue(all(not action.isEnabled() for action in menu.actions() if action.isCheckable()))

    @patch("quack_yapper.desktop.microphone_menu.save_speech_config")
    def test_persists_selection_before_updating_live_config(self, save_config) -> None:
        config = Config()
        config.whisper.device = "cpu"
        menu = MicrophoneMenu(config, lambda: False)

        menu._select("Headset")

        saved_audio, saved_whisper = save_config.call_args.args
        self.assertEqual(saved_audio.input_device, "Headset")
        self.assertIs(saved_whisper, config.whisper)
        self.assertEqual(config.audio.input_device, "Headset")

    @patch("quack_yapper.desktop.microphone_menu.save_speech_config", side_effect=PermissionError)
    def test_reports_save_failure_without_changing_live_config(self, _save_config) -> None:
        config = Config()
        menu = MicrophoneMenu(config, lambda: False)
        failures: list[str] = []
        menu.selection_failed.connect(failures.append)

        with self.assertLogs("quack_yapper.desktop.microphone_menu", level="WARNING"):
            menu._select("Headset")

        self.assertEqual(config.audio.input_device, "")
        self.assertEqual(len(failures), 1)


if __name__ == "__main__":
    unittest.main()
