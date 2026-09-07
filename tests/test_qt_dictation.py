from __future__ import annotations

import unittest
from unittest.mock import patch

from quack_yapper.config import Config
from quack_yapper.desktop.qt_dictation import DictationWorker


class _Controller:
    transcript = "hello world"

    async def run(self):
        yield "hello "
        yield "world"

    async def stop(self) -> None:
        pass


class DictationWorkerTests(unittest.IsolatedAsyncioTestCase):
    @patch("quack_yapper.desktop.qt_dictation.configured_dictation", return_value=_Controller())
    async def test_bridges_async_text_to_qt_signals(self, compose) -> None:
        transcriber = object()
        worker = DictationWorker(Config(), transcriber)
        text: list[str] = []
        completed: list[str] = []
        worker.text_received.connect(text.append)
        worker.dictation_completed.connect(completed.append)

        await worker._run_dictation()

        self.assertEqual(text, ["hello ", "world"])
        self.assertEqual(completed, ["hello world"])
        self.assertIs(compose.call_args.kwargs["transcriber"], transcriber)

    @patch("quack_yapper.desktop.qt_dictation.configured_dictation", return_value=_Controller())
    async def test_honors_stop_requested_before_start(self, _compose) -> None:
        worker = DictationWorker(Config(), object())
        completed: list[str] = []
        worker.dictation_completed.connect(completed.append)
        worker.request_stop()

        await worker._run_dictation()

        self.assertEqual(completed, [""])


if __name__ == "__main__":
    unittest.main()
