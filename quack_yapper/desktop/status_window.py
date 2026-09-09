from __future__ import annotations

import asyncio
import logging

import qtawesome as qta
from PySide6.QtCore import QPoint, QTimer, Signal, Qt
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from quack_yapper.config import Config
from quack_yapper.conversation import ConversationStore
from quack_yapper.desktop.insert import insert_text
from quack_yapper.desktop.qt_call import CallWorker, PiperPreloadWorker, _piper_speech_output
from quack_yapper.desktop.qt_dictation import DictationWorker, TranscriberPreloadWorker
from quack_yapper.desktop.waveform import WaveformWidget
from quack_yapper.speech.piper import PiperServer, PiperSettings
from quack_yapper.speech.transcriber import FasterWhisperSettings, FasterWhisperStreamingTranscriber

_SPEECH_LEVEL = 0.03
_SILENCE_DELAY_MS = 400

logger = logging.getLogger(__name__)


class StatusWindow(QWidget):
    status_changed = Signal(str)

    def __init__(self, config: Config, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._worker: DictationWorker | None = None
        self._call_worker: CallWorker | None = None
        self._conversation = ConversationStore()
        self._piper_servers: dict[str, PiperServer] = {}
        self._piper_preloaders: dict[str, PiperPreloadWorker] = {}
        self._drag_pos: QPoint | None = None
        self._pending_mode: str | None = None
        self._dictation_insert_failed = False
        self._transcriber: FasterWhisperStreamingTranscriber | None = None
        if config.whisper.device in {"cpu", "cuda"}:
            self._transcriber = FasterWhisperStreamingTranscriber(
                FasterWhisperSettings(model=config.whisper.model, device=config.whisper.device)
            )
        self._build_ui()
        self._apply_window_flags()
        self._silence_timer = QTimer(self)
        self._silence_timer.setSingleShot(True)
        self._silence_timer.setInterval(_SILENCE_DELAY_MS)
        self._silence_timer.timeout.connect(self._show_silence)
        self._preloader: TranscriberPreloadWorker | None = None
        if self._transcriber is not None:
            self._preloader = TranscriberPreloadWorker(self._transcriber, self)
            self._preloader.finished.connect(self._on_preload_finished)
            self._preloader.start()
        self.preload_voice(config.tts.voice)

    def _build_ui(self) -> None:
        dark = self._config.ui.theme == "dark"
        background = "#30343b" if dark else "#eff1f5"
        border = "#5b616b" if dark else "#acb0be"
        text = "#f2f4f8" if dark else "#303446"
        muted = "#b4bbc6" if dark else "#6c6f85"
        accent = "#9ccfd8" if dark else "#1e66f5"
        self._wave_background = background
        self._wave_active_color = accent
        self._wave_silent_color = muted

        self.setFixedSize(360, 52)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        card = QFrame(self)
        card.setObjectName("statusCard")
        root.addWidget(card)
        header = QHBoxLayout(card)
        header.setContentsMargins(10, 6, 10, 6)
        header.setSpacing(8)

        self._mode_icon = QLabel()
        self._mode_icon.setFixedSize(24, 24)
        header.addWidget(self._mode_icon)
        self._status = QLabel("Ready")
        self._status.setMinimumWidth(90)
        header.addWidget(self._status)
        self._waveform = WaveformWidget()
        self._waveform.setFixedHeight(34)
        self._waveform.setMinimumWidth(190)
        self._waveform.set_colors(background, muted)
        header.addWidget(self._waveform, stretch=1)

        self.setStyleSheet(
            f"""
            QFrame#statusCard {{
                background: {background};
                border: 1px solid {border};
                border-radius: 22px;
            }}
            QLabel {{
                color: {text};
                font-family: "Segoe UI", "Inter", sans-serif;
                font-size: 14px;
            }}
            """
        )
        self._set_icon("fa5s.microphone", muted)

    def _apply_window_flags(self) -> None:
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

    def show_window(self) -> None:
        self.toggle_dictation()

    def is_busy(self) -> bool:
        return (
            self._pending_mode is not None
            or (self._worker is not None and self._worker.isRunning())
            or (self._call_worker is not None and self._call_worker.isRunning())
        )

    def on_hotkey(self) -> None:
        self.toggle_dictation()

    def on_call_hotkey(self) -> None:
        self.toggle_call()

    def toggle_dictation(self) -> None:
        if self._pending_mode == "dictation":
            self._cancel_pending()
            return
        if self._pending_mode == "call" or (
            self._call_worker is not None and self._call_worker.isRunning()
        ):
            self._show_error("End the active call before dictating")
            return
        if self._worker is not None and self._worker.isRunning():
            self._set_state("finalizing", "Finalizing", "fa5s.microphone-slash")
            self._show_silence()
            self._worker.request_stop()
            return
        if not self._ensure_ready("dictation"):
            return
        self._start_dictation()

    def toggle_call(self) -> None:
        if self._pending_mode == "call":
            self._cancel_pending()
            return
        if self._pending_mode == "dictation" or (self._worker is not None and self._worker.isRunning()):
            self._show_error("Stop dictation before starting a call")
            return
        if self._call_worker is not None and self._call_worker.isRunning():
            self._set_state("call_ending", "Ending call", "fa5s.phone-slash")
            self._show_silence()
            self._call_worker.request_stop()
            return
        if not self._ensure_ready("call"):
            return
        self._start_call()

    def _ensure_ready(self, mode: str) -> bool:
        if self._transcriber is None:
            self._show_error("Run quack-yapper setup first")
            return False
        if mode == "call" and self._config.tts.voice not in self._piper_servers:
            self.preload_voice(self._config.tts.voice)
        voice_preloader = self._piper_preloaders.get(self._config.tts.voice)
        preparing_voice = mode == "call" and voice_preloader is not None and voice_preloader.isRunning()
        if (self._preloader is not None and self._preloader.isRunning()) or preparing_voice:
            self._pending_mode = mode
            self._center_on_cursor_screen()
            icon = "fa5s.headset" if mode == "call" else "fa5s.hourglass-half"
            self._set_state("preparing", "Preparing", icon)
            self.show()
            self.raise_()
            return False
        return True

    def _cancel_pending(self) -> None:
        self._pending_mode = None
        self.hide()
        self._set_state("idle", "Ready", "fa5s.microphone")

    def _on_preload_finished(self) -> None:
        self._resume_pending_mode()

    def _resume_pending_mode(self) -> None:
        pending_mode = self._pending_mode
        if pending_mode is None or not self._ensure_ready(pending_mode):
            return
        self._pending_mode = None
        if pending_mode == "dictation":
            self._start_dictation()
        elif pending_mode == "call":
            self._start_call()

    def _start_dictation(self) -> None:
        self._dictation_insert_failed = False
        self._center_on_cursor_screen()
        self._set_state("listening", "Listening", "fa5s.microphone")
        self._show_silence()
        self.show()
        self.raise_()
        worker = DictationWorker(self._config, self._transcriber, self)
        worker.text_received.connect(self._insert_dictation_text)
        worker.level_received.connect(self._on_level)
        worker.dictation_completed.connect(self._on_completed)
        worker.dictation_failed.connect(self._show_error)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        worker.start()

    def preload_voice(self, voice: str) -> None:
        if voice in self._piper_servers:
            return
        server = PiperServer(PiperSettings(voice))
        previous_servers = tuple(self._piper_servers.values())
        worker = PiperPreloadWorker(server, previous_servers, parent=self)
        worker.preload_failed.connect(
            lambda message, selected=voice: self._on_voice_preload_failed(selected, message)
        )
        worker.finished.connect(lambda selected=voice: self._on_voice_preload_finished(selected))
        self._piper_servers[voice] = server
        self._piper_preloaders[voice] = worker
        worker.start()

    def _on_voice_preload_failed(self, voice: str, message: str) -> None:
        if self._pending_mode == "call" and self._config.tts.voice == voice:
            self._pending_mode = None
            self._show_error(message)

    def _on_voice_preload_finished(self, voice: str) -> None:
        worker = self._piper_preloaders.pop(voice, None)
        if worker is None:
            return
        if voice != self._config.tts.voice:
            server = self._piper_servers.pop(voice, None)
            if worker.succeeded and server is not None:
                asyncio.run(server.stop())
        elif worker.succeeded:
            selected_server = self._piper_servers[voice]
            self._piper_servers = {voice: selected_server}
        else:
            self._piper_servers.pop(voice, None)
        worker.deleteLater()
        self._resume_pending_mode()

    def _start_call(self) -> None:
        self._center_on_cursor_screen()
        self._set_state("call_listening", "Listening", "fa5s.headset")
        self._show_silence()
        self.show()
        self.raise_()
        server = self._piper_servers[self._config.tts.voice]
        worker = CallWorker(
            self._config,
            self._transcriber,
            self._conversation,
            speech_factory=lambda voice: _piper_speech_output(voice, server),
            parent=self,
        )
        worker.state_changed.connect(self._on_call_state)
        worker.level_received.connect(self._on_level)
        worker.call_completed.connect(self._on_call_completed)
        worker.call_failed.connect(self._show_error)
        worker.finished.connect(self._on_worker_finished)
        self._call_worker = worker
        worker.start()

    def _on_level(self, level: float) -> None:
        self._waveform.update_amplitude(level)
        if level >= _SPEECH_LEVEL:
            self._waveform.set_colors(self._wave_background, self._wave_active_color)
            self._waveform.set_animation_running(True)
            self._silence_timer.start()

    def _show_silence(self) -> None:
        self._waveform.update_amplitude(0.0)
        self._waveform.set_colors(self._wave_background, self._wave_silent_color)
        self._waveform.set_animation_running(False)

    def _insert_dictation_text(self, text: str) -> None:
        try:
            insert_text(text)
        except Exception:
            logger.exception("Streaming text insertion failed")
            self._dictation_insert_failed = True
            self._show_error("Could not insert dictated text")
            if self._worker is not None:
                self._worker.request_stop()

    def _on_call_state(self, state: str) -> None:
        if state == "listening":
            self._set_state("call_listening", "Listening", "fa5s.headset")
        elif state == "thinking":
            self._set_state("thinking", "Thinking", "fa5s.robot")
            self._show_silence()
        elif state == "speaking":
            self._set_state("speaking", "Speaking", "fa5s.robot")

    def _on_call_completed(self) -> None:
        self.hide()
        self._set_state("idle", "Ready", "fa5s.microphone")

    def _on_completed(self, _transcript: str) -> None:
        if self._dictation_insert_failed:
            return
        self.hide()
        self._set_state("idle", "Ready", "fa5s.microphone")

    def _show_error(self, message: str) -> None:
        self._status.setText(message)
        self._set_icon("fa5s.exclamation-triangle", "#f38ba8")
        self.status_changed.emit("error")
        if not self.isVisible():
            self._center_on_cursor_screen()
            self.show()
        QTimer.singleShot(4000, self.hide)

    def _on_worker_finished(self) -> None:
        worker = self.sender()
        if worker is self._worker:
            self._worker = None
        if worker is self._call_worker:
            self._call_worker = None
        worker.deleteLater()

    def _set_state(self, state: str, label: str, icon: str) -> None:
        color = "#f2f4f8" if self._config.ui.theme == "dark" else "#303446"
        self._status.setText(label)
        self._set_icon(icon, color)
        self.status_changed.emit(state)

    def _set_icon(self, icon: str, color: str) -> None:
        self._mode_icon.setPixmap(qta.icon(icon, color=color).pixmap(22, 22))

    def _center_on_cursor_screen(self) -> None:
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        geometry = screen.availableGeometry()
        self.move(
            geometry.x() + (geometry.width() - self.width()) // 2,
            geometry.y() + max(24, geometry.height() // 8),
        )

    def shutdown(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_stop()
            self._worker.wait()
        if self._call_worker is not None and self._call_worker.isRunning():
            self._call_worker.request_stop()
            self._call_worker.wait()
        if self._preloader is not None and self._preloader.isRunning():
            self._preloader.wait()
        for worker in self._piper_preloaders.values():
            if worker.isRunning():
                worker.wait()
        if self._piper_servers:
            asyncio.run(self._stop_piper_servers())

    async def _stop_piper_servers(self) -> None:
        await asyncio.gather(*(server.stop() for server in self._piper_servers.values()))

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_pos = None
        super().mouseReleaseEvent(event)
