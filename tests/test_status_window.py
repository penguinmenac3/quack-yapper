from __future__ import annotations

import os
import unittest
from datetime import datetime
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from quack_yapper.config import Config
from quack_yapper.desktop.status_window import StatusWindow, _is_dark_time


class AutomaticThemeTests(unittest.TestCase):
    def test_uses_light_during_day_and_dark_at_night(self) -> None:
        self.assertTrue(_is_dark_time(datetime(2026, 1, 1, 8, 59)))
        self.assertFalse(_is_dark_time(datetime(2026, 1, 1, 9, 0)))
        self.assertFalse(_is_dark_time(datetime(2026, 1, 1, 16, 59)))
        self.assertTrue(_is_dark_time(datetime(2026, 1, 1, 17, 0)))


class StatusWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._piper_patcher = patch(
            "quack_yapper.desktop.status_window.PiperPreloadWorker"
        )
        self.piper_preloader = self._piper_patcher.start()
        self.piper_preloader.return_value.isRunning.return_value = False
        self.addCleanup(self._piper_patcher.stop)

    @patch("quack_yapper.desktop.status_window.TranscriberPreloadWorker")
    @patch("quack_yapper.desktop.status_window.FasterWhisperStreamingTranscriber")
    def test_is_compact_and_does_not_take_focus(self, _transcriber, _preloader) -> None:
        config = Config()
        config.whisper.device = "cpu"
        window = StatusWindow(config)

        self.assertEqual(window.size().width(), 92)
        self.assertEqual(window.size().height(), 52)
        self.assertFalse(hasattr(window, "_status"))
        self.assertFalse(hasattr(window, "_transcript"))
        self.assertTrue(window.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
        self.assertTrue(window.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
        window.close()

    @patch("quack_yapper.desktop.status_window.DictationWorker")
    @patch("quack_yapper.desktop.status_window.TranscriberPreloadWorker")
    @patch("quack_yapper.desktop.status_window.FasterWhisperStreamingTranscriber")
    def test_waits_for_transcriber_preload_before_capture(
        self,
        _transcriber,
        preloader,
        dictation_worker,
    ) -> None:
        config = Config()
        config.whisper.device = "cpu"
        preloader.return_value.isRunning.return_value = True
        window = StatusWindow(config)

        window.toggle_dictation()

        self.assertEqual(window._pending_mode, "dictation")
        dictation_worker.assert_not_called()
        window.close()

    @patch("quack_yapper.desktop.status_window.CallPipelineWorker")
    @patch("quack_yapper.desktop.status_window.TranscriberPreloadWorker")
    @patch("quack_yapper.desktop.status_window.FasterWhisperStreamingTranscriber")
    def test_starts_voice_only_call_and_tracks_state(
        self,
        _transcriber,
        preloader,
        call_runtime,
    ) -> None:
        call_runtime.return_value.call_active.return_value = False
        config = Config()
        config.whisper.device = "cpu"
        preloader.return_value.isRunning.return_value = False
        window = StatusWindow(config)

        window.toggle_call()
        with patch.object(window, "_set_icon") as set_icon:
            window._on_call_state("thinking")
            window._on_call_state("speaking")
            window._on_call_state("listening")

        self.assertEqual(
            [item.args[0] for item in set_icon.call_args_list],
            ["fa5s.robot", "fa5s.robot", "fa5s.microphone"],
        )
        call_runtime.return_value.start.assert_called_once_with()
        call_runtime.return_value.begin_call.assert_called_once_with()
        window.close()

    @patch("quack_yapper.desktop.status_window.TranscriberPreloadWorker")
    @patch("quack_yapper.desktop.status_window.FasterWhisperStreamingTranscriber")
    def test_waveform_changes_between_speech_and_silence(self, _transcriber, _preloader) -> None:
        config = Config()
        config.whisper.device = "cpu"
        window = StatusWindow(config)

        window._on_level(0.5)
        active_color = window._waveform._bar.name()
        self.assertTrue(window._waveform._timer.isActive())
        window._on_speech_level(0.5)
        speech_color = window._waveform._bar.name()
        self.assertNotEqual(speech_color, active_color)
        window._show_silence()

        self.assertNotEqual(window._waveform._bar.name(), speech_color)
        self.assertEqual(window._waveform._samples[-1], 0.0)
        self.assertFalse(window._waveform._timer.isActive())
        window.close()

    @patch("quack_yapper.desktop.status_window.insert_text")
    @patch("quack_yapper.desktop.status_window.TranscriberPreloadWorker")
    @patch("quack_yapper.desktop.status_window.FasterWhisperStreamingTranscriber")
    def test_streams_dictation_to_cursor(self, _transcriber, _preloader, insert) -> None:
        config = Config()
        config.whisper.device = "cpu"
        window = StatusWindow(config)

        window._insert_dictation_text("hello ")
        window._insert_dictation_text("world")
        window._on_completed("hello world")

        self.assertEqual([item.args[0] for item in insert.call_args_list], ["hello ", "world"])
        window.close()


if __name__ == "__main__":
    unittest.main()
