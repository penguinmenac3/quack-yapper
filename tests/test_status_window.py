from __future__ import annotations

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from quack_yapper.config import Config
from quack_yapper.overlay.status_window import StatusWindow


class StatusWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    @patch("quack_yapper.overlay.status_window.TranscriberPreloadWorker")
    @patch("quack_yapper.overlay.status_window.FasterWhisperStreamingTranscriber")
    def test_displays_streamed_text_in_expandable_body(self, _transcriber, _preloader) -> None:
        config = Config()
        config.whisper.device = "cpu"
        window = StatusWindow(config)

        window._append_text("hello ")
        window._append_text("world")

        self.assertEqual(window._transcript.toPlainText(), "hello world")
        self.assertFalse(window._transcript.isHidden())
        window.close()

    @patch("quack_yapper.overlay.status_window.TranscriberPreloadWorker")
    @patch("quack_yapper.overlay.status_window.FasterWhisperStreamingTranscriber")
    def test_grows_for_long_visually_wrapped_transcript(self, _transcriber, _preloader) -> None:
        config = Config()
        config.whisper.device = "cpu"
        window = StatusWindow(config)

        window._append_text("This is a long wrapped sentence " * 80)

        self.assertGreater(window._transcript.height(), 70)
        self.assertLessEqual(window._transcript.height(), 420)
        window.close()

    @patch("quack_yapper.overlay.status_window.DictationWorker")
    @patch("quack_yapper.overlay.status_window.TranscriberPreloadWorker")
    @patch("quack_yapper.overlay.status_window.FasterWhisperStreamingTranscriber")
    def test_waits_for_preload_before_starting_capture(self, _transcriber, preloader, dictation_worker) -> None:
        config = Config()
        config.whisper.device = "cpu"
        preloader.return_value.isRunning.return_value = True
        window = StatusWindow(config)

        window.toggle_dictation()

        self.assertTrue(window._start_pending)
        self.assertEqual(window._status.text(), "Preparing")
        dictation_worker.assert_not_called()
        window.close()

    @patch("quack_yapper.overlay.status_window.TranscriberPreloadWorker")
    @patch("quack_yapper.overlay.status_window.FasterWhisperStreamingTranscriber")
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

    @patch("quack_yapper.overlay.status_window.insert_text")
    @patch("quack_yapper.overlay.status_window.TranscriberPreloadWorker")
    @patch("quack_yapper.overlay.status_window.FasterWhisperStreamingTranscriber")
    def test_inserts_completed_transcript(self, _transcriber, _preloader, insert) -> None:
        config = Config()
        config.whisper.device = "cpu"
        window = StatusWindow(config)

        window._on_completed("hello world")

        insert.assert_called_once_with("hello world", window)
        window.close()


if __name__ == "__main__":
    unittest.main()
