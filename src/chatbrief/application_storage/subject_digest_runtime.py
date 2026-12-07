"""Independent background runtime for scheduled subject digests."""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import suppress

from telegram import Bot as TelegramApiBot

from chatbrief.config.models import Config
from chatbrief.summarizer import Summarizer
from chatbrief.utils import split_message

from .subject_digest_processor import SubjectDigestProcessor
from .subject_digests import DueSubjectDigest, SubjectDigestRepository


class _TelegramSubjectSender:
    """Send subject digests directly to the owning Telegram user."""

    def __init__(self, bot: TelegramApiBot) -> None:
        self.bot = bot

    async def send_digest(self, digest: str, user_id: int | None = None) -> bool:
        if user_id is None:
            raise ValueError("A Telegram user ID is required for subject digest delivery")
        for part in split_message(digest, max_length=4000):
            await self.bot.send_message(
                chat_id=user_id,
                text=part,
                disable_web_page_preview=False,
            )
        return True


class SubjectDigestRuntime:
    """Poll due groups, maintain worker leases, and process immutable windows."""

    def __init__(
        self,
        repository: SubjectDigestRepository,
        processor: SubjectDigestProcessor,
        logger: logging.Logger,
        *,
        worker_id: str | None = None,
        poll_interval_seconds: float = 2.0,
        lease_seconds: int = 120,
    ) -> None:
        if not 0.1 <= poll_interval_seconds <= 60:
            raise ValueError("poll_interval_seconds must be between 0.1 and 60")
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds must be between 5 and 3600")
        self.repository = repository
        self.processor = processor
        self.logger = logger
        self.worker_id = worker_id or str(uuid.uuid4())
        self.poll_interval_seconds = poll_interval_seconds
        self.lease_seconds = lease_seconds
        self._stop = asyncio.Event()
        self._running = False

    @classmethod
    def for_telegram(
        cls,
        database,
        bot: TelegramApiBot,
        config: Config,
        logger: logging.Logger,
    ) -> "SubjectDigestRuntime":
        repository = SubjectDigestRepository(database)
        processor = SubjectDigestProcessor(
            repository,
            _TelegramSubjectSender(bot),
            logger,
            summarizer=Summarizer(config, logger),
        )
        return cls(repository, processor, logger)

    @property
    def is_running(self) -> bool:
        return self._running

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        if self._running:
            raise RuntimeError("Subject digest runtime is already running")
        self._running = True
        self._stop.clear()
        try:
            while not self._stop.is_set():
                try:
                    due = await self.repository.claim_due(
                        worker_id=self.worker_id,
                        lease_seconds=self.lease_seconds,
                        # Claim one at a time: later runs must not sit idle while
                        # their leases expire behind a slow AI/Telegram operation.
                        limit=1,
                    )
                    for item in due:
                        if self._stop.is_set():
                            break
                        await self._process_with_heartbeat(item)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    self.logger.exception("Subject digest polling pass failed; it will retry")
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=self.poll_interval_seconds)
                except TimeoutError:
                    pass
        finally:
            self._running = False

    async def _process_with_heartbeat(self, due: DueSubjectDigest) -> None:
        finished = asyncio.Event()
        lost_lease = asyncio.Event()

        async def heartbeat() -> None:
            interval = max(1.0, self.lease_seconds / 3)
            while not finished.is_set():
                try:
                    await asyncio.wait_for(finished.wait(), timeout=interval)
                    return
                except TimeoutError:
                    pass
                if not await self.repository.renew_lease(
                    due.run.id, self.worker_id, lease_seconds=self.lease_seconds
                ):
                    lost_lease.set()
                    return

        heartbeat_task = asyncio.create_task(heartbeat(), name=f"subject-digest-lease-{due.run.id}")
        process_task = asyncio.create_task(
            self.processor.process(due), name=f"subject-digest-process-{due.run.id}"
        )
        try:
            done, _pending = await asyncio.wait(
                {heartbeat_task, process_task}, return_when=asyncio.FIRST_COMPLETED
            )
            if heartbeat_task in done and lost_lease.is_set() and not process_task.done():
                process_task.cancel()
            await process_task
        finally:
            finished.set()
            if not heartbeat_task.done():
                heartbeat_task.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat_task
