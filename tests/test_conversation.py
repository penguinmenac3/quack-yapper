from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from quack_yapper.conversation import CallBoundary, ConversationStore, ConversationStoreError
from quack_yapper.interfaces import ConversationMessage


class ConversationStoreTests(unittest.TestCase):
    def test_persists_messages_and_call_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = ConversationStore(Path(temp_dir) / "conversation.jsonl")
            records = [
                CallBoundary("call_started"),
                ConversationMessage("user", "hello"),
                ConversationMessage("assistant", "hi"),
                CallBoundary("call_ended"),
            ]
            for record in records:
                store.append(record)

            self.assertEqual(store.records(), records)
            self.assertEqual(store.messages(), records[1:3])

    def test_merges_consecutive_user_continuations_without_rewriting_log(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = ConversationStore(Path(temp_dir) / "conversation.jsonl")
            first = ConversationMessage("user", "This is the first part")
            second = ConversationMessage("user", "and this continues it.")
            store.append(first)
            store.append(second)

            self.assertEqual(store.records(), [first, second])
            self.assertEqual(
                store.messages(),
                [ConversationMessage("user", "This is the first part and this continues it.")],
            )

    def test_strips_legacy_interruption_markers_from_llm_history(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = ConversationStore(Path(temp_dir) / "conversation.jsonl")
            store.append(ConversationMessage("assistant", "Heard text.\n---interrupted---"))
            store.append(ConversationMessage("assistant", "---interrupted---"))

            self.assertEqual(
                store.messages(),
                [ConversationMessage("assistant", "Heard text.")],
            )

    def test_rejects_untrusted_record_shapes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "conversation.jsonl"
            path.write_text(json.dumps({"type": "message", "role": "system", "content": "bad"}) + "\n")

            with self.assertRaisesRegex(ConversationStoreError, "invalid"):
                ConversationStore(path).records()


if __name__ == "__main__":
    unittest.main()
