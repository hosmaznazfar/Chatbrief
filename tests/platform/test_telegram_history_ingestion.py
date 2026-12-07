"""Tests for Telethon-to-archive history ingestion."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from chatbrief.application_storage import MessageMediaType
from chatbrief.platforms.telegram.history_ingestion import TelegramHistoryIngestor


async def _messages(*messages):
    for message in messages:
        yield message


@pytest.mark.asyncio
async def test_history_ingestor_persists_only_recent_normalized_messages():
    source = MagicMock()
    entity = SimpleNamespace(id=123, username="sample")
    source.client.get_entity = AsyncMock(return_value=entity)
    recent = SimpleNamespace(
        id=42,
        date=datetime.now(timezone.utc),
        message="A recent post",
        text="A recent post",
        media=None,
        edit_date=None,
    )
    source.client.iter_messages = MagicMock(return_value=_messages(recent))
    source._get_sender_name = AsyncMock(return_value="Channel")
    source._generate_message_link = MagicMock(return_value="https://t.me/sample/42")
    ingestion = MagicMock()
    ingestion.ingest = AsyncMock(return_value=object())
    subscriptions = MagicMock()
    subscriptions.list_user_subscriptions = AsyncMock(
        return_value=(
            (SimpleNamespace(platform_chat_id="-100123", display_name="Sample"), object()),
        )
    )
    ingestor = TelegramHistoryIngestor(source, ingestion, subscriptions, 100, MagicMock())

    with patch(
        "chatbrief.platforms.telegram.history_ingestion.telethon_utils.get_peer_id",
        return_value=-100123,
    ):
        count = await ingestor.collect_recent_history(24, 500)

    assert count == 1
    source.client.get_entity.assert_awaited_once_with(-100123)
    normalized = ingestion.ingest.await_args.args[0]
    assert normalized.platform_message_id == "42"
    assert normalized.source_chat_id == "-100123"
    assert normalized.text == "A recent post"
    assert normalized.link == "https://t.me/sample/42"
    assert ingestion.ingest.await_args.kwargs == {
        "access_method": "telethon",
        "owner_telegram_user_id": 100,
    }


@pytest.mark.asyncio
async def test_history_ingestor_skips_unregistered_entity_identity():
    source = MagicMock()
    source.client.get_entity = AsyncMock(return_value=SimpleNamespace(id=456))
    ingestion = MagicMock()
    ingestion.ingest = AsyncMock()
    subscriptions = MagicMock()
    subscriptions.list_user_subscriptions = AsyncMock(
        return_value=(
            (SimpleNamespace(platform_chat_id="-100123", display_name="Sample"), object()),
        )
    )
    ingestor = TelegramHistoryIngestor(source, ingestion, subscriptions, 100, MagicMock())

    assert await ingestor.collect_recent_history(24, 500) == 0
    ingestion.ingest.assert_not_awaited()


def test_history_ingestor_maps_document_mime_types():
    from telethon.tl import types

    video = SimpleNamespace(
        media=types.MessageMediaDocument(
            document=types.Document(
                id=1,
                access_hash=2,
                file_reference=b"",
                date=datetime.now(timezone.utc),
                mime_type="video/mp4",
                size=10,
                dc_id=1,
                attributes=[],
            )
        )
    )
    assert TelegramHistoryIngestor._media_type(video) is MessageMediaType.VIDEO


@pytest.mark.asyncio
async def test_explicit_backfill_connects_and_disconnects_its_own_session():
    source = MagicMock()
    source.client.is_connected.return_value = False
    source.connect = AsyncMock()
    source.disconnect = AsyncMock()
    ingestion = MagicMock()
    subscriptions = MagicMock()
    ingestor = TelegramHistoryIngestor(source, ingestion, subscriptions, 100, MagicMock())
    ingestor.collect_recent_history = AsyncMock(return_value=3)

    assert await ingestor.backfill(24, 500) == 3
    source.connect.assert_awaited_once()
    source.disconnect.assert_awaited_once()
    ingestor.collect_recent_history.assert_awaited_once_with(24, 500)


@pytest.mark.asyncio
async def test_explicit_backfill_does_not_disconnect_an_existing_session():
    source = MagicMock()
    source.client.is_connected.return_value = True
    source.connect = AsyncMock()
    source.disconnect = AsyncMock()
    ingestor = TelegramHistoryIngestor(source, MagicMock(), MagicMock(), 100, MagicMock())
    ingestor.collect_recent_history = AsyncMock(return_value=1)

    assert await ingestor.backfill(1, 50) == 1
    source.connect.assert_not_awaited()
    source.disconnect.assert_not_awaited()


@pytest.mark.asyncio
async def test_live_listener_registers_only_when_fallback_sources_are_authorized():
    source = MagicMock()
    source.client.is_connected.return_value = True
    source.client.is_user_authorized = AsyncMock(return_value=True)
    subscriptions = MagicMock()
    subscriptions.list_telethon_source_ids = AsyncMock(return_value=frozenset({"-100123"}))
    ingestor = TelegramHistoryIngestor(source, MagicMock(), subscriptions, 100, MagicMock())

    count = await ingestor.start_live()

    assert count == 1
    source.client.add_event_handler.assert_called_once()
    assert ingestor._live_source_ids == frozenset({"-100123"})


@pytest.mark.asyncio
async def test_stop_live_removes_handler_clears_sources_and_disconnects():
    source = MagicMock()
    source.client.is_connected.return_value = True
    source.client.remove_event_handler = MagicMock()
    source.disconnect = AsyncMock()
    subscriptions = MagicMock()
    ingestor = TelegramHistoryIngestor(source, MagicMock(), subscriptions, 100, MagicMock())
    ingestor._live_source_ids = frozenset({"-100123"})
    ingestor._live_handler_registered = True

    await ingestor.stop_live()

    source.client.remove_event_handler.assert_called_once()
    source.disconnect.assert_awaited_once()
    assert ingestor._live_source_ids == frozenset()
    assert ingestor._live_handler_registered is False


def test_telethon_entity_reference_converts_numeric_ids_but_preserves_usernames():
    from chatbrief.platforms.telegram.telegram_source import telethon_entity_reference

    assert telethon_entity_reference("-100123") == -100123
    assert telethon_entity_reference(-100123) == -100123
    assert telethon_entity_reference("@VahidOnline") == "@VahidOnline"
