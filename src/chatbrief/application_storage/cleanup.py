"""Execute durable Telegram and private-staging cleanup tasks."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Protocol

from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TelegramError

from .delivery import (
    CleanupTaskState,
    CleanupTaskType,
    ExportCleanupRepository,
    ExportCleanupTask,
)
from .staging import PrivateExportStaging


class _DeletionNotConfirmed(RuntimeError):
    """Telegram returned false rather than confirming message deletion."""


class TelegramMessageDeletionBot(Protocol):
    """Minimal Telegram Bot API surface used by cleanup."""

    async def delete_message(self, *, chat_id: int, message_id: int) -> bool:
        """Delete a previously delivered message."""
        ...


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _retry_after_seconds(error: RetryAfter) -> int:
    delay = error.retry_after
    if isinstance(delay, timedelta):
        return max(1, int(delay.total_seconds() + 0.999))
    return max(1, int(float(delay) + 0.999))


def _is_already_deleted(error: BadRequest) -> bool:
    message = str(error).casefold()
    return any(
        marker in message
        for marker in (
            "message to delete not found",
            "message_id_invalid",
            "message identifier is not specified",
        )
    )


class ExportCleanupExecutor:
    """Run due cleanup tasks sequentially with durable retries and idempotency.

    A single executor instance should be registered with the application worker.
    Telegram deletion is safe to retry; staging deletion is idempotent and only
    accepts opaque keys validated by :class:`PrivateExportStaging`.
    """

    def __init__(
        self,
        repository: ExportCleanupRepository,
        staging: PrivateExportStaging,
        bot: TelegramMessageDeletionBot,
        logger: logging.Logger,
        *,
        retry_base_seconds: int = 60,
        retry_max_seconds: int = 3600,
    ) -> None:
        if (
            isinstance(retry_base_seconds, bool)
            or not isinstance(retry_base_seconds, int)
            or retry_base_seconds < 1
        ):
            raise ValueError("retry_base_seconds must be a positive integer")
        if (
            isinstance(retry_max_seconds, bool)
            or not isinstance(retry_max_seconds, int)
            or retry_max_seconds < retry_base_seconds
        ):
            raise ValueError("retry_max_seconds must be at least retry_base_seconds")
        self.repository = repository
        self.staging = staging
        self.bot = bot
        self.logger = logger
        self.retry_base_seconds = retry_base_seconds
        self.retry_max_seconds = retry_max_seconds
        self._run_lock = asyncio.Lock()

    async def run_once(
        self,
        *,
        now: datetime | None = None,
        limit: int = 100,
    ) -> int:
        """Execute due tasks and return the number attempted or finalized."""
        timestamp = now or _utc_now()
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        normalized = timestamp.astimezone(timezone.utc)
        async with self._run_lock:
            tasks = await self.repository.list_due_tasks(normalized.isoformat(), limit=limit)
            processed = 0
            for task in tasks:
                await self._execute(task, normalized)
                processed += 1
            return processed

    async def _execute(self, task: ExportCleanupTask, now: datetime) -> None:
        if task.state is not CleanupTaskState.PENDING:
            return
        deadline = datetime.fromisoformat(task.deadline_at) if task.deadline_at else None
        if deadline is not None and deadline <= now:
            await self._record(task, CleanupTaskState.ABANDONED, now, "cleanup_deadline_expired")
            self.logger.warning("Cleanup task %s passed its execution deadline", task.id)
            return
        try:
            await self._perform(task)
        except Exception as error:  # pylint: disable=broad-exception-caught
            await self._handle_error(task, now, error)
            return
        await self._record(task, CleanupTaskState.SUCCEEDED, now)

    async def _perform(self, task: ExportCleanupTask) -> None:
        if task.task_type is CleanupTaskType.STAGING_DELETE:
            if not task.staging_key:
                raise ValueError("Staging cleanup task has no staging key")
            self.staging.delete_generation(task.staging_key)
            return
        if task.task_type is not CleanupTaskType.TELEGRAM_MESSAGE_DELETE:
            raise ValueError(f"Unsupported cleanup task type: {task.task_type}")
        if task.telegram_chat_id is None or task.telegram_message_id is None:
            raise ValueError("Telegram cleanup task has incomplete message identifiers")
        deleted = await self.bot.delete_message(
            chat_id=task.telegram_chat_id,
            message_id=task.telegram_message_id,
        )
        if deleted is False:
            raise _DeletionNotConfirmed

    async def _handle_error(self, task: ExportCleanupTask, now: datetime, error: Exception) -> None:
        if isinstance(error, BadRequest):
            if _is_already_deleted(error):
                await self._record(task, CleanupTaskState.SUCCEEDED, now)
                return
            await self._record(task, CleanupTaskState.ABANDONED, now, "telegram_delete_rejected")
            self.logger.warning("Telegram rejected cleanup task %s: %s", task.id, error)
            return
        if isinstance(error, Forbidden):
            await self._record(task, CleanupTaskState.ABANDONED, now, "telegram_delete_forbidden")
            self.logger.warning("Telegram denied cleanup task %s: %s", task.id, error)
            return
        if isinstance(error, RetryAfter):
            delay = max(self._backoff(task.attempt_count), _retry_after_seconds(error))
            await self._retry(task, now, delay, "telegram_rate_limited")
            return
        if isinstance(error, (NetworkError, OSError)):
            await self._retry(
                task, now, self._backoff(task.attempt_count), "cleanup_transient_error"
            )
            self.logger.warning("Cleanup task %s will be retried: %s", task.id, error)
            return
        if isinstance(error, TelegramError):
            await self._record(
                task, CleanupTaskState.ABANDONED, now, "telegram_cleanup_unclassified"
            )
            self.logger.warning(
                "Unclassified Telegram cleanup failure for task %s: %s", task.id, error
            )
            return
        if isinstance(error, _DeletionNotConfirmed):
            await self._record(
                task, CleanupTaskState.ABANDONED, now, "telegram_delete_not_confirmed"
            )
            return
        await self._record(task, CleanupTaskState.ABANDONED, now, "cleanup_unclassified_error")
        self.logger.exception("Unclassified cleanup failure for task %s: %s", task.id, error)

    def _backoff(self, attempt_count: int) -> int:
        return min(self.retry_max_seconds, self.retry_base_seconds * (2 ** min(attempt_count, 16)))

    async def _retry(self, task: ExportCleanupTask, now: datetime, delay: int, code: str) -> None:
        retry_at = now + timedelta(seconds=delay)
        # Do not schedule beyond a Telegram deletion deadline; the next due pass
        # will mark the task abandoned without making a futile API call.
        await self._record(
            task,
            CleanupTaskState.PENDING,
            now,
            code,
            next_attempt_at=retry_at.isoformat(),
        )

    async def _record(
        self,
        task: ExportCleanupTask,
        state: CleanupTaskState,
        now: datetime,
        error_code: str | None = None,
        *,
        next_attempt_at: str | None = None,
    ) -> None:
        updated = await self.repository.record_attempt(
            task.id,
            state,
            next_attempt_at=next_attempt_at,
            error_code=error_code,
            updated_at=now.isoformat(),
        )
        if updated is None:
            self.logger.debug("Cleanup task %s was already completed by another executor", task.id)
