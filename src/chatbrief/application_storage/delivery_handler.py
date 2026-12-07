"""Lease-fenced primary ZIP delivery to a user's private Telegram chat."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Protocol

from telegram import InputFile
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TelegramError

from .delivery import (
    DeliveryAttemptOutcome,
    DeliveryDocumentKind,
    ExportCleanupRepository,
    ExportDeliveryRepository,
)
from .exports import ExportJob, ExportJobState, ExportMediaOutcome, ExportRepository
from .packaging import ExportPackageBuilder
from .staging import PrivateExportStaging, StagingError


class TelegramDocumentBot(Protocol):
    """Minimal Bot API surface required by primary export delivery."""

    async def send_document(self, *, chat_id: int, document: InputFile, caption: str) -> object:
        """Send one document and return Telegram's Message object."""


class PrimaryDeliveryError(RuntimeError):
    """A primary document could not be delivered safely."""


class PrimaryDeliveryUnknown(PrimaryDeliveryError):
    """Telegram may have accepted the send; automatic retry is forbidden."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _retry_after_seconds(error: RetryAfter) -> int:
    delay = error.retry_after
    if isinstance(delay, timedelta):
        return max(0, int(delay.total_seconds() + 0.999))
    return max(0, int(float(delay) + 0.999))


class PrimaryDocumentDeliveryHandler:
    """Send the verified primary ZIP, persist its receipt, and schedule expiry."""

    def __init__(
        self,
        bot: TelegramDocumentBot,
        jobs: ExportRepository,
        deliveries: ExportDeliveryRepository,
        cleanup: ExportCleanupRepository,
        package_builder: ExportPackageBuilder,
        staging: PrivateExportStaging,
        logger: logging.Logger,
        *,
        sleep=asyncio.sleep,
        max_attempts: int = 3,
        availability: timedelta = timedelta(hours=24),
    ) -> None:
        if (
            isinstance(max_attempts, bool)
            or not isinstance(max_attempts, int)
            or not 1 <= max_attempts <= 3
        ):
            raise ValueError("max_attempts must be between 1 and 3")
        if availability != timedelta(hours=24):
            raise ValueError("Primary export availability is fixed at 24 hours")
        self.bot = bot
        self.jobs = jobs
        self.deliveries = deliveries
        self.cleanup = cleanup
        self.package_builder = package_builder
        self.staging = staging
        self.logger = logger
        self.sleep = sleep
        self.max_attempts = max_attempts
        self.availability = availability

    async def __call__(self, job: ExportJob) -> None:  # noqa: C901
        """Handle a claimed PACKAGING job without ever blindly resending."""
        if job.state is not ExportJobState.PACKAGING or not job.staging_key:
            raise PrimaryDeliveryError("Packaging job is missing its staged archive")
        worker_id = job.lease_owner
        if not worker_id:
            raise PrimaryDeliveryError("Packaging job has no active worker lease")
        attempts = await self.deliveries.list_attempts(job.id, job.owner_telegram_user_id)
        if attempts is None:
            raise PrimaryDeliveryError("Export job is no longer available to its owner")
        primary = tuple(a for a in attempts if a.document_kind is DeliveryDocumentKind.PRIMARY)
        if primary and primary[-1].outcome is DeliveryAttemptOutcome.STARTED:
            recovered = await self.deliveries.recover_interrupted_attempt(
                primary[-1].id,
                job.owner_telegram_user_id,
                worker_id=worker_id,
                lease_generation=job.lease_generation,
            )
            if recovered is not None or primary[-1].outcome is DeliveryAttemptOutcome.STARTED:
                await self._discard_staging(job)
                raise PrimaryDeliveryUnknown(
                    "Previous Telegram send was interrupted; reconciliation required"
                )
        if primary and primary[-1].outcome is DeliveryAttemptOutcome.DELIVERY_UNKNOWN:
            await self._discard_staging(job)
            raise PrimaryDeliveryUnknown(
                "Telegram delivery remains ambiguous; automatic resend is disabled"
            )
        succeeded = next(
            (a for a in reversed(primary) if a.outcome is DeliveryAttemptOutcome.SUCCEEDED), None
        )
        if succeeded is not None:
            media_outcome = await self._deliver_media(job, worker_id)
            await self._finalize(job, worker_id, succeeded, media_outcome)
            return

        package = self.package_builder.build(job)
        while len(primary) < self.max_attempts:
            attempt = await self.deliveries.start_attempt(
                job.id,
                job.owner_telegram_user_id,
                DeliveryDocumentKind.PRIMARY,
                worker_id=worker_id,
                lease_generation=job.lease_generation,
            )
            if attempt is None:
                raise PrimaryDeliveryError("Export lease was lost before document delivery")
            try:
                with self.staging.open_file(job.staging_key, package.filename) as archive:
                    message = await self.bot.send_document(
                        chat_id=job.owner_telegram_user_id,
                        document=InputFile(archive, filename=package.filename),
                        caption=(
                            "Your ChatBrief export is ready. "
                            "This document will be available for 24 hours.\n"
                            f"Export ID: {job.export_id}"
                        ),
                    )
            except asyncio.CancelledError:
                await asyncio.shield(
                    self.deliveries.finish_attempt(
                        attempt.id,
                        job.owner_telegram_user_id,
                        DeliveryAttemptOutcome.DELIVERY_UNKNOWN,
                        worker_id=worker_id,
                        lease_generation=job.lease_generation,
                        error_code="send_cancelled",
                    )
                )
                await asyncio.shield(self._discard_staging(job))
                raise
            except RetryAfter as error:
                delay = _retry_after_seconds(error)
                finished_at = _utc_now()
                backoff = min(30, 5 * (2 ** len(primary)))
                retry_delay = max(delay, backoff)
                retry_at = finished_at + timedelta(seconds=retry_delay)
                await self.deliveries.finish_attempt(
                    attempt.id,
                    job.owner_telegram_user_id,
                    DeliveryAttemptOutcome.FAILED,
                    worker_id=worker_id,
                    lease_generation=job.lease_generation,
                    finished_at=finished_at.isoformat(),
                    error_code="telegram_rate_limited",
                    retry_after_seconds=retry_delay,
                    retry_after_at=retry_at.isoformat(),
                )
                if len(primary) + 1 >= self.max_attempts:
                    await self._fail(job, worker_id, "telegram_retry_exhausted")
                    return
                await self.sleep(retry_delay)
                attempts = await self.deliveries.list_attempts(job.id, job.owner_telegram_user_id)
                primary = tuple(
                    a for a in (attempts or ()) if a.document_kind is DeliveryDocumentKind.PRIMARY
                )
                continue
            except (BadRequest, Forbidden) as error:
                await self.deliveries.finish_attempt(
                    attempt.id,
                    job.owner_telegram_user_id,
                    DeliveryAttemptOutcome.FAILED,
                    worker_id=worker_id,
                    lease_generation=job.lease_generation,
                    error_code="telegram_rejected_document"
                    if isinstance(error, BadRequest)
                    else "telegram_forbidden",
                )
                await self._fail(job, worker_id, "telegram_document_rejected")
                return
            except NetworkError as error:
                await self.deliveries.finish_attempt(
                    attempt.id,
                    job.owner_telegram_user_id,
                    DeliveryAttemptOutcome.DELIVERY_UNKNOWN,
                    worker_id=worker_id,
                    lease_generation=job.lease_generation,
                    error_code="telegram_network_ambiguous",
                )
                await self._discard_staging(job)
                raise PrimaryDeliveryUnknown(
                    "Telegram send outcome is ambiguous; no resend will be attempted"
                ) from error
            except TelegramError:
                await self.deliveries.finish_attempt(
                    attempt.id,
                    job.owner_telegram_user_id,
                    DeliveryAttemptOutcome.FAILED,
                    worker_id=worker_id,
                    lease_generation=job.lease_generation,
                    error_code="telegram_delivery_error",
                )
                await self._fail(job, worker_id, "telegram_delivery_failed")
                return

            chat = getattr(message, "chat", None)
            telegram_chat_id = getattr(chat, "id", None)
            telegram_message_id = getattr(message, "message_id", None)
            document = getattr(message, "document", None)
            telegram_file_id = getattr(document, "file_id", None)
            if not isinstance(telegram_chat_id, int) or not isinstance(telegram_message_id, int):
                await self.deliveries.finish_attempt(
                    attempt.id,
                    job.owner_telegram_user_id,
                    DeliveryAttemptOutcome.DELIVERY_UNKNOWN,
                    worker_id=worker_id,
                    lease_generation=job.lease_generation,
                    error_code="telegram_receipt_incomplete",
                )
                await self._discard_staging(job)
                raise PrimaryDeliveryUnknown("Telegram response lacked delivery identifiers")
            confirmed = await self.deliveries.finish_attempt(
                attempt.id,
                job.owner_telegram_user_id,
                DeliveryAttemptOutcome.SUCCEEDED,
                worker_id=worker_id,
                lease_generation=job.lease_generation,
                telegram_chat_id=telegram_chat_id,
                telegram_message_id=telegram_message_id,
                telegram_file_id=telegram_file_id,
            )
            if confirmed is None:
                await self._discard_staging(job)
                raise PrimaryDeliveryUnknown(
                    "Telegram accepted the document but its receipt could not be persisted"
                )
            media_outcome = await self._deliver_media(job, worker_id)
            await self._finalize(job, worker_id, confirmed, media_outcome)
            return

        await self._fail(job, worker_id, "telegram_retry_exhausted")

    async def _deliver_media(self, job: ExportJob, worker_id: str) -> ExportMediaOutcome:  # noqa: C901
        """Send the optional companion once; ambiguous outcomes are never retried."""
        if not job.staging_key:
            raise PrimaryDeliveryError("Media delivery has no staging generation")
        try:
            self.staging.file_size(job.staging_key, "media.zip")
        except StagingError:
            return ExportMediaOutcome.OMITTED
        attempts = await self.deliveries.list_attempts(job.id, job.owner_telegram_user_id)
        media_attempts = tuple(
            item for item in (attempts or ()) if item.document_kind is DeliveryDocumentKind.MEDIA
        )
        if media_attempts:
            latest = media_attempts[-1]
            if latest.outcome is DeliveryAttemptOutcome.STARTED:
                await self.deliveries.recover_interrupted_attempt(
                    latest.id,
                    job.owner_telegram_user_id,
                    worker_id=worker_id,
                    lease_generation=job.lease_generation,
                )
                return ExportMediaOutcome.DELIVERY_UNKNOWN
            if latest.outcome is DeliveryAttemptOutcome.SUCCEEDED:
                return ExportMediaOutcome.SENT
            if latest.outcome is DeliveryAttemptOutcome.DELIVERY_UNKNOWN:
                return ExportMediaOutcome.DELIVERY_UNKNOWN
            return ExportMediaOutcome.FAILED

        attempt = await self.deliveries.start_attempt(
            job.id,
            job.owner_telegram_user_id,
            DeliveryDocumentKind.MEDIA,
            worker_id=worker_id,
            lease_generation=job.lease_generation,
        )
        if attempt is None:
            raise PrimaryDeliveryError("Export lease was lost before media delivery")
        try:
            archive_context = self.staging.open_file(job.staging_key, "media.zip")
            archive = archive_context.__enter__()
        except StagingError:
            await self.deliveries.finish_attempt(
                attempt.id,
                job.owner_telegram_user_id,
                DeliveryAttemptOutcome.FAILED,
                worker_id=worker_id,
                lease_generation=job.lease_generation,
                error_code="media_archive_missing",
            )
            return ExportMediaOutcome.OMITTED
        try:
            try:
                message = await self.bot.send_document(
                    chat_id=job.owner_telegram_user_id,
                    document=InputFile(archive, filename="chatbrief-media.zip"),
                    caption=(
                        f"Your ChatBrief media companion archive is ready. Export ID: {job.export_id}"
                    ),
                )
            finally:
                archive_context.__exit__(None, None, None)
        except asyncio.CancelledError:
            await asyncio.shield(
                self.deliveries.finish_attempt(
                    attempt.id,
                    job.owner_telegram_user_id,
                    DeliveryAttemptOutcome.DELIVERY_UNKNOWN,
                    worker_id=worker_id,
                    lease_generation=job.lease_generation,
                    error_code="media_send_cancelled",
                )
            )
            raise
        except BadRequest, Forbidden, RetryAfter:
            await self.deliveries.finish_attempt(
                attempt.id,
                job.owner_telegram_user_id,
                DeliveryAttemptOutcome.FAILED,
                worker_id=worker_id,
                lease_generation=job.lease_generation,
                error_code="media_delivery_failed",
            )
            return ExportMediaOutcome.FAILED
        except NetworkError:
            await self.deliveries.finish_attempt(
                attempt.id,
                job.owner_telegram_user_id,
                DeliveryAttemptOutcome.DELIVERY_UNKNOWN,
                worker_id=worker_id,
                lease_generation=job.lease_generation,
                error_code="media_delivery_ambiguous",
            )
            return ExportMediaOutcome.DELIVERY_UNKNOWN
        except TelegramError:
            await self.deliveries.finish_attempt(
                attempt.id,
                job.owner_telegram_user_id,
                DeliveryAttemptOutcome.FAILED,
                worker_id=worker_id,
                lease_generation=job.lease_generation,
                error_code="media_delivery_failed",
            )
            return ExportMediaOutcome.FAILED

        chat = getattr(message, "chat", None)
        chat_id = getattr(chat, "id", None)
        message_id = getattr(message, "message_id", None)
        document = getattr(message, "document", None)
        file_id = getattr(document, "file_id", None)
        if not isinstance(chat_id, int) or not isinstance(message_id, int):
            await self.deliveries.finish_attempt(
                attempt.id,
                job.owner_telegram_user_id,
                DeliveryAttemptOutcome.DELIVERY_UNKNOWN,
                worker_id=worker_id,
                lease_generation=job.lease_generation,
                error_code="media_receipt_incomplete",
            )
            return ExportMediaOutcome.DELIVERY_UNKNOWN
        confirmed = await self.deliveries.finish_attempt(
            attempt.id,
            job.owner_telegram_user_id,
            DeliveryAttemptOutcome.SUCCEEDED,
            worker_id=worker_id,
            lease_generation=job.lease_generation,
            telegram_chat_id=chat_id,
            telegram_message_id=message_id,
            telegram_file_id=file_id,
        )
        return (
            ExportMediaOutcome.SENT
            if confirmed is not None
            else ExportMediaOutcome.DELIVERY_UNKNOWN
        )

    async def _finalize(
        self,
        job: ExportJob,
        worker_id: str,
        attempt,
        media_outcome: ExportMediaOutcome = ExportMediaOutcome.OMITTED,
    ) -> None:
        if not job.staging_key:
            raise PrimaryDeliveryError("Confirmed export has no staging generation to clean up")
        if (
            attempt.telegram_chat_id is None
            or attempt.telegram_message_id is None
            or not attempt.finished_at
        ):
            raise PrimaryDeliveryUnknown("Confirmed attempt is missing its Telegram receipt")
        delivered_at = datetime.fromisoformat(attempt.finished_at)
        expires_at = delivered_at + self.availability
        # Persist deletion intent before READY; repeated finalization is idempotent.
        task = await self.cleanup.create_telegram_message_task(
            job.id,
            job.owner_telegram_user_id,
            attempt.telegram_chat_id,
            attempt.telegram_message_id,
            next_attempt_at=expires_at.isoformat(),
            deadline_at=(delivered_at + timedelta(hours=48)).isoformat(),
        )
        if task is None:
            raise PrimaryDeliveryError("Could not schedule Telegram document expiry")
        attempts = await self.deliveries.list_attempts(job.id, job.owner_telegram_user_id)
        media_receipt = next(
            (
                item
                for item in reversed(attempts or ())
                if item.document_kind is DeliveryDocumentKind.MEDIA
                and item.outcome is DeliveryAttemptOutcome.SUCCEEDED
            ),
            None,
        )
        if (
            media_receipt is not None
            and media_receipt.telegram_chat_id is not None
            and media_receipt.telegram_message_id is not None
        ):
            media_delivered_at = datetime.fromisoformat(
                media_receipt.finished_at or attempt.finished_at
            )
            media_task = await self.cleanup.create_telegram_message_task(
                job.id,
                job.owner_telegram_user_id,
                media_receipt.telegram_chat_id,
                media_receipt.telegram_message_id,
                next_attempt_at=(media_delivered_at + self.availability).isoformat(),
                deadline_at=(media_delivered_at + timedelta(hours=48)).isoformat(),
            )
            if media_task is None:
                raise PrimaryDeliveryError("Could not schedule media document expiry")
        # Also persist staging cleanup before making the job READY. The cleanup
        # executor can safely treat an already-removed generation as complete.
        staging_task = await self.cleanup.create_staging_task(
            job.id,
            job.owner_telegram_user_id,
            job.staging_key,
        )
        if staging_task is None:
            raise PrimaryDeliveryError("Could not schedule private staging cleanup")
        ready = await self.jobs.transition_claimed_job(
            job.id,
            worker_id,
            job.lease_generation,
            [ExportJobState.PACKAGING],
            ExportJobState.READY,
            updates={"expires_at": expires_at.isoformat(), "media_outcome": media_outcome.value},
        )
        if ready is None:
            current = await self.jobs.get_job(
                job.id, owner_telegram_user_id=job.owner_telegram_user_id
            )
            if current is None or current.state is not ExportJobState.READY:
                raise PrimaryDeliveryError("Confirmed Telegram delivery could not be finalized")
        try:
            self.staging.delete_generation(job.staging_key)
        except StagingError, OSError:  # Cleanup task is durable; the next phase retries it.
            self.logger.warning(
                "Could not immediately remove private staging for export %s", job.id
            )

    async def _discard_staging(self, job: ExportJob) -> None:
        """Remove sensitive staged bytes once delivery is ambiguous or terminal."""
        if not job.staging_key:
            return
        task = await self.cleanup.create_staging_task(
            job.id, job.owner_telegram_user_id, job.staging_key
        )
        if task is None:
            raise PrimaryDeliveryError("Could not persist private staging cleanup")
        try:
            self.staging.delete_generation(job.staging_key)
        except StagingError, OSError:
            self.logger.warning(
                "Could not immediately remove private staging for export %s", job.id
            )

    async def _fail(self, job: ExportJob, worker_id: str, error_code: str) -> None:
        failed = await self.jobs.transition_claimed_job(
            job.id,
            worker_id,
            job.lease_generation,
            [ExportJobState.PACKAGING],
            ExportJobState.FAILED,
            updates={"last_error_code": error_code},
        )
        if failed is None:
            raise PrimaryDeliveryError("Could not persist primary delivery failure")
        if job.staging_key:
            await self.cleanup.create_staging_task(
                job.id, job.owner_telegram_user_id, job.staging_key
            )
