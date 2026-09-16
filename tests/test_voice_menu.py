from __future__ import annotations

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from quack_yapper.config import Config
from quack_yapper.desktop.voice_menu import VoiceMenu


class VoiceMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_lists_builtin_english_voices_and_selected_default(self) -> None:
        menu = VoiceMenu(Config(), lambda: False)

        menu._render()

        self.assertEqual(menu._submenu.title(), "English")
        labels = {action.text() for action in menu._submenu.actions()}
        self.assertIn("Alba", labels)
        self.assertIn("Michael", labels)
        self.assertNotIn("Cosette", labels)
        checked = {action.text() for action in menu._submenu.actions() if action.isChecked()}
        self.assertEqual(checked, {"Michael"})

    def test_disables_switching_while_busy(self) -> None:
        menu = VoiceMenu(Config(), lambda: True)

        menu._render()

        self.assertFalse(menu._submenu.isEnabled())

    @patch("quack_yapper.desktop.voice_menu.save_tts_config")
    def test_persists_selected_voice(self, save_config) -> None:
        config = Config()
        menu = VoiceMenu(config, lambda: False)
        selected = []
        menu.voice_selected.connect(selected.append)

        menu._select("george")

        self.assertEqual(save_config.call_args.args[0].voice, "george")
        self.assertEqual(config.tts.voice, "george")
        self.assertEqual(selected, ["george"])


if __name__ == "__main__":
    unittest.main()
