from __future__ import annotations

import asyncio
import io
from importlib import metadata
import json
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import wave
from collections.abc import AsyncIterable, AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from quack_yapper.config import TTS_VOICES_DIR
from quack_yapper.interfaces import AudioFrame

_SAFE_VOICE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_ABBREVIATIONS = {"dr.", "e.g.", "etc.", "i.e.", "mr.", "mrs.", "ms.", "prof.", "vs."}
_END = object()


class PiperError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class PiperSettings:
    voice: str
    voices_dir: Path = TTS_VOICES_DIR
    phrase_timeout: float = 0.6
    max_phrase_characters: int = 180

    def __post_init__(self) -> None:
        if not _SAFE_VOICE.fullmatch(self.voice):
            raise ValueError("voice must be a safe voice name")
        if self.phrase_timeout <= 0:
            raise ValueError("phrase_timeout must be positive")
        if self.max_phrase_characters <= 0:
            raise ValueError("max_phrase_characters must be positive")


class PiperServer:
    def __init__(self, settings: PiperSettings) -> None:
        self._settings = settings
        self._process: subprocess.Popen[bytes] | None = None
        self._port: int | None = None
        self._lock = Lock()

    async def start(self) -> None:
        await asyncio.to_thread(self._start)

    def _start(self) -> None:
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                return
            try:
                metadata.version("piper-tts")
            except metadata.PackageNotFoundError as exc:
                raise PiperError("Piper is not installed; install the 'tts' extra") from exc
            self._settings.voices_dir.mkdir(parents=True, exist_ok=True)
            model_path = self._ensure_voice()
            port = _free_local_port()
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "piper.http_server",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--model",
                    str(model_path),
                    "--data-dir",
                    str(self._settings.voices_dir),
                    "--download-dir",
                    str(self._settings.voices_dir),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self._process = process
            self._port = port
            try:
                for _ in range(240):
                    if process.poll() is not None:
                        raise PiperError("Piper failed to start; verify the selected voice")
                    try:
                        _request(f"http://127.0.0.1:{port}/info", None)
                        return
                    except PiperError:
                        time.sleep(0.25)
                raise PiperError("Piper did not become ready")
            except Exception:
                self._stop_locked()
                raise

    def _ensure_voice(self) -> Path:
        model_path = self._settings.voices_dir / f"{self._settings.voice}.onnx"
        config_path = model_path.with_suffix(".onnx.json")
        if model_path.exists() and config_path.exists():
            return model_path
        try:
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "piper.download_voices",
                    "--download-dir",
                    str(self._settings.voices_dir),
                    self._settings.voice,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=180,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise PiperError("Piper voice download timed out") from exc
        if result.returncode or not model_path.exists() or not config_path.exists():
            raise PiperError("Piper voice download failed; verify the selected voice")
        return model_path

    async def synthesize(self, text: str) -> bytes:
        await self.start()
        with self._lock:
            port = self._port
        if port is None:
            raise PiperError("Piper is not running")
        return await asyncio.to_thread(
            _request,
            f"http://127.0.0.1:{port}/synthesize",
            json.dumps({"text": text}).encode(),
        )

    async def stop(self) -> None:
        await asyncio.to_thread(self._stop)

    def _stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        process = self._process
        self._process = None
        self._port = None
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


