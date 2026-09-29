from __future__ import annotations

import argparse
import asyncio
import random
import re
import sys
import wave
from collections.abc import AsyncIterator, Callable, Iterable
from pathlib import Path

import av
import numpy as np

from quack_yapper.config import POCKET_TTS_VOICES, load
from quack_yapper.interfaces import AudioFrame
from quack_yapper.speech.player import SoundDeviceAudioPlayer
from quack_yapper.speech.pocket import PocketSpeechSynthesizer, PocketTTSError, PocketTTSSettings

_TURN = re.compile(r"^\s*([^:\r\n]+?)\s*:\s*(\S.*)\s*$")
_FRONTMATTER = re.compile(r"^\s*---\s*$")
_FOOTNOTE = re.compile(r"^\s*\[\^[^]]+\]:")
_MAX_TTS_TOKENS = 45
_DEFAULT_SPEAKER_VOICES = ("vera", "michael", "mary", "paul")


def parse_transcript(text: str) -> list[tuple[str, str]]:
    turns = []
    in_frontmatter = False
    for line_number, line in enumerate(text.splitlines(), 1):
        if line_number == 1 and _FRONTMATTER.match(line):
            in_frontmatter = True
            continue
        if in_frontmatter:
            if _FRONTMATTER.match(line):
                in_frontmatter = False
            continue
        if not line.strip() or line.lstrip().startswith("#") or _FOOTNOTE.match(line):
            continue
        match = _TURN.match(line)
        if match is None:
            raise ValueError(f"line {line_number} must use 'Speaker: text' format")
        turns.append((match.group(1), match.group(2)))
    if not turns:
        raise ValueError("transcript is empty")
    return turns


def _estimated_tts_tokens(text: str) -> int:
    return len(re.findall(r"\w+|[^\w\s]", text, re.UNICODE))


def _tts_chunks(
    text: str,
    token_count: Callable[[str], int] = _estimated_tts_tokens,
) -> Iterable[str]:
    text = text.strip()
    if token_count(text) <= _MAX_TTS_TOKENS:
        yield text
        return

    sentences = re.split(r"(?<=[.!?])\s+", text)
    if len(sentences) > 1:
        midpoint = len(sentences) // 2
        yield from _tts_chunks(" ".join(sentences[:midpoint]), token_count)
        yield from _tts_chunks(" ".join(sentences[midpoint:]), token_count)
        return

    words = text.split()
    if len(words) <= 1:
        yield text
        return
    midpoint = len(words) // 2
    yield from _tts_chunks(" ".join(words[:midpoint]), token_count)
    yield from _tts_chunks(" ".join(words[midpoint:]), token_count)


def _speaker_voices(values: Iterable[str]) -> dict[str, str]:
    result = {}
    for value in values:
        speaker, separator, voice = value.partition("=")
        speaker = speaker.strip()
        if not separator or not speaker or voice not in POCKET_TTS_VOICES:
            raise ValueError(
                "speaker voices must use SPEAKER=VOICE with a built-in Pocket TTS voice"
            )
        if speaker in result:
            raise ValueError(f"duplicate speaker voice: {speaker}")
        result[speaker] = voice
    return result


def _assign_speaker_voices(
    turns: list[tuple[str, str]],
    explicit: dict[str, str],
    fallback: str,
    use_defaults: bool,
) -> dict[str, str]:
    result = dict(explicit)
    speakers = list(dict.fromkeys(speaker for speaker, _ in turns))
    if not use_defaults:
        return {speaker: result.get(speaker, fallback) for speaker in speakers}

    remaining = [voice for voice in POCKET_TTS_VOICES if voice not in _DEFAULT_SPEAKER_VOICES]
    random.SystemRandom().shuffle(remaining)
    voices = [
        *(_DEFAULT_SPEAKER_VOICES),
        *remaining,
    ]
    voices = [voice for voice in voices if voice not in result.values()]
    for speaker in speakers:
        if speaker not in result:
            result[speaker] = voices.pop(0) if voices else fallback
    return result


def _progress_bar(total_chars: int) -> Callable[[int], None]:
    def update(completed_chars: int) -> None:
        completed = min(completed_chars, total_chars)
        percent = 100 if total_chars == 0 else completed * 100 // total_chars
        width = 30
        filled = width * percent // 100
        sys.stderr.write(
            f"\rSynthesizing: [{'#' * filled}{'-' * (width - filled)}] {percent:3d}%"
        )
        if percent == 100:
            sys.stderr.write("\n")
        sys.stderr.flush()

    update(0)
    return update


