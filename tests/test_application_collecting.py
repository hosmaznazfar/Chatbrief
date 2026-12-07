"""Tests for the export collecting phase and private staging boundary."""

import asyncio
import hashlib
import io
import json
import stat
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

from chatbrief.application_storage import (
    AccessMethod,
    AccessState,
    ApplicationDatabase,
    ArchiveContentRepository,
    ArchiveRepository,
    CollectingLeaseLostError,
    CollectingPhaseHandler,
    CollectionMethod,
    DigestScheduleRepository,
    ExportJobState,
    ExportPackageBuilder,
    ExportPackageError,
    ExportRepository,
    ExportSnapshotRepository,
    MediaAssetRepository,
    PrivateExportStaging,
    PrivateMediaStorage,
    QueuedToCollectingHandler,
    SourceType,
    SourceVisibility,
    StagingError,
    SubscriptionState,
    calculate_retention_start_at,
)

CUTOFF = "2026-12-02T12:00:00Z"
RETENTION_START = "2026-11-18T12:00:00Z"
BEFORE_CUTOFF = "2026-12-01T12:00:00Z"
CLAIM_TIME = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
RECLAIM_TIME = (datetime.fromisoformat(CLAIM_TIME) + timedelta(seconds=2)).isoformat()


@pytest_asyncio.fixture
async def collecting_context(tmp_path):
    database = ApplicationDatabase(str(tmp_path / "application.db"))
    await database.initialize()
    archive = ArchiveRepository(database)
    content = ArchiveContentRepository(database)
    exports = ExportRepository(database)
    snapshots = ExportSnapshotRepository(database)
    staging = PrivateExportStaging(tmp_path / "private-staging")
    await archive.ensure_user(100)
    return database, archive, content, exports, snapshots, staging


async def _create_claimed_collecting_job(
    exports, *, retention_start_at: str | None = RETENTION_START
):
    job = await exports.create_job(
        100,
        CUTOFF,
        created_at=BEFORE_CUTOFF,
        retention_start_at=retention_start_at,
    )
    claimed = await exports.claim_next_job("worker-a", now=CLAIM_TIME, lease_seconds=60)
    assert claimed is not None
    await QueuedToCollectingHandler(exports)(claimed)
    collecting = await exports.get_job(job.id)
    assert collecting is not None
    assert collecting.state is ExportJobState.COLLECTING
    return collecting


async def _add_exportable_source(archive, content, *, visibility=SourceVisibility.PUBLIC):
    source = await archive.upsert_source(
        "-100987654321",
        "Example Channel",
        SourceType.CHANNEL,
        visibility,
        updated_at=BEFORE_CUTOFF,
    )
    await archive.set_access(
        source.id,
        AccessMethod.BOT_API,
        AccessState.AVAILABLE,
        verified_at=BEFORE_CUTOFF,
        updated_at=BEFORE_CUTOFF,
    )
    await archive.upsert_subscription(
        100, source.id, SubscriptionState.ACTIVE, changed_at=BEFORE_CUTOFF
    )
    await content.upsert_message(
        source.id,
        "telegram-secret-message-id",
        "Exportable body",
        collected_at="2026-11-25T10:00:00Z",
        source_timestamp="2026-11-20T10:00:00Z",
        sender_label="Private sender",
        link="https://t.me/private/secret",
    )
    await content.record_coverage(
        source.id,
        CollectionMethod.BOT_API,
        RETENTION_START,
        CUTOFF,
        recorded_at=CUTOFF,
    )
    return source


