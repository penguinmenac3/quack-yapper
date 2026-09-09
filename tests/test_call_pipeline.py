from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from quack_yapper.call_pipeline import (
    AbortableQueue,
    AgentActor,
    AudioAborted,
    AudioSentence,
    CallEnded,
    CallStarted,
    InputActor,
    PlaybackAborted,
    PlaybackActor,
    PlaybackCompleted,
    ResponseAborted,
    ResponseEnd,
    ResponseText,
    SentencePlayed,
    Shutdown,
    TranscriptPart,
    TTSActor,
    UserTurnEnd,
)
from quack_yapper.conversation import ConversationStore
from quack_yapper.interfaces import AgentText, AudioFrame, ConversationMessage

_FRAME = AudioFrame(b"\x00\x00", 22_050)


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
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        if not blocking:
            self.release.set()

    async def play(self, audio) -> None:
        self.started.set()
        await self.release.wait()
        self.played.append([frame async for frame in audio])

    async def stop(self) -> None:
        pass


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
                "Only this sentence was heard.\n---interrupted---",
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
                    "Only this sentence was heard.\n---interrupted---",
                ),
                store.messages(),
            )
            self.assertNotIn(
                ConversationMessage("assistant", "generated but not necessarily heard"),
                store.messages(),
            )


class TTSActorTests(unittest.IsolatedAsyncioTestCase):
    async def test_abort_discards_inflight_synthesis_and_clears_audio(self) -> None:
        responses = AbortableQueue()
        audio = AbortableQueue(maxsize=1)
        synthesizer = _Synthesizer()
        actor = TTSActor(responses, audio, synthesizer)
        task = asyncio.create_task(actor.run())
        await audio.put(AudioSentence("queued", (_FRAME,)))
        await responses.put(ResponseText("Current sentence."))
        await synthesizer.started.wait()

        await responses.abort(ResponseAborted())
        await asyncio.sleep(0)
        synthesizer.release.set()

        event = await asyncio.wait_for(audio.await_abort(), 1)
        self.assertIsInstance(event, AudioAborted)
        await responses.abort(Shutdown())
        await task


class PlaybackActorTests(unittest.IsolatedAsyncioTestCase):
    async def test_finishes_sentence_before_reporting_abort(self) -> None:
        audio = AbortableQueue()
        acknowledgements = AbortableQueue()
        player = _Player(blocking=True)
        actor = PlaybackActor(audio, acknowledgements, player)
        task = asyncio.create_task(actor.run())

        await audio.put(AudioSentence("Heard sentence.", (_FRAME,)))
        await player.started.wait()
        await audio.abort(AudioAborted(), clear_pending=False)
        player.release.set()

        self.assertEqual(await acknowledgements.get(), SentencePlayed("Heard sentence."))
        self.assertIsInstance(await acknowledgements.get(), PlaybackAborted)
        await audio.abort(Shutdown())
        await task


if __name__ == "__main__":
    unittest.main()
