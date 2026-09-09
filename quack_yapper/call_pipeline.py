from __future__ import annotations

import asyncio
import re
from collections import deque
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Generic, TypeVar

from quack_yapper.conversation import CallBoundary, ConversationStore
from quack_yapper.interfaces import (
    AudioFrame,
    AudioPlayer,
    ConversationAgent,
    ConversationMessage,
    StreamingSpeechSynthesizer,
    UserTurnSource,
)

T = TypeVar("T")

DEFAULT_GREETING = "Hi there! Hope you are doing well. I am ready for your tasks."


class AbortableQueue(Generic[T]):
    def __init__(self, maxsize: int = 0) -> None:
        self._items: deque[T] = deque()
        self._abort: T | None = None
        self._maxsize = maxsize
        self._condition = asyncio.Condition()

    async def put(self, event: T) -> None:
        async with self._condition:
            await self._condition.wait_for(
                lambda: not self._maxsize or len(self._items) < self._maxsize
            )
            self._items.append(event)
            self._condition.notify_all()

    async def get(self) -> T:
        async with self._condition:
            await self._condition.wait_for(lambda: self._abort is not None or self._items)
            if self._abort is not None:
                event, self._abort = self._abort, None
            else:
                event = self._items.popleft()
            self._condition.notify_all()
            return event

    async def abort(self, event: T, clear_pending: bool = True) -> None:
        async with self._condition:
            if clear_pending:
                self._items.clear()
            self._abort = event
            self._condition.notify_all()

    async def await_abort(self) -> T:
        async with self._condition:
            await self._condition.wait_for(lambda: self._abort is not None)
            event, self._abort = self._abort, None
            self._condition.notify_all()
            return event


@dataclass(frozen=True, slots=True)
class CallStarted:
    pass


@dataclass(frozen=True, slots=True)
class CallEnded:
    pass


@dataclass(frozen=True, slots=True)
class Shutdown:
    pass


@dataclass(frozen=True, slots=True)
class UserSpeechStarted:
    pass


@dataclass(frozen=True, slots=True)
class TranscriptPart:
    text: str


@dataclass(frozen=True, slots=True)
class UserTurnEnd:
    pass


@dataclass(frozen=True, slots=True)
class ResponseText:
    text: str


@dataclass(frozen=True, slots=True)
class ResponseEnd:
    pass


@dataclass(frozen=True, slots=True)
class ResponseAborted:
    pass


@dataclass(frozen=True, slots=True)
class AudioSentence:
    text: str
    frames: tuple[AudioFrame, ...]


@dataclass(frozen=True, slots=True)
class AudioEnd:
    pass


@dataclass(frozen=True, slots=True)
class AudioAborted:
    pass


@dataclass(frozen=True, slots=True)
class SentencePlayed:
    text: str


@dataclass(frozen=True, slots=True)
class PlaybackCompleted:
    pass


@dataclass(frozen=True, slots=True)
class PlaybackAborted:
    pass


InputEvent = CallStarted | CallEnded | Shutdown | UserSpeechStarted | TranscriptPart | UserTurnEnd
ResponseEvent = ResponseText | ResponseEnd | ResponseAborted | Shutdown
AudioEvent = AudioSentence | AudioEnd | AudioAborted | Shutdown
PlaybackEvent = SentencePlayed | PlaybackCompleted | PlaybackAborted | Shutdown


