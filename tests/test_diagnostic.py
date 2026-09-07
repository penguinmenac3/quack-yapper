from __future__ import annotations

import asyncio
import unittest

from quack_yapper.commands.dictate import run_timed_dictation


class _Controller:
    def __init__(self) -> None:
        self._stopped = asyncio.Event()
        self.transcript = ""
        self.stop_calls = 0

    async def run(self):
        self.transcript += "live "
        yield "live "
        await self._stopped.wait()
        self.transcript += "final"
        yield "final"

    async def stop(self) -> None:
        self.stop_calls += 1
        self._stopped.set()


class TimedDictationTests(unittest.IsolatedAsyncioTestCase):
    async def test_streams_text_and_flushes_after_duration(self) -> None:
        controller = _Controller()
        text: list[str] = []
        status: list[str] = []

        transcript = await run_timed_dictation(
            controller,
            seconds=0.01,
            on_text=text.append,
            on_status=status.append,
        )

        self.assertEqual(text, ["live ", "final"])
        self.assertEqual(transcript, "live final")
        self.assertEqual(status, ["START", "STOP"])
        self.assertGreaterEqual(controller.stop_calls, 1)

    async def test_rejects_nonpositive_duration(self) -> None:
        with self.assertRaisesRegex(ValueError, "positive"):
            await run_timed_dictation(_Controller(), 0, lambda text: None)


if __name__ == "__main__":
    unittest.main()