@pytest.mark.asyncio
async def test_collecting_handler_writes_private_deterministic_schema_v1_and_advances(
    collecting_context,
):
    _, archive, content, exports, snapshots, staging = collecting_context
    source = await _add_exportable_source(archive, content)
    await content.upsert_message(
        source.id,
        "telegram-message-without-event-time",
        "No event timestamp",
        collected_at="2026-11-26T10:00:00Z",
    )
    job = await _create_claimed_collecting_job(exports)

    handler = CollectingPhaseHandler(
        snapshots,
        exports,
        staging,
        clock=lambda: datetime.fromisoformat(CLAIM_TIME) + timedelta(seconds=30),
    )
    await handler(job)

    updated = await exports.get_job(job.id)
    assert updated is not None
    assert updated.state is ExportJobState.PACKAGING
    assert updated.staging_key is not None
    document = staging.read_json(updated.staging_key, "export.json")
    report = staging.read_json(updated.staging_key, "export-report.json")
    media_manifest = staging.read_json(updated.staging_key, "media-manifest.json")

    assert media_manifest == {
        "schema_version": 1,
        "export_id": job.export_id,
        "created_at": "2026-12-01T12:00:00Z",
        "items": [],
    }
    assert json.loads(updated.media_manifest_json) == media_manifest
    assert document["schema_version"] == 1
    assert document["export_id"] == job.export_id
    assert document["created_at"] == "2026-12-01T12:00:00Z"
    assert document["cutoff_at"] == "2026-12-02T12:00:00Z"
    assert document["preferences"] == {}
    assert document["schedules"] == []
    assert document["delivery_history"] == []
    assert document["sources"] == [
        {"source_ref": "src-000001", "platform": "telegram", "display_name": "Example Channel"}
    ]
    assert document["subscriptions"][0]["source_ref"] == "src-000001"
    assert document["messages"] == [
        {
            "message_ref": "msg-000001",
            "source_ref": "src-000001",
            "text": "No event timestamp",
        },
        {
            "message_ref": "msg-000002",
            "source_ref": "src-000001",
            "timestamp": "2026-11-20T10:00:00Z",
            "text": "Exportable body",
        },
    ]
    serialized = json.dumps(document)
    assert source.id not in serialized
    assert "telegram-secret-message-id" not in serialized
    assert "telegram-message-without-event-time" not in serialized
    assert "-100987654321" not in serialized
    assert "Private sender" not in serialized
    assert "https://t.me/private/secret" not in serialized
    assert "delivery_history_not_exported" in {warning["code"] for warning in report["warnings"]}
    assert report["result"] == "complete_with_omissions"
    assert updated.report_json is not None
    assert json.loads(updated.report_json) == report

    generation = staging.root / updated.staging_key
    assert stat.S_IMODE(generation.stat().st_mode) == 0o700
    assert stat.S_IMODE((generation / "export.json").stat().st_mode) == 0o600
    assert stat.S_IMODE(staging.root.stat().st_mode) == 0o700


@pytest.mark.asyncio
async def test_collecting_writes_separate_media_manifest_without_claiming_binaries(
    collecting_context,
):
    _, archive, content, exports, snapshots, staging = collecting_context
    source = await _add_exportable_source(archive, content)
    await content.upsert_message(
        source.id,
        "telegram-media-message-id",
        "Image caption",
        collected_at="2026-11-27T10:00:00Z",
        source_timestamp="2026-11-27T09:00:00Z",
        has_media=True,
        media_type="image",
    )
    job = await _create_claimed_collecting_job(exports)
    await CollectingPhaseHandler(snapshots, exports, staging)(job)

    updated = await exports.get_job(job.id)
    assert updated is not None and updated.staging_key is not None
    document = staging.read_json(updated.staging_key, "export.json")
    report = staging.read_json(updated.staging_key, "export-report.json")
    manifest = staging.read_json(updated.staging_key, "media-manifest.json")

    media_message = next(item for item in document["messages"] if item["text"] == "Image caption")
    assert "media" not in media_message
    assert manifest == {
        "schema_version": 1,
        "export_id": job.export_id,
        "created_at": updated.created_at.replace("+00:00", "Z"),
        "items": [],
    }
    assert report["counts"]["media_files"] == 0
    assert report["counts"]["omitted_media_items"] == 1
    assert any(item["category"] == "media" for item in report["omissions"])
    assert json.loads(updated.media_manifest_json) == manifest
    assert (staging.root / updated.staging_key / "media-manifest.json").stat().st_mode & 0o077 == 0


async def test_queued_handler_rejects_wrong_state_and_transitions_once(collecting_context):
    _, _, _, exports, _, _ = collecting_context
    job = await exports.create_job(100, CUTOFF, created_at=BEFORE_CUTOFF)
    claimed = await exports.claim_next_job("worker-a", now=CLAIM_TIME)
    assert claimed is not None

    handler = QueuedToCollectingHandler(exports)
    await handler(claimed)
    current = await exports.get_job(job.id)
    assert current is not None
    with pytest.raises(ValueError, match="non-queued"):
        await handler(current)
    updated = await exports.get_job(job.id)
    assert updated is not None and updated.state is ExportJobState.COLLECTING


