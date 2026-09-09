from __future__ import annotations

import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from quack_yapper.call import AssistantText, AssistantTurnEnd, UserText, UserTurnEnd
from quack_yapper.config import Config
from quack_yapper.desktop.qt_call import CallWorker, PiperPreloadWorker


class _Controller:
    async def wait_for_barge_in(self) -> None:
        await asyncio.Event().wait()

    async def interrupt(self) -> None:
        pass

    async def run(self):
        yield UserText("hello")
        yield UserTurnEnd("hello")
        yield AssistantText("hi")
        yield AssistantTurnEnd("hi")

    async def stop(self) -> None:
        pass


class PiperPreloadWorkerTests(unittest.TestCase):
    def test_preloads_new_server_before_stopping_previous_server(self) -> None:
        server = Mock()
        server.start = AsyncMock()
        previous = Mock()
        previous.stop = AsyncMock()
        worker = PiperPreloadWorker(server, (previous,))

        worker.run()

        server.start.assert_awaited_once_with()
        previous.stop.assert_awaited_once_with()
        self.assertTrue(worker.succeeded)


class CallWorkerTests(unittest.IsolatedAsyncioTestCase):
    @patch("quack_yapper.desktop.qt_call.configured_call", return_value=_Controller())
    async def test_bridges_call_events_to_qt_signals(self, compose) -> None:
        agent = object()
        config = Config()
        config.agent.model = "preferred/model"
        agent_factory = Mock(return_value=agent)
        speech = Mock()
        speech.preload = AsyncMock()
        speech.append = AsyncMock()
        speech.finish_response = AsyncMock()
        speech_factory = Mock(return_value=speech)
        thinking_sound = Mock()
        thinking_sound.start = AsyncMock()
        thinking_sound.stop = AsyncMock()
        worker = CallWorker(
            config,
            object(),
            object(),
            agent_factory=agent_factory,
            speech_factory=speech_factory,
            thinking_sound_factory=lambda _level_callback: thinking_sound,
        )
        states = []
        completed = []
        worker.state_changed.connect(states.append)
        worker.call_completed.connect(lambda: completed.append(True))

        await worker._run_call()

        self.assertEqual(
            states,
            ["listening", "thinking", "speaking", "listening"],
        )
        self.assertEqual(completed, [True])
        self.assertIs(compose.call_args.args[2], agent)
        agent_factory.assert_called_once_with("preferred/model")
        self.assertEqual(speech_factory.call_args.args[0], "en_US-bryce-medium")
        self.assertTrue(callable(speech_factory.call_args.args[1]))
        speech.preload.assert_awaited_once_with()
        speech.append.assert_awaited_once_with("hi")
        speech.finish_response.assert_awaited_once_with()
        thinking_sound.start.assert_awaited_once_with()
        self.assertGreaterEqual(thinking_sound.stop.await_count, 1)

    async def test_barge_in_stops_cue_and_speech_then_interrupts_agent(self) -> None:
        controller = Mock()
        controller.wait_for_barge_in = AsyncMock()
        controller.interrupt = AsyncMock()
        thinking_sound = Mock()
        thinking_sound.stop = AsyncMock()
        speech = Mock()
        speech.interrupt = AsyncMock()
        worker = CallWorker(
            Config(),
            object(),
            object(),
            thinking_sound_factory=lambda _level_callback: thinking_sound,
        )
        worker._speech = speech

        await worker._handle_barge_in(controller)

        thinking_sound.stop.assert_awaited_once_with()
        speech.interrupt.assert_awaited_once_with()
        controller.interrupt.assert_awaited_once_with()

    async def test_signals_agent_interrupt_before_slow_audio_shutdown(self) -> None:
        controller = Mock()
        controller.wait_for_barge_in = AsyncMock()
        controller.interrupt = AsyncMock()
        thinking_sound = Mock()
        thinking_sound.stop = AsyncMock()
        speech = Mock()
        shutdown_started = asyncio.Event()
        release_shutdown = asyncio.Event()

        async def slow_stop() -> None:
            shutdown_started.set()
            await release_shutdown.wait()

        speech.interrupt = AsyncMock(side_effect=slow_stop)
        worker = CallWorker(
            Config(),
            object(),
            object(),
            thinking_sound_factory=lambda _level_callback: thinking_sound,
        )
        worker._speech = speech

        task = asyncio.create_task(worker._handle_barge_in(controller))
        worker._barge_in_task = task
        await shutdown_started.wait()

        controller.interrupt.assert_awaited_once_with()
        cleanup = asyncio.create_task(worker._cancel_barge_in_task())
        await asyncio.sleep(0)
        self.assertFalse(cleanup.done())
        release_shutdown.set()
        await cleanup

    async def test_triggered_cleanup_failure_is_not_silently_discarded(self) -> None:
        worker = CallWorker(Config(), object(), object())

        async def fail() -> None:
            raise RuntimeError("restart failed")

        worker._barge_in_triggered = True
        worker._barge_in_task = asyncio.create_task(fail())

        with self.assertRaisesRegex(RuntimeError, "restart failed"):
            await worker._cancel_barge_in_task()

    async def test_honors_stop_requested_before_agent_setup(self) -> None:
        agent_factory = Mock()
        worker = CallWorker(Config(), object(), object(), agent_factory=agent_factory)
        completed = []
        worker.call_completed.connect(lambda: completed.append(True))
        worker.request_stop()

        await worker._run_call()

        agent_factory.assert_not_called()
        self.assertEqual(completed, [True])


if __name__ == "__main__":
    unittest.main()
