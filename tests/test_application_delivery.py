"""Tests for durable export delivery attempts and cleanup tasks."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

from chatbrief.application_storage import (
    ApplicationDatabase,
    CleanupTaskState,
    DeliveryAttemptOutcome,
    DeliveryDocumentKind,
    ExportCleanupRepository,
    ExportDeliveryRepository,
    ExportJobState,
    ExportRepository,
)


@pytest_asyncio.fixture
async def export_repositories(tmp_path):
    database = ApplicationDatabase(str(tmp_path / "application.db"))
    await database.initialize()
    return (
        database,
        ExportRepository(database),
        ExportDeliveryRepository(database),
        ExportCleanupRepository(database),
    )


async def _packaging_job(jobs: ExportRepository, owner: int = 12345):
    job = await jobs.create_job(owner, "2026-11-02T00:00:00Z")
    collecting = await jobs.transition_job(
        job.id, owner, [ExportJobState.QUEUED], ExportJobState.COLLECTING
    )
    assert collecting is not None
    packaging = await jobs.transition_job(
        job.id, owner, [ExportJobState.COLLECTING], ExportJobState.PACKAGING
    )
    assert packaging is not None
    return packaging


async def _leased_packaging_job(jobs: ExportRepository, owner: int = 12345):
    job = await jobs.create_job(owner, "2026-11-02T00:00:00Z")
    worker_id = "delivery-test-worker"
    claimed = await jobs.claim_next_job(worker_id)
    assert claimed is not None
    collecting = await jobs.transition_claimed_job(
        job.id,
        worker_id,
        claimed.lease_generation,
        [ExportJobState.QUEUED],
        ExportJobState.COLLECTING,
    )
    assert collecting is not None
    packaging = await jobs.transition_claimed_job(
        job.id,
        worker_id,
        claimed.lease_generation,
        [ExportJobState.COLLECTING],
        ExportJobState.PACKAGING,
    )
    assert packaging is not None
    return packaging, worker_id, claimed.lease_generation


@pytest.mark.asyncio
async def test_primary_delivery_attempt_can_be_confirmed_and_job_becomes_ready(
    export_repositories,
):
    _, jobs, deliveries, _ = export_repositories
    job, worker_id, lease_generation = await _leased_packaging_job(jobs)

    attempt = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.PRIMARY,
        started_at="2026-11-02T01:00:00Z",
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert attempt is not None
    assert attempt.attempt_number == 1
    assert attempt.outcome is DeliveryAttemptOutcome.STARTED

    succeeded = await deliveries.finish_attempt(
        attempt.id,
        12345,
        DeliveryAttemptOutcome.SUCCEEDED,
        finished_at="2026-11-02T01:01:00Z",
        telegram_chat_id=12345,
        telegram_message_id=987,
        telegram_file_id="opaque-telegram-file-id",
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert succeeded is not None
    assert succeeded.outcome is DeliveryAttemptOutcome.SUCCEEDED
    assert succeeded.telegram_message_id == 987

    ready = await jobs.transition_job(
        job.id,
        12345,
        [ExportJobState.PACKAGING],
        ExportJobState.READY,
        updates={"expires_at": "2026-11-03T01:01:00Z"},
    )
    assert ready is not None
    assert ready.state is ExportJobState.READY
    assert ready.primary_delivered_at == "2026-11-02T01:01:00+00:00"


@pytest.mark.asyncio
async def test_delivery_attempts_are_owner_scoped(export_repositories):
    _, jobs, deliveries, _ = export_repositories
    job, worker_id, lease_generation = await _leased_packaging_job(jobs)
    assert (
        await deliveries.start_attempt(
            job.id,
            99999,
            DeliveryDocumentKind.PRIMARY,
            worker_id=worker_id,
            lease_generation=lease_generation,
        )
        is None
    )
    attempt = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.PRIMARY,
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert attempt is not None
    assert (
        await deliveries.finish_attempt(
            attempt.id,
            99999,
            DeliveryAttemptOutcome.FAILED,
            worker_id=worker_id,
            lease_generation=lease_generation,
        )
        is None
    )
    assert await deliveries.list_attempts(job.id, 99999) is None
    assert await deliveries.list_attempts(job.id, 12345) == (attempt,)


@pytest.mark.asyncio
async def test_failed_delivery_can_retry_with_a_new_attempt_number(export_repositories):
    _, jobs, deliveries, _ = export_repositories
    job, worker_id, lease_generation = await _leased_packaging_job(jobs)
    first = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.PRIMARY,
        started_at="2026-11-02T00:59:00Z",
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert first is not None

    failed = await deliveries.finish_attempt(
        first.id,
        12345,
        DeliveryAttemptOutcome.FAILED,
        finished_at="2026-11-02T01:00:00Z",
        error_code="telegram_rate_limited",
        retry_after_seconds=30,
        retry_after_at="2026-11-02T01:00:30Z",
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert failed is not None
    assert failed.retry_after_seconds == 30

    second = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.PRIMARY,
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert second is not None
    assert second.attempt_number == 2
    attempts = await deliveries.list_attempts(job.id, 12345)
    assert attempts is not None
    assert len(attempts) == 2


@pytest.mark.asyncio
async def test_started_or_delivery_unknown_attempt_cannot_be_retried(export_repositories):
    _, jobs, deliveries, _ = export_repositories
    job, worker_id, lease_generation = await _leased_packaging_job(jobs)
    started = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.PRIMARY,
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert started is not None
    with pytest.raises(ValueError, match="previous delivery attempt"):
        await deliveries.start_attempt(
            job.id,
            12345,
            DeliveryDocumentKind.PRIMARY,
            worker_id=worker_id,
            lease_generation=lease_generation,
        )

    unknown = await deliveries.finish_attempt(
        started.id,
        12345,
        DeliveryAttemptOutcome.DELIVERY_UNKNOWN,
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert unknown is not None
    with pytest.raises(ValueError, match="previous delivery attempt"):
        await deliveries.start_attempt(
            job.id,
            12345,
            DeliveryDocumentKind.PRIMARY,
            worker_id=worker_id,
            lease_generation=lease_generation,
        )


@pytest.mark.asyncio
async def test_attempt_cannot_be_finished_twice_or_with_started_outcome(export_repositories):
    _, jobs, deliveries, _ = export_repositories
    job, worker_id, lease_generation = await _leased_packaging_job(jobs)
    attempt = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.PRIMARY,
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert attempt is not None

    with pytest.raises(ValueError, match="final outcome"):
        await deliveries.finish_attempt(
            attempt.id,
            12345,
            DeliveryAttemptOutcome.STARTED,
            worker_id=worker_id,
            lease_generation=lease_generation,
        )

    failed = await deliveries.finish_attempt(
        attempt.id,
        12345,
        DeliveryAttemptOutcome.FAILED,
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert failed is not None
    assert (
        await deliveries.finish_attempt(
            attempt.id,
            12345,
            DeliveryAttemptOutcome.SUCCEEDED,
            worker_id=worker_id,
            lease_generation=lease_generation,
        )
        is None
    )


@pytest.mark.asyncio
async def test_media_attempt_requires_primary_success_and_updates_job_outcome(
    export_repositories,
):
    _, jobs, deliveries, _ = export_repositories
    job, worker_id, lease_generation = await _leased_packaging_job(jobs)

    with pytest.raises(ValueError, match="confirmed primary"):
        await deliveries.start_attempt(
            job.id,
            12345,
            DeliveryDocumentKind.MEDIA,
            worker_id=worker_id,
            lease_generation=lease_generation,
        )

    primary = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.PRIMARY,
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert primary is not None
    assert await deliveries.finish_attempt(
        primary.id,
        12345,
        DeliveryAttemptOutcome.SUCCEEDED,
        telegram_chat_id=12345,
        telegram_message_id=988,
        worker_id=worker_id,
        lease_generation=lease_generation,
    )

    media = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.MEDIA,
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert media is not None
    sent = await deliveries.finish_attempt(
        media.id,
        12345,
        DeliveryAttemptOutcome.SUCCEEDED,
        telegram_chat_id=12345,
        telegram_message_id=989,
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert sent is not None
    refreshed = await jobs.get_job(job.id, owner_telegram_user_id=12345)
    assert refreshed is not None
    assert refreshed.media_outcome is not None
    assert refreshed.media_outcome.value == "sent"


@pytest.mark.asyncio
async def test_stale_worker_cannot_start_or_finish_delivery_after_reclaim(
    export_repositories,
):
    _, jobs, deliveries, _ = export_repositories
    job, old_worker, old_generation = await _leased_packaging_job(jobs)

    old_attempt = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.PRIMARY,
        worker_id=old_worker,
        lease_generation=old_generation,
    )
    assert old_attempt is not None

    released = await jobs.release_lease(
        job.id,
        old_worker,
        old_generation,
    )
    assert released is not None

    new_worker = "replacement-delivery-worker"
    reclaimed = await jobs.claim_next_job(new_worker)
    assert reclaimed is not None
    assert reclaimed.id == job.id
    assert reclaimed.lease_generation == old_generation + 1

    assert (
        await deliveries.start_attempt(
            job.id,
            12345,
            DeliveryDocumentKind.PRIMARY,
            worker_id=old_worker,
            lease_generation=old_generation,
        )
        is None
    )
    assert (
        await deliveries.finish_attempt(
            old_attempt.id,
            12345,
            DeliveryAttemptOutcome.SUCCEEDED,
            worker_id=old_worker,
            lease_generation=old_generation,
        )
        is None
    )
    assert (
        await deliveries.finish_attempt(
            old_attempt.id,
            12345,
            DeliveryAttemptOutcome.SUCCEEDED,
            worker_id=new_worker,
            lease_generation=reclaimed.lease_generation,
        )
        is None
    )

    # The replacement worker must not retry an attempt whose delivery
    # outcome is unresolved: the previous worker may have sent it before
    # losing its lease, so retrying could duplicate the Telegram document.
    with pytest.raises(ValueError, match="previous delivery attempt must be resolved as failed"):
        await deliveries.start_attempt(
            job.id,
            12345,
            DeliveryDocumentKind.PRIMARY,
            worker_id=new_worker,
            lease_generation=reclaimed.lease_generation,
        )


@pytest.mark.asyncio
async def test_cleanup_tasks_cover_telegram_and_staging_resources(export_repositories):
    _, jobs, _, cleanup = export_repositories
    job = await _packaging_job(jobs)

    telegram_task = await cleanup.create_telegram_message_task(
        job.id, 12345, -100123, 987, next_attempt_at="2026-11-02T02:00:00Z"
    )
    staging_task = await cleanup.create_staging_task(
        job.id,
        12345,
        "b" * 32,
        next_attempt_at="2026-11-02T02:00:00Z",
    )
    assert telegram_task is not None
    assert staging_task is not None
    assert telegram_task.telegram_chat_id == -100123
    assert telegram_task.telegram_message_id == 987
    assert staging_task.staging_key == "b" * 32
    assert staging_task.telegram_chat_id is None

    due = await cleanup.list_due_tasks("2026-11-02T02:00:00Z")
    assert {task.id for task in due} == {telegram_task.id, staging_task.id}


@pytest.mark.asyncio
async def test_cleanup_due_list_includes_tasks_past_deadline_before_retry_time(
    export_repositories,
):
    _, jobs, _, cleanup = export_repositories
    job = await _packaging_job(jobs)
    expired = await cleanup.create_staging_task(
        job.id,
        12345,
        "c" * 32,
        next_attempt_at="2026-11-02T04:00:00Z",
        deadline_at="2026-11-02T01:00:00Z",
    )
    future = await cleanup.create_staging_task(
        job.id,
        12345,
        "d" * 32,
        next_attempt_at="2026-11-02T04:00:00Z",
        deadline_at="2026-11-02T05:00:00Z",
    )
    assert expired is not None
    assert future is not None

    due = await cleanup.list_due_tasks("2026-11-02T02:00:00Z")

    assert [task.id for task in due] == [expired.id]


@pytest.mark.asyncio
async def test_cleanup_task_retry_and_terminal_update_are_compare_and_set(
    export_repositories,
):
    _, jobs, _, cleanup = export_repositories
    job = await _packaging_job(jobs)
    task = await cleanup.create_staging_task(job.id, 12345, "e" * 32)
    assert task is not None

    retry = await cleanup.record_attempt(
        task.id,
        CleanupTaskState.PENDING,
        next_attempt_at="2026-11-02T03:00:00Z",
        error_code="temporary_io_error",
        updated_at="2026-11-02T02:00:00Z",
    )
    assert retry is not None
    assert retry.attempt_count == 1
    assert retry.last_error_code == "temporary_io_error"
    assert retry.next_attempt_at == "2026-11-02T03:00:00+00:00"

    done = await cleanup.record_attempt(
        task.id,
        CleanupTaskState.SUCCEEDED,
        updated_at="2026-11-02T03:01:00Z",
    )
    assert done is not None
    assert done.state is CleanupTaskState.SUCCEEDED
    assert done.attempt_count == 2
    assert await cleanup.record_attempt(task.id, CleanupTaskState.SUCCEEDED) is None


@pytest.mark.asyncio
async def test_cleanup_task_survives_job_deletion_and_can_be_completed(
    export_repositories,
):
    database, jobs, _, cleanup = export_repositories
    job = await _packaging_job(jobs)
    task = await cleanup.create_staging_task(job.id, 12345, "e" * 32)
    assert task is not None

    connection = await database.connect()
    try:
        await connection.execute("DELETE FROM export_jobs WHERE id = ?", (job.id,))
        await connection.commit()
    finally:
        await connection.close()

    orphaned = await cleanup.get_task(task.id)
    assert orphaned is not None
    assert orphaned.job_id is None
    completed = await cleanup.record_attempt(task.id, CleanupTaskState.SUCCEEDED)
    assert completed is not None
    assert completed.state is CleanupTaskState.SUCCEEDED


@pytest.mark.asyncio
async def test_cleanup_tasks_are_created_only_for_owned_jobs(export_repositories):
    _, jobs, _, cleanup = export_repositories
    job = await _packaging_job(jobs)
    assert await cleanup.create_staging_task(job.id, 99999, "e" * 32) is None
    with pytest.raises(ValueError, match="32-character lowercase hexadecimal"):
        await cleanup.create_staging_task(job.id, 12345, "")
    with pytest.raises(ValueError, match="limit"):
        await cleanup.list_due_tasks("2026-11-02T00:00:00Z", limit=0)


@pytest.mark.asyncio
async def test_delivery_attempt_timestamps_must_be_timezone_aware(export_repositories):
    _, jobs, deliveries, _ = export_repositories
    job, worker_id, lease_generation = await _leased_packaging_job(jobs)

    with pytest.raises(ValueError, match="timezone"):
        await deliveries.start_attempt(
            job.id,
            12345,
            DeliveryDocumentKind.PRIMARY,
            started_at="2026-11-02T01:00:00",
            worker_id=worker_id,
            lease_generation=lease_generation,
        )

    attempt = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.PRIMARY,
        started_at="2026-11-02T01:00:00Z",
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert attempt is not None

    with pytest.raises(ValueError, match="timezone"):
        await deliveries.finish_attempt(
            attempt.id,
            12345,
            DeliveryAttemptOutcome.FAILED,
            finished_at="2026-11-02T01:01:00",
            worker_id=worker_id,
            lease_generation=lease_generation,
        )
    with pytest.raises(ValueError, match="timezone"):
        await deliveries.finish_attempt(
            attempt.id,
            12345,
            DeliveryAttemptOutcome.FAILED,
            finished_at="2026-11-02T01:01:00Z",
            retry_after_at="2026-11-02T01:02:00",
            worker_id=worker_id,
            lease_generation=lease_generation,
        )


@pytest.mark.asyncio
async def test_delivery_attempt_cannot_finish_before_it_started(export_repositories):
    _, jobs, deliveries, _ = export_repositories
    job, worker_id, lease_generation = await _leased_packaging_job(jobs)
    attempt = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.PRIMARY,
        started_at="2026-11-02T01:01:00Z",
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert attempt is not None

    with pytest.raises(ValueError, match="before its start"):
        await deliveries.finish_attempt(
            attempt.id,
            12345,
            DeliveryAttemptOutcome.FAILED,
            finished_at="2026-11-02T01:00:00Z",
            worker_id=worker_id,
            lease_generation=lease_generation,
        )
    with pytest.raises(ValueError, match="retry_after_at must not be before"):
        await deliveries.finish_attempt(
            attempt.id,
            12345,
            DeliveryAttemptOutcome.FAILED,
            finished_at="2026-11-02T01:02:00Z",
            retry_after_at="2026-11-02T01:01:00Z",
            worker_id=worker_id,
            lease_generation=lease_generation,
        )


@pytest.mark.asyncio
async def test_cleanup_timestamps_must_be_timezone_aware(export_repositories):
    _, jobs, _, cleanup = export_repositories
    job = await _packaging_job(jobs)

    with pytest.raises(ValueError, match="timezone"):
        await cleanup.create_staging_task(
            job.id,
            12345,
            "e" * 32,
            next_attempt_at="2026-11-02T01:00:00",
        )
    with pytest.raises(ValueError, match="timezone"):
        await cleanup.create_staging_task(
            job.id,
            12345,
            "e" * 32,
            deadline_at="2026-11-02T01:00:00",
        )
    with pytest.raises(ValueError, match="timezone"):
        await cleanup.list_due_tasks("2026-11-02T01:00:00")

    task = await cleanup.create_staging_task(job.id, 12345, "e" * 32)
    assert task is not None
    with pytest.raises(ValueError, match="timezone"):
        await cleanup.record_attempt(
            task.id,
            CleanupTaskState.PENDING,
            next_attempt_at="2026-11-02T02:00:00",
            updated_at="2026-11-02T01:00:00Z",
        )
    with pytest.raises(ValueError, match="timezone"):
        await cleanup.record_attempt(
            task.id,
            CleanupTaskState.PENDING,
            next_attempt_at="2026-11-02T02:00:00Z",
            updated_at="2026-11-02T01:00:00",
        )


@pytest.mark.asyncio
async def test_concurrent_start_attempts_cannot_create_two_unresolved_attempts(
    export_repositories,
):
    _, jobs, deliveries, _ = export_repositories
    job, worker_id, lease_generation = await _leased_packaging_job(jobs)

    results = await asyncio.gather(
        deliveries.start_attempt(
            job.id,
            12345,
            DeliveryDocumentKind.PRIMARY,
            worker_id=worker_id,
            lease_generation=lease_generation,
        ),
        deliveries.start_attempt(
            job.id,
            12345,
            DeliveryDocumentKind.PRIMARY,
            worker_id=worker_id,
            lease_generation=lease_generation,
        ),
        return_exceptions=True,
    )

    attempts = [
        result for result in results if result is not None and not isinstance(result, BaseException)
    ]
    failures = [result for result in results if isinstance(result, ValueError)]
    assert len(attempts) == 1
    assert len(failures) == 1
    assert attempts[0].outcome is DeliveryAttemptOutcome.STARTED


@pytest.mark.asyncio
async def test_concurrent_finish_attempts_resolve_attempt_exactly_once(
    export_repositories,
):
    _, jobs, deliveries, _ = export_repositories
    job, worker_id, lease_generation = await _leased_packaging_job(jobs)
    attempt = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.PRIMARY,
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert attempt is not None

    results = await asyncio.gather(
        deliveries.finish_attempt(
            attempt.id,
            12345,
            DeliveryAttemptOutcome.FAILED,
            error_code="telegram_failed",
            worker_id=worker_id,
            lease_generation=lease_generation,
        ),
        deliveries.finish_attempt(
            attempt.id,
            12345,
            DeliveryAttemptOutcome.FAILED,
            error_code="telegram_failed",
            worker_id=worker_id,
            lease_generation=lease_generation,
        ),
    )

    assert sum(result is not None for result in results) == 1
    attempts = await deliveries.list_attempts(job.id, 12345)
    assert attempts is not None
    assert len(attempts) == 1
    assert attempts[0].outcome is DeliveryAttemptOutcome.FAILED


@pytest.mark.asyncio
async def test_failed_delivery_respects_explicit_retry_after_timestamp(export_repositories):
    _, jobs, deliveries, _ = export_repositories
    job, worker_id, lease_generation = await _leased_packaging_job(jobs)
    now = datetime.now(timezone.utc)
    attempt = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.PRIMARY,
        started_at=(now - timedelta(seconds=1)).isoformat(),
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert attempt is not None
    await deliveries.finish_attempt(
        attempt.id,
        12345,
        DeliveryAttemptOutcome.FAILED,
        finished_at=now.isoformat(),
        retry_after_at=(now + timedelta(hours=1)).isoformat(),
        error_code="telegram_rate_limited",
        worker_id=worker_id,
        lease_generation=lease_generation,
    )

    with pytest.raises(ValueError, match="retry is not due"):
        await deliveries.start_attempt(
            job.id,
            12345,
            DeliveryDocumentKind.PRIMARY,
            worker_id=worker_id,
            lease_generation=lease_generation,
        )


@pytest.mark.asyncio
async def test_failed_delivery_respects_retry_after_seconds(export_repositories):
    _, jobs, deliveries, _ = export_repositories
    job, worker_id, lease_generation = await _leased_packaging_job(jobs)
    now = datetime.now(timezone.utc)
    attempt = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.PRIMARY,
        started_at=(now - timedelta(seconds=1)).isoformat(),
        worker_id=worker_id,
        lease_generation=lease_generation,
    )
    assert attempt is not None
    await deliveries.finish_attempt(
        attempt.id,
        12345,
        DeliveryAttemptOutcome.FAILED,
        finished_at=now.isoformat(),
        retry_after_seconds=3600,
        error_code="telegram_rate_limited",
        worker_id=worker_id,
        lease_generation=lease_generation,
    )

    with pytest.raises(ValueError, match="retry is not due"):
        await deliveries.start_attempt(
            job.id,
            12345,
            DeliveryDocumentKind.PRIMARY,
            worker_id=worker_id,
            lease_generation=lease_generation,
        )


@pytest.mark.asyncio
async def test_owner_reply_reconciles_unknown_primary_and_schedules_expiry(export_repositories):
    _, jobs, deliveries, cleanup = export_repositories
    job, worker_id, generation = await _leased_packaging_job(jobs)
    started = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.PRIMARY,
        worker_id=worker_id,
        lease_generation=generation,
        started_at="2026-11-02T01:00:00Z",
    )
    assert started is not None
    unknown = await deliveries.finish_attempt(
        started.id,
        12345,
        DeliveryAttemptOutcome.DELIVERY_UNKNOWN,
        worker_id=worker_id,
        lease_generation=generation,
        finished_at="2026-11-02T01:01:00Z",
        error_code="telegram_network_ambiguous",
    )
    assert unknown is not None

    reconciled = await deliveries.reconcile_received_attempt(
        unknown.id,
        12345,
        telegram_chat_id=12345,
        telegram_message_id=9001,
        telegram_file_id="file-primary",
        delivered_at="2026-11-02T01:00:30Z",
    )

    assert reconciled is not None
    assert reconciled.outcome is DeliveryAttemptOutcome.SUCCEEDED
    assert reconciled.telegram_message_id == 9001
    ready = await jobs.get_job(job.id, owner_telegram_user_id=12345)
    assert ready is not None and ready.state is ExportJobState.READY
    assert ready.primary_delivered_at == "2026-11-02T01:00:30+00:00"
    assert ready.expires_at == "2026-11-03T01:00:30+00:00"
    tasks = await cleanup.list_due_tasks("2026-11-03T01:00:30Z")
    receipt_task = next(task for task in tasks if task.telegram_message_id == 9001)
    assert receipt_task.telegram_chat_id == 12345
    assert receipt_task.deadline_at == "2026-11-04T01:00:30+00:00"

    assert (
        await deliveries.reconcile_received_attempt(
            unknown.id,
            12345,
            telegram_chat_id=12345,
            telegram_message_id=9001,
            telegram_file_id="file-primary",
            delivered_at="2026-11-02T01:00:30Z",
        )
        is None
    )
    assert len(await cleanup.list_due_tasks("2026-11-03T01:00:30Z")) == 1


@pytest.mark.asyncio
async def test_owner_reply_reconciles_unknown_media_without_changing_primary_expiry(
    export_repositories,
):
    _, jobs, deliveries, cleanup = export_repositories
    job, worker_id, generation = await _leased_packaging_job(jobs)
    primary = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.PRIMARY,
        worker_id=worker_id,
        lease_generation=generation,
    )
    assert primary is not None
    confirmed_primary = await deliveries.finish_attempt(
        primary.id,
        12345,
        DeliveryAttemptOutcome.SUCCEEDED,
        worker_id=worker_id,
        lease_generation=generation,
        telegram_chat_id=12345,
        telegram_message_id=8001,
        telegram_file_id="primary",
    )
    assert confirmed_primary is not None
    media = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.MEDIA,
        worker_id=worker_id,
        lease_generation=generation,
        started_at="2026-11-02T01:30:00Z",
    )
    assert media is not None
    unknown = await deliveries.finish_attempt(
        media.id,
        12345,
        DeliveryAttemptOutcome.DELIVERY_UNKNOWN,
        worker_id=worker_id,
        lease_generation=generation,
        error_code="media_delivery_ambiguous",
    )
    assert unknown is not None
    ready = await jobs.transition_claimed_job(
        job.id,
        worker_id,
        generation,
        [ExportJobState.PACKAGING],
        ExportJobState.READY,
        updates={"expires_at": "2026-11-03T01:00:00+00:00"},
    )
    assert ready is not None

    reconciled = await deliveries.reconcile_received_attempt(
        unknown.id,
        12345,
        telegram_chat_id=12345,
        telegram_message_id=9002,
        telegram_file_id="file-media",
        delivered_at="2026-11-02T02:00:00Z",
    )

    assert reconciled is not None and reconciled.outcome is DeliveryAttemptOutcome.SUCCEEDED
    refreshed = await jobs.get_job(job.id, owner_telegram_user_id=12345)
    assert refreshed is not None and refreshed.media_outcome.value == "sent"
    assert refreshed.expires_at == "2026-11-03T01:00:00+00:00"
    tasks = await cleanup.list_due_tasks("2026-11-03T02:00:00Z")
    assert any(task.telegram_message_id == 9002 for task in tasks)
