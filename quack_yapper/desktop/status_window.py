from __future__ import annotations

import logging

import qtawesome as qta
from PySide6.QtCore import QPoint, QRect, QSize, QTimer, Signal, Qt
from PySide6.QtGui import QCursor, QGuiApplication, QTextCursor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from quack_yapper.config import Config
from quack_yapper.conversation import ConversationStore
from quack_yapper.desktop.insert import insert_text
from quack_yapper.desktop.qt_call import CallWorker
from quack_yapper.desktop.qt_dictation import DictationWorker, TranscriberPreloadWorker
from quack_yapper.desktop.waveform import WaveformWidget
from quack_yapper.speech.transcriber import FasterWhisperSettings, FasterWhisperStreamingTranscriber

_MAX_TRANSCRIPT_HEIGHT = 420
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
        self._drag_pos: QPoint | None = None
        self._pending_mode: str | None = None
        self._display_role: str | None = None
        self._dictation_insert_failed = False
        self._body_expanded = False
        self._transcript_capped = False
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

        self.setFixedWidth(360)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._card = QFrame(self)
        self._card.setObjectName("statusCard")
        card_layout = QVBoxLayout(self._card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)
        root.addWidget(self._card)

        header = QWidget(self._card)
        header.setFixedHeight(52)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(10, 6, 8, 6)
        header_layout.setSpacing(8)

        self._mode_icon = QLabel()
        self._mode_icon.setFixedSize(24, 24)
        header_layout.addWidget(self._mode_icon)

        self._status = QLabel("Ready")
        self._status.setMinimumWidth(78)
        header_layout.addWidget(self._status)

        self._waveform = WaveformWidget()
        self._waveform.setFixedHeight(34)
        self._waveform.setMinimumWidth(150)
        self._waveform.set_colors(background, muted)
        header_layout.addWidget(self._waveform, stretch=1)

        self._toggle = QPushButton()
        self._toggle.setIcon(qta.icon("fa5s.chevron-down", color=muted))
        self._toggle.setIconSize(QSize(12, 12))
        self._toggle.setFixedSize(24, 24)
        self._toggle.clicked.connect(self._toggle_body)
        header_layout.addWidget(self._toggle)
        card_layout.addWidget(header)

        self._transcript = QPlainTextEdit(self._card)
        self._transcript.setReadOnly(True)
        self._transcript.setFrameShape(QFrame.Shape.NoFrame)
        self._transcript.setPlaceholderText("Listening…")
        self._transcript.hide()
        card_layout.addWidget(self._transcript)

        self.setStyleSheet(
            f"""
            QFrame#statusCard {{
                background: {background};
                border: 1px solid {border};
                border-radius: 22px;
            }}
            QLabel, QPlainTextEdit {{
                color: {text};
                font-family: "Segoe UI", "Inter", sans-serif;
                font-size: 14px;
            }}
            QPlainTextEdit {{
                background: transparent;
                padding: 8px 12px 12px 12px;
                border-top: 1px solid {border};
            }}
            QPushButton {{
                background: transparent;
                border: none;
                border-radius: 6px;
            }}
            QPushButton:hover {{ background: {border}; }}
            """
        )
        self._set_icon("fa5s.microphone", muted)
        self.setFixedHeight(52)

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
        if not self._ensure_transcriber("dictation"):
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
        if not self._ensure_transcriber("call"):
            return
        self._start_call()

    def _ensure_transcriber(self, mode: str) -> bool:
        if self._transcriber is None:
            self._show_error("Run quack-yapper setup first")
            return False
        if self._preloader is not None and self._preloader.isRunning():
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
        pending_mode = self._pending_mode
        self._pending_mode = None
        if pending_mode == "dictation":
            self._start_dictation()
        elif pending_mode == "call":
            self._start_call()

    def _start_dictation(self) -> None:
        self._reset_transcript()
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

    def _start_call(self) -> None:
        self._reset_transcript()
        self._center_on_cursor_screen()
        self._set_state("call_listening", "Listening", "fa5s.headset")
        self._show_silence()
        self.show()
        self.raise_()
        worker = CallWorker(self._config, self._transcriber, self._conversation, parent=self)
        worker.state_changed.connect(self._on_call_state)
        worker.user_text_received.connect(self._append_user_text)
        worker.assistant_text_received.connect(self._append_assistant_text)
        worker.level_received.connect(self._on_level)
        worker.call_completed.connect(self._on_call_completed)
        worker.call_failed.connect(self._show_error)
        worker.finished.connect(self._on_worker_finished)
        self._call_worker = worker
        worker.start()

    def _reset_transcript(self) -> None:
        self._transcript.clear()
        self._display_role = None
        self._body_expanded = False
        self._transcript_capped = False
        self._set_body_visible(False)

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
            if self._display_role != "assistant":
                self._body_expanded = False
                self._set_body_visible(False)
            self._set_state("call_listening", "Listening", "fa5s.headset")
        elif state == "thinking":
            self._body_expanded = False
            self._set_body_visible(False)
            self._set_state("thinking", "Thinking", "fa5s.robot")
            self._show_silence()
        elif state == "responding":
            self._set_state("responding", "Responding", "fa5s.robot")

    def _append_user_text(self, text: str) -> None:
        self._append_role_text("user", text)

    def _append_assistant_text(self, text: str) -> None:
        self._append_role_text("assistant", text)

    def _append_role_text(self, role: str, text: str) -> None:
        if self._display_role != role:
            self._transcript.clear()
            self._transcript_capped = False
            self._display_role = role
        self._append_text(text)

    def _on_call_completed(self) -> None:
        self.hide()
        self._set_state("idle", "Ready", "fa5s.microphone")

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

    def _append_text(self, text: str) -> None:
        cursor = self._transcript.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text)
        self._transcript.setTextCursor(cursor)
        self._body_expanded = True
        self._set_body_visible(True)
        self._resize_transcript()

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

    def _toggle_body(self) -> None:
        self._body_expanded = not self._body_expanded
        self._set_body_visible(self._body_expanded)

    def _set_body_visible(self, visible: bool) -> None:
        self._transcript.setVisible(visible)
        icon = "fa5s.chevron-up" if visible else "fa5s.chevron-down"
        color = "#b4bbc6" if self._config.ui.theme == "dark" else "#6c6f85"
        self._toggle.setIcon(qta.icon(icon, color=color))
        self.setFixedHeight(52 + (self._transcript.height() if visible else 0))

    def _resize_transcript(self) -> None:
        if self._transcript_capped:
            return
        bounds = self._transcript.fontMetrics().boundingRect(
            QRect(0, 0, max(1, self._transcript.viewport().width() - 24), _MAX_TRANSCRIPT_HEIGHT),
            Qt.TextFlag.TextWordWrap,
            self._transcript.toPlainText(),
        )
        height = min(_MAX_TRANSCRIPT_HEIGHT, max(70, bounds.height() + 24))
        self._transcript_capped = height == _MAX_TRANSCRIPT_HEIGHT
        self._transcript.setFixedHeight(height)
        if self._transcript.isVisible():
            self.setFixedHeight(52 + height)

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
