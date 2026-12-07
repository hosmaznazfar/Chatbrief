"""Tests for durable export-job persistence and state transitions."""

import asyncio

import pytest
import pytest_asyncio

from chatbrief.application_storage import ApplicationDatabase
from chatbrief.application_storage.exports import (
    ActiveExportExistsError,
    ExportJobState,
    ExportRepository,
    InvalidExportTransitionError,
)


@pytest_asyncio.fixture
async def export_repository(tmp_path):
    database = ApplicationDatabase(str(tmp_path / "application.db"))
    await database.initialize()
    return ExportRepository(database)


@pytest.mark.asyncio
async def test_create_and_read_export_job_is_scoped_to_its_owner(export_repository):
    job = await export_repository.create_job(
        12345,
        "2026-11-02T00:00:00+00:00",
        created_at="2026-11-02T01:00:00+00:00",
    )

    assert job.state is ExportJobState.QUEUED
    assert job.owner_telegram_user_id == 12345
    assert job.id != job.export_id
    assert await export_repository.get_job(job.id) == job
    assert await export_repository.get_job(job.id, owner_telegram_user_id=12345) == job
    assert await export_repository.get_job(job.id, owner_telegram_user_id=99999) is None
    unauthorized_transition = await export_repository.transition_job(
        job.id,
        99999,
        [ExportJobState.QUEUED],
        ExportJobState.COLLECTING,
    )
    assert unauthorized_transition is None
    assert await export_repository.get_active_job(12345) == job


@pytest.mark.asyncio
async def test_only_one_blocking_export_per_user(export_repository):
    first = await export_repository.create_job(12345, "2026-11-02T00:00:00Z")

    with pytest.raises(ActiveExportExistsError):
        await export_repository.create_job(12345, "2026-11-02T00:00:00Z")

    second_user_job = await export_repository.create_job(67890, "2026-11-02T00:00:00Z")
    assert second_user_job.owner_telegram_user_id == 67890

    failed = await export_repository.transition_job(
        first.id,
        12345,
        [ExportJobState.QUEUED],
        ExportJobState.FAILED,
        updated_at="2026-11-02T01:00:00Z",
    )
    assert failed is not None
    assert failed.terminal_at == "2026-11-02T01:00:00+00:00"

    replacement = await export_repository.create_job(12345, "2026-11-02T02:00:00Z")
    assert replacement.state is ExportJobState.QUEUED


@pytest.mark.asyncio
async def test_transition_is_compare_and_set_and_updates_metadata(export_repository):
    job = await export_repository.create_job(12345, "2026-11-02T00:00:00Z")

    collecting = await export_repository.transition_job(
        job.id,
        12345,
        [ExportJobState.QUEUED],
        ExportJobState.COLLECTING,
        updated_at="2026-11-02T01:00:00Z",
    )
    assert collecting is not None
    assert collecting.state is ExportJobState.COLLECTING

    stale_transition = await export_repository.transition_job(
        job.id,
        12345,
        [ExportJobState.QUEUED],
        ExportJobState.FAILED,
        updated_at="2026-11-02T01:01:00Z",
    )
    assert stale_transition is None
    assert await export_repository.get_job(job.id) == collecting

    packaging = await export_repository.transition_job(
        job.id,
        12345,
        [ExportJobState.COLLECTING],
        ExportJobState.PACKAGING,
        updates={"staging_key": "a" * 32},
    )
    assert packaging is not None
    assert packaging.staging_key == "a" * 32


@pytest.mark.asyncio
async def test_transition_rejects_skipping_required_lifecycle_states(export_repository):
    job = await export_repository.create_job(12345, "2026-11-02T00:00:00Z")

    with pytest.raises(InvalidExportTransitionError):
        await export_repository.transition_job(
            job.id,
            12345,
            [ExportJobState.QUEUED],
            ExportJobState.READY,
        )

    collecting = await export_repository.transition_job(
        job.id, 12345, [ExportJobState.QUEUED], ExportJobState.COLLECTING
    )
    assert collecting is not None
    with pytest.raises(InvalidExportTransitionError):
        await export_repository.transition_job(
            job.id, 12345, [ExportJobState.COLLECTING], ExportJobState.INVALIDATED
        )


