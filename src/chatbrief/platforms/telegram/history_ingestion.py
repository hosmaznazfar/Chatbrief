"""Backfill subscribed Telegram history into the shared archive."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from telethon import events
from telethon import utils as telethon_utils
from telethon.tl import types as tl_types
from telethon.tl.patched import Message as TelegramMessage

from chatbrief.application_storage import (
    AccessMethod,
    MessageIngestionService,
    MessageMediaType,
    NormalizedMessage,
    SourceManagementRepository,
)
from chatbrief.platforms.telegram.telegram_source import (
    TelegramMessageSource,
    telethon_entity_reference,
)


class TelegramHistoryIngestor:
    """Persist a bounded recent history for each currently subscribed source."""

    def __init__(
        self,
        source: TelegramMessageSource,
        ingestion: MessageIngestionService,
        subscriptions: SourceManagementRepository,
        owner_telegram_user_id: int,
        logger: logging.Logger,
    ) -> None:
        self.source = source
        self.ingestion = ingestion
        self.subscriptions = subscriptions
        self.owner_telegram_user_id = owner_telegram_user_id
        self.logger = logger
        self._live_source_ids: frozenset[str] = frozenset()
        self._live_handler_registered = False

    async def start_live(self) -> int:
        """Start Telethon new-message ingestion for explicitly authorized fallback sources."""
        if not self.source.client.is_connected():
            await self.source.connect()
        if not await self.source.client.is_user_authorized():
            raise RuntimeError("The personal Telegram session is not authorized")
        self._live_source_ids = await self.subscriptions.list_telethon_source_ids(
            self.owner_telegram_user_id
        )
        if self._live_source_ids and not self._live_handler_registered:
            self.source.client.add_event_handler(self._handle_live_message, events.NewMessage())
            self._live_handler_registered = True
        self.logger.info(
            "Telethon fallback listener active for %d explicitly authorized sources",
            len(self._live_source_ids),
        )
        return len(self._live_source_ids)

    async def stop_live(self, *, disconnect: bool = True) -> None:
        """Stop personal-account fallback ingestion and optionally disconnect the session."""
        if self._live_handler_registered:
            self.source.client.remove_event_handler(self._handle_live_message)
            self._live_handler_registered = False
        self._live_source_ids = frozenset()
        if disconnect and self.source.client.is_connected():
            await self.source.disconnect()

    async def _handle_live_message(self, event: Any) -> None:
        """Persist a new post only when it belongs to a Telethon-authorized source."""
        chat_id_value = getattr(event, "chat_id", None)
        if chat_id_value is None:
            return
        chat_id = str(chat_id_value)
        if chat_id not in self._live_source_ids:
            return
        try:
            # Re-check on matching fallback events so a source automatically returns
            # to Bot API when its access is restored.
            self._live_source_ids = await self.subscriptions.list_telethon_source_ids(
                self.owner_telegram_user_id
            )
            if chat_id not in self._live_source_ids:
                return
            entity = await event.get_chat()
            message = event.message
            normalized = await self._normalize(chat_id, entity, message)
            if normalized is None:
                return
            await self.ingestion.ingest(
                normalized,
                access_method=AccessMethod.TELETHON,
                owner_telegram_user_id=self.owner_telegram_user_id,
            )
        except Exception as error:  # noqa: BLE001 - one bad event must not stop the listener
            self.logger.warning(
                "Telethon live ingestion failed for source %s (%s)",
                chat_id,
                type(error).__name__,
            )

    async def backfill(self, hours: int, max_messages: int) -> int:
        """Connect only for this explicit request and leave shared sessions intact."""
        was_connected = self.source.client.is_connected()
        if not was_connected:
            await self.source.connect()
        try:
            return await self.collect_recent_history(hours, max_messages)
        finally:
            if not was_connected:
                await self.source.disconnect()

    async def collect_recent_history(self, hours: int, max_messages: int) -> int:
        """Backfill recent messages; message upserts make repeated runs idempotent."""
        if hours < 1 or max_messages < 1:
            raise ValueError("History lookback and message limit must be positive")
        subscribed = await self.subscriptions.list_user_subscriptions(self.owner_telegram_user_id)
        if not subscribed:
            self.logger.info("No active Telegram subscriptions require history backfill")
            return 0

        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        collected = 0
        for archive_source, _subscription in subscribed:
            try:
                collected += await self._collect_source_history(
                    archive_source, cutoff, max_messages
                )
            except Exception as error:  # noqa: BLE001 - isolate inaccessible sources
                self.logger.warning(
                    "Telethon history backfill failed for %s (%s)",
                    archive_source.display_name,
                    type(error).__name__,
                )
        self.logger.info("Telethon history backfill persisted %d message observations", collected)
        return collected

    async def collect_source_history(
        self, archive_source: Any, hours: int, max_messages: int
    ) -> int:
        """Backfill one newly added source without touching other subscriptions."""
        if hours < 1 or max_messages < 1:
            raise ValueError("History lookback and message limit must be positive")
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        return await self._collect_source_history(archive_source, cutoff, max_messages)

    async def _collect_source_history(self, archive_source, cutoff: datetime, limit: int) -> int:
        """Fetch and persist one source without changing Bot API coverage."""
        entity = await self.source.client.get_entity(
            telethon_entity_reference(archive_source.platform_chat_id)
        )
        if isinstance(entity, list):
            self.logger.warning(
                "Skipping Telegram history for %s: entity lookup returned multiple chats",
                archive_source.display_name,
            )
            return 0
        resolved_chat_id = str(telethon_utils.get_peer_id(entity))
        if resolved_chat_id != archive_source.platform_chat_id:
            self.logger.warning(
                "Skipping Telegram history for %s: resolved chat identity did not match",
                archive_source.display_name,
            )
            return 0

        collected = 0
        async for telegram_message in self.source.client.iter_messages(
            entity, limit=limit, offset_date=datetime.now(timezone.utc)
        ):
            if telegram_message.date is None or telegram_message.date < cutoff:
                break
            normalized = await self._normalize(
                archive_source.platform_chat_id, entity, telegram_message
            )
            if normalized is None:
                continue
            archived = await self.ingestion.ingest(
                normalized,
                access_method=AccessMethod.TELETHON,
                owner_telegram_user_id=self.owner_telegram_user_id,
            )
            if archived is not None:
                collected += 1
        self.logger.info("Telethon history backfill completed for %s", archive_source.display_name)
        return collected

    async def _normalize(
        self, chat_id: str, entity: Any, message: TelegramMessage
    ) -> NormalizedMessage | None:
        """Convert a Telethon message into the platform-neutral archive contract."""
        if message.date is None:
            return None
        media_type = self._media_type(message)
        text = message.message or message.text or ""
        if not text and media_type is None:
            return None
        if not text and media_type is not None:
            text = f"[{media_type.value}]"
        sender_label = await self.source._get_sender_name(message)
        now = datetime.now(timezone.utc).isoformat()
        message_date = message.date
        edited_date = message.edit_date
        return NormalizedMessage(
            platform="telegram",
            source_chat_id=chat_id,
            platform_message_id=str(message.id),
            text=text,
            source_timestamp=message_date.astimezone(timezone.utc).isoformat(),
            collected_at=now,
            sender_label=sender_label,
            link=self.source._generate_message_link(entity, message.id),
            has_media=media_type is not None,
            media_type=media_type,
            edited_at=(
                edited_date.astimezone(timezone.utc).isoformat()
                if edited_date is not None
                else None
            ),
        )

    @staticmethod
    def _media_type(message: TelegramMessage) -> MessageMediaType | None:
        """Map Telethon media metadata to the shared archive media taxonomy."""
        media = message.media
        if media is None:
            return None
        if isinstance(media, tl_types.MessageMediaPhoto):
            return MessageMediaType.IMAGE
        if isinstance(media, tl_types.MessageMediaDocument) and isinstance(
            media.document, tl_types.Document
        ):
            mime_type = (media.document.mime_type or "").lower()
            if mime_type.startswith("video/"):
                return MessageMediaType.VIDEO
            if mime_type.startswith("audio/"):
                return MessageMediaType.AUDIO
            return MessageMediaType.DOCUMENT
        return MessageMediaType.OTHER
