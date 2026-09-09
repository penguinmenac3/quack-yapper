from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from quack_yapper.call import AssistantText, AssistantTurnEnd, UserText, UserTurnEnd
from quack_yapper.config import Config
from quack_yapper.desktop.qt_call import CallWorker


class _Controller:
    async def run(self):
        yield UserText("hello")
        yield UserTurnEnd("hello")
        yield AssistantText("hi")
        yield AssistantTurnEnd("hi")

    async def stop(self) -> None:
        pass


class CallWorkerTests(unittest.IsolatedAsyncioTestCase):
    @patch("quack_yapper.desktop.qt_call.configured_call", return_value=_Controller())
    async def test_bridges_call_events_to_qt_signals(self, compose) -> None:
        agent = object()
        config = Config()
        config.agent.model = "preferred/model"
        agent_factory = Mock(return_value=agent)
        worker = CallWorker(config, object(), object(), agent_factory=agent_factory)
        states = []
        user_text = []
        assistant_text = []
        completed = []
        worker.state_changed.connect(states.append)
        worker.user_text_received.connect(user_text.append)
        worker.assistant_text_received.connect(assistant_text.append)
        worker.call_completed.connect(lambda: completed.append(True))

        await worker._run_call()

        self.assertEqual(states, ["listening", "thinking", "responding", "listening"])
        self.assertEqual(user_text, ["hello"])
        self.assertEqual(assistant_text, ["hi"])
        self.assertEqual(completed, [True])
        self.assertIs(compose.call_args.args[2], agent)
        agent_factory.assert_called_once_with("preferred/model")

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
