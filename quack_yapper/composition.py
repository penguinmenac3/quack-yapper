from __future__ import annotations

from collections.abc import Callable

from quack_yapper.call import CallController
from quack_yapper.config import Config
from quack_yapper.conversation import ConversationStore
from quack_yapper.dictation import DictationController
from quack_yapper.interfaces import ConversationAgent
from quack_yapper.speech.audio import SoundDeviceAudioSource
from quack_yapper.speech.devices import device_name_to_index
from quack_yapper.speech.transcriber import FasterWhisperSettings, FasterWhisperStreamingTranscriber
from quack_yapper.speech.turns import ContinuousUserTurnSource, EndpointedUserTurnSource


class SetupRequiredError(RuntimeError):
    pass


def configured_dictation(
    config: Config,
    transcriber: FasterWhisperStreamingTranscriber | None = None,
    level_callback: Callable[[float], None] | None = None,
) -> DictationController:
    device_index = _configured_device_index(config)
    source = SoundDeviceAudioSource(device=device_index, level_callback=level_callback)
    transcriber = transcriber or FasterWhisperStreamingTranscriber(
        FasterWhisperSettings(model=config.whisper.model, device=config.whisper.device)
    )
    return DictationController(source, transcriber)


def configured_call(
    config: Config,
    transcriber: FasterWhisperStreamingTranscriber,
    agent: ConversationAgent,
    conversation: ConversationStore,
    level_callback: Callable[[float], None] | None = None,
    output_level_provider: Callable[[], float] = lambda: 0.0,
    interruption_active_provider: Callable[[], bool] = lambda: False,
    calibration_active_provider: Callable[[], bool] = lambda: False,
) -> CallController:
    turns = configured_turn_source(
        config,
        transcriber,
        level_callback,
        output_level_provider,
        interruption_active_provider,
        calibration_active_provider,
    )
    return CallController(turns, agent, conversation)


def configured_turn_source(
    config: Config,
    transcriber: FasterWhisperStreamingTranscriber,
    level_callback: Callable[[float], None] | None = None,
    output_level_provider: Callable[[], float] = lambda: 0.0,
    interruption_active_provider: Callable[[], bool] = lambda: False,
    calibration_active_provider: Callable[[], bool] = lambda: False,
) -> EndpointedUserTurnSource:
    device_index = _configured_device_index(config)
    return EndpointedUserTurnSource(
        lambda callback: SoundDeviceAudioSource(device=device_index, level_callback=callback),
        transcriber,
        silence_seconds=config.conversation.end_of_turn_silence_seconds,
        level_callback=level_callback,
        output_level_provider=output_level_provider,
        interruption_active_provider=interruption_active_provider,
        calibration_active_provider=calibration_active_provider,
    )


def configured_continuous_turn_source(
    config: Config,
    transcriber: FasterWhisperStreamingTranscriber,
    level_callback: Callable[[float], None] | None = None,
    output_level_provider: Callable[[], float] = lambda: 0.0,
    interruption_active_provider: Callable[[], bool] = lambda: False,
    calibration_active_provider: Callable[[], bool] = lambda: False,
) -> ContinuousUserTurnSource:
    device_index = _configured_device_index(config)
    return ContinuousUserTurnSource(
        lambda callback: SoundDeviceAudioSource(device=device_index, level_callback=callback),
        transcriber,
        silence_seconds=config.conversation.end_of_turn_silence_seconds,
        level_callback=level_callback,
        output_level_provider=output_level_provider,
        interruption_active_provider=interruption_active_provider,
        calibration_active_provider=calibration_active_provider,
    )


def _configured_device_index(config: Config) -> int | None:
    if config.whisper.device not in {"cpu", "cuda"}:
        raise SetupRequiredError("run 'quack-yapper setup' before using audio")
    if not config.audio.input_device:
        return None
    device_index = device_name_to_index(config.audio.input_device)
    if device_index is None:
        raise SetupRequiredError("the configured microphone is unavailable; rerun 'quack-yapper setup'")
    return device_index
