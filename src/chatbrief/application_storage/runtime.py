"""Production composition and lifecycle for asynchronous export processing."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from telegram import Bot as TelegramApiBot

from .cleanup import ExportCleanupExecutor
from .collecting import (
    CollectingPhaseHandler,
    QueuedToCollectingHandler,
    calculate_retention_start_at,
)
from .delivery import ExportCleanupRepository, ExportDeliveryRepository
from .delivery_handler import PrimaryDocumentDeliveryHandler
from .digest_scheduling import DigestScheduleRepository
from .exports import ActiveExportExistsError, ExportJobState, ExportRepository
from .media import MediaRetentionExecutor, PrivateMediaStorage
from .migrations import ApplicationDatabase
from .packaging import ExportPackageBuilder
from .snapshot import ExportSnapshotRepository
from .source_management import SourceManagementRepository
from .staging import PrivateExportStaging
from .worker import ExportWorker


class ExportRuntime:
    """Run export phases, cleanup retries, and expiry maintenance together.

    Exactly one runtime instance should be active for an application database.
    Export job claims are lease-fenced; the cleanup executor also serializes
    calls within this runtime instance. Telegram deletion and staging removal
    remain safe to repeat after process interruption.
    """

    def __init__(
        self,
        database: ApplicationDatabase,
        staging_root: str,
        bot: TelegramApiBot,
        logger: logging.Logger,
        *,
        max_concurrency: int = 1,
        worker_poll_interval_seconds: float = 1.0,
        maintenance_interval_seconds: float = 15.0,
        media_retention: MediaRetentionExecutor | None = None,
        media_retention_days: int = 14,
        media_storage: PrivateMediaStorage | None = None,
        max_media_archive_bytes: int = 50_000_000,
    ) -> None:
        if (
            isinstance(maintenance_interval_seconds, bool)
            or not isinstance(maintenance_interval_seconds, (int, float))
            or not 0.1 <= maintenance_interval_seconds <= 300
        ):
            raise ValueError("maintenance_interval_seconds must be between 0.1 and 300")
        self.logger = logger
        self.jobs = ExportRepository(database)
        self.digest_schedules = DigestScheduleRepository(database)
        self.source_management = SourceManagementRepository(database)
        self.deliveries = ExportDeliveryRepository(database)
        self.cleanup_repository = ExportCleanupRepository(database)
        self.snapshots = ExportSnapshotRepository(database)
        self.staging = PrivateExportStaging(staging_root)
        self.media_storage = media_storage
        self.cleanup = ExportCleanupExecutor(
            self.cleanup_repository,
            self.staging,
            bot,
            logger,
        )
        self.delivery_handler = PrimaryDocumentDeliveryHandler(
            bot,
            self.jobs,
            self.deliveries,
            self.cleanup_repository,
            ExportPackageBuilder(self.staging),
            self.staging,
            logger,
        )
        self.worker = ExportWorker(
            self.jobs,
            {
                ExportJobState.QUEUED: QueuedToCollectingHandler(self.jobs),
                ExportJobState.COLLECTING: CollectingPhaseHandler(
                    self.snapshots,
                    self.jobs,
                    self.staging,
                    media_storage=self.media_storage,
                    max_media_archive_bytes=max_media_archive_bytes,
                    digest_schedules=self.digest_schedules,
                ),
                ExportJobState.PACKAGING: self.delivery_handler,
            },
            logger,
            max_concurrency=max_concurrency,
            poll_interval_seconds=worker_poll_interval_seconds,
        )
        if isinstance(media_retention_days, bool) or not 1 <= media_retention_days <= 3650:
            raise ValueError("media_retention_days must be between 1 and 3650")
        self.media_retention = media_retention
        self.media_retention_days = media_retention_days
        self.maintenance_interval_seconds = float(maintenance_interval_seconds)
        self._stop_event = asyncio.Event()
        self._running = False

    @property
    def is_running(self) -> bool:
        """Whether the combined background runtime is active."""
        return self._running

    def stop(self) -> None:
        """Stop claiming jobs and end periodic maintenance after the current pass."""
        self._stop_event.set()
        self.worker.stop()

    async def run(self) -> None:
        """Run the export worker and periodic cleanup/expiry maintenance."""
        if self._running:
            raise RuntimeError("Export runtime is already running")
        self._running = True
        self._stop_event.clear()
        try:
            async with asyncio.TaskGroup() as group:
                group.create_task(self.worker.run(), name="chatbrief-export-worker")
                group.create_task(self._maintenance_loop(), name="chatbrief-export-maintenance")
                await self._stop_event.wait()
                self.worker.stop()
        finally:
            self._stop_event.set()
            self.worker.stop()
            self._running = False

    async def run_digest_schedules_once(self, *, now: datetime | None = None) -> int:
        """Queue due per-user archive exports; unfinished claims survive restarts."""
        current = now or datetime.now(timezone.utc)
        await self.digest_schedules.claim_due(now=current)
        pending = await self.digest_schedules.list_claimed_runs()
        queued = 0
        for occurrence in pending:
            user_id = occurrence.schedule.telegram_user_id
            try:
                subscriptions = await self.source_management.list_user_subscriptions(user_id)
                if not subscriptions:
                    await self.digest_schedules.finish_run(occurrence.run_id, "skipped_no_sources")
                    continue
                cutoff = current
                cutoff_text = cutoff.isoformat()
                retention_start = calculate_retention_start_at(
                    cutoff_text, self.media_retention_days
                )
                await self.jobs.create_scheduled_job(
                    occurrence.run_id,
                    user_id,
                    cutoff_text,
                    retention_start_at=retention_start,
                )
                queued += 1
            except ActiveExportExistsError:
                await self.digest_schedules.finish_run(occurrence.run_id, "skipped_busy")
                continue
            except Exception:  # pylint: disable=broad-exception-caught
                self.logger.exception(
                    "Could not queue scheduled digest for Telegram user %s", user_id
                )
        return queued

    async def _maintenance_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                scheduled = await self.run_digest_schedules_once()
                cleaned = await self.cleanup.run_once()
                expired = await self.jobs.purge_expired_ready_jobs()
                media_expired = 0
                if self.media_retention is not None:
                    cutoff = (
                        datetime.now(timezone.utc) - timedelta(days=self.media_retention_days)
                    ).isoformat()
                    media_expired = await self.media_retention.run_once(cutoff)
                if scheduled or cleaned or expired or media_expired:
                    self.logger.info(
                        "Maintenance queued %d scheduled exports, processed %d cleanup tasks, "
                        "purged %d exports and %d media files",
                        scheduled,
                        cleaned,
                        expired,
                        media_expired,
                    )
            except asyncio.CancelledError:
                raise
            except Exception:  # pylint: disable=broad-exception-caught
                self.logger.exception("Export maintenance pass failed; it will retry")

            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self.maintenance_interval_seconds,
                )
            except TimeoutError:
                pass