@pytest.mark.asyncio
async def test_ready_transition_requires_confirmed_primary_attempt(export_repository):
    job = await export_repository.create_job(12345, "2026-11-02T00:00:00Z")
    await export_repository.transition_job(
        job.id, 12345, [ExportJobState.QUEUED], ExportJobState.COLLECTING
    )
    await export_repository.transition_job(
        job.id, 12345, [ExportJobState.COLLECTING], ExportJobState.PACKAGING
    )

    with pytest.raises(ValueError, match="confirmed primary delivery attempt"):
        await export_repository.transition_job(
            job.id,
            12345,
            [ExportJobState.PACKAGING],
            ExportJobState.READY,
            updates={
                "primary_delivered_at": "2026-11-02T02:00:00Z",
                "expires_at": "2026-11-03T02:00:00Z",
            },
        )

    unchanged = await export_repository.get_job(job.id)
    assert unchanged is not None
    assert unchanged.state is ExportJobState.PACKAGING


@pytest.mark.asyncio
async def test_transition_rejects_unknown_fields_and_invalid_json(export_repository):
    job = await export_repository.create_job(12345, "2026-11-02T00:00:00Z")

    with pytest.raises(ValueError, match="Unsupported export-job fields"):
        await export_repository.transition_job(
            job.id,
            12345,
            [ExportJobState.QUEUED],
            ExportJobState.COLLECTING,
            updates={"owner_telegram_user_id": "999"},
        )

    with pytest.raises(ValueError, match="valid JSON"):
        await export_repository.transition_job(
            job.id,
            12345,
            [ExportJobState.QUEUED],
            ExportJobState.COLLECTING,
            updates={"report_json": "{invalid"},
        )

    unchanged = await export_repository.get_job(job.id)
    assert unchanged is not None
    assert unchanged.state is ExportJobState.QUEUED


@pytest.mark.asyncio
async def test_terminal_states_release_active_export_constraint(export_repository):
    job = await export_repository.create_job(12345, "2026-11-02T00:00:00Z")

    failed = await export_repository.transition_job(
        job.id,
        12345,
        [ExportJobState.QUEUED],
        ExportJobState.FAILED,
    )
    assert failed is not None
    assert failed.terminal_at is not None
    assert await export_repository.get_active_job(12345) is None

    replacement = await export_repository.create_job(12345, "2026-11-02T01:00:00Z")
    assert replacement.state is ExportJobState.QUEUED


@pytest.mark.asyncio
async def test_owner_id_must_be_positive(export_repository):
    with pytest.raises(ValueError, match="positive integer"):
        await export_repository.create_job(0, "2026-11-02T00:00:00Z")


@pytest.mark.asyncio
async def test_worker_claim_is_atomic_and_assigns_first_lease_generation(export_repository):
    job = await export_repository.create_job(12345, "2026-11-02T00:00:00Z")
    first, second = await asyncio.gather(
        export_repository.claim_next_job("worker-a", now="2026-11-02T01:00:00Z", lease_seconds=60),
        export_repository.claim_next_job("worker-b", now="2026-11-02T01:00:00Z", lease_seconds=60),
    )

    claims = [claim for claim in (first, second) if claim is not None]
    assert len(claims) == 1
    assert claims[0].id == job.id
    assert claims[0].lease_generation == 1
    assert claims[0].lease_owner in {"worker-a", "worker-b"}
    assert claims[0].lease_expires_at == "2026-11-02T01:01:00+00:00"