class InputActor:
    def __init__(
        self,
        commands: AbortableQueue[CallStarted | CallEnded | Shutdown],
        output: AbortableQueue[InputEvent],
        turn_source: UserTurnSource,
    ) -> None:
        self._commands = commands
        self._output = output
        self._turn_source = turn_source

    async def run(self) -> None:
        while True:
            command = await self._commands.get()
            if isinstance(command, Shutdown):
                await self._output.abort(Shutdown())
                return
            if not isinstance(command, CallStarted):
                continue
            await self._output.put(command)
            if not await self._run_call():
                return

    async def _run_call(self) -> bool:
        while True:
            stream = self._turn_source.capture_turn()
            next_part = asyncio.create_task(anext(stream))
            speech = asyncio.create_task(self._turn_source.wait_for_speech())
            command = asyncio.create_task(self._commands.get())
            try:
                while True:
                    waiters = {next_part, command}
                    if speech is not None:
                        waiters.add(speech)
                    done, _ = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
                    if command in done:
                        value = command.result()
                        await self._turn_source.stop()
                        for task in (next_part, speech):
                            if task is not None and not task.done():
                                task.cancel()
                        await asyncio.gather(
                            *(task for task in (next_part, speech) if task is not None),
                            return_exceptions=True,
                        )
                        close = getattr(stream, "aclose", None)
                        if close is not None:
                            await close()
                        if isinstance(value, Shutdown):
                            await self._output.abort(Shutdown())
                            return False
                        await self._output.abort(CallEnded())
                        return True
                    if speech is not None and speech in done:
                        await self._output.abort(UserSpeechStarted(), clear_pending=False)
                        speech = None
                    if next_part in done:
                        try:
                            text = next_part.result()
                        except StopAsyncIteration:
                            await self._output.put(UserTurnEnd())
                            break
                        await self._output.put(TranscriptPart(text))
                        next_part = asyncio.create_task(anext(stream))
            finally:
                for task in (next_part, speech, command):
                    if task is not None and not task.done():
                        task.cancel()
                await asyncio.gather(
                    *(task for task in (next_part, speech, command) if task is not None),
                    return_exceptions=True,
                )


class AgentActor:
    def __init__(
        self,
        input_queue: AbortableQueue[InputEvent],
        response_queue: AbortableQueue[ResponseEvent],
        playback_queue: AbortableQueue[PlaybackEvent],
        agent_factory: Callable[[], ConversationAgent],
        conversation: ConversationStore,
        greeting: str,
        state_callback: Callable[[str], None],
    ) -> None:
        self._input = input_queue
        self._responses = response_queue
        self._playback = playback_queue
        self._agent_factory = agent_factory
        self._conversation = conversation
        self._greeting = greeting
        self._state_callback = state_callback
        self._call_active = False
        self._call_end_pending = False
        self._generating = False
        self._response_started = False
        self._response_open = False
        self._user_parts: list[str] = []
        self._user_turn_ready = False
        self._heard_parts: list[str] = []
        self._stream: AsyncIterator | None = None
        self._next_token: asyncio.Task | None = None
        self._cleanup_tasks: set[asyncio.Task] = set()

    async def run(self) -> None:
        input_task = asyncio.create_task(self._input.get())
        playback_task = asyncio.create_task(self._playback.get())
        try:
            while True:
                waiters = {input_task, playback_task}
                if self._next_token is not None:
                    waiters.add(self._next_token)
                done, _ = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
                if input_task in done:
                    event = input_task.result()
                    input_task = asyncio.create_task(self._input.get())
                    if isinstance(event, Shutdown):
                        await self._abort_generation()
                        await self._responses.abort(Shutdown())
                        return
                    await self._handle_input(event)
                if playback_task in done:
                    event = playback_task.result()
                    playback_task = asyncio.create_task(self._playback.get())
                    await self._handle_playback(event)
                if self._next_token is not None and self._next_token in done:
                    await self._handle_llm_result(self._next_token)
                await self._maybe_start_generation()
        finally:
            for task in (input_task, playback_task, self._next_token):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(
                *(task for task in (input_task, playback_task, self._next_token) if task is not None),
                *self._cleanup_tasks,
                return_exceptions=True,
            )

    async def _handle_input(self, event: InputEvent) -> None:
        if isinstance(event, CallStarted):
            self._call_active = True
            self._conversation.append(CallBoundary("call_started"))
            self._heard_parts = []
            self._response_open = True
            self._state_callback("speaking")
            await self._responses.put(ResponseText(self._greeting))
            await self._responses.put(ResponseEnd())
        elif isinstance(event, CallEnded):
            await self._abort_generation()
            self._call_active = False
            if self._response_open:
                self._call_end_pending = True
                await self._responses.abort(ResponseAborted())
            else:
                self._conversation.append(CallBoundary("call_ended"))
        elif isinstance(event, UserSpeechStarted) and self._response_open:
            await self._abort_generation()
            await self._responses.abort(ResponseAborted())
        elif isinstance(event, TranscriptPart):
            self._user_parts.append(event.text)
        elif isinstance(event, UserTurnEnd):
            text = "".join(self._user_parts)
            self._user_parts = []
            if text.strip():
                self._conversation.append(ConversationMessage("user", text))
                self._user_turn_ready = True

    async def _handle_playback(self, event: PlaybackEvent) -> None:
        if isinstance(event, SentencePlayed):
            self._heard_parts.append(event.text)
        elif isinstance(event, (PlaybackCompleted, PlaybackAborted)):
            text = " ".join(self._heard_parts).strip()
            if isinstance(event, PlaybackAborted):
                text = f"{text}\n---interrupted---".strip()
            if text:
                self._conversation.append(ConversationMessage("assistant", text))
            self._heard_parts = []
            self._response_open = False
            if self._call_end_pending:
                self._call_end_pending = False
                self._conversation.append(CallBoundary("call_ended"))
            else:
                self._state_callback("listening")

    async def _maybe_start_generation(self) -> None:
        if not self._call_active or not self._user_turn_ready or self._response_open:
            return
        self._user_turn_ready = False
        self._generating = True
        self._response_started = False
        self._response_open = True
        self._state_callback("thinking")
        self._stream = self._agent_factory().respond(self._conversation.messages())
        self._next_token = asyncio.create_task(anext(self._stream))

    async def _handle_llm_result(self, task: asyncio.Task) -> None:
        self._next_token = None
        if not self._generating:
            return
        try:
            token = task.result()
        except StopAsyncIteration:
            self._generating = False
            await self._responses.put(ResponseEnd())
            return
        if not self._response_started:
            self._response_started = True
            self._state_callback("speaking")
        await self._responses.put(ResponseText(token.text))
        self._next_token = asyncio.create_task(anext(self._stream))

    async def _abort_generation(self) -> None:
        self._generating = False
        task, stream = self._next_token, self._stream
        self._next_token = None
        self._stream = None
        if task is not None and not task.done():
            task.cancel()

        async def cleanup() -> None:
            if task is not None:
                await asyncio.gather(task, return_exceptions=True)
            if stream is not None:
                close = getattr(stream, "aclose", None)
                if close is not None:
                    await close()

        cleanup_task = asyncio.create_task(cleanup())
        self._cleanup_tasks.add(cleanup_task)
        cleanup_task.add_done_callback(self._cleanup_tasks.discard)


