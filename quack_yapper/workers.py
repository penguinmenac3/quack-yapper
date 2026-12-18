from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Literal

from quack_yapper.config import CONFIG_DIR

WORKERS_FILE = CONFIG_DIR / "workers.json"
_WORKER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_MAX_TASK_LENGTH = 4_000

WorkerState = Literal["idle", "working", "blocked", "error", "unknown"]


@dataclass(frozen=True, slots=True)
class WorkerStatus:
    worker_id: str
    current_task: str | None
    status: WorkerState


@dataclass(frozen=True, slots=True)
class DetailedWorkerStatus(WorkerStatus):
    summary: str = ""
    updates: tuple[str, ...] = ()
    blocked_on: str | None = None
    last_error: str | None = None
    recent_tasks: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class WorkerRecord:
    agent: str
    session_id: str
    current_task: str | None
    last_used_at: str
    last_replay_cursor: str | None = None
    working_directory: str = ""


class WorkerRegistry:
    """Small local routing/search projection; ACP remains authoritative."""

    def __init__(self, path: Path = WORKERS_FILE) -> None:
        self._path = path
        self._lock = Lock()

    def get(self, worker_id: str) -> WorkerRecord | None:
        return self._read().get(worker_id)

    def upsert(self, worker_id: str, record: WorkerRecord) -> None:
        _validate_worker_id(worker_id)
        _validate_task(record.current_task)
        with self._lock:
            workers = self._read()
            workers[worker_id] = record
            self._write(workers)

    def update_task(self, worker_id: str, task: str) -> WorkerRecord:
        _validate_task(task)
        with self._lock:
            workers = self._read()
            record = workers[worker_id]
            updated = WorkerRecord(
                agent=record.agent,
                session_id=record.session_id,
                current_task=task,
                last_used_at=_now(),
                last_replay_cursor=record.last_replay_cursor,
                working_directory=record.working_directory,
            )
            workers[worker_id] = updated
            self._write(workers)
            return updated

    def list_recent(self, limit: int = 10) -> list[tuple[str, WorkerRecord]]:
        workers = self._read()
        return sorted(
            workers.items(),
            key=lambda item: item[1].last_used_at,
            reverse=True,
        )[:limit]

    def search(self, query: str, limit: int = 10) -> list[tuple[str, WorkerRecord]]:
        terms = {term.casefold() for term in query.split() if term.strip()}
        if not terms:
            return []
        scored: list[tuple[int, str, WorkerRecord]] = []
        for worker_id, record in self._read().items():
            haystack = f"{worker_id} {record.current_task or ''}".casefold()
            score = sum(term in haystack for term in terms)
            if score:
                scored.append((score, record.last_used_at, worker_id, record))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [(worker_id, record) for _score, _updated, worker_id, record in scored[:limit]]

    def _read(self) -> dict[str, WorkerRecord]:
        if not self._path.exists():
            return {}
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            workers = raw.get("workers", {})
            return {
                worker_id: WorkerRecord(**record)
                for worker_id, record in workers.items()
                if _WORKER_ID.fullmatch(worker_id)
            }
        except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise RuntimeError("worker registry is invalid") from exc

    def _write(self, workers: dict[str, WorkerRecord]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "workers": {worker_id: asdict(record) for worker_id, record in workers.items()},
        }
        fd, temporary = tempfile.mkstemp(
            prefix=f".{self._path.name}.",
            dir=self._path.parent,
            text=True,
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as target:
                json.dump(payload, target, ensure_ascii=False, indent=2)
                target.write("\n")
                target.flush()
                os.fsync(target.fileno())
            os.replace(temporary, self._path)
        except Exception:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
            raise


def list_projects(project_roots: tuple[str, ...]) -> list[str]:
    projects: set[str] = set()
    for configured_root in project_roots:
        root = Path(configured_root).expanduser()
        if not root.is_dir():
            continue
        for current, directories, files in os.walk(root, followlinks=False):
            current_path = Path(current)
            markers = {".git", ".agents"} & (set(directories) | set(files))
            if markers:
                projects.add(str(current_path.resolve()))
                directories[:] = []
    return sorted(projects, key=str.casefold)


def _validate_worker_id(worker_id: str) -> None:
    if not _WORKER_ID.fullmatch(worker_id):
        raise ValueError("worker_id must be a safe identifier")


def _validate_task(task: str | None) -> None:
    if task is not None and (not task.strip() or len(task) > _MAX_TASK_LENGTH):
        raise ValueError("current_task must be 1-4000 characters")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