@pytest.mark.asyncio
async def test_expired_lease_reclaim_fences_stale_worker(export_repository):
    job = await export_repository.create_job(12345, "2026-11-02T00:00:00Z")
    first_claim = await export_repository.claim_next_job(
        "worker-a", now="2026-11-02T01:00:00Z", lease_seconds=60
    )
    assert first_claim is not None

    reclaimed = await export_repository.claim_next_job(
        "worker-b", now="2026-11-02T01:01:00Z", lease_seconds=60
    )
    assert reclaimed is not None
    assert reclaimed.id == job.id
    assert reclaimed.lease_owner == "worker-b"
    assert reclaimed.lease_generation == first_claim.lease_generation + 1

    assert (
        await export_repository.renew_lease(
            job.id,
            "worker-a",
            first_claim.lease_generation,
            now="2026-11-02T01:01:01Z",
        )
        is None
    )
    assert (
        await export_repository.release_lease(
            job.id,
            "worker-a",
            first_claim.lease_generation,
            now="2026-11-02T01:01:01Z",
        )
        is None
    )
    assert (
        await export_repository.transition_claimed_job(
            job.id,
            "worker-a",
            first_claim.lease_generation,
            [ExportJobState.QUEUED],
            ExportJobState.COLLECTING,
            updated_at="2026-11-02T01:01:01Z",
        )
        is None
    )

    collecting = await export_repository.transition_claimed_job(
        job.id,
        "worker-b",
        reclaimed.lease_generation,
        [ExportJobState.QUEUED],
        ExportJobState.COLLECTING,
        updated_at="2026-11-02T01:01:02Z",
    )
    assert collecting is not None
    assert collecting.state is ExportJobState.COLLECTING
    assert collecting.lease_owner == "worker-b"


@pytest.mark.asyncio
async def test_worker_lease_can_be_renewed_and_released_with_backoff(export_repository):
    job = await export_repository.create_job(12345, "2026-11-02T00:00:00Z")
    claimed = await export_repository.claim_next_job(
        "worker-a", now="2026-11-02T01:00:00Z", lease_seconds=60
    )
    assert claimed is not None

    renewed = await export_repository.renew_lease(
        job.id,
        "worker-a",
        claimed.lease_generation,
        now="2026-11-02T01:00:30Z",
        lease_seconds=120,
    )
    assert renewed is not None
    assert renewed.lease_expires_at == "2026-11-02T01:02:30+00:00"

    released = await export_repository.release_lease(
        job.id,
        "worker-a",
        claimed.lease_generation,
        now="2026-11-02T01:00:40Z",
        next_run_at="2026-11-02T02:00:00Z",
    )
    assert released is not None
    assert released.lease_owner is None
    assert released.lease_expires_at is None
    assert released.next_run_at == "2026-11-02T02:00:00+00:00"
    assert await export_repository.claim_next_job("worker-b", now="2026-11-02T01:59:59Z") is None

    next_claim = await export_repository.claim_next_job("worker-b", now="2026-11-02T02:00:00Z")
    assert next_claim is not None
    assert next_claim.lease_generation == claimed.lease_generation + 1


@pytest.mark.asyncio
async def test_worker_lease_rejects_invalid_parameters(export_repository):
    with pytest.raises(ValueError, match="Worker ID"):
        await export_repository.claim_next_job(" ")
    with pytest.raises(ValueError, match="Lease duration"):
        await export_repository.claim_next_job("worker-a", lease_seconds=0)
    with pytest.raises(ValueError, match="timezone"):
        await export_repository.claim_next_job("worker-a", now="2026-11-02T01:00:00")


@pytest.mark.asyncio
async def test_claimed_terminal_transition_releases_lease(export_repository):
    job = await export_repository.create_job(12345, "2026-11-02T00:00:00Z")
    claimed = await export_repository.claim_next_job("worker-a", now="2026-11-02T01:00:00Z")
    assert claimed is not None

    failed = await export_repository.transition_claimed_job(
        job.id,
        "worker-a",
        claimed.lease_generation,
        [ExportJobState.QUEUED],
        ExportJobState.FAILED,
        updated_at="2026-11-02T01:00:10Z",
    )
    assert failed is not None
    assert failed.state is ExportJobState.FAILED
    assert failed.terminal_at == "2026-11-02T01:00:10+00:00"
    assert failed.lease_owner is None
    assert failed.lease_expires_at is None


