from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any

from acp import Client, PROTOCOL_VERSION, spawn_agent_process, text_block
from acp.schema import (
    ClientCapabilities,
    DeniedOutcome,
    FileSystemCapabilities,
    ReadTextFileResponse,
    RequestPermissionResponse,
)

from quack_norris.core.llm import Param, ToolResult, tool

from quack_yapper.config import WorkerConfig
from quack_yapper.workers import (
    DetailedWorkerStatus,
    WorkerRecord,
    WorkerRegistry,
    WorkerStatus,
    list_projects,
)

logger = logging.getLogger(__name__)


class _WorkerClient(Client):
    def __init__(self) -> None:
        self.updates: list[str] = []
        self.session_roots: dict[str, Path] = {}

    async def read_text_file(
        self, session_id: str, path: str, line: int | None = None,
        limit: int | None = None, **_kwargs: Any,
    ) -> ReadTextFileResponse:
        root = self.session_roots[session_id]
        target = Path(path).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise ValueError("file is outside the worker project")
        if any(
            part.lower() in {".git", "secrets", "credentials"}
            or part.lower().startswith(".env")
            or part.lower().endswith((".pem", ".key", ".p12"))
            for part in target.relative_to(root).parts
        ):
            raise ValueError("protected file")
        if target.stat().st_size > 1024 * 1024:
            raise ValueError("file exceeds one megabyte")
        lines = target.read_text(encoding="utf-8").splitlines(keepends=True)
        start = max(0, (line or 1) - 1)
        count = min(max(limit or 200, 1), 500)
        return ReadTextFileResponse(content="".join(lines[start:start + count]))

    async def request_permission(self, *_args: Any, **_kwargs: Any) -> RequestPermissionResponse:
        return RequestPermissionResponse(outcome=DeniedOutcome(outcome="cancelled"))

    async def session_update(self, _session_id: str, update: Any, **_kwargs: Any) -> None:
        self.updates.append(str(update))


class _ACPHost:
    def __init__(self, command: str = "devin") -> None:
        self.command = command
        self.client = _WorkerClient()
        self.context = None
        self.connection = None
        self.process = None
        self.loaded_sessions: set[str] = set()

    async def start(self) -> None:
        if self.connection is not None:
            return
        self.context = spawn_agent_process(self.client, self.command, "acp")
        self.connection, self.process = await self.context.__aenter__()
        await self.connection.initialize(
            protocol_version=PROTOCOL_VERSION,
            client_capabilities=ClientCapabilities(
                fs=FileSystemCapabilities(read_text_file=True, write_text_file=False),
                terminal=False,
            ),
        )

    async def close(self) -> None:
        if self.context is not None:
            await self.context.__aexit__(None, None, None)
        self.context = self.connection = self.process = None