@pytest.mark.asyncio
async def test_collecting_invalidates_private_source_and_enqueues_staging_cleanup(
    collecting_context,
):
    database, archive, content, exports, snapshots, staging = collecting_context
    source = await _add_exportable_source(archive, content, visibility=SourceVisibility.PRIVATE)
    job = await _create_claimed_collecting_job(exports)
    staging_key = "a" * 32
    connection = await database.connect()
    try:
        await connection.execute(
            "UPDATE export_jobs SET staging_key = ? WHERE id = ?",
            (staging_key, job.id),
        )
        await connection.commit()
    finally:
        await connection.close()
    staged = await exports.get_job(job.id)
    assert staged is not None

    await CollectingPhaseHandler(snapshots, exports, staging)(staged)

    invalidated = await exports.get_job(job.id)
    assert invalidated is not None
    assert invalidated.state is ExportJobState.INVALIDATED
    assert invalidated.last_error_code == "snapshot_authorization_changed"
    connection = await database.connect()
    try:
        async with connection.execute(
            "SELECT task_type, state, staging_key FROM export_cleanup_tasks WHERE job_id = ?",
            (job.id,),
        ) as cursor:
            task = await cursor.fetchone()
    finally:
        await connection.close()
    assert task == ("staging_delete", "pending", staging_key)
    assert source.id


@pytest.mark.asyncio
async def test_stale_generation_cannot_publish_and_its_staging_is_removed(collecting_context):
    _, archive, content, exports, snapshots, staging = collecting_context
    await _add_exportable_source(archive, content)
    job = await exports.create_job(
        100, CUTOFF, created_at=BEFORE_CUTOFF, retention_start_at=RETENTION_START
    )
    old_claim = await exports.claim_next_job("worker-old", now=CLAIM_TIME, lease_seconds=1)
    assert old_claim is not None
    await QueuedToCollectingHandler(exports)(old_claim)
    old_collecting = await exports.get_job(job.id)
    assert old_collecting is not None

    new_claim = await exports.claim_next_job("worker-new", now=RECLAIM_TIME, lease_seconds=60)
    assert new_claim is not None
    assert new_claim.lease_generation > old_collecting.lease_generation
    handler = CollectingPhaseHandler(snapshots, exports, staging)
    with pytest.raises(CollectingLeaseLostError):
        await handler(old_collecting)

    current = await exports.get_job(job.id)
    assert current is not None
    assert current.state is ExportJobState.COLLECTING
    assert current.staging_key is None
    assert not list(staging.root.iterdir())


@pytest.mark.asyncio
async def test_collecting_requires_persisted_request_time_retention_boundary(collecting_context):
    _, _, _, exports, snapshots, staging = collecting_context
    job = await _create_claimed_collecting_job(exports, retention_start_at=None)
    with pytest.raises(RuntimeError, match="request-time retention boundary"):
        await CollectingPhaseHandler(snapshots, exports, staging)(job)


def test_private_staging_rejects_traversal_and_unsafe_entries(tmp_path):
    staging = PrivateExportStaging(tmp_path / "staging")
    with pytest.raises(StagingError, match="Invalid export staging key"):
        staging.read_json("../outside", "export.json")
    with pytest.raises(StagingError, match="Unsupported export staging filename"):
        staging.write_json("a" * 32, "../../outside", {})
    key = staging.create_generation()
    (staging.root / key / "link").symlink_to(tmp_path)
    with pytest.raises(StagingError, match="Unexpected object"):
        staging.delete_generation(key)


@pytest.mark.parametrize(
    ("cutoff", "days", "expected"),
    [
        ("2026-12-02T12:00:00Z", 14, "2026-11-18T12:00:00+00:00"),
        ("2026-12-02T12:00:00+02:00", 1, "2026-12-01T10:00:00+00:00"),
    ],
)
def test_calculate_retention_boundary_uses_utc_and_configured_days(cutoff, days, expected):
    assert calculate_retention_start_at(cutoff, days) == expected


@pytest.mark.parametrize("days", [True, 0, -1, 3651, "14"])
def test_calculate_retention_boundary_rejects_invalid_policy(days):
    with pytest.raises(ValueError, match="retention_days"):
        calculate_retention_start_at(CUTOFF, days)


