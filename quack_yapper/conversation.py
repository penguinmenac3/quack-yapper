from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import Lock
from typing import Literal

from quack_yapper.config import CONFIG_DIR
from quack_yapper.interfaces import ConversationMessage

CONVERSATION_FILE = CONFIG_DIR / "conversation.jsonl"
_MAX_RECORD_BYTES = 256 * 1024


class ConversationStoreError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class CallBoundary:
    event: Literal["call_started", "call_ended"]

    def __post_init__(self) -> None:
        if self.event not in {"call_started", "call_ended"}:
            raise ValueError("invalid call boundary")


ConversationRecord = ConversationMessage | CallBoundary


class ConversationStore:
    def __init__(self, path: Path = CONVERSATION_FILE) -> None:
        self._path = path
        self._lock = Lock()

    def records(self) -> list[ConversationRecord]:
        if not self._path.exists():
            return []
        records: list[ConversationRecord] = []
        try:
            with self._path.open("r", encoding="utf-8") as source:
                for line in source:
                    if len(line.encode("utf-8")) > _MAX_RECORD_BYTES:
                        raise ConversationStoreError("conversation record is too large")
                    raw = json.loads(line)
                    if not isinstance(raw, dict):
                        raise TypeError
                    if raw.get("type") == "message" and set(raw) == {"type", "role", "content"}:
                        records.append(ConversationMessage(raw["role"], raw["content"]))
                    elif raw.get("type") == "call" and set(raw) == {"type", "event"}:
                        records.append(CallBoundary(raw["event"]))
                    else:
                        raise TypeError
        except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
            if isinstance(exc, ConversationStoreError):
                raise
            raise ConversationStoreError("conversation history is invalid") from exc
        return records

    def messages(self) -> list[ConversationMessage]:
        messages: list[ConversationMessage] = []
        for record in self.records():
            if not isinstance(record, ConversationMessage):
                continue
            if record.role == "assistant" and "---interrupted---" in record.content:
                content = record.content.replace("---interrupted---", "").strip()
                if not content:
                    continue
                record = ConversationMessage("assistant", content)
            if record.role == "user" and messages and messages[-1].role == "user":
                previous = messages[-1]
                messages[-1] = ConversationMessage(
                    "user", f"{previous.content.rstrip()} {record.content.lstrip()}"
                )
            else:
                messages.append(record)
        return messages

    def append(self, record: ConversationRecord) -> None:
        payload = (
            {"type": "message", **asdict(record)}
            if isinstance(record, ConversationMessage)
            else {"type": "call", **asdict(record)}
        )
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        if len(encoded.encode("utf-8")) > _MAX_RECORD_BYTES:
            raise ConversationStoreError("conversation record is too large")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, self._path.open("a", encoding="utf-8") as target:
            target.write(encoded)
            target.flush()
            os.fsync(target.fileno())
