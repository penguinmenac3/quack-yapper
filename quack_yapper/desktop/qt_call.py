from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from threading import Event, Lock
from time import monotonic

from PySide6.QtCore import QThread, Signal

from quack_yapper.agents.quack_norris import QuackNorrisConversationAgent
from quack_yapper.call import AssistantText, AssistantTurnEnd, CallController, UserTurnEnd
from quack_yapper.call_pipeline import CallPipeline, DEFAULT_GREETING
from quack_yapper.composition import configured_call, configured_turn_source
from quack_yapper.config import Config
from quack_yapper.conversation import ConversationStore
from quack_yapper.interfaces import ConversationAgent
from quack_yapper.speech.cues import ThinkingSound
from quack_yapper.speech.output import SpeechOutput
from quack_yapper.speech.piper import PiperError, PiperServer, PiperSettings, PiperSpeechSynthesizer
from quack_yapper.speech.player import SoundDeviceAudioPlayer
from quack_yapper.speech.transcriber import FasterWhisperStreamingTranscriber

logger = logging.getLogger(__name__)


def _thinking_sound(level_callback: Callable[[float], None]) -> ThinkingSound:
    return ThinkingSound(SoundDeviceAudioPlayer(level_callback=level_callback))


def _piper_speech_output(
    voice: str,
    server: PiperServer | None = None,
    level_callback: Callable[[float], None] | None = None,
) -> SpeechOutput:
    return SpeechOutput(
        PiperSpeechSynthesizer(PiperSettings(voice), server=server),
        SoundDeviceAudioPlayer(level_callback=level_callback),
    )