@pytest.mark.asyncio
async def test_collecting_cancellation_removes_unpublished_generation(
    collecting_context, monkeypatch
):
    _, archive, content, exports, snapshots, staging = collecting_context
    await _add_exportable_source(archive, content)
    job = await _create_claimed_collecting_job(exports)

    async def cancel_before_publish(*args, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(exports, "transition_claimed_job", cancel_before_publish)
    with pytest.raises(asyncio.CancelledError):
        await CollectingPhaseHandler(snapshots, exports, staging)(job)

    current = await exports.get_job(job.id)
    assert current is not None and current.state is ExportJobState.COLLECTING
    assert not list(staging.root.iterdir())


@pytest.mark.asyncio
async def test_stale_worker_cannot_invalidate_replacement_generation(collecting_context):
    database, _, _, exports, _, _ = collecting_context
    job = await exports.create_job(
        100, CUTOFF, created_at="2026-12-02T12:00:30Z", retention_days=14
    )
    old_claim = await exports.claim_next_job("worker-old", now=CLAIM_TIME, lease_seconds=1)
    assert old_claim is not None
    await QueuedToCollectingHandler(exports)(old_claim)

    new_claim = await exports.claim_next_job("worker-new", now=RECLAIM_TIME, lease_seconds=60)
    assert new_claim is not None
    invalidated = await exports.invalidate_claimed_job(
        job.id,
        old_claim.lease_owner,
        old_claim.lease_generation,
        error_code="snapshot_authorization_changed",
        now=RECLAIM_TIME,
    )
    assert invalidated is None

    current = await exports.get_job(job.id)
    assert current is not None
    assert current.state is ExportJobState.COLLECTING
    assert current.lease_owner == "worker-new"
    connection = await database.connect()
    try:
        async with connection.execute(
            "SELECT COUNT(*) FROM export_cleanup_tasks WHERE job_id = ?", (job.id,)
        ) as cursor:
            row = await cursor.fetchone()
    finally:
        await connection.close()
    assert row[0] == 0


@pytest.mark.asyncio
async def test_primary_package_is_deterministic_and_contains_verified_manifest(
    collecting_context,
):
    _, archive, content, exports, snapshots, staging = collecting_context
    await _add_exportable_source(archive, content)
    job = await _create_claimed_collecting_job(exports)
    await CollectingPhaseHandler(snapshots, exports, staging)(job)
    packaging_job = await exports.get_job(job.id)
    assert packaging_job is not None
    assert packaging_job.state is ExportJobState.PACKAGING

    builder = ExportPackageBuilder(staging)
    first = builder.build(packaging_job)
    first_bytes = staging.read_bytes(packaging_job.staging_key, "export.zip")
    second = builder.build(packaging_job)
    second_bytes = staging.read_bytes(packaging_job.staging_key, "export.zip")

    assert first == second
    assert first_bytes == second_bytes
    assert first.sha256 == hashlib.sha256(first_bytes).hexdigest()
    assert first.files == (
        "README.md",
        "export-report.json",
        "export.json",
        "manifest.json",
    )
    with zipfile.ZipFile(io.BytesIO(first_bytes)) as package:
        assert set(package.namelist()) == set(first.files)
        readme = package.read("README.md").decode("utf-8")
        manifest = json.loads(package.read("manifest.json"))
        assert "primary text/data export only" in readme
        assert manifest["algorithm"] == "sha256"
        assert len(manifest["files"]) == 3
    assert (
        stat.S_IMODE((staging.root / packaging_job.staging_key / "export.zip").stat().st_mode)
        == 0o600
    )
    current = await exports.get_job(job.id)
    assert current is not None
    # Packaging must not imply delivery or mark the export READY.
    assert current.state is ExportJobState.PACKAGING


@pytest.mark.asyncio
async def test_primary_package_rejects_wrong_state_and_checksum_tampering(
    collecting_context,
):
    _, archive, content, exports, snapshots, staging = collecting_context
    await _add_exportable_source(archive, content)
    job = await _create_claimed_collecting_job(exports)
    handler = CollectingPhaseHandler(snapshots, exports, staging)
    await handler(job)
    packaging_job = await exports.get_job(job.id)
    assert packaging_job is not None
    builder = ExportPackageBuilder(staging)

    with pytest.raises(ExportPackageError, match="PACKAGING"):
        builder.build(job)

    package = builder.build(packaging_job)
    package_bytes = staging.read_bytes(packaging_job.staging_key, package.filename)
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(package_bytes)) as source_zip:
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as changed_zip:
            for name in source_zip.namelist():
                payload = source_zip.read(name)
                if name == "export.json":
                    payload = payload.replace(b"Exportable body", b"Tampered body")
                changed_zip.writestr(source_zip.getinfo(name), payload)

    with pytest.raises(ExportPackageError, match="checksum"):
        builder.verify(output.getvalue(), expected_export_id=packaging_job.export_id)


