from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from quack_yapper.config import Config
from quack_yapper.desktop.voice_menu import (
    VoiceDiscoveryWorker,
    VoiceMenu,
    _highest_quality_per_language,
)


def _nested_labels(menu: VoiceMenu) -> dict[str, set[str]]:
    return {
        submenu.title(): {action.text() for action in submenu.actions()}
        for submenu in menu._submenus
    }


class VoiceMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_keeps_only_highest_available_quality_per_language(self) -> None:
        voices = _highest_quality_per_language(
            {
                "en_US-amy-low",
                "en_US-bryce-medium",
                "en_GB-cori-high",
                "de_DE-karlsson-low",
                "de_DE-thorsten-medium",
                "fr_FR-gilles-low",
            }
        )

        self.assertEqual(
            voices,
            ["de_DE-thorsten-medium", "en_GB-cori-high", "fr_FR-gilles-low"],
        )

    def test_lists_discovered_voices_and_selected_default(self) -> None:
        menu = VoiceMenu(Config(), lambda: False)

        menu._on_voices_loaded(["de_DE-test-medium", "en_US-bryce-medium"])

        self.assertEqual(
            _nested_labels(menu),
            {
                "English": {"Bryce (US, medium)"},
                "German": {"Test (DE, medium)"},
            },
        )

    def test_keeps_current_selection_visible_outside_filtered_tier(self) -> None:
        menu = VoiceMenu(Config(), lambda: False)

        menu._on_voices_loaded(["en_GB-cori-high"])

        self.assertEqual(
            _nested_labels(menu),
            {"English": {"Bryce (US, medium)", "Cori (GB, high)"}},
        )
        english = menu._submenus[0]
        checked = {action.text() for action in english.actions() if action.isChecked()}
        self.assertEqual(checked, {"Bryce (US, medium)"})

    @patch("quack_yapper.desktop.voice_menu.VoiceDiscoveryWorker")
    def test_shows_loading_until_catalog_is_available(self, discovery) -> None:
        menu = VoiceMenu(Config(), lambda: False)

        menu.begin_refresh()

        self.assertEqual([action.text() for action in menu.actions()], ["(loading...)"])
        discovery.return_value.start.assert_called_once_with()

    @patch("quack_yapper.desktop.voice_menu.save_tts_config")
    def test_persists_selected_voice(self, save_config) -> None:
        config = Config()
        menu = VoiceMenu(config, lambda: False)
        selected = []
        menu.voice_selected.connect(selected.append)

        menu._select("de_DE-test-medium")

        self.assertEqual(save_config.call_args.args[0].voice, "de_DE-test-medium")
        self.assertEqual(config.tts.voice, "de_DE-test-medium")
        self.assertEqual(selected, ["de_DE-test-medium"])

    @patch("quack_yapper.desktop.voice_menu.subprocess.run")
    def test_discovers_and_validates_piper_catalog(self, run) -> None:
        run.return_value = SimpleNamespace(
            stdout="en_US-bryce-medium\ninvalid voice name\nde_DE-thorsten-high\n"
        )
        worker = VoiceDiscoveryWorker()
        loaded = []
        worker.voices_loaded.connect(loaded.append)

        worker.run()

        self.assertEqual(loaded, [["de_DE-thorsten-high", "en_US-bryce-medium"]])


if __name__ == "__main__":
    unittest.main()