class PiperSpeechSynthesizer:
    def __init__(self, settings: PiperSettings, server: PiperServer | None = None) -> None:
        self._settings = settings
        self._owns_server = server is None
        self._server = server or PiperServer(settings)

    async def preload(self) -> None:
        await self._server.start()

    async def synthesize_sentence(self, text: str) -> tuple[AudioFrame, ...]:
        return _wav_frames(await self._server.synthesize(text))

    def synthesize(self, text: AsyncIterable[str], /) -> AsyncIterator[AudioFrame]:
        return self._synthesize(text)

    async def _synthesize(self, text: AsyncIterable[str]) -> AsyncIterator[AudioFrame]:
        output: asyncio.Queue[AudioFrame | PiperError | object] = asyncio.Queue(maxsize=32)

        async def produce() -> None:
            try:
                async for phrase in _phrases(
                    text,
                    self._settings.phrase_timeout,
                    self._settings.max_phrase_characters,
                ):
                    wav = await self._server.synthesize(phrase)
                    for frame in _wav_frames(wav):
                        await output.put(frame)
            except Exception:
                await output.put(PiperError("Piper speech synthesis failed"))
            finally:
                task = asyncio.current_task()
                if task is not None and task.cancelling():
                    try:
                        output.put_nowait(_END)
                    except asyncio.QueueFull:
                        pass
                else:
                    await output.put(_END)

        producer = asyncio.create_task(produce())
        try:
            while True:
                item = await output.get()
                if item is _END:
                    break
                if isinstance(item, PiperError):
                    raise item
                yield item
            await producer
        finally:
            if not producer.done():
                producer.cancel()
            await asyncio.gather(producer, return_exceptions=True)

    async def interrupt(self) -> None:
        await self._server.stop()
        await self._server.start()

    async def close(self) -> None:
        if self._owns_server:
            await self._server.stop()


async def _phrases(
    text: AsyncIterable[str],
    timeout: float,
    max_characters: int,
) -> AsyncIterator[str]:
    iterator = aiter(text)
    pending = asyncio.create_task(anext(iterator))
    buffer = ""
    try:
        while True:
            done, _ = await asyncio.wait(
                {pending},
                timeout=timeout if buffer else None,
            )
            if not done:
                phrase, buffer = _flush_phrase(buffer, max_characters, force=True)
                if phrase:
                    yield phrase
                continue
            try:
                chunk = pending.result()
            except StopAsyncIteration:
                phrase = _plain_speech(buffer)
                if phrase:
                    yield phrase
                return
            buffer += chunk
            pending = asyncio.create_task(anext(iterator))
            while True:
                phrase, buffer = _flush_phrase(buffer, max_characters)
                if not phrase:
                    break
                yield phrase
    finally:
        if not pending.done():
            pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)


def _flush_phrase(buffer: str, max_characters: int, force: bool = False) -> tuple[str, str]:
    boundaries = []
    for match in re.finditer(r"[.!?](?:\s+|$)", buffer):
        candidate = buffer[: match.end()].rstrip()
        token = candidate.rsplit(maxsplit=1)[-1].casefold()
        if candidate.endswith(".") and token in _ABBREVIATIONS:
            continue
        boundaries.append(match.end())
    if boundaries:
        boundary = boundaries[0]
    elif len(buffer) >= max_characters:
        boundary = buffer.rfind(" ", 0, max_characters + 1)
        if boundary <= 0:
            boundary = max_characters
    elif force:
        boundary = len(buffer)
    else:
        return "", buffer
    return _plain_speech(buffer[:boundary]), buffer[boundary:].lstrip()


def _plain_speech(text: str) -> str:
    return re.sub(r"[*_`#]+", "", text).strip()


def _wav_frames(data: bytes, samples_per_frame: int = 2048) -> tuple[AudioFrame, ...]:
    if len(data) > 32 * 1024 * 1024:
        raise PiperError("Piper audio response is too large")
    try:
        with wave.open(io.BytesIO(data), "rb") as source:
            if source.getsampwidth() != 2 or source.getnchannels() != 1:
                raise PiperError("Piper returned an unsupported audio format")
            sample_rate = source.getframerate()
            frames = []
            while pcm := source.readframes(samples_per_frame):
                frames.append(AudioFrame(pcm=pcm, sample_rate=sample_rate))
            return tuple(frames)
    except (EOFError, wave.Error) as exc:
        raise PiperError("Piper returned invalid audio") from exc


def _request(url: str, body: bytes | None) -> bytes:
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"} if body is not None else {},
        method="POST" if body is not None else "GET",
    )
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=5) as response:
            data = response.read(32 * 1024 * 1024 + 1)
    except (OSError, urllib.error.URLError) as exc:
        raise PiperError("Piper request failed") from exc
    if len(data) > 32 * 1024 * 1024:
        raise PiperError("Piper response is too large")
    return data


def _free_local_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]
