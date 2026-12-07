"""Tests for durable export cleanup execution."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter

from chatbrief.application_storage import (
    ApplicationDatabase,
    CleanupTaskState,
    ExportCleanupExecutor,
    ExportCleanupRepository,
    ExportRepository,
    PrivateExportStaging,
)


class FakeDeleteBot:
    def __init__(self, outcomes=()):
        self.outcomes = list(outcomes)
        self.calls = []

    async def delete_message(self, *, chat_id, message_id):
        self.calls.append((chat_id, message_id))
        outcome = self.outcomes.pop(0) if self.outcomes else True
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


@pytest_asyncio.fixture
async def cleanup_context(tmp_path):
    database = ApplicationDatabase(str(tmp_path / "cleanup.db"))
    await database.initialize()
    jobs = ExportRepository(database)
    repository = ExportCleanupRepository(database)
    staging = PrivateExportStaging(tmp_path / "staging")
    job = await jobs.create_job(12345, "2026-12-01T00:00:00Z")
    yield database, jobs, repository, staging, job


def _executor(context, bot):
    _, _, repository, staging, _ = context
    return ExportCleanupExecutor(
        repository,
        staging,
        bot,
        logging.getLogger("test-cleanup"),
        retry_base_seconds=60,
        retry_max_seconds=3600,
    )


@pytest.mark.asyncio
async def test_staging_cleanup_removes_generation_and_marks_task_succeeded(cleanup_context):
    _, _, repository, staging, job = cleanup_context
    key = staging.create_generation()
    staging.write_json(key, "export.json", {"private": True})
    task = await repository.create_staging_task(job.id, 12345, key)
    assert task is not None

    processed = await _executor(cleanup_context, FakeDeleteBot()).run_once()

    result = await repository.get_task(task.id)
    assert processed == 1
    assert result is not None and result.state is CleanupTaskState.SUCCEEDED
    assert result.attempt_count == 1
    assert not (staging.root / key).exists()


@pytest.mark.asyncio
async def test_staging_cleanup_is_idempotent_when_generation_was_already_removed(cleanup_context):
    _, _, repository, staging, job = cleanup_context
    key = staging.create_generation()
    staging.delete_generation(key)
    task = await repository.create_staging_task(job.id, 12345, key)
    assert task is not None

    await _executor(cleanup_context, FakeDeleteBot()).run_once()

    result = await repository.get_task(task.id)
    assert result is not None and result.state is CleanupTaskState.SUCCEEDED


@pytest.mark.asyncio
async def test_telegram_delete_success_and_already_deleted_are_terminal_success(cleanup_context):
    _, _, repository, _, job = cleanup_context
    task = await repository.create_telegram_message_task(
        job.id,
        12345,
        12345,
        777,
        next_attempt_at="2026-12-01T00:00:00Z",
    )
    assert task is not None
    bot = FakeDeleteBot([BadRequest("Message to delete not found")])

    await _executor(cleanup_context, bot).run_once(
        now=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )

    result = await repository.get_task(task.id)
    assert result is not None and result.state is CleanupTaskState.SUCCEEDED
    assert bot.calls == [(12345, 777)]


@pytest.mark.asyncio
async def test_rate_limit_is_durably_retried_without_sleeping(cleanup_context):
    _, _, repository, _, job = cleanup_context
    task = await repository.create_telegram_message_task(
        job.id,
        12345,
        12345,
        778,
        next_attempt_at="2026-12-01T00:00:00Z",
    )
    assert task is not None
    bot = FakeDeleteBot([RetryAfter(120)])
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)

    await _executor(cleanup_context, bot).run_once(now=now)

    result = await repository.get_task(task.id)
    assert result is not None and result.state is CleanupTaskState.PENDING
    assert result.attempt_count == 1
    assert result.last_error_code == "telegram_rate_limited"
    assert datetime.fromisoformat(result.next_attempt_at) == now + timedelta(seconds=120)
    assert await _executor(cleanup_context, bot).run_once(now=now) == 0


@pytest.mark.asyncio
async def test_transient_network_failure_retries_with_exponential_backoff(cleanup_context):
    _, _, repository, _, job = cleanup_context
    task = await repository.create_telegram_message_task(
        job.id,
        12345,
        12345,
        779,
        next_attempt_at="2026-12-01T00:00:00Z",
    )
    assert task is not None
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)

    await _executor(cleanup_context, FakeDeleteBot([NetworkError("timeout")])).run_once(now=now)

    result = await repository.get_task(task.id)
    assert result is not None and result.state is CleanupTaskState.PENDING
    assert result.last_error_code == "cleanup_transient_error"
    assert datetime.fromisoformat(result.next_attempt_at) == now + timedelta(seconds=60)


@pytest.mark.asyncio
async def test_forbidden_delete_is_abandoned(cleanup_context):
    _, _, repository, _, job = cleanup_context
    task = await repository.create_telegram_message_task(
        job.id,
        12345,
        12345,
        780,
        next_attempt_at="2026-12-01T00:00:00Z",
    )
    assert task is not None

    await _executor(cleanup_context, FakeDeleteBot([Forbidden("bot was blocked")])).run_once(
        now=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )

    result = await repository.get_task(task.id)
    assert result is not None and result.state is CleanupTaskState.ABANDONED
    assert result.last_error_code == "telegram_delete_forbidden"


@pytest.mark.asyncio
async def test_expired_telegram_deletion_deadline_abandons_without_api_call(cleanup_context):
    _, _, repository, _, job = cleanup_context
    task = await repository.create_telegram_message_task(
        job.id,
        12345,
        12345,
        781,
        next_attempt_at="2026-12-01T00:00:00Z",
        deadline_at="2026-12-01T00:01:00Z",
    )
    assert task is not None
    bot = FakeDeleteBot()

    await _executor(cleanup_context, bot).run_once(
        now=datetime(2026, 12, 1, 0, 1, tzinfo=timezone.utc),
    )

    result = await repository.get_task(task.id)
    assert result is not None and result.state is CleanupTaskState.ABANDONED
    assert result.last_error_code == "cleanup_deadline_expired"
    assert bot.calls == []


@pytest.mark.asyncio
async def test_bad_request_other_than_already_deleted_is_abandoned(cleanup_context):
    _, _, repository, _, job = cleanup_context
    task = await repository.create_telegram_message_task(
        job.id,
        12345,
        12345,
        782,
        next_attempt_at="2026-12-01T00:00:00Z",
    )
    assert task is not None

    await _executor(
        cleanup_context, FakeDeleteBot([BadRequest("message can't be deleted")])
    ).run_once(
        now=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )

    result = await repository.get_task(task.id)
    assert result is not None and result.state is CleanupTaskState.ABANDONED
    assert result.last_error_code == "telegram_delete_rejected"


@pytest.mark.asyncio
async def test_concurrent_run_once_calls_do_not_duplicate_cleanup(cleanup_context):
    _, _, repository, _, job = cleanup_context
    task = await repository.create_telegram_message_task(
        job.id,
        12345,
        12345,
        783,
        next_attempt_at="2026-12-01T00:00:00Z",
    )
    assert task is not None
    bot = FakeDeleteBot()
    executor = _executor(cleanup_context, bot)
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)

    results = await asyncio.gather(executor.run_once(now=now), executor.run_once(now=now))

    assert sorted(results) == [0, 1]
    assert bot.calls == [(12345, 783)]


@pytest.mark.asyncio
async def test_false_delete_result_is_abandoned(cleanup_context):
    _, _, repository, _, job = cleanup_context
    task = await repository.create_telegram_message_task(
        job.id,
        12345,
        12345,
        784,
        next_attempt_at="2026-12-01T00:00:00Z",
    )
    assert task is not None

    await _executor(cleanup_context, FakeDeleteBot([False])).run_once(
        now=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )

    result = await repository.get_task(task.id)
    assert result is not None and result.state is CleanupTaskState.ABANDONED
    assert result.last_error_code == "telegram_delete_not_confirmed"
