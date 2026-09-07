from __future__ import annotations

import asyncio
import logging
import tempfile
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread
from typing import Any

import av
import numpy as np
import sounddevice as sd

from quack_yapper.interfaces import AudioFrame

logger = logging.getLogger(__name__)

_TARGET_SAMPLE_RATE = 16_000
_CHANNELS = 1
_SAMPLE_WIDTH = 2
_END = object()


class AudioCaptureError(RuntimeError):
    pass


class AudioCaptureOverflow(AudioCaptureError):
    pass


class _Pcm16MonoResampler:
    def __init__(self, input_sample_rate: int) -> None:
        if input_sample_rate <= 0:
            raise ValueError("input_sample_rate must be positive")
        self._input_sample_rate = input_sample_rate
        self._input_samples = 0
        self._resampler = av.AudioResampler(format="s16", layout="mono", rate=_TARGET_SAMPLE_RATE)

    def convert(self, pcm: bytes) -> tuple[AudioFrame, ...]:
        if not pcm or len(pcm) % _SAMPLE_WIDTH:
            raise ValueError("pcm must contain complete mono PCM16 samples")
        samples = np.frombuffer(pcm, dtype="<i2").reshape(1, -1)
        frame = av.AudioFrame.from_ndarray(samples, format="s16", layout="mono")
        frame.sample_rate = self._input_sample_rate
        frame.pts = self._input_samples
        frame.time_base = Fraction(1, self._input_sample_rate)
        self._input_samples += samples.shape[1]
        return self._convert_frames(self._resampler.resample(frame))

    def flush(self) -> tuple[AudioFrame, ...]:
        return self._convert_frames(self._resampler.resample(None))

    @staticmethod
    def _convert_frames(frames: list[av.AudioFrame]) -> tuple[AudioFrame, ...]:
        return tuple(
            AudioFrame(
                pcm=frame.to_ndarray().astype("<i2", copy=False).tobytes(),
                sample_rate=_TARGET_SAMPLE_RATE,
            )
            for frame in frames
            if frame.samples
        )


@dataclass(frozen=True, slots=True)
class _SpoolRecord:
    offset: int
    size: int


class _DiskAudioSpool:
    def __init__(
        self,
        input_sample_rate: int,
        max_pending_frames: int = 64,
        temp_dir: Path | None = None,
        converter: Any | None = None,
    ) -> None:
        if max_pending_frames <= 0:
            raise ValueError("max_pending_frames must be positive")
        tmp = tempfile.NamedTemporaryFile(prefix="quack-yapper-", suffix=".pcm", dir=temp_dir, delete=False)
        self._path = Path(tmp.name)
        tmp.close()
        self._converter = converter or _Pcm16MonoResampler(input_sample_rate)
        self._pending: Queue[bytes | object] = Queue(maxsize=max_pending_frames)
        self._ready: Queue[_SpoolRecord | object] = Queue()
        self._aborted = Event()
        self._finished = Event()
        self._state_lock = Lock()
        self._failure: AudioCaptureError | None = None
        self._finish_requested = False
        self._thread = Thread(target=self._write, name="audio-spool", daemon=True)
        self._thread.start()

    def submit(self, pcm: bytes) -> None:
        with self._state_lock:
            if self._failure is not None:
                raise self._failure
            if self._finish_requested:
                raise AudioCaptureError("audio capture is already stopping")
            try:
                self._pending.put_nowait(pcm)
                return
            except Full:
                pass
        failure = AudioCaptureOverflow("audio capture could not preserve incoming audio")
        self.abort(failure)
        raise failure

    def abort(self, failure: AudioCaptureError) -> None:
        with self._state_lock:
            if self._failure is None:
                self._failure = failure
        self._aborted.set()

    async def finish(self) -> None:
        with self._state_lock:
            should_signal = not self._finish_requested and not self._finished.is_set()
            self._finish_requested = True
        if should_signal:
            while not self._aborted.is_set() and not self._finished.is_set():
                try:
                    self._pending.put_nowait(_END)
                    break
                except Full:
                    await asyncio.sleep(0.01)
        await asyncio.to_thread(self._finished.wait)
        await asyncio.to_thread(self._thread.join)

    async def frames(self) -> AsyncIterator[AudioFrame]:
        with self._path.open("rb") as source:
            while True:
                record = await asyncio.to_thread(self._ready.get)
                if record is _END:
                    failure = self._get_failure()
                    if failure is not None:
                        raise failure
                    return
                source.seek(record.offset)
                pcm = source.read(record.size)
                if len(pcm) != record.size:
                    raise AudioCaptureError("audio spool is incomplete")
                yield AudioFrame(pcm=pcm, sample_rate=_TARGET_SAMPLE_RATE)

    def cleanup(self) -> None:
        if not self._finished.is_set():
            raise RuntimeError("audio spool must finish before cleanup")
        self._path.unlink(missing_ok=True)

    def _write(self) -> None:
        try:
            with self._path.open("wb") as target:
                while True:
                    try:
                        pending = self._pending.get(timeout=0.1)
                    except Empty:
                        if self._aborted.is_set():
                            break
                        continue
                    if pending is _END:
                        self._write_frames(target, self._converter.flush())
                        break
                    self._write_frames(target, self._converter.convert(pending))
                    if self._aborted.is_set() and self._pending.empty():
                        break
        except Exception:
            logger.exception("Audio spooling failed")
            self.abort(AudioCaptureError("audio processing failed"))
        finally:
            self._finished.set()
            self._ready.put(_END)

    def _write_frames(self, target: Any, frames: tuple[AudioFrame, ...]) -> None:
        for frame in frames:
            offset = target.tell()
            target.write(frame.pcm)
            target.flush()
            self._ready.put(_SpoolRecord(offset=offset, size=len(frame.pcm)))

    def _get_failure(self) -> AudioCaptureError | None:
        with self._state_lock:
            return self._failure


