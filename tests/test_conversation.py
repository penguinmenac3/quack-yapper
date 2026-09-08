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

    def test_rejects_untrusted_record_shapes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "conversation.jsonl"
            path.write_text(json.dumps({"type": "message", "role": "system", "content": "bad"}) + "\n")

            with self.assertRaisesRegex(ConversationStoreError, "invalid"):
                ConversationStore(path).records()


if __name__ == "__main__":
    unittest.main()
