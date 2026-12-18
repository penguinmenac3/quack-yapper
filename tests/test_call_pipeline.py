from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from quack_yapper.call_pipeline import (
    AbortableQueue,
    AgentActor,
    AudioAborted,
    AudioForceAborted,
    AudioSentence,
    CallEnded,
    CallStarted,
    InputActor,
    PlaybackAborted,
    PlaybackActor,
    PlaybackCompleted,
    PlaybackStarted,
    ResponseAborted,
    ResponseEnd,
    ResponseText,
    SentencePlayed,
    Shutdown,
    TranscriptPart,
    TTSActor,
    UserSpeechStarted,
    UserTurnEnd,
    _pop_sentence,
)
from quack_yapper.conversation import ConversationStore
from quack_yapper.interfaces import AgentText, AudioFrame, ConversationMessage

_FRAME = AudioFrame(b"\x00\x00", 22_050)


async def _frames(*frames: AudioFrame):
    for frame in frames:
        yield frame


class _Synthesizer:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def synthesize(self, text):
        async for _ in text:
            self.started.set()
            await self.release.wait()
            yield _FRAME


class _Player:
    def __init__(self, blocking: bool = False) -> None:
        self.played = []
        self.stopped = False
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        if not blocking:
            self.release.set()

    async def play(self, audio) -> None:
        self.started.set()
        await self.release.wait()
        self.played.append([frame async for frame in audio])

    async def stop(self) -> None:
        self.stopped = True
        self.release.set()


class _TurnSource:
    def __init__(self) -> None:
        self.starts = 0
        self.started = asyncio.Event()
        self._stopped = asyncio.Event()

    async def prepare_turn(self) -> None:
        pass

    async def wait_for_speech(self) -> None:
        await asyncio.Event().wait()

    async def capture_turn(self):
        self.starts += 1
        self._stopped = asyncio.Event()
        self.started.set()
        await self._stopped.wait()
        if False:
            yield ""

    async def stop(self) -> None:
        self._stopped.set()


class _Agent:
    async def respond(self, _messages):
        yield AgentText("generated but not necessarily heard")


class AbortableQueueTests(unittest.IsolatedAsyncioTestCase):
    async def test_abort_clears_data_and_has_priority(self) -> None:
        queue = AbortableQueue[str]()
        await queue.put("old")

        await queue.abort("abort")
        await queue.put("new")

        self.assertEqual(await queue.get(), "abort")
        self.assertEqual(await queue.get(), "new")

    async def test_abort_waiter_leaves_normal_head_untouched(self) -> None:
        queue = AbortableQueue[str]()
        await queue.put("normal")
        waiter = asyncio.create_task(queue.await_abort())
        await asyncio.sleep(0)
        self.assertFalse(waiter.done())

        await queue.abort("abort", clear_pending=False)

        self.assertEqual(await waiter, "abort")
        self.assertEqual(await queue.get(), "normal")


class InputActorTests(unittest.IsolatedAsyncioTestCase):
    async def test_survives_end_and_start_of_second_call(self) -> None:
        commands = AbortableQueue()
        output = AbortableQueue()
        turns = _TurnSource()
        actor = InputActor(commands, output, turns)
        task = asyncio.create_task(actor.run())

        await commands.put(CallStarted())
        self.assertIsInstance(await output.get(), CallStarted)
        await turns.started.wait()
        await commands.abort(CallEnded())
        self.assertIsInstance(await output.get(), CallEnded)

        turns.started.clear()
        await commands.put(CallStarted())
        self.assertIsInstance(await output.get(), CallStarted)
        await turns.started.wait()
        self.assertGreaterEqual(turns.starts, 2)

        await commands.abort(Shutdown())
        self.assertIsInstance(await output.get(), Shutdown)
        await task


