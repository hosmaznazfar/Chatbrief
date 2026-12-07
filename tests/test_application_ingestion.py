"""Tests for authorization-aware normalized archive ingestion."""

# pylint: disable=redefined-outer-name

import pytest
import pytest_asyncio

from chatbrief.application_storage import (
    AccessMethod,
    AccessState,
    ApplicationDatabase,
    ArchiveContentRepository,
    ArchiveRepository,
    AuthorizationState,
    MessageIngestionService,
    MessageMediaType,
    NormalizedMessage,
    SourceType,
    SourceVisibility,
    SubscriptionState,
)


@pytest_asyncio.fixture
async def ingestion_context(tmp_path):
    database = ApplicationDatabase(str(tmp_path / "application.db"))
    await database.initialize()
    archive = ArchiveRepository(database)
    content = ArchiveContentRepository(database)
    await archive.ensure_user(100)
    source = await archive.upsert_source(
        "-100123",
        "Example source",
        SourceType.CHANNEL,
        SourceVisibility.PUBLIC,
    )
    await archive.set_access(source.id, AccessMethod.BOT_API, AccessState.UNKNOWN)
    await archive.upsert_subscription(100, source.id, SubscriptionState.ACTIVE)
    service = MessageIngestionService(archive, content)
    return database, archive, content, source, service


def normalized_message(**changes):
    values = {
        "platform": "telegram",
        "source_chat_id": "-100123",
        "platform_message_id": "42",
        "text": "Original text",
        "source_timestamp": "2026-12-02T11:00:00Z",
        "collected_at": "2026-12-02T12:00:00Z",
    }
    values.update(changes)
    return NormalizedMessage(**values)


@pytest.mark.asyncio
async def test_ingestion_persists_message_and_confirms_bot_api_access(ingestion_context):
    _, archive, content, source, service = ingestion_context

    result = await service.ingest(normalized_message())

    assert result is not None
    assert result.source_id == source.id
    assert result.platform_message_id == "42"
    assert result.text == "Original text"
    access = await archive.get_access(source.id, AccessMethod.BOT_API)
    assert access is not None
    assert access.state is AccessState.AVAILABLE
    assert access.verified_at == "2026-12-02T12:00:00+00:00"
    assert await content.get_message(source.id, "42") == result
    # Individual updates cannot prove a complete time interval.
    assert await content.list_coverage(source.id) == ()


@pytest.mark.asyncio
async def test_ingestion_deduplicates_edits_by_stable_platform_identity(ingestion_context):
    _, archive, content, source, service = ingestion_context
    first = await service.ingest(normalized_message())
    edited = await service.ingest(
        normalized_message(
            text="Edited text",
            collected_at="2026-12-02T12:05:00Z",
            edited_at="2026-12-02T12:04:00Z",
        )
    )

    assert first is not None and edited is not None
    assert edited.id == first.id
    assert edited.text == "Edited text"
    assert edited.collected_at == first.collected_at
    assert edited.edited_at == "2026-12-02T12:04:00+00:00"
    access = await archive.get_access(source.id, AccessMethod.BOT_API)
    assert access is not None
    assert access.updated_at == "2026-12-02T12:00:00+00:00"
    assert len(await content.list_coverage(source.id)) == 0


@pytest.mark.asyncio
async def test_unknown_or_unsubscribed_sources_are_not_created_or_ingested(ingestion_context):
    _, archive, content, _, service = ingestion_context

    unknown = await service.ingest(normalized_message(source_chat_id="-999"))
    assert unknown is None
    assert await archive.get_source_by_platform_chat_id("-999") is None

    source = await archive.upsert_source(
        "-100456", "Unsubscribed", SourceType.GROUP, SourceVisibility.PUBLIC
    )
    assert await service.ingest(normalized_message(source_chat_id="-100456")) is None
    assert await content.get_message(source.id, "42") is None


@pytest.mark.asyncio
async def test_private_source_requires_active_authorization_for_active_subscriber(
    ingestion_context,
):
    _, archive, content, source, service = ingestion_context
    await archive.upsert_source(
        "-100123",
        "Private source",
        SourceType.CHANNEL,
        SourceVisibility.PRIVATE,
    )
    assert await service.ingest(normalized_message()) is None
    assert await content.get_message(source.id, "42") is None

    await archive.set_authorization(source.id, 100, AuthorizationState.ACTIVE)
    result = await service.ingest(normalized_message())
    assert result is not None


