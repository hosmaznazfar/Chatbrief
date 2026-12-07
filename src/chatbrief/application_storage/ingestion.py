"""Platform-neutral normalized message ingestion into the shared archive."""

from __future__ import annotations

from dataclasses import dataclass

from .archive import AccessMethod, AccessState, ArchiveRepository
from .archive_content import ArchiveContentRepository, ArchiveMessage, MessageMediaType


# pylint: disable=too-many-instance-attributes
@dataclass(frozen=True, slots=True)
class NormalizedMessage:
    """Message content with platform identity isolated to ingestion metadata."""

    platform: str
    source_chat_id: str
    platform_message_id: str
    text: str
    source_timestamp: str
    collected_at: str
    sender_label: str | None = None
    link: str | None = None
    has_media: bool = False
    media_type: MessageMediaType | None = None
    edited_at: str | None = None


class MessageIngestionService:  # pylint: disable=too-few-public-methods
    """Enforce source authorization and persist normalized message observations."""

    def __init__(
        self,
        archive: ArchiveRepository,
        content: ArchiveContentRepository,
    ) -> None:
        self.archive = archive
        self.content = content

    async def ingest(
        self,
        message: NormalizedMessage,
        *,
        access_method: AccessMethod = AccessMethod.BOT_API,
        owner_telegram_user_id: int | None = None,
    ) -> ArchiveMessage | None:
        """Persist only messages from a registered source with an authorized subscriber.

        Returning ``None`` means the source is unknown, unsubscribed, or not
        authorized. Coverage is intentionally not advanced by individual
        updates: an update stream alone cannot prove a complete time interval.
        """
        if message.platform != "telegram":
            raise ValueError("Only Telegram ingestion is currently supported")
        method = AccessMethod(access_method)
        if method is AccessMethod.BOT_API:
            if owner_telegram_user_id is not None:
                raise ValueError("Bot API ingestion must not specify a user owner")
            source = await self.archive.get_ingestible_source(message.source_chat_id)
        else:
            if owner_telegram_user_id is None:
                raise ValueError("Telethon ingestion requires its owning Telegram user")
            source = await self.archive.get_telethon_ingestible_source(
                message.source_chat_id, owner_telegram_user_id
            )
        if source is None:
            return None

        access = await self.archive.get_access(
            source.id,
            method,
            owner_telegram_user_id=owner_telegram_user_id,
        )
        if (
            access is None
            or access.state is not AccessState.AVAILABLE
            or access.verified_at is None
        ):
            await self.archive.set_access(
                source.id,
                method,
                AccessState.AVAILABLE,
                owner_telegram_user_id=owner_telegram_user_id,
                verified_at=message.collected_at,
                updated_at=message.collected_at,
            )
        return await self.content.upsert_message(
            source.id,
            message.platform_message_id,
            message.text,
            collected_at=message.collected_at,
            sender_label=message.sender_label,
            source_timestamp=message.source_timestamp,
            link=message.link,
            has_media=message.has_media,
            media_type=message.media_type,
            edited_at=message.edited_at,
        )
