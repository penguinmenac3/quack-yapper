from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from typing import Any

from quack_norris.core import ErrorOutput, LLM, TextOutput, agent
from quack_norris.core.llm import AssistantMessage, UserMessage

from quack_yapper.interfaces import AgentText, ConversationMessage

_SYSTEM_PROMPT = """You are the foreground voice assistant for Quack Yapper.
Respond naturally and concisely in language suitable for speech.
Avoid markdown and long enumerations unless the user explicitly asks for them.
You currently have no action tools, so never claim that you performed an external action.
"""
_END = object()


class ConversationAgentError(RuntimeError):
    pass


class QuackNorrisConversationAgent:
    def __init__(
        self,
        model: str,
        system_prompt: str = _SYSTEM_PROMPT,
        agent_fn: Any = agent,
    ) -> None:
        if not model:
            raise ValueError("model must not be empty")
        self._model = model
        self._system_prompt = system_prompt
        self._agent_fn = agent_fn

    @classmethod
    def from_global_config(cls) -> QuackNorrisConversationAgent:
        LLM.setup()
        model = LLM.default_model()
        if not model:
            raise ConversationAgentError("Quack Norris has no default model configured")
        return cls(model)

    def respond(self, messages: Sequence[ConversationMessage], /) -> AsyncIterator[AgentText]:
        return self._respond(messages)

    async def _respond(self, messages: Sequence[ConversationMessage]) -> AsyncIterator[AgentText]:
        history = [
            UserMessage(content=message.content)
            if message.role == "user"
            else AssistantMessage(content=message.content)
            for message in messages
        ]
        output: asyncio.Queue[AgentText | ConversationAgentError | object] = asyncio.Queue()

        async def on_output(item: Any) -> None:
            if isinstance(item, TextOutput) and item.text:
                await output.put(AgentText(item.text))
            elif isinstance(item, ErrorOutput):
                await output.put(ConversationAgentError(item.message))

        async def run() -> None:
            try:
                await self._agent_fn(
                    model=self._model,
                    system_prompt=self._system_prompt,
                    tools=[],
                    chat_history=history,
                    on_permission_request=lambda _request: _deny_permission(),
                    on_output=on_output,
                )
            except Exception:
                await output.put(ConversationAgentError("Foreground agent failed"))
            finally:
                await output.put(_END)

        task = asyncio.create_task(run())
        try:
            while True:
                item = await output.get()
                if item is _END:
                    break
                if isinstance(item, ConversationAgentError):
                    raise item
                yield item
            await task
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def _deny_permission() -> bool:
    return False