@pytest.mark.asyncio
async def test_private_source_authorization_of_another_user_is_not_sufficient(
    ingestion_context,
):
    _, archive, content, source, service = ingestion_context
    await archive.ensure_user(200)
    await archive.upsert_source(
        "-100123",
        "Private source",
        SourceType.CHANNEL,
        SourceVisibility.PRIVATE,
    )
    await archive.set_authorization(source.id, 200, AuthorizationState.ACTIVE)

    assert await service.ingest(normalized_message()) is None
    assert await content.get_message(source.id, "42") is None


@pytest.mark.asyncio
async def test_revoked_authorization_stops_ingestion(ingestion_context):
    _, archive, content, source, service = ingestion_context
    await archive.upsert_source(
        "-100123",
        "Private source",
        SourceType.CHANNEL,
        SourceVisibility.PRIVATE,
    )
    await archive.set_authorization(source.id, 100, AuthorizationState.ACTIVE)
    await archive.set_authorization(source.id, 100, AuthorizationState.REVOKED)

    assert await service.ingest(normalized_message()) is None
    assert await content.get_message(source.id, "42") is None


@pytest.mark.asyncio
async def test_non_telegram_normalized_message_is_rejected(ingestion_context):
    *_, service = ingestion_context
    with pytest.raises(ValueError, match="Only Telegram"):
        await service.ingest(normalized_message(platform="bale"))


@pytest.mark.asyncio
async def test_media_metadata_is_preserved_without_claiming_binary_storage(ingestion_context):
    _, _, _, _, service = ingestion_context
    result = await service.ingest(
        normalized_message(
            text="",
            has_media=True,
            media_type=MessageMediaType.IMAGE,
        )
    )
    assert result is not None
    assert result.has_media is True
    assert result.media_type is MessageMediaType.IMAGE


@pytest.mark.asyncio
async def test_unknown_visibility_source_is_never_ingested(ingestion_context):
    _, archive, content, source, service = ingestion_context
    await archive.upsert_source(
        "-100123",
        "Unknown source",
        SourceType.CHANNEL,
        SourceVisibility.UNKNOWN,
    )

    assert await service.ingest(normalized_message()) is None
    assert await content.get_message(source.id, "42") is None


@pytest.mark.asyncio
async def test_message_update_completes_unverified_available_access(ingestion_context):
    _, archive, _, source, service = ingestion_context
    await archive.set_access(source.id, AccessMethod.BOT_API, AccessState.AVAILABLE)

    result = await service.ingest(normalized_message())

    assert result is not None
    access = await archive.get_access(source.id, AccessMethod.BOT_API)
    assert access is not None
    assert access.state is AccessState.AVAILABLE
    assert access.verified_at == "2026-12-02T12:00:00+00:00"


@pytest.mark.asyncio
async def test_telethon_ingestion_uses_owner_authorization_and_separate_access(ingestion_context):
    _, archive, content, source, service = ingestion_context
    await archive.set_access(source.id, AccessMethod.BOT_API, AccessState.UNKNOWN)

    result = await service.ingest(
        normalized_message(),
        access_method=AccessMethod.TELETHON,
        owner_telegram_user_id=100,
    )

    assert result is not None
    telethon_access = await archive.get_access(
        source.id, AccessMethod.TELETHON, owner_telegram_user_id=100
    )
    bot_access = await archive.get_access(source.id, AccessMethod.BOT_API)
    assert telethon_access is not None and telethon_access.state is AccessState.AVAILABLE
    assert bot_access is not None and bot_access.state is AccessState.UNKNOWN
    assert await content.get_message(source.id, "42") == result


@pytest.mark.asyncio
async def test_telethon_ingestion_requires_own_subscription_and_private_authorization(
    ingestion_context,
):
    _, archive, content, source, service = ingestion_context
    await archive.upsert_source(
        "-100123", "Private source", SourceType.CHANNEL, SourceVisibility.PRIVATE
    )
    await archive.ensure_user(200)
    await archive.set_authorization(source.id, 200, AuthorizationState.ACTIVE)

    # A different subscriber's authorization must not authorize this Telethon account.
    assert (
        await service.ingest(
            normalized_message(),
            access_method=AccessMethod.TELETHON,
            owner_telegram_user_id=100,
        )
        is None
    )
    assert await content.get_message(source.id, "42") is None

    await archive.set_authorization(source.id, 100, AuthorizationState.ACTIVE)
    result = await service.ingest(
        normalized_message(),
        access_method=AccessMethod.TELETHON,
        owner_telegram_user_id=100,
    )
    assert result is not None


@pytest.mark.asyncio
async def test_telethon_ingestion_requires_owner_id(ingestion_context):
    *_, service = ingestion_context
    with pytest.raises(ValueError, match="requires its owning Telegram user"):
        await service.ingest(normalized_message(), access_method=AccessMethod.TELETHON)
