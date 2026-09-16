from __future__ import annotations

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from quack_yapper.speech.pocket import PocketSpeechSynthesizer, PocketTTSSettings


class _Tensor:
    def __init__(self, values) -> None:
        self._values = np.asarray(values, dtype=np.float32)

    def detach(self):
        return self

    def cpu(self):
        return self

    def float(self):
        return self

    def numpy(self):
        return self._values


class _Model:
    sample_rate = 24_000

    def __init__(self) -> None:
        self.voice = None

    def get_state_for_audio_prompt(self, voice):
        self.voice = voice
        return {"voice": voice}

    def generate_audio_stream(self, state, text):
        yield _Tensor([-1.5, 0.0])
        yield _Tensor([1.5])


class PocketSpeechSynthesizerTests(unittest.IsolatedAsyncioTestCase):
    async def test_preloads_voice_and_generates_pcm16_frames(self) -> None:
        model = _Model()
        model_type = Mock()
        model_type.load_model.return_value = model
        module = SimpleNamespace(TTSModel=model_type)
        synthesizer = PocketSpeechSynthesizer(PocketTTSSettings(voice="michael"))

        with patch.dict(sys.modules, {"pocket_tts": module}):
            await synthesizer.preload()
            frames = await synthesizer.synthesize_sentence("Hello.")

        model_type.load_model.assert_called_once_with(language="english", quantize=True)
        self.assertEqual(model.voice, "michael")
        self.assertEqual(frames[0].sample_rate, 24_000)
        self.assertEqual(len(frames), 2)
        self.assertEqual(np.frombuffer(frames[0].pcm, dtype="<i2").tolist(), [-32767, 0])
        self.assertEqual(np.frombuffer(frames[1].pcm, dtype="<i2").tolist(), [32767])


if __name__ == "__main__":
    unittest.main()
