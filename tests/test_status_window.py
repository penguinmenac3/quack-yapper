from __future__ import annotations

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from quack_yapper.config import Config
from quack_yapper.desktop.status_window import StatusWindow


class StatusWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    @patch("quack_yapper.desktop.status_window.TranscriberPreloadWorker")
    @patch("quack_yapper.desktop.status_window.FasterWhisperStreamingTranscriber")
    def test_does_not_take_focus_from_insertion_target(self, _transcriber, _preloader) -> None:
        config = Config()
        config.whisper.device = "cpu"
        window = StatusWindow(config)

        self.assertTrue(window.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
        self.assertTrue(window.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
        window.close()

    @patch("quack_yapper.desktop.status_window.TranscriberPreloadWorker")
    @patch("quack_yapper.desktop.status_window.FasterWhisperStreamingTranscriber")
    def test_displays_streamed_text_in_expandable_body(self, _transcriber, _preloader) -> None:
        config = Config()
        config.whisper.device = "cpu"
        window = StatusWindow(config)

        window._append_text("hello ")
        window._append_text("world")

        self.assertEqual(window._transcript.toPlainText(), "hello world")
        self.assertFalse(window._transcript.isHidden())
        window.close()

    @patch("quack_yapper.desktop.status_window.TranscriberPreloadWorker")
    @patch("quack_yapper.desktop.status_window.FasterWhisperStreamingTranscriber")
    def test_grows_for_long_visually_wrapped_transcript(self, _transcriber, _preloader) -> None:
        config = Config()
        config.whisper.device = "cpu"
        window = StatusWindow(config)

        window._append_text("This is a long wrapped sentence " * 80)

        self.assertGreater(window._transcript.height(), 70)
        self.assertLessEqual(window._transcript.height(), 420)
        window.close()

    @patch("quack_yapper.desktop.status_window.DictationWorker")
    @patch("quack_yapper.desktop.status_window.TranscriberPreloadWorker")
    @patch("quack_yapper.desktop.status_window.FasterWhisperStreamingTranscriber")
    def test_waits_for_preload_before_starting_capture(self, _transcriber, preloader, dictation_worker) -> None:
        config = Config()
        config.whisper.device = "cpu"
        preloader.return_value.isRunning.return_value = True
        window = StatusWindow(config)

        window.toggle_dictation()

        self.assertEqual(window._pending_mode, "dictation")
        self.assertEqual(window._status.text(), "Preparing")
        dictation_worker.assert_not_called()
        window.close()

    @patch("quack_yapper.desktop.status_window.CallWorker")
    @patch("quack_yapper.desktop.status_window.TranscriberPreloadWorker")
    @patch("quack_yapper.desktop.status_window.FasterWhisperStreamingTranscriber")
    def test_starts_call_and_switches_between_user_and_assistant_text(
        self,
        _transcriber,
        preloader,
        call_worker,
    ) -> None:
        config = Config()
        config.whisper.device = "cpu"
        preloader.return_value.isRunning.return_value = False
        window = StatusWindow(config)

        window.toggle_call()
        window._append_user_text("hello")
        self.assertEqual(window._transcript.toPlainText(), "hello")
        window._on_call_state("thinking")
        self.assertTrue(window._transcript.isHidden())
        window._append_assistant_text("hi there")
        window._on_call_state("listening")

        self.assertEqual(window._transcript.toPlainText(), "hi there")
        self.assertFalse(window._transcript.isHidden())
        window._append_user_text("next turn")
        self.assertEqual(window._transcript.toPlainText(), "next turn")
        call_worker.return_value.start.assert_called_once_with()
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
        window._show_silence()

        self.assertNotEqual(window._waveform._bar.name(), active_color)
        self.assertEqual(window._waveform._samples[-1], 0.0)
        self.assertFalse(window._waveform._timer.isActive())
        window.close()

    @patch("quack_yapper.desktop.status_window.insert_text")
    @patch("quack_yapper.desktop.status_window.TranscriberPreloadWorker")
    @patch("quack_yapper.desktop.status_window.FasterWhisperStreamingTranscriber")
    def test_streams_dictation_to_cursor_without_repeating_final_text(
        self,
        _transcriber,
        _preloader,
        insert,
    ) -> None:
        config = Config()
        config.whisper.device = "cpu"
        window = StatusWindow(config)

        window._insert_dictation_text("hello ")
        window._insert_dictation_text("world")
        window._on_completed("hello world")

        self.assertEqual([item.args[0] for item in insert.call_args_list], ["hello ", "world"])
        self.assertTrue(window._transcript.isHidden())
        window.close()


if __name__ == "__main__":
    unittest.main()
