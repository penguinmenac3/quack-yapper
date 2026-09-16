from __future__ import annotations

import unittest

from quack_yapper.config import Config
from quack_yapper.desktop.qt_call import CallPipelineWorker


class CallPipelineWorkerTests(unittest.TestCase):
    def test_queues_call_start_while_pocket_model_loads(self) -> None:
        worker = CallPipelineWorker(Config(), object(), object())

        worker.begin_call()

        self.assertTrue(worker.call_active())
        self.assertTrue(worker._begin_requested)

    def test_call_end_cancels_queued_start(self) -> None:
        worker = CallPipelineWorker(Config(), object(), object())
        worker.begin_call()

        worker.end_call()

        self.assertFalse(worker.call_active())
        self.assertFalse(worker._begin_requested)

    def test_uses_sensitive_continuation_detection_until_first_token(self) -> None:
        worker = CallPipelineWorker(Config(), object(), object())
        worker._calibration_active = False
        worker._state = "thinking"

        self.assertFalse(worker._is_interruption_active())
        worker._state = "speaking"
        self.assertTrue(worker._is_interruption_active())

    def test_tracks_recent_output_level_for_echo_detection(self) -> None:
        worker = CallPipelineWorker(Config(), object(), object())

        worker._on_speech_level(0.5)

        self.assertEqual(worker._get_output_level(), 0.5)


if __name__ == "__main__":
    unittest.main()
