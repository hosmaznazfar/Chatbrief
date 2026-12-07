"""Tests for Telegram Bot API message normalization."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from telegram import MessageEntity

from chatbrief.application_storage import AccessMethod, AccessState, MessageMediaType
from chatbrief.platforms.telegram.ingestion import TelegramUpdateIngestor


def _message(*, chat_type="channel", username="public_feed", **changes):
    values = {
        "chat": SimpleNamespace(id=-100123, type=chat_type, username=username),
        "message_id": 42,
        "date": datetime(2026, 12, 2, 11, tzinfo=timezone.utc),
        "edit_date": None,
        "text": "Post body",
        "caption": None,
        "entities": [],
        "from_user": None,
        "photo": None,
        "video": None,
        "animation": None,
        "video_note": None,
        "document": None,
        "audio": None,
        "voice": None,
        "sticker": None,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def test_normalize_channel_post_without_leaking_telegram_objects():
    normalized = TelegramUpdateIngestor.normalize_message(_message())

    assert normalized is not None
    assert normalized.platform == "telegram"
    assert normalized.source_chat_id == "-100123"
    assert normalized.platform_message_id == "42"
    assert normalized.text == "Post body"
    assert normalized.link == "https://t.me/public_feed/42"
    assert normalized.has_media is False
    assert normalized.media_type is None


def test_normalize_private_group_does_not_create_shareable_message_link():
    normalized = TelegramUpdateIngestor.normalize_message(
        _message(chat_type="supergroup", username=None)
    )

    assert normalized is not None
    assert normalized.link is None


def test_normalize_media_only_message_preserves_media_type():
    normalized = TelegramUpdateIngestor.normalize_message(_message(text=None, photo=[object()]))

    assert normalized is not None
    assert normalized.text == ""
    assert normalized.has_media is True
    assert normalized.media_type is MessageMediaType.IMAGE


def test_normalize_edit_preserves_edit_timestamp():
    edited_at = datetime(2026, 12, 2, 11, 5, tzinfo=timezone.utc)
    normalized = TelegramUpdateIngestor.normalize_message(_message(edit_date=edited_at))

    assert normalized is not None
    assert normalized.edited_at == edited_at.isoformat()


def test_private_user_chats_are_not_ingested_as_sources():
    assert TelegramUpdateIngestor.normalize_message(_message(chat_type="private")) is None


def test_service_messages_without_content_are_ignored():
    assert TelegramUpdateIngestor.normalize_message(_message(text=None)) is None


@pytest.mark.asyncio
async def test_membership_removal_marks_registered_source_inaccessible():
    archive = MagicMock()
    archive.get_source_by_platform_chat_id = AsyncMock(return_value=SimpleNamespace(id="source-1"))
    archive.set_access = AsyncMock()
    ingestor = TelegramUpdateIngestor(MagicMock(), archive)
    membership = SimpleNamespace(
        chat=SimpleNamespace(id=-100123),
        new_chat_member=SimpleNamespace(status="kicked"),
    )
    update = SimpleNamespace(
        my_chat_member=membership,
        channel_post=None,
        edited_channel_post=None,
        message=None,
        edited_message=None,
    )

    await ingestor.handle_update(update)

    archive.set_access.assert_awaited_once()
    assert archive.set_access.await_args.args == (
        "source-1",
        AccessMethod.BOT_API,
        AccessState.INACCESSIBLE,
    )


@pytest.mark.asyncio
async def test_membership_addition_does_not_assume_message_visibility():
    archive = MagicMock()
    archive.get_source_by_platform_chat_id = AsyncMock(return_value=SimpleNamespace(id="source-1"))
    archive.set_access = AsyncMock()
    ingestor = TelegramUpdateIngestor(MagicMock(), archive)
    membership = SimpleNamespace(
        chat=SimpleNamespace(id=-100123),
        new_chat_member=SimpleNamespace(status="member"),
    )
    update = SimpleNamespace(
        my_chat_member=membership,
        channel_post=None,
        edited_channel_post=None,
        message=None,
        edited_message=None,
    )

    await ingestor.handle_update(update)

    assert archive.set_access.await_args.args == (
        "source-1",
        AccessMethod.BOT_API,
        AccessState.UNKNOWN,
    )


def test_bot_command_detection_does_not_archive_commands():
    command = _message(
        text="/start", entities=[SimpleNamespace(type=MessageEntity.BOT_COMMAND, offset=0)]
    )
    assert TelegramUpdateIngestor._is_command(command) is True


@pytest.mark.asyncio
async def test_authorized_media_message_is_downloaded_to_private_storage(tmp_path):
    from chatbrief.application_storage import (
        ApplicationDatabase,
        ArchiveContentRepository,
        ArchiveRepository,
        MediaAssetRepository,
        MessageIngestionService,
        PrivateMediaStorage,
        SourceType,
        SourceVisibility,
        SubscriptionState,
    )

    database = ApplicationDatabase(str(tmp_path / "application.db"))
    await database.initialize()
    archive = ArchiveRepository(database)
    await archive.ensure_user(100)
    source = await archive.upsert_source(
        "-100123", "Public", SourceType.CHANNEL, SourceVisibility.PUBLIC
    )
    await archive.upsert_subscription(100, source.id, SubscriptionState.ACTIVE)
    ingestion = MessageIngestionService(archive, ArchiveContentRepository(database))
    assets = MediaAssetRepository(database)
    storage = PrivateMediaStorage(tmp_path / "media")
    payload = b"fake-photo-data"

    async def download_to_memory(*, out):
        out.write(payload)

    telegram_file = SimpleNamespace(
        file_size=len(payload), download_to_memory=AsyncMock(side_effect=download_to_memory)
    )
    bot = SimpleNamespace(get_file=AsyncMock(return_value=telegram_file))
    photo = SimpleNamespace(
        file_id="download-id",
        file_unique_id="stable-id",
        file_size=len(payload),
        width=10,
        height=10,
    )
    message = _message(text=None, caption="photo caption", photo=[photo])
    message.get_bot = lambda: bot
    update = SimpleNamespace(
        my_chat_member=None,
        channel_post=message,
        edited_channel_post=None,
        message=None,
        edited_message=None,
    )
    ingestor = TelegramUpdateIngestor(
        ingestion, archive, media_assets=assets, media_storage=storage
    )

    await ingestor.handle_update(update)

    archived = await ingestion.content.get_message(source.id, "42")
    assert archived is not None
    asset = await assets.get_for_message(archived.id)
    assert asset is not None and asset.status == "downloaded"
    assert storage.read(asset.storage_key) == payload
    bot.get_file.assert_awaited_once_with("download-id")


@pytest.mark.asyncio
async def test_oversized_media_is_recorded_without_downloading(tmp_path):
    from chatbrief.application_storage import (
        ApplicationDatabase,
        ArchiveContentRepository,
        ArchiveRepository,
        MediaAssetRepository,
        MessageIngestionService,
        PrivateMediaStorage,
        SourceType,
        SourceVisibility,
        SubscriptionState,
    )

    database = ApplicationDatabase(str(tmp_path / "application.db"))
    await database.initialize()
    archive = ArchiveRepository(database)
    await archive.ensure_user(100)
    source = await archive.upsert_source(
        "-100123", "Public", SourceType.CHANNEL, SourceVisibility.PUBLIC
    )
    await archive.upsert_subscription(100, source.id, SubscriptionState.ACTIVE)
    ingestion = MessageIngestionService(archive, ArchiveContentRepository(database))
    assets = MediaAssetRepository(database)
    storage = PrivateMediaStorage(tmp_path / "media")
    bot = SimpleNamespace(get_file=AsyncMock())
    photo = SimpleNamespace(
        file_id="download-id", file_unique_id="stable-id", file_size=101, width=10, height=10
    )
    message = _message(text=None, caption="large", photo=[photo])
    message.get_bot = lambda: bot
    update = SimpleNamespace(
        my_chat_member=None,
        channel_post=message,
        edited_channel_post=None,
        message=None,
        edited_message=None,
    )
    ingestor = TelegramUpdateIngestor(
        ingestion,
        archive,
        media_assets=assets,
        media_storage=storage,
        max_media_file_bytes=100,
    )

    await ingestor.handle_update(update)

    archived = await ingestion.content.get_message(source.id, "42")
    assert archived is not None
    asset = await assets.get_for_message(archived.id)
    assert asset is not None and asset.status == "skipped_too_large"
    bot.get_file.assert_not_awaited()


@pytest.mark.asyncio
async def test_unsupported_sticker_is_not_downloaded_or_stored(tmp_path):
    from chatbrief.application_storage import (
        ApplicationDatabase,
        ArchiveContentRepository,
        ArchiveRepository,
        MediaAssetRepository,
        MessageIngestionService,
        PrivateMediaStorage,
        SourceType,
        SourceVisibility,
        SubscriptionState,
    )

    database = ApplicationDatabase(str(tmp_path / "application.db"))
    await database.initialize()
    archive = ArchiveRepository(database)
    await archive.ensure_user(100)
    source = await archive.upsert_source(
        "-100123", "Public", SourceType.CHANNEL, SourceVisibility.PUBLIC
    )
    await archive.upsert_subscription(100, source.id, SubscriptionState.ACTIVE)
    ingestion = MessageIngestionService(archive, ArchiveContentRepository(database))
    assets = MediaAssetRepository(database)
    storage = PrivateMediaStorage(tmp_path / "media")
    bot = SimpleNamespace(get_file=AsyncMock())
    sticker = SimpleNamespace(file_id="sticker-file", file_size=100)
    message = _message(text=None, sticker=sticker)
    message.get_bot = lambda: bot
    update = SimpleNamespace(
        my_chat_member=None,
        channel_post=message,
        edited_channel_post=None,
        message=None,
        edited_message=None,
    )
    ingestor = TelegramUpdateIngestor(
        ingestion, archive, media_assets=assets, media_storage=storage
    )

    await ingestor.handle_update(update)

    archived = await ingestion.content.get_message(source.id, "42")
    assert archived is not None
    asset = await assets.get_for_message(archived.id)
    assert asset is not None and asset.status == "unavailable"
    assert asset.error_code == "unsupported_media_type"
    bot.get_file.assert_not_awaited()
    assert await assets.total_stored_bytes() == 0


@pytest.mark.asyncio
async def test_edited_message_replaces_old_media_and_reuses_its_quota(tmp_path):
    from chatbrief.application_storage import (
        ApplicationDatabase,
        ArchiveContentRepository,
        ArchiveRepository,
        MediaAssetRepository,
        MessageIngestionService,
        PrivateMediaStorage,
        SourceType,
        SourceVisibility,
        SubscriptionState,
    )

    database = ApplicationDatabase(str(tmp_path / "application.db"))
    await database.initialize()
    archive = ArchiveRepository(database)
    await archive.ensure_user(100)
    source = await archive.upsert_source(
        "-100123", "Public", SourceType.CHANNEL, SourceVisibility.PUBLIC
    )
    await archive.upsert_subscription(100, source.id, SubscriptionState.ACTIVE)
    ingestion = MessageIngestionService(archive, ArchiveContentRepository(database))
    assets = MediaAssetRepository(database)
    storage = PrivateMediaStorage(tmp_path / "media")
    ingestor = TelegramUpdateIngestor(
        ingestion,
        archive,
        media_assets=assets,
        media_storage=storage,
        max_media_file_bytes=16,
        max_media_storage_bytes=16,
    )

    async def make_message(file_id, payload, *, edit_date=None, caption="caption"):
        async def download_to_memory(*, out):
            out.write(payload)

        telegram_file = SimpleNamespace(
            file_size=len(payload), download_to_memory=AsyncMock(side_effect=download_to_memory)
        )
        bot = SimpleNamespace(get_file=AsyncMock(return_value=telegram_file))
        photo = SimpleNamespace(
            file_id=file_id,
            file_unique_id=f"unique-{file_id}",
            file_size=len(payload),
            width=10,
            height=10,
        )
        message = _message(
            text=None,
            caption=caption,
            photo=[photo],
            edit_date=edit_date,
        )
        message.get_bot = lambda: bot
        return message, bot

    original, original_bot = await make_message("first-file", b"original-media")
    await ingestor.handle_update(
        SimpleNamespace(
            my_chat_member=None,
            channel_post=original,
            edited_channel_post=None,
            message=None,
            edited_message=None,
        )
    )
    archived = await ingestion.content.get_message(source.id, "42")
    assert archived is not None
    old_asset = await assets.get_for_message(archived.id)
    assert old_asset is not None and old_asset.status == "downloaded"
    old_key = old_asset.storage_key
    assert storage.read(old_key) == b"original-media"

    edited, edited_bot = await make_message(
        "replacement-file",
        b"replacement",
        edit_date=datetime(2026, 12, 2, 11, 10, tzinfo=timezone.utc),
        caption="updated caption",
    )
    await ingestor.handle_update(
        SimpleNamespace(
            my_chat_member=None,
            channel_post=None,
            edited_channel_post=edited,
            message=None,
            edited_message=None,
        )
    )

    replacement = await assets.get_for_message(archived.id)
    assert replacement is not None and replacement.status == "downloaded"
    assert replacement.storage_key != old_key
    assert storage.read(replacement.storage_key) == b"replacement"
    assert not (storage.root / f"{old_key}.bin").exists()
    assert await assets.total_stored_bytes() == len(b"replacement")
    original_bot.get_file.assert_awaited_once_with("first-file")
    edited_bot.get_file.assert_awaited_once_with("replacement-file")


@pytest.mark.asyncio
async def test_edited_message_removing_attachment_expires_previous_binary(tmp_path):
    from chatbrief.application_storage import (
        ApplicationDatabase,
        ArchiveContentRepository,
        ArchiveRepository,
        MediaAssetRepository,
        MessageIngestionService,
        PrivateMediaStorage,
        SourceType,
        SourceVisibility,
        SubscriptionState,
    )

    database = ApplicationDatabase(str(tmp_path / "application.db"))
    await database.initialize()
    archive = ArchiveRepository(database)
    await archive.ensure_user(100)
    source = await archive.upsert_source(
        "-100123", "Public", SourceType.CHANNEL, SourceVisibility.PUBLIC
    )
    await archive.upsert_subscription(100, source.id, SubscriptionState.ACTIVE)
    ingestion = MessageIngestionService(archive, ArchiveContentRepository(database))
    assets = MediaAssetRepository(database)
    storage = PrivateMediaStorage(tmp_path / "media")
    payload = b"original-media"

    async def download_to_memory(*, out):
        out.write(payload)

    telegram_file = SimpleNamespace(
        file_size=len(payload), download_to_memory=AsyncMock(side_effect=download_to_memory)
    )
    bot = SimpleNamespace(get_file=AsyncMock(return_value=telegram_file))
    photo = SimpleNamespace(
        file_id="first-file",
        file_unique_id="unique-first",
        file_size=len(payload),
        width=10,
        height=10,
    )
    original = _message(text=None, caption="caption", photo=[photo])
    original.get_bot = lambda: bot
    ingestor = TelegramUpdateIngestor(
        ingestion, archive, media_assets=assets, media_storage=storage
    )
    await ingestor.handle_update(
        SimpleNamespace(
            my_chat_member=None,
            channel_post=original,
            edited_channel_post=None,
            message=None,
            edited_message=None,
        )
    )
    archived = await ingestion.content.get_message(source.id, "42")
    assert archived is not None
    previous = await assets.get_for_message(archived.id)
    assert previous is not None and previous.status == "downloaded"
    old_key = previous.storage_key

    edited = _message(
        text="caption without attachment",
        edit_date=datetime(2026, 12, 2, 11, 15, tzinfo=timezone.utc),
    )
    await ingestor.handle_update(
        SimpleNamespace(
            my_chat_member=None,
            channel_post=None,
            edited_channel_post=edited,
            message=None,
            edited_message=None,
        )
    )

    current = await assets.get_for_message(archived.id)
    assert current is not None and current.status == "unavailable"
    assert current.storage_key is None
    assert current.error_code == "attachment_removed"
    assert not (storage.root / f"{old_key}.bin").exists()
    assert await assets.total_stored_bytes() == 0
    bot.get_file.assert_awaited_once_with("first-file")
