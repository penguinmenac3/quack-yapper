from __future__ import annotations

from collections import deque

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

_WAVEFORM_HISTORY = 60
_PAINT_HZ = 30


class WaveformWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._samples: deque[float] = deque([0.0] * _WAVEFORM_HISTORY, maxlen=_WAVEFORM_HISTORY)
        self._bg = QColor("#1e1e2e")
        self._bar = QColor("#cba6f7")
        self._timer = QTimer(self)
        self._timer.setInterval(1000 // _PAINT_HZ)
        self._timer.timeout.connect(self.update)
        self._timer.start()
        self.setMinimumHeight(32)

    def set_colors(self, bg: str, bar: str) -> None:
        self._bg = QColor(bg)
        self._bar = QColor(bar)
        self.update()

    def update_amplitude(self, rms: float) -> None:
        self._samples.append(rms)

    def set_animation_running(self, running: bool) -> None:
        if running:
            self._timer.start()
        else:
            self._timer.stop()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = self.width()
        height = self.height()
        painter.fillRect(0, 0, width, height, self._bg)

        samples = list(self._samples)
        if not samples:
            return

        bar_width = max(1, width // len(samples))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._bar)

        for index, amplitude in enumerate(samples):
            bar_height = max(2, int(amplitude * (height - 4)))
            x = index * bar_width
            y = (height - bar_height) // 2
            painter.drawRect(x, y, max(1, bar_width - 1), bar_height)
