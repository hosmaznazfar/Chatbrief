"""Process one immutable subject-digest window and deliver its result."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Protocol

from chatbrief.message import Message
from chatbrief.summarizer import ERROR_SUMMARY_PREFIX
from chatbrief.utils import split_message

from .archive_content import ArchiveMessage
from .subject_digests import DueSubjectDigest, SubjectDigestRepository


class SubjectDigestSummarizer(Protocol):
    async def summarize_all_complete(
        self,
        messages_by_channel: dict[str, list[Message]],
        *,
        preserve_source_language: bool = False,
    ) -> dict:
        """Summarize the complete supplied batch, chunking without dropping posts."""
        ...


class SubjectDigestSender(Protocol):
    async def send_digest(self, digest: str, user_id: int | None = None) -> bool:
        """Send the complete digest, splitting it to fit Telegram limits."""
        ...


def _as_message(source_name: str, archived: ArchiveMessage) -> Message:
    timestamp = datetime.fromisoformat(archived.source_timestamp or archived.collected_at)
    return Message(
        text=archived.text,
        sender=archived.sender_label or source_name,
        timestamp=timestamp,
        link=archived.link,
        channel_name=source_name,
        has_media=archived.has_media,
        media_type=archived.media_type.value if archived.media_type else None,
    )


def format_regular_digest(group_name: str, posts: tuple[tuple[str, ArchiveMessage], ...]) -> str:
    """Render original posts chronologically without invoking an AI provider."""
    lines = [f"{group_name} — regular digest", f"Posts: {len(posts)}", ""]
    for source_name, archived in posts:
        timestamp = (
            datetime.fromisoformat(archived.source_timestamp or archived.collected_at)
            .astimezone(timezone.utc)
            .strftime("%Y-%m-%d %H:%M UTC")
        )
        sender = archived.sender_label or source_name
        lines.extend((f"[{timestamp}] {source_name} · {sender}", archived.text or "[Media post]"))
        if archived.link:
            lines.append(archived.link)
        lines.append("")
    return "\n".join(lines).strip()


class SubjectDigestProcessor:
    """Build and send AI or regular digests for claimed subject windows."""

    def __init__(
        self,
        repository: SubjectDigestRepository,
        sender: SubjectDigestSender,
        logger: logging.Logger,
        *,
        summarizer: SubjectDigestSummarizer | None = None,
    ) -> None:
        self.repository = repository
        self.sender = sender
        self.logger = logger
        self.summarizer = summarizer

    async def process(self, due: DueSubjectDigest) -> str:  # noqa: C901
        """Process a claimed run. Returns its terminal state."""
        group, run = due.group, due.run
        delivery_started = False
        try:
            posts = await self.repository.list_messages(group.telegram_user_id, group.id, run.id)
            if not posts:
                await self.repository.finish_run(
                    run.id,
                    "empty",
                    now=datetime.now(timezone.utc).isoformat(),
                    worker_id=due.lease_owner,
                )
                return "empty"

            if group.delivery_mode == "regular":
                digest = format_regular_digest(group.name, posts)
            elif group.delivery_mode == "ai":
                if self.summarizer is None:
                    raise RuntimeError("AI summarizer is not configured")
                messages = [_as_message(source, post) for source, post in posts]
                result = await self.summarizer.summarize_all_complete(
                    {group.name: messages}, preserve_source_language=True
                )
                summaries = result.get("channel_summaries", {})
                digest = summaries.get(group.name, "")
                if not digest or digest.lower().startswith(ERROR_SUMMARY_PREFIX.lower()):
                    raise RuntimeError("AI summarization returned no usable subject summary")
                digest = f"{group.name} — AI digest\nPosts analyzed: {len(posts)}\n\n{digest}"
            else:
                raise ValueError(f"Unsupported subject delivery mode: {group.delivery_mode}")

            parts = split_message(digest, max_length=4000)
            if not await self.repository.mark_delivery_started(run.id, due.lease_owner):
                raise RuntimeError("Subject digest lease was lost before delivery")
            delivery_started = True
            delivered = await self.sender.send_digest(digest, user_id=group.telegram_user_id)
            if not delivered:
                # Sender's boolean API cannot distinguish a definite rejection from
                # a partial/ambiguous multi-part delivery. Never automatically resend.
                await self.repository.finish_run(
                    run.id,
                    "delivery_unknown",
                    output_message_count=len(parts),
                    error_code="sender_returned_false",
                    worker_id=due.lease_owner,
                )
                return "delivery_unknown"
            await self.repository.finish_run(
                run.id,
                "delivered",
                output_message_count=len(parts),
                worker_id=due.lease_owner,
            )
            return "delivered"
        except asyncio.CancelledError:
            try:
                await asyncio.shield(
                    self.repository.finish_run(
                        run.id,
                        "delivery_unknown" if delivery_started else "failed",
                        error_code="worker_cancelled",
                        worker_id=due.lease_owner,
                    )
                )
            except LookupError:
                pass
            raise
        except Exception as exc:
            self.logger.exception("Subject digest run %s failed", run.id)
            terminal_state = "delivery_unknown" if delivery_started else "failed"
            try:
                await self.repository.finish_run(
                    run.id,
                    terminal_state,
                    error_code=type(exc).__name__,
                    worker_id=due.lease_owner,
                )
            except LookupError:
                self.logger.exception("Could not finalize failed subject digest run %s", run.id)
            return terminal_state