class AgentActorTests(unittest.IsolatedAsyncioTestCase):
    async def test_speech_barrier_opens_after_sentence_and_closes_on_interruption(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            barrier = asyncio.Event()
            actor = AgentActor(
                AbortableQueue(), AbortableQueue(), AbortableQueue(),
                _Agent, ConversationStore(Path(temp_dir) / "conversation.jsonl"),
                "Greeting.", lambda _state: None, barrier,
            )
            await actor._handle_input(CallStarted())
            self.assertFalse(barrier.is_set())
            await actor._handle_playback(SentencePlayed("Audible preamble."))
            self.assertTrue(barrier.is_set())
            await actor._handle_input(UserSpeechStarted())
            self.assertFalse(barrier.is_set())
            await actor._handle_playback(PlaybackAborted())
            self.assertFalse(barrier.is_set())

    async def test_barrier_opens_during_response_before_generation_ends(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            barrier = asyncio.Event()
            actor = AgentActor(
                AbortableQueue(), AbortableQueue(), AbortableQueue(),
                _Agent, ConversationStore(Path(temp_dir) / "conversation.jsonl"),
                "Greeting.", lambda _state: None, barrier,
            )
            actor._call_active = True
            actor._user_turn_ready = True
            await actor._maybe_start_generation()
            self.assertFalse(barrier.is_set())
            await actor._handle_playback(SentencePlayed("I will investigate."))
            self.assertTrue(barrier.is_set())
            await actor._abort_generation()

    async def test_prefixes_user_turn_that_interrupts_audible_playback(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = ConversationStore(Path(temp_dir) / "conversation.jsonl")
            actor = AgentActor(
                AbortableQueue(),
                AbortableQueue(),
                AbortableQueue(),
                _Agent,
                store,
                "Greeting.",
                lambda _state: None,
            )
            actor._response_open = True
            actor._playback_started = True

            await actor._handle_input(UserSpeechStarted())
            await actor._handle_input(TranscriptPart("Tell me more."))
            await actor._handle_input(UserTurnEnd())
            await actor._handle_input(UserSpeechStarted())
            await actor._handle_input(TranscriptPart("That is enough."))
            await actor._handle_input(UserTurnEnd())
            await actor._handle_playback(SentencePlayed("Assistant sentence."))
            await actor._handle_playback(PlaybackAborted())

            self.assertEqual(
                store.messages(),
                [
                    ConversationMessage("assistant", "Assistant sentence."),
                    ConversationMessage(
                        "user",
                        "(interrupting) Tell me more. That is enough.",
                    ),
                ],
            )

    async def test_invisible_abort_adds_no_assistant_marker(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = ConversationStore(Path(temp_dir) / "conversation.jsonl")
            actor = AgentActor(
                AbortableQueue(),
                AbortableQueue(),
                AbortableQueue(),
                _Agent,
                store,
                "Greeting.",
                lambda _state: None,
            )
            actor._response_open = True

            await actor._handle_playback(PlaybackAborted())

            self.assertEqual(store.messages(), [])
            self.assertFalse(actor._response_open)

    async def test_persists_only_playback_acknowledged_assistant_text(self) -> None:
        inputs = AbortableQueue()
        responses = AbortableQueue()
        playback = AbortableQueue()
        with tempfile.TemporaryDirectory() as temp_dir:
            store = ConversationStore(Path(temp_dir) / "conversation.jsonl")
            actor = AgentActor(
                inputs,
                responses,
                playback,
                _Agent,
                store,
                "Greeting.",
                lambda _state: None,
            )
            task = asyncio.create_task(actor.run())
            await inputs.put(CallStarted())
            self.assertEqual(await responses.get(), ResponseText("Greeting."))
            self.assertIsInstance(await responses.get(), ResponseEnd)
            await playback.put(SentencePlayed("Greeting."))
            await playback.put(PlaybackCompleted())
            await inputs.put(TranscriptPart("question"))
            await inputs.put(UserTurnEnd())
            self.assertEqual(
                await responses.get(),
                ResponseText("generated but not necessarily heard"),
            )
            self.assertIsInstance(await responses.get(), ResponseEnd)
            await playback.put(SentencePlayed("Only this sentence was heard."))
            await playback.put(PlaybackAborted())
            expected = ConversationMessage(
                "assistant",
                "Only this sentence was heard.",
            )
            async def wait_for_history() -> None:
                while expected not in store.messages():
                    await asyncio.sleep(0)

            await asyncio.wait_for(wait_for_history(), 1)
            await inputs.abort(Shutdown())
            await task

            self.assertIn(
                ConversationMessage(
                    "assistant",
                    "Only this sentence was heard.",
                ),
                store.messages(),
            )
            self.assertNotIn(
                ConversationMessage("assistant", "generated but not necessarily heard"),
                store.messages(),
            )


class TTSActorTests(unittest.IsolatedAsyncioTestCase):
    def test_combines_short_lead_in_with_following_sentence(self) -> None:
        actor = TTSActor(AbortableQueue(), AbortableQueue(), _Synthesizer())
        actor._buffer = "Sure!"

        self.assertEqual(_pop_sentence(actor), "")
        actor._buffer += " Here is the longer explanation."

        self.assertEqual(
            _pop_sentence(actor),
            "Sure! Here is the longer explanation.",
        )

    def test_response_end_flushes_short_standalone_answer(self) -> None:
        actor = TTSActor(AbortableQueue(), AbortableQueue(), _Synthesizer())
        actor._buffer = "Sure!"

        self.assertEqual(actor._take_buffer(), "Sure!")

    async def test_abort_clears_future_sentence_stream(self) -> None:
        responses = AbortableQueue()
        audio = AbortableQueue(maxsize=1)
        actor = TTSActor(responses, audio, _Synthesizer())
        task = asyncio.create_task(actor.run())
        await responses.put(
            ResponseText(
                "Current sentence has five words. Future sentence also has five words."
            )
        )
        current = await asyncio.wait_for(audio.get(), 1)
        self.assertIsInstance(current, AudioSentence)
        await asyncio.sleep(0)

        await responses.abort(ResponseAborted())

        event = await asyncio.wait_for(audio.await_abort(), 1)
        self.assertIsInstance(event, AudioAborted)
        await responses.abort(Shutdown())
        await task


class PlaybackActorTests(unittest.IsolatedAsyncioTestCase):
    async def test_abort_before_first_pcm_is_invisible(self) -> None:
        audio = AbortableQueue()
        acknowledgements = AbortableQueue()
        player = _Player()
        actor = PlaybackActor(audio, acknowledgements, player)
        task = asyncio.create_task(actor.run())
        stream_started = asyncio.Event()

        async def delayed_audio():
            stream_started.set()
            await asyncio.Event().wait()
            yield _FRAME

        await audio.put(AudioSentence("Unheard sentence.", delayed_audio()))
        await stream_started.wait()
        await audio.abort(AudioAborted())

        self.assertIsInstance(await acknowledgements.get(), PlaybackAborted)
        self.assertEqual(player.played, [])
        await audio.abort(Shutdown())
        await task

    async def test_force_abort_stops_sentence_after_sustained_user_speech(self) -> None:
        audio = AbortableQueue()
        acknowledgements = AbortableQueue()
        player = _Player(blocking=True)
        actor = PlaybackActor(audio, acknowledgements, player)
        task = asyncio.create_task(actor.run())

        await audio.put(AudioSentence("Long sentence.", _frames(_FRAME)))
        self.assertIsInstance(await acknowledgements.get(), PlaybackStarted)
        await player.started.wait()
        await audio.abort(AudioForceAborted())

        self.assertIsInstance(await acknowledgements.get(), PlaybackAborted)
        self.assertTrue(player.stopped)
        self.assertEqual(player.played, [])
        await audio.abort(Shutdown())
        await task

    async def test_finishes_sentence_before_reporting_abort(self) -> None:
        audio = AbortableQueue()
        acknowledgements = AbortableQueue()
        player = _Player(blocking=True)
        actor = PlaybackActor(audio, acknowledgements, player)
        task = asyncio.create_task(actor.run())

        await audio.put(AudioSentence("Heard sentence.", _frames(_FRAME)))
        self.assertIsInstance(await acknowledgements.get(), PlaybackStarted)
        await player.started.wait()
        await audio.abort(AudioAborted(), clear_pending=False)
        player.release.set()

        self.assertEqual(await acknowledgements.get(), SentencePlayed("Heard sentence."))
        self.assertIsInstance(await acknowledgements.get(), PlaybackAborted)
        await audio.abort(Shutdown())
        await task


if __name__ == "__main__":
    unittest.main()