class TTSActor:
    def __init__(
        self,
        response_queue: AbortableQueue[ResponseEvent],
        audio_queue: AbortableQueue[AudioEvent],
        synthesizer: StreamingSpeechSynthesizer,
    ) -> None:
        self._responses = response_queue
        self._audio = audio_queue
        self._synthesizer = synthesizer
        self._buffer = ""

    async def run(self) -> None:
        while True:
            event = await self._responses.get()
            if isinstance(event, Shutdown):
                await self._audio.abort(Shutdown())
                return
            if isinstance(event, ResponseAborted):
                self._buffer = ""
                await self._audio.abort(AudioAborted())
                continue
            if isinstance(event, ResponseText):
                self._buffer += event.text
                while sentence := _pop_sentence(self):
                    if not await self._synthesize(sentence):
                        break
            elif isinstance(event, ResponseEnd):
                if self._buffer.strip() and not await self._synthesize(self._take_buffer()):
                    continue
                await self._audio.put(AudioEnd())

    async def _synthesize(self, sentence: str) -> bool:
        synthesis = asyncio.create_task(_collect_audio(self._synthesizer, sentence))
        abort = asyncio.create_task(self._responses.await_abort())
        done, _ = await asyncio.wait({synthesis, abort}, return_when=asyncio.FIRST_COMPLETED)
        if abort in done:
            event = abort.result()
            self._buffer = ""
            await self._audio.abort(AudioAborted())
            await asyncio.gather(synthesis, return_exceptions=True)
            return False
        abort.cancel()
        await asyncio.gather(abort, return_exceptions=True)
        audio = AudioSentence(sentence, synthesis.result())
        publish = asyncio.create_task(self._audio.put(audio))
        abort = asyncio.create_task(self._responses.await_abort())
        done, _ = await asyncio.wait({publish, abort}, return_when=asyncio.FIRST_COMPLETED)
        if abort in done:
            publish.cancel()
            await asyncio.gather(publish, return_exceptions=True)
            self._buffer = ""
            await self._audio.abort(AudioAborted())
            return False
        abort.cancel()
        await asyncio.gather(abort, return_exceptions=True)
        return True

    def _take_buffer(self) -> str:
        text, self._buffer = self._buffer.strip(), ""
        return re.sub(r"[*_`#]+", "", text).strip()


