"""Tests for private media storage, metadata, quotas, and retention."""

import stat

import pytest
import pytest_asyncio

from chatbrief.application_storage import (
    ApplicationDatabase,
    ArchiveContentRepository,
    ArchiveRepository,
    MediaAssetRepository,
    MediaRetentionExecutor,
    MessageIngestionService,
    MessageMediaType,
    NormalizedMessage,
    PrivateMediaStorage,
    SourceType,
    SourceVisibility,
    SubscriptionState,
)


@pytest_asyncio.fixture
async def media_context(tmp_path):
    database = ApplicationDatabase(str(tmp_path / "application.db"))
    await database.initialize()
    archive = ArchiveRepository(database)
    content = ArchiveContentRepository(database)
    await archive.ensure_user(100)
    source = await archive.upsert_source(
        "-100123", "Media source", SourceType.CHANNEL, SourceVisibility.PUBLIC
    )
    await archive.upsert_subscription(100, source.id, SubscriptionState.ACTIVE)
    service = MessageIngestionService(archive, content)
    assets = MediaAssetRepository(database)
    storage = PrivateMediaStorage(tmp_path / "private-media")
    return database, source, service, assets, storage


def _message(**changes):
    values = dict(
        platform="telegram",
        source_chat_id="-100123",
        platform_message_id="42",
        text="caption",
        source_timestamp="2026-12-02T10:00:00Z",
        collected_at="2026-12-02T11:00:00Z",
        has_media=True,
        media_type=MessageMediaType.IMAGE,
    )
    values.update(changes)
    return NormalizedMessage(**values)


@pytest.mark.asyncio
async def test_media_asset_metadata_and_private_file_round_trip(media_context, tmp_path):
    _, source, ingestion, assets, storage = media_context
    message = await ingestion.ingest(_message())
    assert message is not None and message.source_id == source.id
    key, checksum = storage.write(b"image-bytes")
    asset = await assets.record(
        message.id,
        media_type="image",
        mime_type="image/jpeg",
        size_bytes=11,
        sha256=checksum,
        storage_key=key,
        status="downloaded",
        error_code=None,
        stored_at="2026-12-02T11:00:00Z",
    )
    assert asset.status == "downloaded"
    assert storage.read(key) == b"image-bytes"
    assert storage.root.stat().st_mode & 0o777 == stat.S_IRWXU
    assert (storage.root / f"{key}.bin").stat().st_mode & 0o777 == stat.S_IRUSR | stat.S_IWUSR
    assert await assets.total_stored_bytes() == 11


@pytest.mark.asyncio
async def test_media_retention_deletes_binary_but_preserves_expired_metadata(media_context):
    _, _, ingestion, assets, storage = media_context
    message = await ingestion.ingest(_message(collected_at="2026-11-01T00:00:00Z"))
    assert message is not None
    key, checksum = storage.write(b"old-media")
    asset = await assets.record(
        message.id,
        media_type="image",
        mime_type="image/jpeg",
        size_bytes=9,
        sha256=checksum,
        storage_key=key,
        status="downloaded",
        error_code=None,
        stored_at="2026-11-01T00:00:00Z",
    )
    executor = MediaRetentionExecutor(assets, storage)
    assert await executor.run_once("2026-11-15T00:00:00Z") == 1
    expired = await assets.get_for_message(message.id)
    assert expired is not None and expired.id == asset.id
    assert expired.status == "expired" and expired.storage_key is None
    assert not (storage.root / f"{key}.bin").exists()
    assert await assets.total_stored_bytes() == 0


@pytest.mark.asyncio
async def test_media_storage_rejects_path_traversal_and_empty_payload(media_context):
    _, _, _, _, storage = media_context
    with pytest.raises(ValueError, match="non-empty bytes"):
        storage.write(b"")
    with pytest.raises(Exception, match="Invalid media storage key"):
        storage.read("../outside")


@pytest.mark.asyncio
async def test_media_retention_also_purges_when_parent_message_is_deleted(media_context):
    database, _, ingestion, assets, storage = media_context
    message = await ingestion.ingest(_message())
    assert message is not None
    key, checksum = storage.write(b"deleted-media")
    await assets.record(
        message.id,
        media_type="image",
        mime_type="image/jpeg",
        size_bytes=12,
        sha256=checksum,
        storage_key=key,
        status="downloaded",
        error_code=None,
        stored_at="2026-12-02T11:00:00Z",
    )
    connection = await database.connect()
    try:
        await connection.execute(
            "UPDATE messages SET deleted_at = ? WHERE id = ?",
            ("2026-12-02T11:30:00Z", message.id),
        )
        await connection.commit()
    finally:
        await connection.close()

    assert await MediaRetentionExecutor(assets, storage).run_once("2026-12-02T11:00:00Z") == 1
    expired = await assets.get_for_message(message.id)
    assert expired is not None and expired.status == "expired"
    assert not (storage.root / f"{key}.bin").exists()
