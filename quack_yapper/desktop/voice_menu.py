from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import Signal
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QMenu

from quack_yapper.config import Config, POCKET_TTS_VOICES, TTSConfig, save_tts_config

logger = logging.getLogger(__name__)


class VoiceMenu(QMenu):
    selection_failed = Signal(str)
    voice_selected = Signal(str)

    def __init__(self, config: Config, is_busy: Callable[[], bool], parent=None) -> None:
        super().__init__("Voice", parent)
        self._config = config
        self._is_busy = is_busy
        self._group: QActionGroup | None = None
        self._submenu: QMenu | None = None
        self.aboutToShow.connect(self._render)

    def begin_refresh(self) -> None:
        self._render()

    def _render(self) -> None:
        self.clear()
        if self._group is not None:
            self._group.deleteLater()
        self._group = QActionGroup(self)
        self._group.setExclusive(True)
        self._submenu = self.addMenu("English")
        enabled = not self._is_busy()
        self._submenu.setEnabled(enabled)
        for voice in POCKET_TTS_VOICES:
            self._add_voice(voice.replace("_", " ").title(), voice, enabled)

    def shutdown(self) -> None:
        pass

    def _add_voice(self, label: str, voice: str, enabled: bool) -> None:
        action = self._submenu.addAction(label)
        action.setCheckable(True)
        action.setChecked(self._config.tts.voice == voice)
        action.setEnabled(enabled)
        self._group.addAction(action)
        action.triggered.connect(lambda checked, value=voice: self._select(value) if checked else None)

    def _select(self, voice: str) -> None:
        tts = TTSConfig(voice=voice)
        try:
            save_tts_config(tts)
        except OSError:
            logger.warning("Saving TTS voice failed")
            self.selection_failed.emit("Could not save TTS voice; the config file may be in use.")
            return
        self._config.tts = tts
        self.voice_selected.emit(voice)
