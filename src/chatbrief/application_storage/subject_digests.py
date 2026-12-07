"""Per-user subject groups and durable batch-digest schedule windows."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import AsyncIterator

import aiosqlite

from .archive import _timestamp
from .archive_content import ArchiveMessage, _message
from .migrations import ApplicationDatabase


@dataclass(frozen=True, slots=True)
class SubjectDigestGroup:
    id: str
    telegram_user_id: int
    name: str
    delivery_mode: str
    enabled: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class SubjectDigestRun:
    id: str
    group_id: str
    window_start_at: str
    window_end_at: str
    state: str
    attempt_count: int
    output_message_count: int
    created_at: str
    updated_at: str
    delivered_at: str | None
    last_error_code: str | None
    lease_owner: str | None
    lease_expires_at: str | None
    next_attempt_at: str | None
    delivery_started_at: str | None


@dataclass(frozen=True, slots=True)
class DueSubjectDigest:
    group: SubjectDigestGroup
    run: SubjectDigestRun
    lease_owner: str


def _group(row: aiosqlite.Row) -> SubjectDigestGroup:
    return SubjectDigestGroup(
        row["id"],
        row["telegram_user_id"],
        row["name"],
        row["delivery_mode"],
        bool(row["enabled"]),
        row["created_at"],
        row["updated_at"],
    )


def _run(row: aiosqlite.Row) -> SubjectDigestRun:
    return SubjectDigestRun(
        row["id"],
        row["group_id"],
        row["window_start_at"],
        row["window_end_at"],
        row["state"],
        row["attempt_count"],
        row["output_message_count"],
        row["created_at"],
        row["updated_at"],
        row["delivered_at"],
        row["last_error_code"],
        row["lease_owner"],
        row["lease_expires_at"],
        row["next_attempt_at"],
        row["delivery_started_at"],
    )


class SubjectDigestRepository:
    """Persist independent subject groups, source membership, schedules, and run windows."""

    def __init__(self, database: ApplicationDatabase) -> None:
        self._database = database

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[aiosqlite.Connection]:
        connection = await self._database.connect()
        connection.row_factory = aiosqlite.Row
        try:
            yield connection
        finally:
            await connection.close()

    @staticmethod
    def _user_id(user_id: int) -> None:
        if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
            raise ValueError("Telegram user ID must be a positive integer")

    async def create_group(
        self, user_id: int, name: str, delivery_mode: str = "ai", *, now: str | None = None
    ) -> SubjectDigestGroup:
        self._user_id(user_id)
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
            raise ValueError("group name must contain 1-80 non-whitespace characters")
        if delivery_mode not in {"ai", "regular"}:
            raise ValueError("delivery_mode must be 'ai' or 'regular'")
        timestamp = _timestamp(now, "now")
        identifier = str(uuid.uuid4())
        async with self._connection() as connection:
            await connection.execute(
                "INSERT INTO subject_digest_groups "
                "(id, telegram_user_id, name, delivery_mode, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (identifier, user_id, name.strip(), delivery_mode, timestamp, timestamp),
            )
            async with connection.execute(
                "SELECT * FROM subject_digest_groups WHERE id = ?", (identifier,)
            ) as cursor:
                row = await cursor.fetchone()
            await connection.commit()
        if row is None:
            raise RuntimeError("Subject digest group was not persisted")
        return _group(row)

    async def list_groups(self, user_id: int) -> tuple[SubjectDigestGroup, ...]:
        self._user_id(user_id)
        async with self._connection() as connection:
            async with connection.execute(
                "SELECT * FROM subject_digest_groups WHERE telegram_user_id = ? "
                "ORDER BY name COLLATE NOCASE, id",
                (user_id,),
            ) as cursor:
                rows = await cursor.fetchall()
        return tuple(_group(row) for row in rows)

    async def list_group_sources(self, user_id: int, group_id: str) -> tuple[tuple[str, str], ...]:
        """List source IDs and display names for a group owned by the user."""
        self._user_id(user_id)
        async with self._connection() as connection:
            async with connection.execute(
                """SELECT src.id, src.display_name FROM subject_digest_group_sources AS gs
                JOIN subject_digest_groups AS g ON g.id = gs.group_id
                JOIN sources AS src ON src.id = gs.source_id
                WHERE g.id = ? AND g.telegram_user_id = ? ORDER BY src.display_name COLLATE NOCASE""",
                (group_id, user_id),
            ) as cursor:
                rows = await cursor.fetchall()
        return tuple((row["id"], row["display_name"]) for row in rows)

    async def get_schedule(self, user_id: int, group_id: str) -> dict[str, object] | None:
        """Return schedule metadata only when the group belongs to the user."""
        self._user_id(user_id)
        async with self._connection() as connection:
            async with connection.execute(
                """SELECT s.* FROM subject_digest_schedules AS s
                JOIN subject_digest_groups AS g ON g.id = s.group_id
                WHERE s.group_id = ? AND g.telegram_user_id = ?""",
                (group_id, user_id),
            ) as cursor:
                row = await cursor.fetchone()
        if row is None:
            return None
        return {
            "interval_minutes": row["interval_minutes"],
            "window_start_at": row["window_start_at"],
            "next_run_at": row["next_run_at"],
            "enabled": bool(row["enabled"]),
        }

    async def list_recent_runs(
        self, user_id: int, group_id: str, *, limit: int = 5
    ) -> tuple[SubjectDigestRun, ...]:
        """Return recent run outcomes for a group owned by the user."""
        self._user_id(user_id)
        if not 1 <= limit <= 20:
            raise ValueError("limit must be between 1 and 20")
        async with self._connection() as connection:
            async with connection.execute(
                """SELECT r.* FROM subject_digest_runs AS r
                JOIN subject_digest_groups AS g ON g.id = r.group_id
                WHERE r.group_id = ? AND g.telegram_user_id = ?
                ORDER BY r.window_end_at DESC LIMIT ?""",
                (group_id, user_id, limit),
            ) as cursor:
                rows = await cursor.fetchall()
        return tuple(_run(row) for row in rows)

    async def delete_group(self, user_id: int, group_id: str) -> bool:
        """Delete an owned group and its schedule, source links, and run metadata."""
        self._user_id(user_id)
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                async with connection.execute(
                    """SELECT 1 FROM subject_digest_runs AS r
                    JOIN subject_digest_groups AS g ON g.id = r.group_id
                    WHERE r.group_id = ? AND g.telegram_user_id = ? AND r.state = 'claimed'""",
                    (group_id, user_id),
                ) as cursor:
                    if await cursor.fetchone() is not None:
                        raise RuntimeError(
                            "A digest run is currently processing; try again after it finishes"
                        )
                cursor = await connection.execute(
                    "DELETE FROM subject_digest_groups WHERE id = ? AND telegram_user_id = ?",
                    (group_id, user_id),
                )
                await connection.commit()
            except Exception:
                await connection.rollback()
                raise
        return cursor.rowcount == 1

    async def set_delivery_mode(
        self, user_id: int, group_id: str, delivery_mode: str, *, now: str | None = None
    ) -> SubjectDigestGroup:
        self._user_id(user_id)
        if delivery_mode not in {"ai", "regular"}:
            raise ValueError("delivery_mode must be 'ai' or 'regular'")
        timestamp = _timestamp(now, "now")
        async with self._connection() as connection:
            cursor = await connection.execute(
                "UPDATE subject_digest_groups SET delivery_mode = ?, updated_at = ? "
                "WHERE id = ? AND telegram_user_id = ?",
                (delivery_mode, timestamp, group_id, user_id),
            )
            if cursor.rowcount != 1:
                raise LookupError("Subject digest group not found for this user")
            async with connection.execute(
                "SELECT * FROM subject_digest_groups WHERE id = ?", (group_id,)
            ) as cursor:
                row = await cursor.fetchone()
            await connection.commit()
        if row is None:
            raise RuntimeError("Subject digest group disappeared after update")
        return _group(row)

    async def add_source(
        self, user_id: int, group_id: str, source_id: str, *, now: str | None = None
    ) -> None:
        self._user_id(user_id)
        timestamp = _timestamp(now, "now")
        async with self._connection() as connection:
            async with connection.execute(
                "SELECT 1 FROM subject_digest_groups WHERE id = ? AND telegram_user_id = ?",
                (group_id, user_id),
            ) as cursor:
                if await cursor.fetchone() is None:
                    raise LookupError("Subject digest group not found for this user")
            async with connection.execute(
                """SELECT 1 FROM subscriptions AS sub JOIN sources AS src ON src.id = sub.source_id
                WHERE sub.telegram_user_id = ? AND sub.source_id = ? AND sub.state = 'active'
                  AND src.visibility IN ('public', 'private')
                  AND (src.visibility = 'public' OR EXISTS (
                    SELECT 1 FROM source_authorizations AS auth
                    WHERE auth.source_id = src.id AND auth.telegram_user_id = sub.telegram_user_id
                      AND auth.state = 'active'))""",
                (user_id, source_id),
            ) as cursor:
                if await cursor.fetchone() is None:
                    raise PermissionError("An active authorized subscription is required")
            await connection.execute(
                "INSERT INTO subject_digest_group_sources(group_id, source_id, created_at) "
                "VALUES (?, ?, ?) ON CONFLICT(group_id, source_id) DO NOTHING",
                (group_id, source_id, timestamp),
            )
            await connection.commit()

    async def remove_source(self, user_id: int, group_id: str, source_id: str) -> bool:
        self._user_id(user_id)
        async with self._connection() as connection:
            cursor = await connection.execute(
                """DELETE FROM subject_digest_group_sources WHERE group_id = ? AND source_id = ?
                AND EXISTS (SELECT 1 FROM subject_digest_groups WHERE id = ? AND telegram_user_id = ?)""",
                (group_id, source_id, group_id, user_id),
            )
            await connection.commit()
        return cursor.rowcount == 1

    async def configure_schedule(
        self,
        user_id: int,
        group_id: str,
        interval_minutes: int,
        *,
        starts_at: datetime | None = None,
    ) -> None:
        self._user_id(user_id)
        if (
            isinstance(interval_minutes, bool)
            or not isinstance(interval_minutes, int)
            or interval_minutes < 15
        ):
            raise ValueError("interval_minutes must be an integer of at least 15")
        current = starts_at or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("starts_at must be timezone-aware")
        current = current.astimezone(timezone.utc)
        start = current.isoformat()
        next_run = (current + timedelta(minutes=interval_minutes)).isoformat()
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                async with connection.execute(
                    "SELECT 1 FROM subject_digest_groups WHERE id = ? AND telegram_user_id = ?",
                    (group_id, user_id),
                ) as cursor:
                    if await cursor.fetchone() is None:
                        raise LookupError("Subject digest group not found for this user")
                await connection.execute(
                    """INSERT INTO subject_digest_schedules
                    (group_id, interval_minutes, window_start_at, next_run_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(group_id) DO UPDATE SET interval_minutes = excluded.interval_minutes,
                    window_start_at = excluded.window_start_at, next_run_at = excluded.next_run_at,
                    enabled = 1, updated_at = excluded.updated_at""",
                    (group_id, interval_minutes, start, next_run, start),
                )
                await connection.commit()
            except Exception:
                await connection.rollback()
                raise

    async def disable_schedule(self, user_id: int, group_id: str) -> bool:
        self._user_id(user_id)
        async with self._connection() as connection:
            cursor = await connection.execute(
                """UPDATE subject_digest_schedules SET enabled = 0, updated_at = ?
                WHERE group_id = ? AND EXISTS (
                    SELECT 1 FROM subject_digest_groups WHERE id = ? AND telegram_user_id = ?)""",
                (datetime.now(timezone.utc).isoformat(), group_id, group_id, user_id),
            )
            await connection.commit()
        return cursor.rowcount == 1

    async def claim_due(
        self,
        *,
        worker_id: str,
        lease_seconds: int = 120,
        now: datetime | None = None,
        limit: int = 100,
    ) -> tuple[DueSubjectDigest, ...]:
        """Claim due windows, retry safe failures, and recover expired leases."""
        if not isinstance(worker_id, str) or not worker_id.strip() or len(worker_id) > 128:
            raise ValueError("worker_id must be a non-empty identifier of at most 128 characters")
        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, int)
            or not 5 <= lease_seconds <= 3600
        ):
            raise ValueError("lease_seconds must be between 5 and 3600")
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        current = current.astimezone(timezone.utc)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        timestamp = current.isoformat()
        lease_expiry = (current + timedelta(seconds=lease_seconds)).isoformat()
        claimed: list[DueSubjectDigest] = []
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                # A lease that expired after delivery began is ambiguous and must never
                # be replayed. A pre-delivery claim is safe to retry.
                await connection.execute(
                    """UPDATE subject_digest_runs SET state = 'delivery_unknown',
                    lease_owner = NULL, lease_expires_at = NULL, updated_at = ?,
                    last_error_code = 'worker_lost_during_delivery'
                    WHERE state = 'claimed' AND lease_expires_at <= ?
                      AND delivery_started_at IS NOT NULL""",
                    (timestamp, timestamp),
                )
                await connection.execute(
                    """UPDATE subject_digest_runs SET state = 'failed',
                    lease_owner = NULL, lease_expires_at = NULL, updated_at = ?,
                    next_attempt_at = ?, last_error_code = 'worker_lease_expired'
                    WHERE state = 'claimed' AND lease_expires_at <= ?
                      AND delivery_started_at IS NULL AND attempt_count < 3""",
                    (timestamp, timestamp, timestamp),
                )
                # Exhausted pre-delivery claims become terminal failures.
                await connection.execute(
                    """UPDATE subject_digest_runs SET state = 'failed',
                    lease_owner = NULL, lease_expires_at = NULL, updated_at = ?,
                    last_error_code = 'worker_lease_expired_attempts_exhausted'
                    WHERE state = 'claimed' AND lease_expires_at <= ?
                      AND delivery_started_at IS NULL AND attempt_count >= 3""",
                    (timestamp, timestamp),
                )

                async with connection.execute(
                    """SELECT r.id FROM subject_digest_runs AS r
                    JOIN subject_digest_groups AS g ON g.id = r.group_id
                    WHERE r.state = 'failed' AND r.next_attempt_at <= ?
                      AND r.attempt_count < 3 AND g.enabled = 1
                    ORDER BY r.next_attempt_at, r.created_at LIMIT ?""",
                    (timestamp, limit),
                ) as cursor:
                    retry_ids = [row["id"] for row in await cursor.fetchall()]
                for run_id in retry_ids:
                    cursor = await connection.execute(
                        """UPDATE subject_digest_runs SET state = 'claimed', attempt_count = attempt_count + 1,
                        lease_owner = ?, lease_expires_at = ?, updated_at = ?, next_attempt_at = NULL
                        WHERE id = ? AND state = 'failed' AND attempt_count < 3""",
                        (worker_id, lease_expiry, timestamp, run_id),
                    )
                    if cursor.rowcount == 1:
                        claimed.append(await self._load_due(connection, run_id, worker_id))

                remaining = limit - len(claimed)
                if remaining > 0:
                    async with connection.execute(
                        """SELECT s.group_id, s.window_start_at, s.next_run_at, s.interval_minutes
                        FROM subject_digest_schedules AS s
                        JOIN subject_digest_groups AS g ON g.id = s.group_id
                        WHERE s.enabled = 1 AND g.enabled = 1 AND s.next_run_at <= ?
                        ORDER BY s.next_run_at, s.group_id LIMIT ?""",
                        (timestamp, remaining),
                    ) as cursor:
                        rows = await cursor.fetchall()
                    for row in rows:
                        start = datetime.fromisoformat(row["window_start_at"]).astimezone(
                            timezone.utc
                        )
                        end = datetime.fromisoformat(row["next_run_at"]).astimezone(timezone.utc)
                        run_id = str(uuid.uuid4())
                        await connection.execute(
                            """INSERT INTO subject_digest_runs
                            (id, group_id, window_start_at, window_end_at, state, attempt_count,
                             created_at, updated_at, lease_owner, lease_expires_at)
                            VALUES (?, ?, ?, ?, 'claimed', 1, ?, ?, ?, ?)""",
                            (
                                run_id,
                                row["group_id"],
                                start.isoformat(),
                                end.isoformat(),
                                timestamp,
                                timestamp,
                                worker_id,
                                lease_expiry,
                            ),
                        )
                        next_run = end + timedelta(minutes=row["interval_minutes"])
                        await connection.execute(
                            "UPDATE subject_digest_schedules SET window_start_at = ?, next_run_at = ?, updated_at = ? WHERE group_id = ?",
                            (end.isoformat(), next_run.isoformat(), timestamp, row["group_id"]),
                        )
                        claimed.append(await self._load_due(connection, run_id, worker_id))
                await connection.commit()
            except Exception:
                await connection.rollback()
                raise
        return tuple(claimed)

    async def _load_due(
        self, connection: aiosqlite.Connection, run_id: str, worker_id: str
    ) -> DueSubjectDigest:
        async with connection.execute(
            """SELECT r.*, g.* FROM subject_digest_runs AS r
            JOIN subject_digest_groups AS g ON g.id = r.group_id WHERE r.id = ?""",
            (run_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            raise RuntimeError("Claimed subject digest could not be reloaded")
        async with connection.execute(
            "SELECT * FROM subject_digest_groups WHERE id = ?", (row["group_id"],)
        ) as cursor:
            group_row = await cursor.fetchone()
        async with connection.execute(
            "SELECT * FROM subject_digest_runs WHERE id = ?", (run_id,)
        ) as cursor:
            run_row = await cursor.fetchone()
        if group_row is None or run_row is None:
            raise RuntimeError("Claimed subject digest could not be reloaded")
        return DueSubjectDigest(_group(group_row), _run(run_row), worker_id)

    async def renew_lease(
        self,
        run_id: str,
        worker_id: str,
        *,
        lease_seconds: int = 120,
        now: datetime | None = None,
    ) -> bool:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        expiry = (current.astimezone(timezone.utc) + timedelta(seconds=lease_seconds)).isoformat()
        async with self._connection() as connection:
            cursor = await connection.execute(
                """UPDATE subject_digest_runs SET lease_expires_at = ?, updated_at = ?
                WHERE id = ? AND state = 'claimed' AND lease_owner = ? AND lease_expires_at > ?""",
                (
                    expiry,
                    current.astimezone(timezone.utc).isoformat(),
                    run_id,
                    worker_id,
                    current.astimezone(timezone.utc).isoformat(),
                ),
            )
            await connection.commit()
        return cursor.rowcount == 1

    async def mark_delivery_started(self, run_id: str, worker_id: str) -> bool:
        """Persist the no-blind-retry boundary immediately before Telegram send."""
        timestamp = datetime.now(timezone.utc).isoformat()
        async with self._connection() as connection:
            cursor = await connection.execute(
                """UPDATE subject_digest_runs SET delivery_started_at = ?, updated_at = ?
                WHERE id = ? AND state = 'claimed' AND lease_owner = ?
                  AND lease_expires_at > ? AND delivery_started_at IS NULL""",
                (timestamp, timestamp, run_id, worker_id, timestamp),
            )
            await connection.commit()
        return cursor.rowcount == 1

    async def list_messages(
        self, user_id: int, group_id: str, run_id: str
    ) -> tuple[tuple[str, ArchiveMessage], ...]:
        """Load authorized, non-deleted posts in the run's fixed (start, end] window."""
        self._user_id(user_id)
        async with self._connection() as connection:
            async with connection.execute(
                """SELECT src.display_name, m.* FROM subject_digest_runs AS r
                JOIN subject_digest_groups AS g ON g.id = r.group_id
                JOIN subject_digest_group_sources AS gs ON gs.group_id = g.id
                JOIN sources AS src ON src.id = gs.source_id
                JOIN subscriptions AS sub ON sub.source_id = src.id
                  AND sub.telegram_user_id = g.telegram_user_id AND sub.state = 'active'
                JOIN messages AS m ON m.source_id = src.id
                WHERE r.id = ? AND r.group_id = ? AND g.telegram_user_id = ?
                  AND m.deleted_at IS NULL AND m.source_timestamp > r.window_start_at
                  AND m.source_timestamp <= r.window_end_at
                  AND src.visibility IN ('public', 'private')
                  AND (src.visibility = 'public' OR EXISTS (
                    SELECT 1 FROM source_authorizations AS auth
                    WHERE auth.source_id = src.id AND auth.telegram_user_id = g.telegram_user_id
                      AND auth.state = 'active'))
                ORDER BY m.source_timestamp, src.display_name COLLATE NOCASE, m.id""",
                (run_id, group_id, user_id),
            ) as cursor:
                rows = await cursor.fetchall()
        return tuple((row["display_name"], _message(row)) for row in rows)

    async def get_run(self, run_id: str) -> SubjectDigestRun | None:
        """Return a run by its opaque identifier, primarily for status and recovery."""
        _nonempty_run_id = run_id.strip() if isinstance(run_id, str) else ""
        if not _nonempty_run_id:
            raise ValueError("run_id must be a non-empty string")
        async with self._connection() as connection:
            async with connection.execute(
                "SELECT * FROM subject_digest_runs WHERE id = ?", (_nonempty_run_id,)
            ) as cursor:
                row = await cursor.fetchone()
        return _run(row) if row is not None else None

    async def finish_run(
        self,
        run_id: str,
        state: str,
        *,
        output_message_count: int = 0,
        error_code: str | None = None,
        now: str | None = None,
        worker_id: str | None = None,
        retry_delay_seconds: int = 30,
    ) -> SubjectDigestRun:
        if state not in {"delivered", "empty", "failed", "delivery_unknown"}:
            raise ValueError("invalid terminal run state")
        if (
            isinstance(output_message_count, bool)
            or not isinstance(output_message_count, int)
            or output_message_count < 0
        ):
            raise ValueError("output_message_count must be a non-negative integer")
        timestamp = _timestamp(now, "now")
        delivered_at = timestamp if state == "delivered" else None
        retry_at = None
        if state == "failed":
            retry_at = (
                datetime.fromisoformat(timestamp) + timedelta(seconds=retry_delay_seconds)
            ).isoformat()
        async with self._connection() as connection:
            cursor = await connection.execute(
                """UPDATE subject_digest_runs SET state = ?, output_message_count = ?,
                updated_at = ?, delivered_at = ?, last_error_code = ?,
                lease_owner = NULL, lease_expires_at = NULL,
                next_attempt_at = ?
                WHERE id = ? AND state = 'claimed' AND lease_owner = ?""",
                (
                    state,
                    output_message_count,
                    timestamp,
                    delivered_at,
                    error_code,
                    retry_at,
                    run_id,
                    worker_id,
                ),
            )
            if cursor.rowcount != 1:
                raise LookupError("Claimed subject digest run not found or already finalized")
            async with connection.execute(
                "SELECT * FROM subject_digest_runs WHERE id = ?", (run_id,)
            ) as cursor:
                row = await cursor.fetchone()
            await connection.commit()
        if row is None:
            raise RuntimeError("Subject digest run disappeared after finalization")
        return _run(row)
