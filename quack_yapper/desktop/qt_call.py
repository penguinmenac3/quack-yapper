from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from threading import Lock

from PySide6.QtCore import QThread, Signal

from quack_yapper.agents.quack_norris import QuackNorrisConversationAgent
from quack_yapper.call import AssistantText, AssistantTurnEnd, CallController, UserText, UserTurnEnd
from quack_yapper.composition import configured_call
from quack_yapper.config import Config
from quack_yapper.conversation import ConversationStore
from quack_yapper.interfaces import ConversationAgent
from quack_yapper.speech.transcriber import FasterWhisperStreamingTranscriber

logger = logging.getLogger(__name__)


class CallWorker(QThread):
    state_changed = Signal(str)
    user_text_received = Signal(str)
    assistant_text_received = Signal(str)
    level_received = Signal(float)
    call_completed = Signal()
    call_failed = Signal(str)

    def __init__(
        self,
        config: Config,
        transcriber: FasterWhisperStreamingTranscriber,
        conversation: ConversationStore,
        agent_factory: Callable[[str | None], ConversationAgent] = QuackNorrisConversationAgent.from_global_config,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._transcriber = transcriber
        self._conversation = conversation
        self._agent_factory = agent_factory
        self._loop: asyncio.AbstractEventLoop | None = None
        self._controller: CallController | None = None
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
            loop.run_until_complete(self._run_call())
        except Exception:
            logger.exception("Voice call failed")
            self.call_failed.emit("Call failed. Check the Quack Norris model configuration.")
        finally:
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
        controller = configured_call(
            self._config,
            self._transcriber,
            self._agent_factory(self._config.agent.model or None),
            self._conversation,
            level_callback=self.level_received.emit,
        )
        with self._lock:
            self._controller = controller
        self.state_changed.emit("listening")
        async for event in controller.run():
            if isinstance(event, UserText):
                self.user_text_received.emit(event.text)
            elif isinstance(event, UserTurnEnd):
                self.state_changed.emit("thinking")
            elif isinstance(event, AssistantText):
                self.state_changed.emit("responding")
                self.assistant_text_received.emit(event.text)
            elif isinstance(event, AssistantTurnEnd):
                self.state_changed.emit("listening")
        self.call_completed.emit()
