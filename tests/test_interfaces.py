import unittest

from quack_yapper.interfaces import AgentText, AudioFrame, ConversationMessage


class ConversationContractTests(unittest.TestCase):
    def test_accepts_portable_messages_and_agent_text(self) -> None:
        self.assertEqual(ConversationMessage("user", "hello").content, "hello")
        self.assertEqual(AgentText("hi").text, "hi")

    def test_rejects_invalid_messages_and_empty_output(self) -> None:
        with self.assertRaisesRegex(ValueError, "role"):
            ConversationMessage("system", "hidden")
        with self.assertRaisesRegex(ValueError, "non-empty"):
            AgentText("")


class AudioFrameTests(unittest.TestCase):
    def test_accepts_complete_pcm_samples(self) -> None:
        frame = AudioFrame(pcm=b"\x00\x00\x01\x00", sample_rate=16_000)

        self.assertEqual(frame.channels, 1)
        self.assertEqual(frame.sample_width, 2)

    def test_rejects_empty_pcm(self) -> None:
        with self.assertRaisesRegex(ValueError, "non-empty bytes"):
            AudioFrame(pcm=b"", sample_rate=16_000)

    def test_rejects_incomplete_pcm_samples(self) -> None:
        with self.assertRaisesRegex(ValueError, "complete samples"):
            AudioFrame(pcm=b"\x00", sample_rate=16_000)

    def test_rejects_invalid_audio_format(self) -> None:
        for values in (
            {"sample_rate": 0},
            {"sample_rate": 16_000, "channels": 0},
            {"sample_rate": 16_000, "sample_width": 0},
        ):
            with self.subTest(values=values), self.assertRaises(ValueError):
                AudioFrame(pcm=b"\x00\x00", **values)


if __name__ == "__main__":
    unittest.main()
