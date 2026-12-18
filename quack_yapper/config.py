from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

CONFIG_DIR = Path.home() / ".config" / "quack-yapper"
CONFIG_FILE = CONFIG_DIR / "config.toml"
MODELS_DIR = CONFIG_DIR / "models"
POCKET_TTS_VOICES = (
    "alba", "anna", "azelma", "bill_boerst", "caro_davy", "charles", "eponine",
    "eve", "fantine", "george", "jane", "jean", "javert", "marius",
    "mary", "michael", "paul", "peter_yearsley", "stuart_bell", "vera",
)
_SAFE_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")

_DEFAULT_CONFIG_TOML = """\
[hotkeys]
toggle_recording = "ctrl+shift+z"
toggle_call = "ctrl+shift+a"

[ui]
theme = "dark"  # dark | light

[audio]
input_device = ""  # empty = system default; set to device name to persist selection

[agent]
model = ""  # empty = Quack Norris default

[tts]
voice = "michael"

[conversation]
end_of_turn_silence_seconds = 0.45

[workers]
project_roots = []

[whisper]
model = "base"   # tiny, base, small, large-v3-turbo, large-v3
device = "auto"  # setup replaces auto with cpu or cuda
"""


@dataclass
class WhisperConfig:
    model: str = "base"
    device: str = "auto"


@dataclass
class HotkeyConfig:
    toggle_recording: str = "ctrl+shift+z"
    toggle_call: str = "ctrl+shift+a"


@dataclass
class UIConfig:
    theme: str = "dark"  # "dark" | "light"


@dataclass
class AudioConfig:
    input_device: str = ""  # empty = system default; stores device name


@dataclass
class AgentConfig:
    model: str = ""  # empty = Quack Norris default


@dataclass
class TTSConfig:
    voice: str = "michael"


@dataclass
class ConversationConfig:
    end_of_turn_silence_seconds: float = 0.45


@dataclass
class WorkerConfig:
    project_roots: tuple[str, ...] = ()


@dataclass
class Config:
    hotkeys: HotkeyConfig = field(default_factory=HotkeyConfig)
    whisper: WhisperConfig = field(default_factory=WhisperConfig)
    ui: UIConfig = field(default_factory=UIConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    agent: AgentConfig = field(default_factory=AgentConfig)
    tts: TTSConfig = field(default_factory=TTSConfig)
    conversation: ConversationConfig = field(default_factory=ConversationConfig)
    workers: WorkerConfig = field(default_factory=WorkerConfig)


def _ensure_defaults() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if not CONFIG_FILE.exists():
        CONFIG_FILE.write_text(_DEFAULT_CONFIG_TOML, encoding="utf-8")
        logger.info("Created default config: %s", CONFIG_FILE)


def load() -> Config:
    _ensure_defaults()
    raw = tomllib.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    hotkeys_raw = raw.get("hotkeys", {})
    whisper_raw = raw.get("whisper", {})
    ui_raw = raw.get("ui", {})
    audio_raw = raw.get("audio", {})
    agent_raw = raw.get("agent", {})
    tts_raw = raw.get("tts", {})
    conversation_raw = raw.get("conversation", {})
    workers_raw = raw.get("workers", {})
    project_roots_raw = workers_raw.get("project_roots", [])
    project_roots = tuple(
        root for root in project_roots_raw
        if isinstance(root, str) and root.strip() and len(root) <= 1024
    ) if isinstance(project_roots_raw, list) else ()
    tts_voice = tts_raw.get("voice", "michael")
    if tts_voice not in POCKET_TTS_VOICES:
        tts_voice = "michael"
    endpoint_silence = conversation_raw.get("end_of_turn_silence_seconds", 0.45)
    if (
        isinstance(endpoint_silence, bool)
        or not isinstance(endpoint_silence, int | float)
        or not 0.1 <= endpoint_silence <= 5.0
    ):
        endpoint_silence = 0.45
    return Config(
        hotkeys=HotkeyConfig(
            toggle_recording=hotkeys_raw.get("toggle_recording", "ctrl+shift+z"),
            toggle_call=hotkeys_raw.get("toggle_call", "ctrl+shift+a"),
        ),
        whisper=WhisperConfig(
            model=whisper_raw.get("model", "base"),
            device=whisper_raw.get("device", "auto"),
        ),
        ui=UIConfig(
            theme=ui_raw.get("theme", "dark"),
        ),
        audio=AudioConfig(
            input_device=audio_raw.get("input_device", ""),
        ),
        agent=AgentConfig(
            model=agent_raw.get("model", ""),
        ),
        tts=TTSConfig(voice=tts_voice),
        conversation=ConversationConfig(
            end_of_turn_silence_seconds=float(endpoint_silence),
        ),
        workers=WorkerConfig(project_roots=project_roots),
    )


def save_speech_config(audio: AudioConfig, whisper: WhisperConfig, path: Path = CONFIG_FILE) -> None:
    if not isinstance(audio.input_device, str) or len(audio.input_device) > 512:
        raise ValueError("input_device must be a short string")
    if not _SAFE_MODEL_NAME.fullmatch(whisper.model):
        raise ValueError("model must be a safe model name")
    if whisper.device not in {"cpu", "cuda"}:
        raise ValueError("device must be cpu or cuda")
    if path == CONFIG_FILE:
        _ensure_defaults()
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = existing.splitlines()
    _replace_section(lines, "audio", [f"input_device = {json.dumps(audio.input_device, ensure_ascii=False)}"])
    _replace_section(
        lines,
        "whisper",
        [f'model = "{whisper.model}"', f'device = "{whisper.device}"'],
    )
    _write_config(path, lines)


def save_agent_config(agent: AgentConfig, path: Path = CONFIG_FILE) -> None:
    if (
        not isinstance(agent.model, str)
        or len(agent.model) > 256
        or any(ord(character) < 32 for character in agent.model)
    ):
        raise ValueError("agent model must be a short single-line string")
    if path == CONFIG_FILE:
        _ensure_defaults()
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = existing.splitlines()
    _replace_section(lines, "agent", [f"model = {json.dumps(agent.model, ensure_ascii=False)}"])
    _write_config(path, lines)


def save_tts_config(tts: TTSConfig, path: Path = CONFIG_FILE) -> None:
    if not _SAFE_MODEL_NAME.fullmatch(tts.voice):
        raise ValueError("voice must be a safe voice name")
    if path == CONFIG_FILE:
        _ensure_defaults()
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = existing.splitlines()
    _replace_section(lines, "tts", [f'voice = "{tts.voice}"'])
    _write_config(path, lines)


def _write_config(path: Path, lines: list[str]) -> None:
    content = "\n".join(lines) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        _replace_with_retry(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _replace_with_retry(source: Path, destination: Path) -> None:
    for attempt in range(5):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt == 4:
                raise PermissionError(
                    "configuration file is in use; close any editor holding it and retry"
                ) from None
            time.sleep(0.05 * 2**attempt)


def _replace_section(lines: list[str], name: str, body: list[str]) -> None:
    heading = f"[{name}]"
    start = next((index for index, line in enumerate(lines) if line.strip() == heading), len(lines))
    end = next(
        (index for index in range(start + 1, len(lines)) if lines[index].strip().startswith("[")),
        len(lines),
    )
    section = [heading, *body]
    if start == len(lines):
        lines += ([""] if lines and lines[-1] else []) + section
    else:
        lines[start:end] = section