@pytest.mark.asyncio
async def test_claims_rotate_fairly_across_users(export_repository):
    """A recently served user moves behind users who have not been served."""
    for owner in (101, 202, 303):
        await export_repository.create_job(
            owner,
            "2026-11-02T00:00:00Z",
            created_at="2026-11-02T00:00:00Z",
        )

    first = await export_repository.claim_next_job(
        "worker-a", now="2026-11-02T01:00:00Z", lease_seconds=60
    )
    assert first is not None
    assert first.owner_telegram_user_id == 101

    released = await export_repository.release_lease(
        first.id,
        "worker-a",
        first.lease_generation,
        now="2026-11-02T01:00:01Z",
    )
    assert released is not None

    second = await export_repository.claim_next_job(
        "worker-b", now="2026-11-02T01:00:02Z", lease_seconds=60
    )
    assert second is not None
    assert second.owner_telegram_user_id == 202

    released_second = await export_repository.release_lease(
        second.id,
        "worker-b",
        second.lease_generation,
        now="2026-11-02T01:00:03Z",
    )
    assert released_second is not None

    third = await export_repository.claim_next_job(
        "worker-a", now="2026-11-02T01:00:04Z", lease_seconds=60
    )
    assert third is not None
    assert third.owner_telegram_user_id == 303

    released_third = await export_repository.release_lease(
        third.id,
        "worker-a",
        third.lease_generation,
        now="2026-11-02T01:00:05Z",
    )
    assert released_third is not None

    next_round = await export_repository.claim_next_job(
        "worker-b", now="2026-11-02T01:00:06Z", lease_seconds=60
    )
    assert next_round is not None
    assert next_round.owner_telegram_user_id == 101


@pytest.mark.asyncio
async def test_concurrent_export_creation_allows_only_one_job_per_user(export_repository):
    results = await asyncio.gather(
        export_repository.create_job(12345, "2026-11-02T00:00:00Z"),
        export_repository.create_job(12345, "2026-11-02T00:00:00Z"),
        return_exceptions=True,
    )

    created = [result for result in results if not isinstance(result, BaseException)]
    rejected = [result for result in results if isinstance(result, ActiveExportExistsError)]

    assert len(created) == 1
    assert len(rejected) == 1
    assert created[0].owner_telegram_user_id == 12345
    assert await export_repository.get_active_job(12345) == created[0]


@pytest.mark.asyncio
async def test_export_timestamps_must_be_timezone_aware(export_repository):
    with pytest.raises(ValueError, match="timezone"):
        await export_repository.create_job(12345, "2026-11-02T00:00:00")
    with pytest.raises(ValueError, match="timezone"):
        await export_repository.create_job(
            12345,
            "2026-11-02T00:00:00Z",
            created_at="2026-11-02T01:00:00",
        )

    job = await export_repository.create_job(12345, "2026-11-02T00:00:00Z")
    with pytest.raises(ValueError, match="timezone"):
        await export_repository.transition_job(
            job.id,
            12345,
            [ExportJobState.QUEUED],
            ExportJobState.COLLECTING,
            updated_at="2026-11-02T01:00:00",
        )
    with pytest.raises(ValueError, match="timezone"):
        await export_repository.transition_job(
            job.id,
            12345,
            [ExportJobState.QUEUED],
            ExportJobState.COLLECTING,
            updates={"expires_at": "2026-11-03T00:00:00"},
        )


@pytest.mark.asyncio
async def test_export_job_update_metadata_rejects_empty_or_unstable_values(
    export_repository,
):
    job = await export_repository.create_job(12345, "2026-11-02T00:00:00Z")

    with pytest.raises(ValueError, match="staging_key"):
        await export_repository.transition_job(
            job.id,
            12345,
            [ExportJobState.QUEUED],
            ExportJobState.COLLECTING,
            updates={"staging_key": "not-an-opaque-key"},
        )
    with pytest.raises(ValueError, match="last_error_code"):
        await export_repository.transition_job(
            job.id,
            12345,
            [ExportJobState.QUEUED],
            ExportJobState.FAILED,
            updates={"last_error_code": "Not A Stable Code"},
        )


