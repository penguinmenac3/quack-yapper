# Quack Yapper

Quack Yapper is a voice-first desktop agent and real-time dictation application for Windows and Linux.

- [Product concept](plan/VOICE-CALL-CONCEPT.md)
- [Implementation plan](plan/PLAN.md)
- [Handoff notes](plan/NOTES.md)

## Transcript audio

Install the optional TTS dependencies, then render a `Speaker: text` transcript:

```text
uv run quack-yapper-audio transcript.txt lecture.wav --speaker-voice Professor=george --speaker-voice Student=anna
uv run quack-yapper-audio transcript.txt lecture.mp3
uv run quack-yapper-audio transcript.txt
printf "Professor: A short text." | uv run quack-yapper-audio -
```

Omit the output path to play the transcript directly through the speakers. A progress bar is printed while the transcript is synthesized. By default, speakers receive distinct voices in first-seen order: Vera, Michael, Mary, Paul, then the remaining voices in random order. Use `--voice` to use one voice for all speakers, or repeat `--speaker-voice` for explicit per-speaker voices.

## Third-party attribution

Quack Yapper optionally uses [Pocket TTS 2.1.0](https://github.com/kyutai-labs/pocket-tts), whose software is MIT licensed. Its [official model](https://huggingface.co/kyutai/pocket-tts-without-voice-cloning) is licensed under Creative Commons Attribution 4.0 International and is used without modification through quantized CPU inference.

Pocket voice conditioning data comes from [Kyutai's TTS voices collection](https://huggingface.co/kyutai/tts-voices). Voices derived from the Voice Cloning Toolkit dataset, including the default `michael` voice, are licensed under Creative Commons Attribution 4.0 International. Kyutai's own recordings are available under CC0. Voices identified upstream as non-commercial are not offered by Quack Yapper.
