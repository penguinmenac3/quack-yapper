from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass

from quack_yapper.conversation import CallBoundary, ConversationStore
from quack_yapper.interfaces import AgentText, ConversationAgent, ConversationMessage, UserTurnSource

_INTERRUPTED = "---interrupted---"
_GREETING = "Hi there! Hope you are doing well. I am ready for your tasks."


@dataclass(frozen=True, slots=True)
class UserText:
    text: str


@dataclass(frozen=True, slots=True)
class UserTurnEnd:
    text: str


@dataclass(frozen=True, slots=True)
class AssistantText:
    text: str


@dataclass(frozen=True, slots=True)
class AssistantTurnEnd:
    text: str


CallEvent = UserText | UserTurnEnd | AssistantText | AssistantTurnEnd


class CallController:
    def __init__(
        self,
        turn_source: UserTurnSource,
        agent: ConversationAgent,
        conversation: ConversationStore,
        greeting: str = _GREETING,
    ) -> None:
        self._turn_source = turn_source
        self._agent = agent
        self._conversation = conversation
        self._greeting = greeting
        self._active = False
        self._stop_event = asyncio.Event()
        self._interrupt_event = asyncio.Event()

    @property
    def active(self) -> bool:
        return self._active

    def run(self) -> AsyncIterator[CallEvent]:
        return self._run()

    async def _run(self) -> AsyncIterator[CallEvent]:
        if self._active:
            raise RuntimeError("call is already active")
        self._active = True
        self._stop_event.clear()
        started = False
        try:
            self._conversation.append(CallBoundary("call_started"))
            started = True
            await self._turn_source.prepare_turn()
            if self._greeting:
                self._conversation.append(ConversationMessage("assistant", self._greeting))
                yield AssistantText(self._greeting)
                yield AssistantTurnEnd(self._greeting)
            while self._active:
                user_chunks: list[str] = []
                async for text in self._turn_source.capture_turn():
                    if not self._active:
                        break
                    user_chunks.append(text)
                    yield UserText(text)
                if not self._active:
                    break
                user_text = "".join(user_chunks)
                if not user_text.strip():
                    continue
                self._conversation.append(ConversationMessage("user", user_text))
                await self._turn_source.prepare_turn()
                self._interrupt_event.clear()
                yield UserTurnEnd(user_text)

                assistant_chunks: list[str] = []
                async for event in self._agent_until_stopped(self._conversation.messages()):
                    assistant_chunks.append(event.text)
                    yield AssistantText(event.text)
                assistant_text = "".join(assistant_chunks)
                if not self._active:
                    if assistant_text:
                        self._conversation.append(
                            ConversationMessage("assistant", f"{assistant_text}\n{_INTERRUPTED}")
                        )
                    break
                if self._interrupt_event.is_set():
                    if assistant_text:
                        self._conversation.append(
                            ConversationMessage("assistant", f"{assistant_text}\n{_INTERRUPTED}")
                        )
                    yield AssistantTurnEnd(assistant_text)
                    continue
                if assistant_text:
                    self._conversation.append(ConversationMessage("assistant", assistant_text))
                yield AssistantTurnEnd(assistant_text)
        finally:
            try:
                await self._turn_source.stop()
            finally:
                self._active = False
                if started:
                    self._conversation.append(CallBoundary("call_ended"))

    async def wait_for_barge_in(self) -> None:
        await self._turn_source.wait_for_speech()

    async def interrupt(self) -> None:
        self._interrupt_event.set()

    async def stop(self) -> None:
        self._active = False
        self._stop_event.set()
        await self._turn_source.stop()

    async def _agent_until_stopped(
        self,
        messages: list[ConversationMessage],
    ) -> AsyncIterator[AgentText]:
        stream = self._agent.respond(messages)
        stop_waiter = asyncio.create_task(self._stop_event.wait())
        interrupt_waiter = asyncio.create_task(self._interrupt_event.wait())
        try:
            while True:
                next_event = asyncio.create_task(anext(stream))
                done, _ = await asyncio.wait(
                    {next_event, stop_waiter, interrupt_waiter},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if stop_waiter in done or interrupt_waiter in done:
                    next_event.cancel()
                    await asyncio.gather(next_event, return_exceptions=True)
                    close = getattr(stream, "aclose", None)
                    if close is not None:
                        await close()
                    return
                try:
                    yield next_event.result()
                except StopAsyncIteration:
                    return
        finally:
            for waiter in (stop_waiter, interrupt_waiter):
                if not waiter.done():
                    waiter.cancel()
            await asyncio.gather(stop_waiter, interrupt_waiter, return_exceptions=True)
