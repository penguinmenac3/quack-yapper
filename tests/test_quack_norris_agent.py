from __future__ import annotations

import unittest
from unittest.mock import patch

from quack_norris.core import ErrorOutput, TextOutput

from quack_yapper.agents.quack_norris import ConversationAgentError, QuackNorrisConversationAgent
from quack_yapper.interfaces import ConversationMessage


class QuackNorrisConversationAgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_streams_text_and_maps_portable_history(self) -> None:
        calls = []

        async def agent_fn(**kwargs):
            calls.append(kwargs)
            await kwargs["on_output"](TextOutput("Hello "))
            await kwargs["on_output"](TextOutput("there"))
            return "Hello there"

        adapter = QuackNorrisConversationAgent("test/model", agent_fn=agent_fn)
        messages = (
            ConversationMessage("user", "Hi"),
            ConversationMessage("assistant", "Hello"),
            ConversationMessage("user", "How are you?"),
        )

        chunks = [event.text async for event in adapter.respond(messages)]

        self.assertEqual(chunks, ["Hello ", "there"])
        self.assertEqual([message.role for message in calls[0]["chat_history"]], ["user", "assistant", "user"])
        self.assertEqual(calls[0]["tools"], [])
        self.assertFalse(await calls[0]["on_permission_request"](object()))

    async def test_maps_provider_error_to_safe_adapter_error(self) -> None:
        async def agent_fn(**kwargs):
            await kwargs["on_output"](ErrorOutput("provider unavailable"))
            return ""

        adapter = QuackNorrisConversationAgent("test/model", agent_fn=agent_fn)

        with self.assertRaisesRegex(ConversationAgentError, "provider unavailable"):
            _ = [event async for event in adapter.respond((ConversationMessage("user", "Hi"),))]

    @patch("quack_yapper.agents.quack_norris.LLM")
    def test_loads_default_model_from_quack_norris_config(self, llm) -> None:
        llm.default_model.return_value = "ollama/test"

        adapter = QuackNorrisConversationAgent.from_global_config()

        llm.setup.assert_called_once_with()
        self.assertEqual(adapter._model, "ollama/test")


if __name__ == "__main__":
    unittest.main()