class SoundDeviceAudioSource:
    def __init__(
        self,
        device: int | str | None = None,
        max_pending_frames: int = 64,
        temp_dir: Path | None = None,
        input_sample_rate: int | None = None,
        level_callback: Callable[[float], None] | None = None,
        stream_factory: Any = sd.InputStream,
    ) -> None:
        self._device = device
        self._max_pending_frames = max_pending_frames
        self._temp_dir = temp_dir
        self._configured_sample_rate = input_sample_rate
        self._level_callback = level_callback
        self._stream_factory = stream_factory
        self._stream: Any | None = None
        self._spool: _DiskAudioSpool | None = None

    def capture(self) -> AsyncIterator[AudioFrame]:
        return self._capture()

    async def _capture(self) -> AsyncIterator[AudioFrame]:
        if self._spool is not None:
            raise RuntimeError("audio capture is already active")
        input_sample_rate = self._input_sample_rate()
        spool = _DiskAudioSpool(input_sample_rate, self._max_pending_frames, self._temp_dir)

        def callback(indata: np.ndarray, _frames: int, _time: Any, status: Any) -> None:
            if status:
                logger.warning("Audio input status: %s", status)
                failure = AudioCaptureOverflow("audio input overflowed")
                spool.abort(failure)
                raise sd.CallbackAbort
            if self._level_callback is not None:
                values = indata.astype(np.float32) / 32768.0
                try:
                    self._level_callback(min(float(np.sqrt(np.mean(values**2))) / 0.1, 1.0))
                except Exception:
                    logger.exception("Audio level callback failed")
            try:
                spool.submit(indata.tobytes())
            except AudioCaptureError:
                raise sd.CallbackAbort

        self._spool = spool
        try:
            stream = self._stream_factory(
                samplerate=input_sample_rate,
                channels=_CHANNELS,
                dtype="int16",
                device=self._device,
                latency="high",
                callback=callback,
            )
            self._stream = stream
            stream.start()
            async for frame in spool.frames():
                yield frame
        finally:
            await self.stop()
            spool.cleanup()
            if self._spool is spool:
                self._spool = None

    async def stop(self) -> None:
        stream = self._stream
        self._stream = None
        if stream is not None:
            await asyncio.to_thread(self._close_stream, stream)
        if self._spool is not None:
            await self._spool.finish()

    def _input_sample_rate(self) -> int:
        if self._configured_sample_rate is not None:
            if self._configured_sample_rate <= 0:
                raise ValueError("input_sample_rate must be positive")
            return self._configured_sample_rate
        device = self._device if self._device is not None else sd.default.device[0]
        try:
            return int(sd.query_devices(device)["default_samplerate"])
        except Exception:
            return 48_000

    @staticmethod
    def _close_stream(stream: Any) -> None:
        try:
            stream.stop()
        except Exception:
            logger.exception("Stopping audio input failed")
        try:
            stream.close()
        except Exception:
            logger.exception("Closing audio input failed")