class PiperPreloadWorker(QThread):
    preload_failed = Signal(str)

    def __init__(
        self,
        server: PiperServer,
        previous_servers: tuple[PiperServer, ...] = (),
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._server = server
        self._previous_servers = previous_servers
        self.succeeded = False

    def run(self) -> None:
        async def prepare() -> None:
            await self._server.start()
            await asyncio.gather(*(server.stop() for server in self._previous_servers))

        try:
            asyncio.run(prepare())
            self.succeeded = True
        except PiperError as exc:
            self.preload_failed.emit(str(exc))
        except Exception:
            logger.warning("Piper preload failed")
            self.preload_failed.emit("Piper voice preload failed")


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
        server: PiperServer,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._transcriber = transcriber
        self._conversation = conversation
        self._server = server
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pipeline: CallPipeline | None = None
        self._ready = Event()
        self._lock = Lock()
        self._active = False
        self._state = "idle"
        self._calibration_active = False
        self._output_level = 0.0
        self._output_level_expires = 0.0

    def run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        synthesizer = PiperSpeechSynthesizer(
            PiperSettings(self._config.tts.voice),
            server=self._server,
        )
        player = SoundDeviceAudioPlayer(level_callback=self._on_speech_level)
        thinking = _thinking_sound(self._on_cue_level)
        turns = configured_turn_source(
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
            if state == "thinking":
                loop.create_task(thinking.start())
            else:
                loop.create_task(thinking.stop())
            self.state_changed.emit(state)

        self._pipeline = CallPipeline(
            turns,
            lambda: self._agent_factory(),
            synthesizer,
            player,
            self._conversation,
            DEFAULT_GREETING,
            on_state,
        )
        self._ready.set()
        try:
            loop.run_forever()
        except Exception:
            logger.exception("Call pipeline failed")
            self.call_failed.emit("Call pipeline failed")
        finally:
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()
            self._loop = None
            self._pipeline = None

    def _agent_factory(self) -> ConversationAgent:
        return QuackNorrisConversationAgent.from_global_config(
            self._config.agent.model or None
        )

    def begin_call(self) -> None:
        with self._lock:
            self._active = True
            self._calibration_active = True
        self._submit("start_call")

    def end_call(self) -> None:
        with self._lock:
            self._active = False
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
        self._ready.wait(5)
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
            return self._state in {"thinking", "speaking"} and not self._calibration_active

    def _is_calibration_active(self) -> bool:
        with self._lock:
            return self._calibration_active


class CallWorker(QThread):
    state_changed = Signal(str)
    level_received = Signal(float)
    speech_level_received = Signal(float)
    call_completed = Signal()
    call_failed = Signal(str)

    def __init__(
        self,
        config: Config,
        transcriber: FasterWhisperStreamingTranscriber,
        conversation: ConversationStore,
        agent_factory: Callable[[str | None], ConversationAgent] = QuackNorrisConversationAgent.from_global_config,
        speech_factory: Callable[[str, Callable[[float], None]], SpeechOutput] = _piper_speech_output,
        thinking_sound_factory: Callable[[Callable[[float], None]], ThinkingSound] = _thinking_sound,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._transcriber = transcriber
        self._conversation = conversation
        self._agent_factory = agent_factory
        self._speech_factory = speech_factory
        self._loop: asyncio.AbstractEventLoop | None = None
        self._controller: CallController | None = None
        self._speech: SpeechOutput | None = None
        self._barge_in_task: asyncio.Task[None] | None = None
        self._barge_in_triggered = False
        self._output_level = 0.0
        self._output_level_expires = 0.0
        self._interruption_active = False
        self._calibration_active = True
        self._stop_requested = False
        self._lock = Lock()
        self._thinking_sound = thinking_sound_factory(self._on_cue_level)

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

    def _is_calibration_active(self) -> bool:
        with self._lock:
            return self._calibration_active

    def _is_interruption_active(self) -> bool:
        with self._lock:
            return self._interruption_active

    def _set_interruption_active(self, active: bool) -> None:
        with self._lock:
            self._interruption_active = active

    def request_stop(self) -> None:
        with self._lock:
            self._stop_requested = True
            loop = self._loop
            controller = self._controller
        if loop is not None and controller is not None and loop.is_running():
            asyncio.run_coroutine_threadsafe(self._stop_call(), loop)

    async def _stop_call(self) -> None:
        self._set_interruption_active(False)
        await self._cancel_barge_in_task(force=True)
        try:
            await self._thinking_sound.stop()
            if self._speech is not None:
                await self._speech.stop()
        finally:
            if self._controller is not None:
                await self._controller.stop()

    async def _handle_barge_in(self, controller: CallController) -> None:
        await controller.wait_for_barge_in()
        self._barge_in_triggered = True
        await controller.interrupt()
        await self._thinking_sound.stop()
        if self._speech is not None:
            await self._speech.interrupt()

    async def _cancel_barge_in_task(self, force: bool = False) -> None:
        task = self._barge_in_task
        triggered = self._barge_in_triggered
        self._barge_in_task = None
        self._barge_in_triggered = False
        if task is not None and not task.done() and (force or not triggered):
            task.cancel()
        if task is not None:
            result = (await asyncio.gather(task, return_exceptions=True))[0]
            if triggered and not force and isinstance(result, Exception):
                raise result

    def run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        with self._lock:
            self._loop = loop
        try:
            loop.run_until_complete(self._run_call())
        except PiperError as exc:
            logger.warning("Piper TTS failed")
            self.call_failed.emit(str(exc))
        except Exception:
            logger.exception("Voice call failed")
            self.call_failed.emit("Call failed. Check the Quack Norris model configuration.")
        finally:
            loop.run_until_complete(self._cancel_barge_in_task(force=True))
            loop.run_until_complete(self._thinking_sound.stop())
            if self._speech is not None:
                try:
                    loop.run_until_complete(self._speech.close())
                except Exception:
                    logger.warning("Closing speech output failed")
                self._speech = None
            loop.run_until_complete(loop.shutdown_asyncgens())
            with self._lock:
                self._controller = None
                self._loop = None
            loop.close()

    async def _run_call(self) -> None:
        with self._lock:
            if self._stop_requested:
                self.call_completed.emit()
                return
        self._speech = self._speech_factory(
            self._config.tts.voice,
            self._on_speech_level,
        )
        await self._speech.preload()
        controller = configured_call(
            self._config,
            self._transcriber,
            self._agent_factory(self._config.agent.model or None),
            self._conversation,
            level_callback=self.level_received.emit,
            output_level_provider=self._get_output_level,
            interruption_active_provider=self._is_interruption_active,
            calibration_active_provider=self._is_calibration_active,
        )
        with self._lock:
            self._controller = controller
        self.state_changed.emit("listening")
        async for event in controller.run():
            if isinstance(event, UserTurnEnd):
                self._set_interruption_active(True)
                self.state_changed.emit("thinking")
                await self._thinking_sound.start()
                self._barge_in_triggered = False
                self._barge_in_task = asyncio.create_task(self._handle_barge_in(controller))
            elif isinstance(event, AssistantText):
                await self._thinking_sound.stop()
                self.state_changed.emit("speaking")
                await self._speech.append(event.text)
            elif isinstance(event, AssistantTurnEnd):
                await self._thinking_sound.stop()
                await self._speech.finish_response()
                await self._cancel_barge_in_task()
                with self._lock:
                    self._calibration_active = False
                self._set_interruption_active(False)
                self.state_changed.emit("listening")
        self.call_completed.emit()
