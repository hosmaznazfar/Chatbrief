"""Tests for lease-fenced primary Telegram document delivery."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from telegram.error import NetworkError, RetryAfter

from chatbrief.application_storage import (
    ApplicationDatabase,
    DeliveryAttemptOutcome,
    DeliveryDocumentKind,
    ExportCleanupRepository,
    ExportDeliveryRepository,
    ExportJobState,
    ExportPackageBuilder,
    ExportRepository,
    PrimaryDeliveryUnknown,
    PrimaryDocumentDeliveryHandler,
    PrivateExportStaging,
)


class FakeBot:
    def __init__(self, outcomes=()):
        self.outcomes = list(outcomes)
        self.calls = []

    async def send_document(self, *, chat_id, document, caption):
        self.calls.append((chat_id, document.filename, caption))
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if isinstance(outcome, BaseException):
            raise outcome
        return SimpleNamespace(
            chat=SimpleNamespace(id=chat_id),
            message_id=700 + len(self.calls),
            document=SimpleNamespace(file_id="telegram-file-id"),
        )


@pytest_asyncio.fixture
async def delivery_context(tmp_path):
    database = ApplicationDatabase(str(tmp_path / "application.db"))
    await database.initialize()
    jobs = ExportRepository(database)
    deliveries = ExportDeliveryRepository(database)
    cleanup = ExportCleanupRepository(database)
    staging = PrivateExportStaging(tmp_path / "private-staging")
    job = await jobs.create_job(12345, "2026-11-02T00:00:00Z")
    claimed = await jobs.claim_next_job("delivery-worker")
    assert claimed is not None
    collecting = await jobs.transition_claimed_job(
        job.id,
        "delivery-worker",
        claimed.lease_generation,
        [ExportJobState.QUEUED],
        ExportJobState.COLLECTING,
    )
    assert collecting is not None
    key = staging.create_generation()
    staging.write_json(
        key,
        "export.json",
        {
            "schema_version": 1,
            "export_id": job.export_id,
            "created_at": "2026-11-02T00:00:00Z",
            "cutoff_at": "2026-11-02T00:00:00Z",
        },
    )
    staging.write_json(
        key,
        "export-report.json",
        {
            "schema_version": 1,
            "export_id": job.export_id,
            "result": "complete",
            "counts": {
                "sources": 0,
                "messages": 0,
                "subscriptions": 0,
                "preferences": 0,
                "schedules": 0,
                "delivery_history": 0,
            },
            "omissions": [],
            "warnings": [],
        },
    )
    packaging = await jobs.transition_claimed_job(
        job.id,
        "delivery-worker",
        claimed.lease_generation,
        [ExportJobState.COLLECTING],
        ExportJobState.PACKAGING,
        updates={"staging_key": key},
    )
    assert packaging is not None
    yield database, jobs, deliveries, cleanup, staging, packaging


def _handler(context, bot, sleeps=None):
    _, jobs, deliveries, cleanup, staging, _ = context

    async def record_sleep(seconds):
        if sleeps is not None:
            sleeps.append(seconds)
        await asyncio.sleep(seconds)

    return PrimaryDocumentDeliveryHandler(
        bot,
        jobs,
        deliveries,
        cleanup,
        ExportPackageBuilder(staging),
        staging,
        logging.getLogger("test-primary-delivery"),
        sleep=(record_sleep if sleeps is not None else _no_sleep),
    )


async def _no_sleep(_seconds):
    return None


@pytest.mark.asyncio
async def test_successful_delivery_persists_receipt_expiry_and_cleanup(delivery_context):
    _, jobs, deliveries, cleanup, staging, job = delivery_context
    bot = FakeBot()
    await _handler(delivery_context, bot)(job)

    ready = await jobs.get_job(job.id, owner_telegram_user_id=12345)
    assert ready is not None and ready.state is ExportJobState.READY
    delivered = datetime.fromisoformat(ready.primary_delivered_at)
    assert datetime.fromisoformat(ready.expires_at) - delivered == timedelta(hours=24)
    attempts = await deliveries.list_attempts(job.id, 12345)
    assert attempts is not None and len(attempts) == 1
    assert attempts[0].outcome is DeliveryAttemptOutcome.SUCCEEDED
    assert attempts[0].telegram_chat_id == 12345
    assert attempts[0].telegram_message_id == 701
    assert attempts[0].telegram_file_id == "telegram-file-id"
    tasks = await cleanup.list_due_tasks(datetime.now(timezone.utc).isoformat())
    assert len(tasks) == 1
    assert tasks[0].staging_key == job.staging_key
    deletion_task = await cleanup.create_telegram_message_task(
        job.id,
        12345,
        12345,
        701,
        next_attempt_at=ready.expires_at,
        deadline_at=(delivered + timedelta(hours=48)).isoformat(),
    )
    assert deletion_task is not None
    assert deletion_task.id != tasks[0].id
    repeated = await cleanup.create_telegram_message_task(
        job.id,
        12345,
        12345,
        701,
        next_attempt_at=ready.expires_at,
        deadline_at=(delivered + timedelta(hours=48)).isoformat(),
    )
    assert repeated is not None and repeated.id == deletion_task.id
    assert not (staging.root / job.staging_key).exists()
    assert len(bot.calls) == 1


@pytest.mark.asyncio
async def test_retry_after_is_recorded_and_respected_before_retry(delivery_context):
    _, jobs, deliveries, _, _, job = delivery_context
    bot = FakeBot([RetryAfter(2)])
    sleeps = []
    await _handler(delivery_context, bot, sleeps)(job)

    attempts = await deliveries.list_attempts(job.id, 12345)
    assert attempts is not None
    assert [attempt.outcome for attempt in attempts] == [
        DeliveryAttemptOutcome.FAILED,
        DeliveryAttemptOutcome.SUCCEEDED,
    ]
    assert attempts[0].retry_after_seconds == 5
    assert len(bot.calls) == 2
    assert sleeps and sleeps[0] >= 5
    ready = await jobs.get_job(job.id, owner_telegram_user_id=12345)
    assert ready is not None and ready.state is ExportJobState.READY


@pytest.mark.asyncio
async def test_network_error_is_ambiguous_and_never_automatically_resent(delivery_context):
    _, jobs, deliveries, _, _, job = delivery_context
    bot = FakeBot([NetworkError("connection lost after request")])
    handler = _handler(delivery_context, bot)
    with pytest.raises(PrimaryDeliveryUnknown):
        await handler(job)
    attempts = await deliveries.list_attempts(job.id, 12345)
    assert attempts is not None
    assert attempts[-1].outcome is DeliveryAttemptOutcome.DELIVERY_UNKNOWN
    assert len(bot.calls) == 1
    assert not (delivery_context[4].root / job.staging_key).exists()

    await jobs.release_lease(
        job.id,
        "delivery-worker",
        job.lease_generation,
        next_run_at=(datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
    )
    reclaimed = await jobs.claim_next_job("replacement-worker")
    assert reclaimed is not None
    with pytest.raises(PrimaryDeliveryUnknown):
        await handler(reclaimed)
    assert len(bot.calls) == 1
    refreshed = await deliveries.list_attempts(job.id, 12345)
    assert refreshed is not None and len(refreshed) == 1
    assert refreshed[0].outcome is DeliveryAttemptOutcome.DELIVERY_UNKNOWN


@pytest.mark.asyncio
async def test_successful_attempt_is_finalized_after_worker_crash_without_resend(delivery_context):
    _, jobs, deliveries, _, _, job = delivery_context
    attempt = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.PRIMARY,
        worker_id="delivery-worker",
        lease_generation=job.lease_generation,
    )
    assert attempt is not None
    succeeded = await deliveries.finish_attempt(
        attempt.id,
        12345,
        DeliveryAttemptOutcome.SUCCEEDED,
        worker_id="delivery-worker",
        lease_generation=job.lease_generation,
        telegram_chat_id=12345,
        telegram_message_id=799,
        finished_at=(datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat(),
    )
    assert succeeded is not None
    bot = FakeBot()
    await _handler(delivery_context, bot)(job)
    ready = await jobs.get_job(job.id, owner_telegram_user_id=12345)
    assert ready is not None and ready.state is ExportJobState.READY
    assert datetime.fromisoformat(ready.expires_at) - datetime.fromisoformat(
        ready.primary_delivered_at
    ) == timedelta(hours=24)
    assert not bot.calls


@pytest.mark.asyncio
async def test_interrupted_started_attempt_is_recovered_as_unknown(delivery_context):
    _, jobs, deliveries, _, _, job = delivery_context
    attempt = await deliveries.start_attempt(
        job.id,
        12345,
        DeliveryDocumentKind.PRIMARY,
        worker_id="delivery-worker",
        lease_generation=job.lease_generation,
    )
    assert attempt is not None
    await jobs.release_lease(job.id, "delivery-worker", job.lease_generation)
    replacement = await jobs.claim_next_job("replacement-worker")
    assert replacement is not None
    bot = FakeBot()
    with pytest.raises(PrimaryDeliveryUnknown):
        await _handler(delivery_context, bot)(replacement)
    attempts = await deliveries.list_attempts(job.id, 12345)
    assert attempts is not None
    assert attempts[0].outcome is DeliveryAttemptOutcome.DELIVERY_UNKNOWN
    assert attempts[0].error_code == "interrupted_send"
    assert not bot.calls


@pytest.mark.asyncio
async def test_cancelled_send_is_recorded_unknown_and_staging_is_discarded(delivery_context):
    _, jobs, deliveries, cleanup, staging, job = delivery_context
    bot = FakeBot([asyncio.CancelledError()])
    with pytest.raises(asyncio.CancelledError):
        await _handler(delivery_context, bot)(job)
    attempts = await deliveries.list_attempts(job.id, 12345)
    assert attempts is not None
    assert attempts[0].outcome is DeliveryAttemptOutcome.DELIVERY_UNKNOWN
    assert attempts[0].error_code == "send_cancelled"
    assert not (staging.root / job.staging_key).exists()
    cleanup_tasks = await cleanup.list_due_tasks(datetime.now(timezone.utc).isoformat())
    assert any(task.staging_key == job.staging_key for task in cleanup_tasks)
    current = await jobs.get_job(job.id, owner_telegram_user_id=12345)
    assert current is not None and current.state is ExportJobState.PACKAGING


@pytest.mark.asyncio
async def test_media_companion_is_sent_after_primary_and_has_separate_expiry(delivery_context):
    _, jobs, deliveries, cleanup, staging, job = delivery_context
    staging.write_generated_file(
        job.staging_key, "media.zip", lambda stream: stream.write(b"media-zip")
    )
    bot = FakeBot()
    await _handler(delivery_context, bot)(job)

    ready = await jobs.get_job(job.id, owner_telegram_user_id=12345)
    assert ready is not None and ready.state is ExportJobState.READY
    assert ready.media_outcome is not None and ready.media_outcome.value == "sent"
    attempts = await deliveries.list_attempts(job.id, 12345)
    assert attempts is not None
    assert {attempt.document_kind for attempt in attempts} == {
        DeliveryDocumentKind.PRIMARY,
        DeliveryDocumentKind.MEDIA,
    }
    assert [call[1] for call in bot.calls] == ["export.zip", "chatbrief-media.zip"]
    cleanup_due_at = (datetime.fromisoformat(ready.expires_at) + timedelta(seconds=2)).isoformat()
    tasks = await cleanup.list_due_tasks(cleanup_due_at)
    assert len(tasks) == 3  # primary receipt, media receipt, private staging
    assert sum(task.task_type.value == "telegram_message_delete" for task in tasks) == 2
    assert any(task.task_type.value == "staging_delete" for task in tasks)


@pytest.mark.asyncio
async def test_ambiguous_media_delivery_does_not_resend_or_block_primary_export(delivery_context):
    _, jobs, deliveries, _, staging, job = delivery_context
    staging.write_generated_file(
        job.staging_key, "media.zip", lambda stream: stream.write(b"media-zip")
    )
    bot = FakeBot([None, NetworkError("media send outcome unknown")])
    await _handler(delivery_context, bot)(job)

    ready = await jobs.get_job(job.id, owner_telegram_user_id=12345)
    assert ready is not None and ready.state is ExportJobState.READY
    assert ready.media_outcome is not None and ready.media_outcome.value == "delivery_unknown"
    attempts = await deliveries.list_attempts(job.id, 12345)
    assert attempts is not None and len(attempts) == 2
    media_attempt = next(
        item for item in attempts if item.document_kind is DeliveryDocumentKind.MEDIA
    )
    assert media_attempt.outcome is DeliveryAttemptOutcome.DELIVERY_UNKNOWN
    assert len(bot.calls) == 2
