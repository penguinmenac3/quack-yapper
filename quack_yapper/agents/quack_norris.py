from __future__ import annotations

import asyncio
import inspect
from collections.abc import AsyncIterator, Sequence
from typing import Any

from quack_norris.core import ErrorOutput, LLM, TextOutput, agent
from quack_norris.core.llm import AssistantMessage, UserMessage

from quack_yapper.interfaces import AgentText, ConversationMessage

_SYSTEM_PROMPT = """You are Quack Yapper, an American foreground voice assistant.
Always respond in English, even when the user speaks another language. You may understand other languages, but English is your only spoken language.
Every user message is an automatic speech transcript and may contain missing, duplicated, or incorrectly recognized words. Infer obvious corrections from context without calling attention to minor errors. If the intended meaning is materially unclear, ask a concise clarifying question. Prefer offering likely interpretations or short rephrasings instead of asking the user to repeat the same words.
Respond naturally and concisely in language suitable for speech.
Output plain spoken text only. Never use Markdown, headings, tables, bullet markers, emphasis markers, code fences, or other visual formatting. The response will be read aloud, so write exactly what should be spoken.
You currently have no action tools, so never claim that you performed an external action.
"""
_END = object()


class ConversationAgentError(RuntimeError):
    pass


class QuackNorrisConversationAgent:
    def __init__(
        self,
        model: str | None,
        system_prompt: str = _SYSTEM_PROMPT,
        agent_fn: Any = agent,
        manage_llm: bool = False,
    ) -> None:
        if not model and not manage_llm:
            raise ValueError("model must not be empty")
        self._model = model
        self._system_prompt = system_prompt
        self._agent_fn = agent_fn
        self._manage_llm = manage_llm

    @classmethod
    def from_global_config(cls, preferred_model: str | None = None) -> QuackNorrisConversationAgent:
        return cls(preferred_model, manage_llm=True)

    @staticmethod
    async def discover_model_options() -> tuple[str | None, list[str]]:
        LLM.setup()
        try:
            configured_models = LLM.available_models()
            discovered_models = await LLM.refresh_available_models(force=True)
            dynamic_groups = {config.group for config in LLM.configs() if config.models is None}
            if any(
                not any(model.startswith(f"{group}/") for model in discovered_models)
                for group in dynamic_groups
            ):
                discovered_models = await LLM.refresh_available_models(force=True)
            models = sorted(set(configured_models) | set(discovered_models), key=str.casefold)
            return LLM.default_model(), [model for model in models if _is_chat_model(model)]
        finally:
            await _close_llm_clients()

    def respond(self, messages: Sequence[ConversationMessage], /) -> AsyncIterator[AgentText]:
        return self._respond(messages)

    async def _respond(self, messages: Sequence[ConversationMessage]) -> AsyncIterator[AgentText]:
        if self._manage_llm:
            LLM.setup()
        model = self._model or LLM.default_model()
        if not model:
            if self._manage_llm:
                await _close_llm_clients()
            raise ConversationAgentError("Quack Norris has no default model configured")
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
                    model=model,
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
            if self._manage_llm:
                await _close_llm_clients()


async def _close_llm_clients() -> None:
    seen: set[int] = set()
    for providers in LLM._groups.values():
        for provider, _models in providers:
            client = getattr(provider, "_client", None)
            if client is None or id(client) in seen:
                continue
            seen.add(id(client))
            close = getattr(client, "close", None) or getattr(client, "aclose", None)
            if close is None:
                continue
            try:
                result = close()
                if inspect.isawaitable(result):
                    await result
            except Exception:
                pass


def _is_chat_model(model: str) -> bool:
    lowered = model.casefold()
    return "embed" not in lowered and "trajectory-compaction" not in lowered


async def _deny_permission() -> bool:
    return False