async def _synthesize_transcript(
    turns: list[tuple[str, str]],
    default_voice: str,
    speaker_voices: dict[str, str],
    progress: Callable[[int], None] | None = None,
) -> AsyncIterator[AudioFrame]:
    synthesizer = PocketSpeechSynthesizer(PocketTTSSettings(voice=default_voice))
    await synthesizer.preload()
    completed_chars = 0
    for speaker, text in turns:
        voice = speaker_voices.get(speaker, default_voice)
        for chunk in _tts_chunks(text, synthesizer.text_token_count):
            async for frame in synthesizer.stream_sentence(chunk, voice=voice):
                yield frame
            completed_chars += len(chunk)
            if progress is not None:
                progress(completed_chars)
    if progress is not None:
        progress(sum(len(text) for _, text in turns))


async def render_transcript(
    turns: list[tuple[str, str]],
    output: Path,
    default_voice: str,
    speaker_voices: dict[str, str],
    progress: Callable[[int], None] | None = None,
) -> None:
    frames = [
        frame
        async for frame in _synthesize_transcript(
            turns, default_voice, speaker_voices, progress
        )
    ]
    _write_audio(frames, output)


async def play_transcript(
    turns: list[tuple[str, str]],
    default_voice: str,
    speaker_voices: dict[str, str],
    progress: Callable[[int], None] | None = None,
) -> None:
    await SoundDeviceAudioPlayer().play(
        _synthesize_transcript(turns, default_voice, speaker_voices, progress)
    )


def _write_audio(frames: list[AudioFrame], output: Path) -> None:
    if not frames:
        raise ValueError("transcript produced no audio")
    first = frames[0]
    if any(
        (frame.sample_rate, frame.channels, frame.sample_width)
        != (first.sample_rate, first.channels, first.sample_width)
        for frame in frames
    ):
        raise ValueError("synthesized audio format changed")
    output.parent.mkdir(parents=True, exist_ok=True)
    pcm = b"".join(frame.pcm for frame in frames)
    suffix = output.suffix.lower()
    if suffix == ".wav":
        with wave.open(str(output), "wb") as target:
            target.setnchannels(first.channels)
            target.setsampwidth(first.sample_width)
            target.setframerate(first.sample_rate)
            target.writeframes(pcm)
        return
    if suffix != ".mp3":
        raise ValueError("output must end in .wav or .mp3")
    with av.open(str(output), "w", format="mp3") as container:
        stream = container.add_stream("libmp3lame", rate=first.sample_rate)
        stream.layout = "mono" if first.channels == 1 else "stereo"
        frame = av.AudioFrame.from_ndarray(
            np.frombuffer(pcm, dtype="<i2").reshape(first.channels, -1),
            format="s16",
            layout=stream.layout,
        )
        frame.sample_rate = first.sample_rate
        for packet in stream.encode(frame):
            container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


def _read_transcript(source: str) -> str:
    if source == "-":
        return sys.stdin.read()
    return Path(source).read_text(encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="quack-yapper-audio",
        description="Turn a Speaker: text transcript into a WAV or MP3 document.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "transcript",
        help="UTF-8 transcript file, or - to read from stdin",
    )
    parser.add_argument(
        "output",
        type=Path,
        nargs="?",
        help="output .wav or .mp3 file; omit to play through the speakers",
    )
    parser.add_argument("--voice", default=None, help="default Pocket TTS voice")
    parser.add_argument(
        "--speaker-voice",
        action="append",
        default=[],
        metavar="SPEAKER=VOICE",
        help="voice override; may be repeated",
    )
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        turns = parse_transcript(_read_transcript(args.transcript))
        config = load()
        default_voice = args.voice or config.tts.voice
        if default_voice not in POCKET_TTS_VOICES:
            raise ValueError(f"unknown Pocket TTS voice: {default_voice}")
        explicit_speaker_voices = _speaker_voices(args.speaker_voice)
        speaker_voices = _assign_speaker_voices(
            turns,
            explicit_speaker_voices,
            default_voice,
            use_defaults=args.voice is None,
        )
        progress = _progress_bar(sum(len(text) for _, text in turns))
        if args.output is None:
            asyncio.run(play_transcript(turns, default_voice, speaker_voices, progress))
        else:
            asyncio.run(render_transcript(turns, args.output, default_voice, speaker_voices, progress))
    except (OSError, ValueError, PocketTTSError) as exc:
        parser.exit(1, f"Audio document failed: {exc}\n")


if __name__ == "__main__":
    main()