@pytest.mark.asyncio
async def test_job_persists_request_time_retention_boundary(export_repository):
    job = await export_repository.create_job(
        12345,
        "2026-11-02T00:00:00Z",
        retention_start_at="2026-10-19T00:00:00Z",
    )
    loaded = await export_repository.get_job(job.id, owner_telegram_user_id=12345)
    assert loaded is not None
    assert loaded.retention_start_at == "2026-10-19T00:00:00+00:00"


@pytest.mark.asyncio
async def test_job_rejects_retention_boundary_after_cutoff(export_repository):
    with pytest.raises(ValueError, match="must not be after cutoff_at"):
        await export_repository.create_job(
            12345,
            "2026-11-02T00:00:00Z",
            retention_start_at="2026-11-02T00:00:01Z",
        )


@pytest.mark.asyncio
async def test_job_freezes_configured_retention_days_at_creation(export_repository):
    job = await export_repository.create_job(
        12345,
        "2026-11-02T12:00:00Z",
        retention_days=14,
    )
    assert job.retention_start_at == "2026-10-19T12:00:00+00:00"


@pytest.mark.asyncio
async def test_expired_ready_jobs_are_purged_and_cleanup_tasks_survive(export_repository):
    from chatbrief.application_storage import ExportCleanupRepository

    database = export_repository._database
    cleanup = ExportCleanupRepository(database)
    job = await export_repository.create_job(101, "2026-12-01T00:00:00Z")
    task = await cleanup.create_telegram_message_task(
        job.id,
        101,
        101,
        991,
        next_attempt_at="2026-12-02T00:00:00Z",
        deadline_at="2026-12-03T00:00:00Z",
    )
    assert task is not None
    connection = await database.connect()
    try:
        await connection.execute(
            "UPDATE export_jobs SET state = 'ready', expires_at = ? WHERE id = ?",
            ("2026-12-02T00:00:00+00:00", job.id),
        )
        await connection.commit()
    finally:
        await connection.close()

    purged = await export_repository.purge_expired_ready_jobs(now="2026-12-02T00:00:00Z")

    assert purged == 1
    assert await export_repository.get_job(job.id) is None
    orphaned = await cleanup.get_task(task.id)
    assert orphaned is not None
    assert orphaned.job_id is None
    assert orphaned.telegram_message_id == 991


@pytest.mark.asyncio
async def test_expired_ready_job_without_telegram_cleanup_intent_is_retained(export_repository):
    job = await export_repository.create_job(101, "2026-12-01T00:00:00Z")
    database = export_repository._database
    connection = await database.connect()
    try:
        await connection.execute(
            "UPDATE export_jobs SET state = 'ready', expires_at = ? WHERE id = ?",
            ("2026-12-02T00:00:00+00:00", job.id),
        )
        await connection.commit()
    finally:
        await connection.close()

    assert await export_repository.purge_expired_ready_jobs(now="2026-12-02T00:00:00Z") == 0
    current = await export_repository.get_job(job.id)
    assert current is not None and current.state is ExportJobState.READY


@pytest.mark.asyncio
async def test_expired_ready_job_purge_validates_limit_and_timestamp(export_repository):
    with pytest.raises(ValueError, match="limit"):
        await export_repository.purge_expired_ready_jobs(limit=0)
    with pytest.raises(ValueError, match="timezone"):
        await export_repository.purge_expired_ready_jobs(now="2026-12-02T00:00:00")


