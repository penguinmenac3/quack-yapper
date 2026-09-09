from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from quack_yapper.call import AssistantText, AssistantTurnEnd, CallController, UserText, UserTurnEnd
from quack_yapper.conversation import CallBoundary, ConversationStore
from quack_yapper.interfaces import AgentText, ConversationMessage


class _TurnSource:
    def __init__(self) -> None:
        self.calls = 0
        self.stopped = asyncio.Event()

    async def prepare_turn(self) -> None:
        pass

    async def wait_for_speech(self) -> None:
        await asyncio.Event().wait()

    async def capture_turn(self):
        self.calls += 1
        if self.calls == 1:
            yield "hello"
            return
        await self.stopped.wait()

    async def stop(self) -> None:
        self.stopped.set()


class _Agent:
    def __init__(self) -> None:
        self.histories = []

    async def respond(self, messages):
        self.histories.append(list(messages))
        yield AgentText("Hi ")
        yield AgentText("there")


class CallControllerTests(unittest.IsolatedAsyncioTestCase):
    async def test_greets_each_call_and_persists_greeting(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = ConversationStore(Path(temp_dir) / "conversation.jsonl")
            controller = CallController(_TurnSource(), _Agent(), store, greeting="Hello there.")
            events = []

            async for event in controller.run():
                events.append(event)
                if isinstance(event, AssistantTurnEnd):
                    await controller.stop()

            self.assertEqual(
                events,
                [AssistantText("Hello there."), AssistantTurnEnd("Hello there.")],
            )
            self.assertEqual(
                store.records(),
                [
                    CallBoundary("call_started"),
                    ConversationMessage("assistant", "Hello there."),
                    CallBoundary("call_ended"),
                ],
            )

    async def test_interrupts_agent_without_ending_call(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = ConversationStore(Path(temp_dir) / "conversation.jsonl")
            controller = CallController(_TurnSource(), _Agent(), store, greeting="")
            events = []

            async for event in controller.run():
                events.append(event)
                if isinstance(event, UserTurnEnd):
                    await controller.interrupt()
                if isinstance(event, AssistantTurnEnd):
                    self.assertTrue(controller.active)
                    await controller.stop()

            self.assertFalse(any(isinstance(event, AssistantText) for event in events))
            self.assertEqual(store.messages(), [ConversationMessage("user", "hello")])

    async def test_runs_turn_and_preserves_continuous_history(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = ConversationStore(Path(temp_dir) / "conversation.jsonl")
            store.append(ConversationMessage("user", "Earlier"))
            turns = _TurnSource()
            agent = _Agent()
            controller = CallController(turns, agent, store, greeting="")
            events = []

            async for event in controller.run():
                events.append(event)
                if isinstance(event, AssistantTurnEnd):
                    await controller.stop()

            self.assertEqual(
                [type(event) for event in events],
                [UserText, UserTurnEnd, AssistantText, AssistantText, AssistantTurnEnd],
            )
            self.assertEqual([message.content for message in agent.histories[0]], ["Earlier", "hello"])
            self.assertEqual(
                store.records(),
                [
                    ConversationMessage("user", "Earlier"),
                    CallBoundary("call_started"),
                    ConversationMessage("user", "hello"),
                    ConversationMessage("assistant", "Hi there"),
                    CallBoundary("call_ended"),
                ],
            )
            self.assertFalse(controller.active)


if __name__ == "__main__":
    unittest.main()