class PlaybackActor:
    def __init__(
        self,
        audio_queue: AbortableQueue[AudioEvent],
        playback_queue: AbortableQueue[PlaybackEvent],
        player: AudioPlayer,
    ) -> None:
        self._audio = audio_queue
        self._playback = playback_queue
        self._player = player

    async def run(self) -> None:
        while True:
            event = await self._audio.get()
            if isinstance(event, Shutdown):
                await self._player.stop()
                await self._playback.abort(Shutdown())
                return
            if isinstance(event, AudioSentence):
                await self._player.play(_frames(event.frames))
                await self._playback.put(SentencePlayed(event.text))
            elif isinstance(event, AudioEnd):
                await self._playback.put(PlaybackCompleted())
            elif isinstance(event, AudioAborted):
                await self._playback.put(PlaybackAborted())


class CallPipeline:
    def __init__(
        self,
        turn_source: UserTurnSource,
        agent_factory: Callable[[], ConversationAgent],
        synthesizer: StreamingSpeechSynthesizer,
        player: AudioPlayer,
        conversation: ConversationStore,
        greeting: str,
        state_callback: Callable[[str], None],
    ) -> None:
        self._commands: AbortableQueue[CallStarted | CallEnded | Shutdown] = AbortableQueue()
        self._input: AbortableQueue[InputEvent] = AbortableQueue()
        self._responses: AbortableQueue[ResponseEvent] = AbortableQueue()
        self._audio: AbortableQueue[AudioEvent] = AbortableQueue(maxsize=1)
        self._playback: AbortableQueue[PlaybackEvent] = AbortableQueue()
        self._actors = (
            InputActor(self._commands, self._input, turn_source),
            AgentActor(
                self._input,
                self._responses,
                self._playback,
                agent_factory,
                conversation,
                greeting,
                state_callback,
            ),
            TTSActor(self._responses, self._audio, synthesizer),
            PlaybackActor(self._audio, self._playback, player),
        )
        self._tasks: tuple[asyncio.Task, ...] = ()

    async def start(self) -> None:
        if not self._tasks:
            self._tasks = tuple(asyncio.create_task(actor.run()) for actor in self._actors)

    async def start_call(self) -> None:
        await self.start()
        await self._commands.put(CallStarted())

    async def end_call(self) -> None:
        await self._commands.abort(CallEnded())

    async def shutdown(self) -> None:
        if not self._tasks:
            return
        tasks, self._tasks = self._tasks, ()
        await self._commands.abort(Shutdown())
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


async def _collect_audio(
    synthesizer: StreamingSpeechSynthesizer,
    sentence: str,
) -> tuple[AudioFrame, ...]:
    synthesize_sentence = getattr(synthesizer, "synthesize_sentence", None)
    if synthesize_sentence is not None:
        return await synthesize_sentence(sentence)

    async def text():
        yield sentence

    return tuple([frame async for frame in synthesizer.synthesize(text())])


async def _frames(frames: tuple[AudioFrame, ...]):
    for frame in frames:
        yield frame


def _pop_sentence(actor: TTSActor) -> str:
    match = re.search(r"[.!?](?:\s+|$)", actor._buffer)
    if match is None and len(actor._buffer) < 180:
        return ""
    boundary = match.end() if match is not None else actor._buffer.rfind(" ", 0, 181)
    if boundary <= 0:
        boundary = min(len(actor._buffer), 180)
    sentence = actor._buffer[:boundary].strip()
    actor._buffer = actor._buffer[boundary:].lstrip()
    return re.sub(r"[*_`#]+", "", sentence).strip()