class WorkerManager:
    """ACP-backed worker operations with a small local routing projection."""

    def __init__(
        self,
        config: WorkerConfig,
        registry: WorkerRegistry | None = None,
        speech_barrier: asyncio.Event | None = None,
    ) -> None:
        self._config = config
        self._speech_barrier = speech_barrier if speech_barrier is not None else asyncio.Event()
        if speech_barrier is None:
            self._speech_barrier.set()
        self._registry = registry or WorkerRegistry()
        self._hosts: dict[str, _ACPHost] = {}
        self._statuses: dict[str, WorkerStatus] = {}
        self._prompt_tasks: set[asyncio.Task] = set()

    async def create_worker(self, working_directory: str, initial_task: str) -> WorkerStatus:
        path = self._validate_project(working_directory)
        worker_id = f"worker-{uuid.uuid4().hex[:12]}"
        host = await self._host("devin")
        session = await host.connection.new_session(cwd=str(path), mcp_servers=[])
        host.client.session_roots[session.session_id] = path
        host.loaded_sessions.add(session.session_id)
        record = WorkerRecord("devin", session.session_id, initial_task, _now(), working_directory=str(path))
        self._registry.upsert(worker_id, record)
        self._spawn_prompt(
            host.connection.prompt(session_id=session.session_id, prompt=[text_block(initial_task)])
        )
        status = WorkerStatus(worker_id, initial_task, "working")
        self._statuses[worker_id] = status
        return status

    async def inspect_worker(self, worker_id: str) -> DetailedWorkerStatus:
        record = self._registry.get(worker_id)
        if record is None:
            raise ValueError(f"unknown worker: {worker_id}")
        status = self._statuses.get(worker_id, WorkerStatus(worker_id, record.current_task, "unknown"))
        host = await self._host(record.agent)
        await self._ensure_session(host, record)
        return DetailedWorkerStatus(
            status.worker_id,
            record.current_task,
            status.status,
            summary="\n".join(host.client.updates[-10:]),
            updates=tuple(host.client.updates[-10:]),
            recent_tasks=(record.current_task,) if record.current_task else (),
        )

    async def steer_worker(self, worker_id: str, steering_input: str) -> WorkerStatus:
        record = self._require(worker_id)
        host = await self._host(record.agent)
        await self._ensure_session(host, record)
        self._spawn_prompt(
            host.connection.prompt(session_id=record.session_id, prompt=[text_block(steering_input)])
        )
        record = self._registry.update_task(worker_id, steering_input)
        status = WorkerStatus(worker_id, record.current_task, "working")
        self._statuses[worker_id] = status
        return status

    async def stop_worker(self, worker_id: str) -> WorkerStatus:
        record = self._require(worker_id)
        host = await self._host(record.agent)
        await self._ensure_session(host, record)
        await host.connection.cancel(session_id=record.session_id)
        status = WorkerStatus(worker_id, record.current_task, "idle")
        self._statuses[worker_id] = status
        return status

    async def get_workers(self) -> list[WorkerStatus]:
        await self._refresh_sessions()
        return [
            self._statuses.get(worker_id, WorkerStatus(worker_id, record.current_task, "unknown"))
            for worker_id, record in self._registry.list_recent()
        ]

    async def search_workers(self, query: str) -> list[WorkerStatus]:
        await self._refresh_sessions()
        return [
            self._statuses.get(worker_id, WorkerStatus(worker_id, record.current_task, "unknown"))
            for worker_id, record in self._registry.search(query)
        ]

    def list_projects(self) -> list[str]:
        if not self._config.project_roots:
            raise ValueError("No project roots configured; set [workers].project_roots in config.toml")
        return list_projects(self._config.project_roots)

    async def _refresh_sessions(self) -> None:
        if not self._config.project_roots:
            return
        host = await self._host("devin")
        for project in self.list_projects():
            response = await host.connection.list_sessions(cwd=project)
            for session in getattr(response, "sessions", []):
                session_id = getattr(session, "sessionId", "")
                if not session_id:
                    continue
                worker_id = f"worker-{session_id[:12]}"
                if self._registry.get(worker_id) is None:
                    self._registry.upsert(
                        worker_id,
                        WorkerRecord(
                            agent="devin",
                            session_id=session_id,
                            current_task=getattr(session, "title", None),
                            last_used_at=getattr(session, "updatedAt", _now()),
                            working_directory=project,
                        ),
                    )

    async def close(self) -> None:
        for task in self._prompt_tasks:
            task.cancel()
        await asyncio.gather(*self._prompt_tasks, return_exceptions=True)
        await asyncio.gather(*(host.close() for host in self._hosts.values()))
        self._hosts.clear()

    def _spawn_prompt(self, coroutine) -> None:
        task = asyncio.create_task(coroutine)
        self._prompt_tasks.add(task)
        task.add_done_callback(self._prompt_tasks.discard)

    async def _host(self, agent: str) -> _ACPHost:
        host = self._hosts.get(agent)
        if host is None:
            host = _ACPHost(agent)
            self._hosts[agent] = host
        await host.start()
        return host

    @staticmethod
    async def _ensure_session(host: _ACPHost, record: WorkerRecord) -> None:
        if record.session_id in host.loaded_sessions:
            return
        host.client.session_roots[record.session_id] = Path(record.working_directory).resolve()
        await host.connection.load_session(session_id=record.session_id, cwd=record.working_directory)
        host.loaded_sessions.add(record.session_id)

    def _require(self, worker_id: str) -> WorkerRecord:
        record = self._registry.get(worker_id)
        if record is None:
            raise ValueError(f"unknown worker: {worker_id}")
        return record

    def _validate_project(self, working_directory: str) -> Path:
        path = Path(working_directory).expanduser().resolve()
        if not path.is_dir() or str(path) not in self.list_projects():
            raise ValueError("working_directory must be a project under a configured root")
        return path