@pytest.mark.asyncio
async def test_collecting_builds_separate_media_zip_with_verified_binary(
    collecting_context, tmp_path
):
    _, archive, content, exports, snapshots, staging = collecting_context
    source = await _add_exportable_source(archive, content)
    message = await content.upsert_message(
        source.id,
        "telegram-media-message-id",
        "Image caption",
        collected_at="2026-11-27T10:00:00Z",
        source_timestamp="2026-11-27T09:00:00Z",
        has_media=True,
        media_type="image",
    )
    storage = PrivateMediaStorage(tmp_path / "media-storage")
    payload = b"verified-image-payload"
    key, checksum = storage.write(payload)
    await MediaAssetRepository(archive._database).record(
        message.id,
        media_type="image",
        mime_type="image/jpeg",
        size_bytes=len(payload),
        sha256=checksum,
        storage_key=key,
        status="downloaded",
        error_code=None,
        stored_at="2026-11-27T10:00:00Z",
    )
    job = await _create_claimed_collecting_job(exports)
    await CollectingPhaseHandler(snapshots, exports, staging, media_storage=storage)(job)

    updated = await exports.get_job(job.id)
    assert updated is not None and updated.staging_key is not None
    manifest = staging.read_json(updated.staging_key, "media-manifest.json")
    report = staging.read_json(updated.staging_key, "export-report.json")
    assert manifest["items"][0]["sha256"] == checksum
    assert report["counts"]["media_files"] == 1
    assert report["counts"]["media_bytes"] == len(payload)
    archive_path = staging.root / updated.staging_key / "media.zip"
    assert archive_path.is_file()
    with zipfile.ZipFile(archive_path) as package:
        assert package.read("media/images/media-000001.jpg") == payload
        packaged_manifest = json.loads(package.read("media-manifest.json"))
        assert "storage_key" not in json.dumps(packaged_manifest)
        assert "private-photo.jpg" not in json.dumps(packaged_manifest)


@pytest.mark.asyncio
async def test_media_companion_over_upload_limit_is_omitted_without_broken_references(
    collecting_context, tmp_path
):
    _, archive, content, exports, snapshots, staging = collecting_context
    source = await _add_exportable_source(archive, content)
    message = await content.upsert_message(
        source.id,
        "telegram-media-message-id",
        "Image caption",
        collected_at="2026-11-27T10:00:00Z",
        source_timestamp="2026-11-27T09:00:00Z",
        has_media=True,
        media_type="image",
    )
    storage = PrivateMediaStorage(tmp_path / "media-storage")
    payload = b"oversized-for-configured-archive-limit"
    key, checksum = storage.write(payload)
    await MediaAssetRepository(archive._database).record(
        message.id,
        media_type="image",
        mime_type="image/jpeg",
        size_bytes=len(payload),
        sha256=checksum,
        storage_key=key,
        status="downloaded",
        error_code=None,
        stored_at="2026-11-27T10:00:00Z",
    )
    job = await _create_claimed_collecting_job(exports)
    await CollectingPhaseHandler(
        snapshots,
        exports,
        staging,
        media_storage=storage,
        max_media_archive_bytes=1,
    )(job)

    updated = await exports.get_job(job.id)
    assert updated is not None and updated.staging_key is not None
    document = staging.read_json(updated.staging_key, "export.json")
    report = staging.read_json(updated.staging_key, "export-report.json")
    manifest = staging.read_json(updated.staging_key, "media-manifest.json")
    exported_message = next(
        item for item in document["messages"] if item["text"] == "Image caption"
    )
    assert "media" not in exported_message
    assert manifest["items"] == []
    assert report["counts"]["media_files"] == 0
    assert report["counts"]["media_bytes"] == 0
    assert report["counts"]["omitted_media_items"] == 1
    assert any(
        item["category"] == "media" and item["reason_code"] == "size_limit"
        for item in report["omissions"]
    )
    assert not (staging.root / updated.staging_key / "media.zip").exists()


@pytest.mark.asyncio
async def test_collecting_export_includes_owner_digest_schedule(collecting_context):
    database, archive, content, exports, snapshots, staging = collecting_context
    source = await _add_exportable_source(archive, content)
    schedules = DigestScheduleRepository(database)
    schedule = await schedules.configure(
        100,
        "weekly",
        "09:15",
        "Europe/Berlin",
        weekday=0,
        now=datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc),
    )
    job = await _create_claimed_collecting_job(exports)

    await CollectingPhaseHandler(snapshots, exports, staging, digest_schedules=schedules)(job)

    updated = await exports.get_job(job.id)
    assert updated is not None and updated.staging_key is not None
    document = staging.read_json(updated.staging_key, "export.json")
    report = staging.read_json(updated.staging_key, "export-report.json")
    assert document["schedules"] == [
        {
            "cadence": "weekly",
            "enabled": True,
            "local_time": "09:15",
            "timezone": "Europe/Berlin",
            "weekday": 0,
            "next_run_at": schedule.next_run_at,
            "last_run_at": None,
            "updated_at": "2026-12-01T12:00:00Z",
        }
    ]
    assert report["counts"]["schedules"] == 1
    assert source.id
