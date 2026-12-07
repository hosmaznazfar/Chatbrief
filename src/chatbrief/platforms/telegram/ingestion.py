"""Normalize Telegram Bot API updates before they enter application storage."""

from __future__ import annotations

import io
import logging
import re
from datetime import datetime, timezone

from telegram import Message, Update

from chatbrief.application_storage import (
    AccessMethod,
    AccessState,
    ArchiveRepository,
    MediaAssetRepository,
    MessageIngestionService,
    MessageMediaType,
    NormalizedMessage,
    PrivateMediaStorage,
)


class TelegramUpdateIngestor:
    """Translate supported Bot API updates into the platform-neutral archive contract."""

    def __init__(
        self,
        ingestion: MessageIngestionService,
        archive: ArchiveRepository,
        *,
        media_assets: MediaAssetRepository | None = None,
        media_storage: PrivateMediaStorage | None = None,
        max_media_file_bytes: int = 20_000_000,
        max_media_storage_bytes: int = 1_073_741_824,
        logger: logging.Logger | None = None,
    ) -> None:
        if (media_assets is None) != (media_storage is None):
            raise ValueError("Media repository and storage must be configured together")
        if not 1 <= max_media_file_bytes <= 20_000_000:
            raise ValueError("max_media_file_bytes must be between 1 and 20000000")
        if max_media_storage_bytes < max_media_file_bytes:
            raise ValueError("max_media_storage_bytes must be at least max_media_file_bytes")
        self.ingestion = ingestion
        self.archive = archive
        self.media_assets = media_assets
        self.media_storage = media_storage
        self.max_media_file_bytes = max_media_file_bytes
        self.max_media_storage_bytes = max_media_storage_bytes
        self.logger = logger or logging.getLogger(__name__)

    async def handle_update(self, update: Update) -> None:
        """Persist one message/edit update or update known bot-membership state."""
        if update.my_chat_member is not None:
            await self._handle_bot_membership(update)
            return

        message = (
            update.channel_post
            or update.edited_channel_post
            or update.message
            or update.edited_message
        )
        if message is None or self._is_command(message):
            return
        if message.from_user is not None and message.from_user.is_bot:
            return
        normalized = self.normalize_message(message)
        if normalized is not None:
            archived = await self.ingestion.ingest(normalized)
            if archived is not None and self.media_assets is not None:
                is_edit = message.edit_date is not None
                if normalized.has_media and normalized.media_type is not None:
                    await self._capture_media(
                        message, archived.id, normalized.media_type.value, force_refresh=is_edit
                    )
                elif is_edit:
                    await self._remove_media(archived.id)

    async def _handle_bot_membership(self, update: Update) -> None:
        membership = update.my_chat_member
        if membership is None:
            return
        source = await self.archive.get_source_by_platform_chat_id(str(membership.chat.id))
        if source is None:
            return
        status = membership.new_chat_member.status
        state = AccessState.INACCESSIBLE if status in {"left", "kicked"} else AccessState.UNKNOWN
        timestamp = datetime.now(timezone.utc).isoformat()
        await self.archive.set_access(
            source.id,
            AccessMethod.BOT_API,
            state,
            updated_at=timestamp,
        )

    @staticmethod
    def _is_command(message: Message) -> bool:
        return bool(
            message.entities
            and message.text
            and any(
                entity.type == "bot_command" and entity.offset == 0 for entity in message.entities
            )
        )

    @staticmethod
    def _media_file(message: Message):
        """Select the best downloadable Bot API representation for a message."""
        if message.photo:
            return max(
                message.photo, key=lambda item: (item.file_size or 0, item.width * item.height)
            )
        for attribute in (
            "video",
            "animation",
            "document",
            "audio",
            "voice",
            "video_note",
            "sticker",
        ):
            item = getattr(message, attribute, None)
            if item is not None:
                return item
        return None

    async def _record_media_asset(
        self,
        message_id: str,
        previous,
        **metadata,
    ):
        """Replace metadata first, then remove superseded private bytes."""
        if self.media_assets is None or self.media_storage is None:
            raise RuntimeError("Media collection is not configured")
        asset = await self.media_assets.record(message_id, **metadata)
        if (
            previous is not None
            and previous.storage_key is not None
            and previous.storage_key != asset.storage_key
        ):
            self.media_storage.delete(previous.storage_key)
        return asset

    async def _remove_media(self, message_id: str) -> None:
        """Invalidate a previously captured attachment removed by a Telegram edit."""
        if self.media_assets is None or self.media_storage is None:
            return
        previous = await self.media_assets.get_for_message(message_id)
        if previous is None:
            return
        await self._record_media_asset(
            message_id,
            previous,
            media_type=previous.media_type,
            mime_type=None,
            size_bytes=None,
            sha256=None,
            storage_key=None,
            status="unavailable",
            error_code="attachment_removed",
            stored_at=datetime.now(timezone.utc).isoformat(),
        )

    async def _capture_media(  # noqa: C901
        self, message: Message, message_id: str, media_type: str, *, force_refresh: bool = False
    ) -> None:
        """Download a bounded attachment, refreshing prior bytes for edited messages."""
        if self.media_assets is None or self.media_storage is None:
            raise RuntimeError("Media collection is not configured")
        previous = await self.media_assets.get_for_message(message_id)
        if (
            previous is not None
            and not force_refresh
            and previous.status
            in {
                "downloaded",
                "skipped_too_large",
                "skipped_quota",
                "unavailable",
                "expired",
            }
        ):
            return
        now = datetime.now(timezone.utc).isoformat()

        async def record(**metadata):
            return await self._record_media_asset(message_id, previous, stored_at=now, **metadata)

        if media_type not in {"image", "video", "document", "audio"}:
            await record(
                media_type=media_type,
                mime_type=None,
                size_bytes=None,
                sha256=None,
                storage_key=None,
                status="unavailable",
                error_code="unsupported_media_type",
            )
            return
        item = self._media_file(message)
        if item is None or not getattr(item, "file_id", None):
            await record(
                media_type=media_type,
                mime_type=None,
                size_bytes=None,
                sha256=None,
                storage_key=None,
                status="unavailable",
                error_code="telegram_file_reference_missing",
            )
            return
        mime_type = getattr(item, "mime_type", None)
        if (
            not isinstance(mime_type, str)
            or re.fullmatch(r"[A-Za-z0-9.+-]+/[A-Za-z0-9.+-]+", mime_type) is None
        ):
            mime_type = None
        else:
            mime_type = mime_type.lower()
        announced_size = getattr(item, "file_size", None)
        if announced_size is not None and announced_size > self.max_media_file_bytes:
            await record(
                media_type=media_type,
                mime_type=mime_type,
                size_bytes=announced_size,
                sha256=None,
                storage_key=None,
                status="skipped_too_large",
                error_code="file_size_limit",
            )
            return
        previous_bytes = (
            previous.size_bytes
            if previous is not None and previous.status == "downloaded" and previous.size_bytes
            else 0
        )
        if (
            await self.media_assets.total_stored_bytes() - previous_bytes
            >= self.max_media_storage_bytes
        ):
            await record(
                media_type=media_type,
                mime_type=mime_type,
                size_bytes=announced_size,
                sha256=None,
                storage_key=None,
                status="skipped_quota",
                error_code="storage_quota_reached",
            )
            return
        try:
            telegram_file = await message.get_bot().get_file(item.file_id)
            if (
                telegram_file.file_size is not None
                and telegram_file.file_size > self.max_media_file_bytes
            ):
                await record(
                    media_type=media_type,
                    mime_type=mime_type,
                    size_bytes=telegram_file.file_size,
                    sha256=None,
                    storage_key=None,
                    status="skipped_too_large",
                    error_code="file_size_limit",
                )
                return
            buffer = io.BytesIO()
            await telegram_file.download_to_memory(out=buffer)
            payload = buffer.getvalue()
            if not payload or len(payload) > self.max_media_file_bytes:
                status = (
                    "skipped_too_large"
                    if len(payload) > self.max_media_file_bytes
                    else "unavailable"
                )
                await record(
                    media_type=media_type,
                    mime_type=mime_type,
                    size_bytes=len(payload),
                    sha256=None,
                    storage_key=None,
                    status=status,
                    error_code="download_size_limit"
                    if status == "skipped_too_large"
                    else "empty_download",
                )
                return
            if (
                await self.media_assets.total_stored_bytes() - previous_bytes + len(payload)
                > self.max_media_storage_bytes
            ):
                await record(
                    media_type=media_type,
                    mime_type=mime_type,
                    size_bytes=len(payload),
                    sha256=None,
                    storage_key=None,
                    status="skipped_quota",
                    error_code="storage_quota_reached",
                )
                return
            storage_key, checksum = self.media_storage.write(payload)
            try:
                await record(
                    media_type=media_type,
                    mime_type=mime_type,
                    size_bytes=len(payload),
                    sha256=checksum,
                    storage_key=storage_key,
                    status="downloaded",
                    error_code=None,
                )
            except Exception:
                self.media_storage.delete(storage_key)
                raise
        except Exception as error:  # noqa: BLE001 - media failure must not block message ingestion
            self.logger.warning(
                "Telegram media capture failed for archived message %s (%s)",
                message_id,
                type(error).__name__,
            )
            await record(
                media_type=media_type,
                mime_type=mime_type,
                size_bytes=announced_size,
                sha256=None,
                storage_key=None,
                status="failed",
                error_code="telegram_download_failed",
            )

    @staticmethod
    def normalize_message(message: Message) -> NormalizedMessage | None:
        """Convert a Telegram message/edit without leaking SDK objects downstream."""
        chat = message.chat
        if chat.type not in {"channel", "group", "supergroup"}:
            return None

        media_type: MessageMediaType | None = None
        if message.photo:
            media_type = MessageMediaType.IMAGE
        elif message.video or message.animation or message.video_note:
            media_type = MessageMediaType.VIDEO
        elif message.document:
            media_type = MessageMediaType.DOCUMENT
        elif message.audio or message.voice:
            media_type = MessageMediaType.AUDIO
        elif message.sticker:
            media_type = MessageMediaType.OTHER

        text = message.text or message.caption or ""
        if not text and media_type is None:
            # Service messages (joins, pins, migrations, etc.) are not archive
            # content. Their presence does not establish message coverage.
            return None

        now = datetime.now(timezone.utc)
        source_timestamp = message.date
        edited_timestamp = message.edit_date
        username = chat.username
        link = f"https://t.me/{username}/{message.message_id}" if username else None
        return NormalizedMessage(
            platform="telegram",
            source_chat_id=str(chat.id),
            platform_message_id=str(message.message_id),
            text=text,
            source_timestamp=source_timestamp.astimezone(timezone.utc).isoformat(),
            collected_at=now.isoformat(),
            link=link,
            has_media=media_type is not None,
            media_type=media_type,
            edited_at=(
                edited_timestamp.astimezone(timezone.utc).isoformat()
                if edited_timestamp is not None
                else None
            ),
        )
