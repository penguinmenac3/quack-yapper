from __future__ import annotations

import io
import logging
import tempfile
import wave
from pathlib import Path

import numpy as np
import sounddevice as sd
from PySide6.QtCore import QObject, Signal

from quack_yapper.audio_devices import get_input_sample_rate

logger = logging.getLogger(__name__)

_CHANNELS = 1
_DTYPE = "int16"
_AMPLITUDE_CEIL = 0.1


class AudioRecorder(QObject):
    amplitude_updated = Signal(float)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._stream: sd.InputStream | None = None
        self._frames: list[np.ndarray] = []
        self._device: int | None = None
        self._sample_rate: int = 48_000

    def start(self, device: int | None = None) -> None:
        self._device = device
        self._frames = []
        self._sample_rate = get_input_sample_rate(device)

        def _callback(indata: np.ndarray, frames: int, time, status) -> None:
            if status:
                logger.debug("sounddevice status: %s", status)
            chunk = indata.copy()
            self._frames.append(chunk)
            float_chunk = chunk.astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(float_chunk ** 2)))
            normalized = min(rms / _AMPLITUDE_CEIL, 1.0)
            self.amplitude_updated.emit(normalized)

        self._stream = sd.InputStream(
            samplerate=self._sample_rate,
            channels=_CHANNELS,
            dtype=_DTYPE,
            device=device,
            callback=_callback,
        )
        self._stream.start()
        logger.info("Recording started (device=%s, sample_rate=%s Hz)", device, self._sample_rate)

    def stop(self) -> Path:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None

        pcm = np.concatenate(self._frames, axis=0) if self._frames else np.zeros((0, 1), dtype=np.int16)
        self._frames = []

        tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        with wave.open(tmp.name, "wb") as wf:
            wf.setnchannels(_CHANNELS)
            wf.setsampwidth(2)
            wf.setframerate(self._sample_rate)
            wf.writeframes(pcm.tobytes())

        logger.info("Recording saved: %s", tmp.name)
        return Path(tmp.name)
