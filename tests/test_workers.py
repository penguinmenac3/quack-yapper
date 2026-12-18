from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from quack_yapper.worker_manager import WorkerManager, _WorkerClient, make_worker_tools
from quack_yapper.config import WorkerConfig
from quack_yapper.workers import WorkerRecord, WorkerRegistry, list_projects


class WorkerToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_read_only_project_files_and_deny_approval(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "notes.txt").write_text("first\nsecond\n", encoding="utf-8")
            (root / ".env").write_text("FAKE-KEY-FOR-TESTING", encoding="utf-8")
            (root / ".env.local").write_text("FAKE-KEY-FOR-TESTING", encoding="utf-8")
            client = _WorkerClient()
            client.session_roots["fake-session"] = root.resolve()
            result = await client.read_text_file("fake-session", str(root / "notes.txt"), line=2)
            self.assertEqual(result.content, "second\n")
            with self.assertRaisesRegex(ValueError, "protected"):
                await client.read_text_file("fake-session", str(root / ".env"))
            with self.assertRaisesRegex(ValueError, "protected"):
                await client.read_text_file("fake-session", str(root / ".env.local"))
            with self.assertRaisesRegex(ValueError, "outside"):
                await client.read_text_file("fake-session", str(root.parent / "missing.txt"))
            permission = await client.request_permission("fake-session", object(), [])
            self.assertEqual(permission.outcome.outcome, "cancelled")

    async def test_create_worker_returns_before_prompt_and_reuses_session(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / ".git").mkdir()
            registry = WorkerRegistry(root / "workers.json")
            manager = WorkerManager(WorkerConfig((str(root),)), registry)
            release = asyncio.Event()

            async def prompt(**_kwargs):
                await release.wait()

            conn = SimpleNamespace(
                new_session=AsyncMock(return_value=SimpleNamespace(session_id="fake-session")),
                load_session=AsyncMock(), prompt=AsyncMock(side_effect=prompt),
            )
            host = SimpleNamespace(connection=conn, client=_WorkerClient(), loaded_sessions=set())
            with patch.object(manager, "_host", AsyncMock(return_value=host)):
                status = await manager.create_worker(str(root), "Research the bug")
                self.assertEqual(status.current_task, "Research the bug")
                await manager.steer_worker(status.worker_id, "Check the tests")
                self.assertEqual(registry.get(status.worker_id).current_task, "Check the tests")
                conn.load_session.assert_not_awaited()
            release.set()
            await asyncio.gather(*manager._prompt_tasks)

    async def test_side_effects_wait_for_completed_speech(self) -> None:
        barrier = asyncio.Event()
        manager = WorkerManager(WorkerConfig(), speech_barrier=barrier)
        tools = make_worker_tools(manager)
        create = next(item for item in tools if item.name == "create_worker")
        check = next(item for item in tools if item.name == "list_projects")
        waiting = asyncio.create_task(create.pre_execute_hook({"initial_task": "fake task"}))
        await asyncio.sleep(0)
        self.assertFalse(waiting.done())
        self.assertIsNone(check.pre_execute_hook)
        barrier.set()
        self.assertEqual(await waiting, {"initial_task": "fake task"})

    async def test_unconfigured_project_roots_return_actionable_error(self) -> None:
        manager = WorkerManager(WorkerConfig())
        projects_tool = next(tool for tool in make_worker_tools(manager) if tool.name == "list_projects")

        result = await projects_tool.execute()

        self.assertTrue(result.is_error)
        self.assertIn("[workers].project_roots", result.content)


class WorkerRegistryTests(unittest.TestCase):
    def test_persists_current_task_and_searches_idle_workers(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            registry = WorkerRegistry(Path(temp_dir) / "workers.json")
            registry.upsert(
                "flaky-flower",
                WorkerRecord(
                    agent="devin",
                    session_id="session-1",
                    current_task="Investigate authentication race",
                    last_used_at="2026-09-29T12:00:00+00:00",
                ),
            )
            registry.update_task("flaky-flower", "Add the regression test")

            matches = registry.search("regression test")
            self.assertEqual(matches[0][0], "flaky-flower")
            self.assertEqual(matches[0][1].current_task, "Add the regression test")
            self.assertEqual(registry.get("flaky-flower").session_id, "session-1")

    def test_lists_only_marked_projects_under_configured_roots(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            git_project = root / "git-project"
            agents_project = root / "agents-project"
            ignored = root / "ignored"
            (git_project / ".git").mkdir(parents=True)
            (agents_project / ".agents").mkdir(parents=True)
            ignored.mkdir()

            self.assertEqual(
                list_projects((str(root),)),
                sorted([str(git_project), str(agents_project)], key=str.casefold),
            )

    def test_rejects_unsafe_ids_and_overlong_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            registry = WorkerRegistry(Path(temp_dir) / "workers.json")
            record = WorkerRecord("devin", "session-1", "task", "now")
            with self.assertRaises(ValueError):
                registry.upsert("../worker", record)
            with self.assertRaises(ValueError):
                registry.upsert("worker", WorkerRecord("devin", "s", "x" * 4001, "now"))


if __name__ == "__main__":
    unittest.main()
