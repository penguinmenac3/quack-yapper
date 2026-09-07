from __future__ import annotations

import asyncio
import logging
from threading import Lock

from PySide6.QtCore import QThread, Signal

from quack_yapper.composition import configured_dictation
from quack_yapper.config import Config
from quack_yapper.dictation import DictationController
from quack_yapper.streaming_transcribe import FasterWhisperStreamingTranscriber

logger = logging.getLogger(__name__)


class DictationWorker(QThread):
    text_received = Signal(str)
    level_received = Signal(float)
    dictation_completed = Signal(str)
    dictation_failed = Signal(str)

    def __init__(
        self,
        config: Config,
        transcriber: FasterWhisperStreamingTranscriber,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._transcriber = transcriber
        self._loop: asyncio.AbstractEventLoop | None = None
        self._controller: DictationController | None = None
        self._stop_requested = False
        self._lock = Lock()

    def request_stop(self) -> None:
        with self._lock:
            self._stop_requested = True
            loop = self._loop
            controller = self._controller
        if loop is not None and controller is not None and loop.is_running():
            asyncio.run_coroutine_threadsafe(controller.stop(), loop)

    def run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        with self._lock:
            self._loop = loop
        try:
            loop.run_until_complete(self._run_dictation())
        except Exception:
            logger.exception("Streaming dictation failed")
            self.dictation_failed.emit("Dictation failed. Run setup again if audio or model settings changed.")
        finally:
            loop.run_until_complete(loop.shutdown_asyncgens())
            with self._lock:
                self._controller = None
                self._loop = None
            loop.close()

    async def _run_dictation(self) -> None:
        controller = configured_dictation(
            self._config,
            transcriber=self._transcriber,
            level_callback=self.level_received.emit,
        )
        with self._lock:
            self._controller = controller
            stop_requested = self._stop_requested
        if stop_requested:
            self.dictation_completed.emit("")
            return
        async for text in controller.run():
            self.text_received.emit(text)
        self.dictation_completed.emit(controller.transcript)


class TranscriberPreloadWorker(QThread):
    def __init__(self, transcriber: FasterWhisperStreamingTranscriber, parent=None) -> None:
        super().__init__(parent)
        self._transcriber = transcriber

    def run(self) -> None:
        try:
            asyncio.run(self._transcriber.preload())
        except Exception:
            logger.exception("Streaming transcription preload failed")
