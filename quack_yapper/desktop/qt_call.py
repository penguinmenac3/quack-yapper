from __future__ import annotations

import asyncio
import logging
from threading import Event, Lock
from time import monotonic

from PySide6.QtCore import QThread, Signal

from quack_yapper.agents.quack_norris import QuackNorrisConversationAgent
from quack_yapper.call_pipeline import CallPipeline, DEFAULT_GREETING
from quack_yapper.composition import configured_continuous_turn_source
from quack_yapper.config import Config
from quack_yapper.conversation import ConversationStore
from quack_yapper.speech.cues import ThinkingSound
from quack_yapper.speech.player import SoundDeviceAudioPlayer
from quack_yapper.speech.pocket import PocketSpeechSynthesizer, PocketTTSError, PocketTTSSettings
from quack_yapper.speech.transcriber import FasterWhisperStreamingTranscriber
from quack_yapper.worker_manager import WorkerManager, make_worker_tools

logger = logging.getLogger(__name__)


class CallPipelineWorker(QThread):
    state_changed = Signal(str)
    level_received = Signal(float)
    speech_level_received = Signal(float)
    call_failed = Signal(str)

    def __init__(
        self,
        config: Config,
        transcriber: FasterWhisperStreamingTranscriber,
        conversation: ConversationStore,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._transcriber = transcriber
        self._conversation = conversation
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pipeline: CallPipeline | None = None
        self._ready = Event()
        self._lock = Lock()
        self._active = False
        self._begin_requested = False
        self._state = "idle"
        self._calibration_active = False
        self._output_level = 0.0
        self._output_level_expires = 0.0

    def run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        synthesizer = PocketSpeechSynthesizer(
            PocketTTSSettings(voice=self._config.tts.voice)
        )
        try:
            loop.run_until_complete(synthesizer.preload())
        except PocketTTSError as exc:
            with self._lock:
                self._active = False
            self.call_failed.emit(str(exc))
            self._ready.set()
            loop.close()
            return
        player = SoundDeviceAudioPlayer(level_callback=self._on_speech_level)
        thinking = ThinkingSound(
            SoundDeviceAudioPlayer(level_callback=self._on_cue_level)
        )
        speech_barrier = asyncio.Event()
        speech_barrier.set()
        manager = WorkerManager(self._config.workers, speech_barrier=speech_barrier)
        turns = configured_continuous_turn_source(
            self._config,
            self._transcriber,
            self.level_received.emit,
            self._get_output_level,
            self._is_interruption_active,
            self._is_calibration_active,
        )

        def on_state(state: str) -> None:
            with self._lock:
                self._state = state
                if state == "listening":
                    self._calibration_active = False
            loop.create_task(thinking.start() if state == "thinking" else thinking.stop())
            self.state_changed.emit(state)

        self._pipeline = CallPipeline(
            turns,
            lambda: QuackNorrisConversationAgent.from_global_config(
                self._config.agent.model or None,
                tools_provider=lambda: make_worker_tools(manager),
            ),
            synthesizer,
            player,
            self._conversation,
            DEFAULT_GREETING,
            on_state,
            speech_barrier,
        )
        self._ready.set()
        with self._lock:
            begin_requested = self._begin_requested
            self._begin_requested = False
        if begin_requested:
            loop.create_task(self._pipeline.start_call())
        try:
            loop.run_forever()
        except Exception:
            logger.exception("Call pipeline failed")
            self.call_failed.emit("Call pipeline failed")
        finally:
            loop.run_until_complete(thinking.stop())
            loop.run_until_complete(manager.close())
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()
            self._loop = None
            self._pipeline = None

    def begin_call(self) -> None:
        with self._lock:
            self._active = True
            self._calibration_active = True
            if not self._ready.is_set():
                self._begin_requested = True
                return
        self._submit("start_call")

    def end_call(self) -> None:
        with self._lock:
            self._active = False
            self._begin_requested = False
            if not self._ready.is_set():
                return
        self._submit("end_call")

    def call_active(self) -> bool:
        with self._lock:
            return self._active

    def shutdown_runtime(self) -> None:
        if not self.isRunning():
            return
        self._ready.wait(5)
        loop, pipeline = self._loop, self._pipeline
        if loop is not None and pipeline is not None:
            future = asyncio.run_coroutine_threadsafe(pipeline.shutdown(), loop)
            try:
                future.result(timeout=10)
            except Exception:
                logger.warning("Call pipeline shutdown did not complete cleanly")
            finally:
                loop.call_soon_threadsafe(loop.stop)
        self.wait()

    def _submit(self, method: str) -> None:
        loop, pipeline = self._loop, self._pipeline
        if loop is None or pipeline is None:
            self.call_failed.emit("Call pipeline is unavailable")
            return
        asyncio.run_coroutine_threadsafe(getattr(pipeline, method)(), loop)

    def _on_cue_level(self, level: float) -> None:
        self._record_output_level(level)

    def _on_speech_level(self, level: float) -> None:
        self._record_output_level(level)
        self.speech_level_received.emit(level)

    def _record_output_level(self, level: float) -> None:
        with self._lock:
            if level > 0:
                self._output_level = level
                self._output_level_expires = monotonic() + 0.35

    def _get_output_level(self) -> float:
        with self._lock:
            if monotonic() >= self._output_level_expires:
                self._output_level = 0.0
            return self._output_level

    def _is_interruption_active(self) -> bool:
        with self._lock:
            return self._state == "speaking" and not self._calibration_active

    def _is_calibration_active(self) -> bool:
        with self._lock:
            return self._calibration_active
