from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from quack_norris.core import ErrorOutput, TextOutput, ToolCallOutput, ToolResultOutput
from quack_norris.core.llm import ToolResult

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
        self.assertIn("Always respond in English", calls[0]["system_prompt"])
        self.assertIn("automatic speech transcript", calls[0]["system_prompt"])
        self.assertIn("clarifying question", calls[0]["system_prompt"])
        self.assertIn("plain spoken text only", calls[0]["system_prompt"])
        self.assertIn("Never use Markdown", calls[0]["system_prompt"])
        self.assertFalse(await calls[0]["on_permission_request"](object()))

    async def test_advertises_available_worker_tools(self) -> None:
        calls = []

        async def agent_fn(**kwargs):
            calls.append(kwargs)
            return ""

        tools = [SimpleNamespace(name="list_projects"), SimpleNamespace(name="create_worker")]
        adapter = QuackNorrisConversationAgent(
            "test/model", agent_fn=agent_fn, tools_provider=lambda: tools
        )
        _ = [event async for event in adapter.respond((ConversationMessage("user", "What can you do?"),))]

        self.assertIs(calls[0]["tools"], tools)
        self.assertIn("list_projects", calls[0]["system_prompt"])
        self.assertIn("create_worker", calls[0]["system_prompt"])
        self.assertNotIn("no action tools", calls[0]["system_prompt"])

    async def test_logs_tool_names_and_status_without_arguments_or_results(self) -> None:
        async def agent_fn(**kwargs):
            await kwargs["on_output"](
                ToolCallOutput("fake-call", "list_projects", {"query": "private text", "sensitive": "FAKE-KEY-FOR-TESTING"}, False)
            )
            await kwargs["on_output"](
                ToolResultOutput("fake-call", "list_projects", ToolResult("private result"))
            )
            return ""

        adapter = QuackNorrisConversationAgent(
            "test/model",
            agent_fn=agent_fn,
            tools_provider=lambda: [SimpleNamespace(name="list_projects")],
        )
        with self.assertLogs("quack_yapper.agents.quack_norris", level="INFO") as captured:
            _ = [event async for event in adapter.respond((ConversationMessage("user", "Check projects"),))]

        output = "\n".join(captured.output)
        self.assertIn("list_projects", output)
        self.assertIn("fields=['query']", output)
        self.assertIn("result_bytes=14", output)
        self.assertNotIn("sensitive", output)
        self.assertNotIn("FAKE-KEY-FOR-TESTING", output)
        self.assertNotIn("private text", output)
        self.assertNotIn("private result", output)
        self.assertNotIn("fake-call", output)

    async def test_maps_provider_error_to_safe_adapter_error(self) -> None:
        async def agent_fn(**kwargs):
            await kwargs["on_output"](ErrorOutput("provider unavailable"))
            return ""

        adapter = QuackNorrisConversationAgent("test/model", agent_fn=agent_fn)

        with self.assertRaisesRegex(ConversationAgentError, "provider unavailable"):
            _ = [event async for event in adapter.respond((ConversationMessage("user", "Hi"),))]

    @patch("quack_yapper.agents.quack_norris.LLM")
    def test_prefers_quack_yapper_model_over_default(self, llm) -> None:
        llm.default_model.return_value = "default/model"

        adapter = QuackNorrisConversationAgent.from_global_config("preferred/model")

        self.assertEqual(adapter._model, "preferred/model")

    @patch("quack_yapper.agents.quack_norris.LLM")
    def test_defers_default_model_setup_to_response_loop(self, llm) -> None:
        adapter = QuackNorrisConversationAgent.from_global_config()

        llm.setup.assert_not_called()
        self.assertIsNone(adapter._model)
        self.assertTrue(adapter._manage_llm)

    @patch("quack_yapper.agents.quack_norris.LLM")
    async def test_closes_managed_provider_client_before_response_loop_ends(self, llm) -> None:
        client = SimpleNamespace(close=AsyncMock())
        llm._groups = {"ollama": [(SimpleNamespace(_client=client), None)]}
        llm.default_model.return_value = "ollama/test"

        async def agent_fn(**kwargs):
            await kwargs["on_output"](TextOutput("hello"))
            return "hello"

        adapter = QuackNorrisConversationAgent(None, agent_fn=agent_fn, manage_llm=True)
        chunks = [event.text async for event in adapter.respond((ConversationMessage("user", "Hi"),))]

        self.assertEqual(chunks, ["hello"])
        llm.setup.assert_called_once_with()
        client.close.assert_awaited_once_with()

    @patch("quack_yapper.agents.quack_norris.LLM")
    async def test_discovers_dynamic_models(self, llm) -> None:
        llm.default_model.return_value = "default/model"
        llm.available_models.return_value = ["default/model", "static/model"]
        llm.refresh_available_models = AsyncMock(
            return_value=["default/model", "ollama/qwen3:14b", "ollama/qwen3-embedding:0.6b"]
        )

        options = await QuackNorrisConversationAgent.discover_model_options()

        self.assertEqual(
            options,
            ("default/model", ["default/model", "ollama/qwen3:14b", "static/model"]),
        )
        llm.refresh_available_models.assert_awaited_once_with(force=True)

    @patch("quack_yapper.agents.quack_norris.LLM")
    async def test_retries_missing_dynamic_provider_once(self, llm) -> None:
        llm.default_model.return_value = "default/model"
        llm.configs.return_value = [SimpleNamespace(group="ollama", models=None)]
        llm.refresh_available_models = AsyncMock(
            side_effect=[
                ["default/model"],
                ["default/model", "ollama/qwen3:14b"],
            ]
        )

        options = await QuackNorrisConversationAgent.discover_model_options()

        self.assertEqual(options, ("default/model", ["default/model", "ollama/qwen3:14b"]))
        self.assertEqual(llm.refresh_available_models.await_count, 2)


if __name__ == "__main__":
    unittest.main()
