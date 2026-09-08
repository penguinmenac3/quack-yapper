from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import Signal
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QMenu

from quack_yapper.config import AudioConfig, Config, save_speech_config
from quack_yapper.speech.devices import list_input_devices

logger = logging.getLogger(__name__)


class MicrophoneMenu(QMenu):
    selection_failed = Signal(str)

    def __init__(self, config: Config, is_busy: Callable[[], bool], parent=None) -> None:
        super().__init__("Microphone", parent)
        self._config = config
        self._is_busy = is_busy
        self._group: QActionGroup | None = None
        self.aboutToShow.connect(self.refresh)

    def refresh(self) -> None:
        self.clear()
        if self._group is not None:
            self._group.deleteLater()
        self._group = QActionGroup(self)
        self._group.setExclusive(True)
        enabled = not self._is_busy()
        self._add_device("System default", "", enabled)
        try:
            devices = list_input_devices()
        except Exception:
            logger.exception("Microphone discovery failed")
            unavailable = self.addAction("Microphones unavailable")
            unavailable.setEnabled(False)
            return
        available_names = {name for _, name in devices}
        for _, name in devices:
            self._add_device(name, name, enabled)
        configured = self._config.audio.input_device
        if configured and configured not in available_names:
            self.addSeparator()
            unavailable = self.addAction(f"Unavailable: {configured}")
            unavailable.setEnabled(False)

    def _add_device(self, label: str, device_name: str, enabled: bool) -> None:
        action = self.addAction(label)
        action.setCheckable(True)
        action.setChecked(self._config.audio.input_device == device_name)
        action.setEnabled(enabled)
        self._group.addAction(action)
        action.triggered.connect(lambda checked, name=device_name: self._select(name) if checked else None)

    def _select(self, device_name: str) -> None:
        audio = AudioConfig(input_device=device_name)
        try:
            save_speech_config(audio, self._config.whisper)
        except OSError:
            logger.warning("Saving microphone selection failed")
            self.selection_failed.emit("Could not save microphone selection; the config file may be in use.")
            return
        self._config.audio = audio
