from __future__ import annotations

import logging
import re
import subprocess
import sys
from collections.abc import Callable

from PySide6.QtCore import QLocale, QThread, Signal
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QMenu

from quack_yapper.config import Config, TTSConfig, save_tts_config

logger = logging.getLogger(__name__)

_SAFE_VOICE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_VOICE_PARTS = re.compile(
    r"^(?P<language>[a-z]{2})(?:_(?P<territory>[A-Z]{2}))?-(?P<speaker>.+)-(?P<quality>x_low|low|medium|high)$"
)
_QUALITY_RANK = {"x_low": 0, "low": 1, "medium": 2, "high": 3}


def _highest_quality_per_language(voices: set[str]) -> list[str]:
    parsed = [(voice, match) for voice in voices if (match := _VOICE_PARTS.fullmatch(voice))]
    best: dict[str, int] = {}
    for _voice, match in parsed:
        language = match.group("language")
        best[language] = max(best.get(language, -1), _QUALITY_RANK[match.group("quality")])
    return sorted(
        (
            voice
            for voice, match in parsed
            if _QUALITY_RANK[match.group("quality")] == best[match.group("language")]
        ),
        key=str.casefold,
    )


def _voice_labels(voice: str) -> tuple[str, str]:
    match = _VOICE_PARTS.fullmatch(voice)
    if match is None:
        return "Other", voice
    locale_name = match.group("language")
    territory = match.group("territory")
    if territory:
        locale_name += f"_{territory}"
    locale = QLocale(locale_name)
    language = QLocale.languageToString(locale.language())
    speaker = match.group("speaker").replace("_", " ").title()
    quality = match.group("quality").replace("_", " ")
    details = ", ".join(part for part in (territory, quality) if part)
    return language, f"{speaker} ({details})"


class VoiceDiscoveryWorker(QThread):
    voices_loaded = Signal(object)
    discovery_failed = Signal()

    def run(self) -> None:
        try:
            result = subprocess.run(
                [sys.executable, "-m", "piper.download_voices"],
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            )
            voices = _highest_quality_per_language(
                {
                    line.strip()
                    for line in result.stdout.splitlines()
                    if _SAFE_VOICE.fullmatch(line.strip())
                }
            )
            if not voices or len(voices) > 1000:
                raise ValueError
            self.voices_loaded.emit(voices)
        except Exception:
            logger.warning("Piper voice discovery failed")
            self.discovery_failed.emit()


class VoiceMenu(QMenu):
    selection_failed = Signal(str)
    voice_selected = Signal(str)

    def __init__(self, config: Config, is_busy: Callable[[], bool], parent=None) -> None:
        super().__init__("Voice", parent)
        self._config = config
        self._is_busy = is_busy
        self._group: QActionGroup | None = None
        self._submenus: list[QMenu] = []
        self._voices: list[str] = []
        self._loading = False
        self._load_failed = False
        self._discovery: VoiceDiscoveryWorker | None = None
        self.aboutToShow.connect(self._render)

    def begin_refresh(self) -> None:
        if self._is_busy() or (self._discovery is not None and self._discovery.isRunning()):
            return
        self._loading = True
        self._load_failed = False
        self._render()
        discovery = VoiceDiscoveryWorker(self)
        discovery.voices_loaded.connect(self._on_voices_loaded)
        discovery.discovery_failed.connect(self._on_discovery_failed)
        discovery.finished.connect(self._on_discovery_finished)
        self._discovery = discovery
        discovery.start()

    def _render(self) -> None:
        self.clear()
        self._submenus = []
        if self._group is not None:
            self._group.deleteLater()
        self._group = QActionGroup(self)
        self._group.setExclusive(True)
        if self._loading:
            loading = self.addAction("(loading...)")
            loading.setEnabled(False)
            return
        if not self._voices:
            label = "Voice discovery failed; install the 'tts' extra" if self._load_failed else "Open tray menu to load voices"
            unavailable = self.addAction(label)
            unavailable.setEnabled(False)
            return
        enabled = not self._is_busy()
        selected = self._config.tts.voice
        voices = list(self._voices)
        if selected not in voices:
            voices.append(selected)
        grouped: dict[str, list[tuple[str, str]]] = {}
        for voice in voices:
            language, speaker = _voice_labels(voice)
            grouped.setdefault(language, []).append((speaker, voice))
        for language in sorted(grouped, key=str.casefold):
            submenu = self.addMenu(language)
            self._submenus.append(submenu)
            submenu.setEnabled(enabled)
            for speaker, voice in sorted(grouped[language], key=lambda item: item[0].casefold()):
                self._add_voice(submenu, speaker, voice, enabled)

    def _on_voices_loaded(self, voices: list[str]) -> None:
        self._voices = voices
        self._loading = False
        self._render()

    def _on_discovery_failed(self) -> None:
        self._loading = False
        self._load_failed = True
        self._render()

    def _on_discovery_finished(self) -> None:
        discovery = self._discovery
        self._discovery = None
        if discovery is not None:
            discovery.deleteLater()

    def shutdown(self) -> None:
        if self._discovery is not None and self._discovery.isRunning():
            self._discovery.wait()

    def _add_voice(self, menu: QMenu, label: str, voice: str, enabled: bool) -> None:
        action = menu.addAction(label)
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
