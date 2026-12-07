"""Tests for production export-runtime composition and lifecycle."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import cast

import pytest
import pytest_asyncio
from telegram import Bot as TelegramApiBot

from chatbrief.application_storage import (
    ApplicationDatabase,
    CleanupTaskState,
    ExportCleanupRepository,
    ExportJobState,
    ExportRepository,
    ExportRuntime,
    SourceType,
)


class FakeTelegramBot:
    def __init__(self):
        self.deleted = []
        self.deleted_event = asyncio.Event()

    async def delete_message(self, *, chat_id: int, message_id: int) -> bool:
        self.deleted.append((chat_id, message_id))
        self.deleted_event.set()
        return True

    async def send_document(self, *, chat_id, document, caption):
        raise AssertionError("No export should be delivered in this runtime test")


@pytest_asyncio.fixture
async def runtime_context(tmp_path):
    database = ApplicationDatabase(str(tmp_path / "runtime.db"))
    await database.initialize()
    jobs = ExportRepository(database)
    cleanup = ExportCleanupRepository(database)
    bot = FakeTelegramBot()
    runtime = ExportRuntime(
        database,
        str(tmp_path / "private-staging"),
        cast(TelegramApiBot, bot),
        logging.getLogger("test.export.runtime"),
        worker_poll_interval_seconds=0.05,
        maintenance_interval_seconds=0.1,
    )
    yield database, jobs, cleanup, bot, runtime


@pytest.mark.asyncio
async def test_runtime_registers_all_export_phases_and_stops_gracefully(runtime_context):
    _, _, _, _, runtime = runtime_context
    assert set(runtime.worker.phase_handlers) == {
        ExportJobState.QUEUED,
        ExportJobState.COLLECTING,
        ExportJobState.PACKAGING,
    }

    running = asyncio.create_task(runtime.run())
    await asyncio.sleep(0.05)
    assert runtime.is_running
    assert runtime.worker.is_running

    runtime.stop()
    await asyncio.wait_for(running, timeout=2)

    assert not runtime.is_running
    assert not runtime.worker.is_running


@pytest.mark.asyncio
async def test_runtime_processes_cleanup_and_purges_expired_ready_exports(runtime_context):
    database, jobs, cleanup, bot, runtime = runtime_context
    now = datetime.now(timezone.utc)
    cleanup_job = await jobs.create_job(101, now.isoformat())
    cleanup_task = await cleanup.create_telegram_message_task(
        cleanup_job.id,
        101,
        101,
        880,
        next_attempt_at=(now - timedelta(seconds=1)).isoformat(),
    )
    assert cleanup_task is not None

    expired_job = await jobs.create_job(202, now.isoformat())
    orphan_task = await cleanup.create_telegram_message_task(
        expired_job.id,
        202,
        202,
        881,
        next_attempt_at=(now + timedelta(hours=1)).isoformat(),
        deadline_at=(now + timedelta(hours=2)).isoformat(),
    )
    assert orphan_task is not None
    connection = await database.connect()
    try:
        await connection.execute(
            "UPDATE export_jobs SET state = 'ready', expires_at = ? WHERE id = ?",
            ((now - timedelta(seconds=1)).isoformat(), expired_job.id),
        )
        await connection.commit()
    finally:
        await connection.close()

    running = asyncio.create_task(runtime.run())
    await asyncio.wait_for(bot.deleted_event.wait(), timeout=2)
    for _ in range(100):
        if await jobs.get_job(expired_job.id) is None:
            break
        await asyncio.sleep(0.01)
    runtime.stop()
    await asyncio.wait_for(running, timeout=2)

    assert bot.deleted == [(101, 880)]
    completed = await cleanup.get_task(cleanup_task.id)
    assert completed is not None and completed.state is CleanupTaskState.SUCCEEDED
    assert await jobs.get_job(expired_job.id) is None
    orphaned = await cleanup.get_task(orphan_task.id)
    assert orphaned is not None and orphaned.job_id is None


@pytest.mark.asyncio
async def test_runtime_queues_due_personal_digest_for_active_subscriptions(runtime_context):
    _database, jobs, _cleanup, _bot, runtime = runtime_context
    source = await runtime.source_management.register_public_and_subscribe(
        "-100901",
        "Scheduled source",
        SourceType.CHANNEL,
        901,
        verified_at="2026-12-01T00:00:00Z",
    )
    schedule = await runtime.digest_schedules.configure(
        901,
        "daily",
        "08:00",
        "UTC",
        now=datetime(2026, 12, 1, 8, 1, tzinfo=timezone.utc),
    )
    assert schedule.next_run_at == "2026-12-02T08:00:00+00:00"

    queued = await runtime.run_digest_schedules_once(
        now=datetime(2026, 12, 2, 7, 59, tzinfo=timezone.utc)
    )

    assert queued == 0  # The configured occurrence is still in the future.
    queued = await runtime.run_digest_schedules_once(
        now=datetime(2026, 12, 2, 8, 1, tzinfo=timezone.utc)
    )
    assert queued == 1
    job = await jobs.get_latest_job(901)
    assert job is not None and job.state is ExportJobState.QUEUED
    runs = await runtime.digest_schedules.list_runs(901)
    assert runs[0]["state"] == "queued"
    assert runs[0]["job_id"] == job.id
    assert source.id


@pytest.mark.asyncio
async def test_runtime_skips_schedule_when_user_has_no_active_sources(runtime_context):
    _database, _jobs, _cleanup, _bot, runtime = runtime_context
    await runtime.source_management.ensure_user(902)
    await runtime.digest_schedules.configure(
        902,
        "daily",
        "08:00",
        "UTC",
        now=datetime(2026, 12, 1, 8, 1, tzinfo=timezone.utc),
    )

    queued = await runtime.run_digest_schedules_once(
        now=datetime(2026, 12, 2, 8, 1, tzinfo=timezone.utc)
    )

    assert queued == 0
    assert (await runtime.digest_schedules.list_runs(902))[0]["state"] == "skipped_no_sources"


@pytest.mark.asyncio
async def test_runtime_skips_due_schedule_when_user_already_has_blocking_export(runtime_context):
    _database, jobs, _cleanup, _bot, runtime = runtime_context
    await runtime.source_management.register_public_and_subscribe(
        "-100903",
        "Busy user's source",
        SourceType.CHANNEL,
        903,
        verified_at="2026-12-01T00:00:00Z",
    )
    await runtime.digest_schedules.configure(
        903,
        "daily",
        "08:00",
        "UTC",
        now=datetime(2026, 12, 1, 8, 1, tzinfo=timezone.utc),
    )
    await jobs.create_job(903, "2026-12-02T07:59:00Z")

    queued = await runtime.run_digest_schedules_once(
        now=datetime(2026, 12, 2, 8, 1, tzinfo=timezone.utc)
    )

    assert queued == 0
    assert (await runtime.digest_schedules.list_runs(903))[0]["state"] == "skipped_busy"