@pytest.mark.asyncio
async def test_new_request_immediately_purges_its_expired_ready_job(export_repository):
    from chatbrief.application_storage import ExportCleanupRepository

    database = export_repository._database
    cleanup = ExportCleanupRepository(database)
    expired = await export_repository.create_job(
        101,
        "2026-12-01T00:00:00Z",
        created_at="2026-12-01T00:00:00Z",
    )
    task = await cleanup.create_telegram_message_task(
        expired.id,
        101,
        101,
        992,
        next_attempt_at="2026-12-01T00:00:00Z",
    )
    assert task is not None
    connection = await database.connect()
    try:
        await connection.execute(
            "UPDATE export_jobs SET state = 'ready', expires_at = ? WHERE id = ?",
            ("2026-12-01T12:00:00+00:00", expired.id),
        )
        await connection.commit()
    finally:
        await connection.close()

    replacement = await export_repository.create_job(
        101,
        "2026-12-02T00:00:00Z",
        created_at="2026-12-02T00:00:00Z",
    )

    assert replacement.id != expired.id
    assert await export_repository.get_job(expired.id) is None
    orphaned = await cleanup.get_task(task.id)
    assert orphaned is not None and orphaned.job_id is None


@pytest.mark.asyncio
async def test_get_active_job_purges_expired_ready_job(export_repository):
    from chatbrief.application_storage import ExportCleanupRepository

    database = export_repository._database
    cleanup = ExportCleanupRepository(database)
    expired = await export_repository.create_job(
        101,
        "2026-12-01T00:00:00Z",
        created_at="2026-12-01T00:00:00Z",
    )
    await cleanup.create_telegram_message_task(
        expired.id,
        101,
        101,
        993,
        next_attempt_at="2026-12-01T00:00:00Z",
    )
    connection = await database.connect()
    try:
        await connection.execute(
            "UPDATE export_jobs SET state = 'ready', expires_at = ? WHERE id = ?",
            ("2026-12-01T12:00:00+00:00", expired.id),
        )
        await connection.commit()
    finally:
        await connection.close()

    assert await export_repository.get_active_job(101) is None
    assert await export_repository.get_job(expired.id) is None


@pytest.mark.asyncio
async def test_cancel_queued_job_is_owner_scoped_and_only_cancels_unclaimed_job(
    export_repository,
):
    job = await export_repository.create_job(12345, "2026-11-02T00:00:00Z")

    assert await export_repository.cancel_queued_job(job.id, 99999) is None
    cancelled = await export_repository.cancel_queued_job(job.id, 12345, now="2026-11-02T01:00:00Z")
    assert cancelled is not None
    assert cancelled.state is ExportJobState.CANCELLED
    assert cancelled.terminal_at == "2026-11-02T01:00:00+00:00"
    assert await export_repository.get_active_job(12345) is None

    next_job = await export_repository.create_job(12345, "2026-11-02T02:00:00Z")
    await export_repository.transition_job(
        next_job.id, 12345, [ExportJobState.QUEUED], ExportJobState.COLLECTING
    )
    assert await export_repository.cancel_queued_job(next_job.id, 12345) is None


@pytest.mark.asyncio
async def test_latest_job_is_scoped_to_owner_and_includes_terminal_jobs(export_repository):
    job = await export_repository.create_job(12345, "2026-11-02T00:00:00Z")
    await export_repository.transition_job(
        job.id, 12345, [ExportJobState.QUEUED], ExportJobState.FAILED
    )

    assert await export_repository.get_latest_job(12345) == await export_repository.get_job(job.id)
    assert await export_repository.get_latest_job(99999) is None


@pytest.mark.asyncio
async def test_get_latest_job_purges_expired_ready_job(export_repository):
    from chatbrief.application_storage import ExportCleanupRepository

    cleanup = ExportCleanupRepository(export_repository._database)
    expired = await export_repository.create_job(
        101,
        "2026-12-01T00:00:00Z",
        created_at="2026-12-01T00:00:00Z",
    )
    await cleanup.create_telegram_message_task(
        expired.id,
        101,
        101,
        993,
        next_attempt_at="2026-12-01T00:00:00Z",
    )
    connection = await export_repository._database.connect()
    try:
        await connection.execute(
            "UPDATE export_jobs SET state = 'ready', expires_at = ? WHERE id = ?",
            ("2026-12-01T12:00:00+00:00", expired.id),
        )
        await connection.commit()
    finally:
        await connection.close()

    assert await export_repository.get_latest_job(101) is None
    assert await export_repository.get_job(expired.id) is None