def make_worker_tools(manager: WorkerManager) -> list:
    @tool(needs_approval=False, show_output=False)
    async def create_worker(
        working_directory: Annotated[str, Param("Project directory containing .git or .agents")],
        initial_task: Annotated[str, Param("Initial task for the background worker")],
    ) -> ToolResult:
        try:
            status = await manager.create_worker(working_directory, initial_task)
            return ToolResult(content=json.dumps(asdict(status), ensure_ascii=False))
        except Exception as exc:
            return ToolResult(content=f"Worker creation failed: {exc}", is_error=True)

    @tool(needs_approval=False, show_output=False)
    async def inspect_worker(
        worker_id: Annotated[str, Param("Worker identifier")],
    ) -> ToolResult:
        try:
            status = await manager.inspect_worker(worker_id)
            return ToolResult(content=json.dumps(asdict(status), ensure_ascii=False))
        except Exception as exc:
            return ToolResult(content=f"Worker inspection failed: {exc}", is_error=True)

    @tool(needs_approval=False, show_output=False)
    async def steer_worker(
        worker_id: Annotated[str, Param("Worker identifier")],
        steering_input: Annotated[str, Param("Additional direction for the worker")],
    ) -> ToolResult:
        try:
            status = await manager.steer_worker(worker_id, steering_input)
            return ToolResult(content=json.dumps(asdict(status), ensure_ascii=False))
        except Exception as exc:
            return ToolResult(content=f"Worker steering failed: {exc}", is_error=True)

    @tool(needs_approval=False, show_output=False)
    async def stop_worker(
        worker_id: Annotated[str, Param("Worker identifier")],
    ) -> ToolResult:
        try:
            status = await manager.stop_worker(worker_id)
            return ToolResult(content=json.dumps(asdict(status), ensure_ascii=False))
        except Exception as exc:
            return ToolResult(content=f"Worker stop failed: {exc}", is_error=True)

    @tool(needs_approval=False, show_output=False)
    async def get_workers() -> ToolResult:
        return ToolResult(content=json.dumps([asdict(item) for item in await manager.get_workers()]))

    @tool(needs_approval=False, show_output=False)
    async def search_workers(
        query: Annotated[str, Param("What previous worker task to find")],
    ) -> ToolResult:
        return ToolResult(content=json.dumps([asdict(item) for item in await manager.search_workers(query)]))

    @tool(needs_approval=False, show_output=False)
    async def list_projects() -> ToolResult:
        try:
            return ToolResult(content=json.dumps(manager.list_projects(), ensure_ascii=False))
        except ValueError as exc:
            return ToolResult(content=str(exc), is_error=True)

    async def await_speech_barrier(arguments: dict[str, Any]) -> dict[str, Any]:
        await manager._speech_barrier.wait()
        return arguments

    for side_effect in (create_worker, steer_worker, stop_worker):
        side_effect.pre_execute_hook = await_speech_barrier
    return [create_worker, inspect_worker, steer_worker, stop_worker, get_workers, search_workers, list_projects]


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()
