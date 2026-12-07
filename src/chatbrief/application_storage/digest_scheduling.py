"""Durable per-user digest schedule preferences and due-run coordination."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from typing import AsyncIterator
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiosqlite

from .migrations import ApplicationDatabase


@dataclass(frozen=True, slots=True)
class DigestSchedule:
    """A user's persisted local-time digest schedule."""

    telegram_user_id: int
    enabled: bool
    cadence: str
    local_time: str
    timezone: str
    weekday: int | None
    next_run_at: str | None
    last_run_at: str | None
    updated_at: str


@dataclass(frozen=True, slots=True)
class DueDigestSchedule:
    """A schedule occurrence atomically claimed by the runtime."""

    schedule: DigestSchedule
    scheduled_for: str
    run_id: str


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _aware_utc(value: datetime, field: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _validate_local_time(value: str) -> time:
    if not isinstance(value, str) or len(value) != 5 or value[2] != ":":
        raise ValueError("local_time must use HH:MM")
    try:
        parsed = time.fromisoformat(value)
    except ValueError as error:
        raise ValueError("local_time must use HH:MM") from error
    if parsed.second or parsed.microsecond:
        raise ValueError("local_time must use HH:MM")
    return parsed


def _next_occurrence(
    now: datetime,
    cadence: str,
    local_time: time,
    zone: ZoneInfo,
    weekday: int | None,
) -> datetime:
    current_utc = _aware_utc(now, "now")
    candidate_date = current_utc.astimezone(zone).date()
    for _ in range(9):
        if cadence == "weekly" and candidate_date.weekday() != weekday:
            candidate_date += timedelta(days=1)
            continue
        candidate = datetime.combine(candidate_date, local_time, tzinfo=zone)
        candidate_utc = candidate.astimezone(timezone.utc)
        round_trip = candidate_utc.astimezone(zone)
        if candidate_utc > current_utc:
            if round_trip.replace(tzinfo=None) == candidate.replace(tzinfo=None):
                return candidate_utc
            # For a spring-forward gap, zoneinfo's round trip shifts the
            # nonexistent wall time forward by the DST gap (e.g. 02:30 -> 03:30).
            round_trip_utc = round_trip.astimezone(timezone.utc)
            if round_trip_utc > current_utc:
                return round_trip_utc
        candidate_date += timedelta(days=1)
    raise RuntimeError("Could not calculate the next digest schedule occurrence")


def _schedule_from_row(row: aiosqlite.Row) -> DigestSchedule:
    return DigestSchedule(
        telegram_user_id=row["telegram_user_id"],
        enabled=bool(row["enabled"]),
        cadence=row["cadence"],
        local_time=row["local_time"],
        timezone=row["timezone"],
        weekday=row["weekday"],
        next_run_at=row["next_run_at"],
        last_run_at=row["last_run_at"],
        updated_at=row["updated_at"],
    )


class DigestScheduleRepository:
    """Persist validated user preferences and claim occurrences without duplicates."""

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
    def _validate_user(user_id: int) -> None:
        if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
            raise ValueError("Telegram user ID must be a positive integer")

    async def configure(
        self,
        user_id: int,
        cadence: str,
        local_time: str,
        timezone_name: str,
        *,
        weekday: int | None = None,
        now: datetime | None = None,
    ) -> DigestSchedule:
        """Create or replace a user's schedule; timezone and DST use IANA rules."""
        self._validate_user(user_id)
        if cadence not in {"daily", "weekly"}:
            raise ValueError("cadence must be daily or weekly")
        parsed_time = _validate_local_time(local_time)
        if cadence == "weekly":
            if isinstance(weekday, bool) or not isinstance(weekday, int) or not 0 <= weekday <= 6:
                raise ValueError("weekly schedules require weekday 0-6 (Monday-Sunday)")
        elif weekday is not None:
            raise ValueError("daily schedules must not specify a weekday")
        try:
            zone = ZoneInfo(timezone_name)
        except (ZoneInfoNotFoundError, TypeError, ValueError) as error:
            raise ValueError("timezone must be a valid IANA timezone name") from error
        current = _aware_utc(now or _utc_now(), "now")
        next_run = _next_occurrence(current, cadence, parsed_time, zone, weekday)
        timestamp = current.isoformat()
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                await connection.execute(
                    "UPDATE digest_schedule_runs SET state = 'skipped_reconfigured' "
                    "WHERE telegram_user_id = ? AND state = 'claimed'",
                    (user_id,),
                )
                await connection.execute(
                    """INSERT INTO digest_schedules(
                        telegram_user_id, enabled, cadence, local_time, timezone,
                        weekday, next_run_at, last_run_at, updated_at
                    ) VALUES (?, 1, ?, ?, ?, ?, ?, NULL, ?)
                    ON CONFLICT(telegram_user_id) DO UPDATE SET
                        enabled = 1, cadence = excluded.cadence,
                        local_time = excluded.local_time, timezone = excluded.timezone,
                        weekday = excluded.weekday, next_run_at = excluded.next_run_at,
                        updated_at = excluded.updated_at""",
                    (
                        user_id,
                        cadence,
                        local_time,
                        timezone_name,
                        weekday,
                        next_run.isoformat(),
                        timestamp,
                    ),
                )
                async with connection.execute(
                    "SELECT * FROM digest_schedules WHERE telegram_user_id = ?", (user_id,)
                ) as cursor:
                    row = await cursor.fetchone()
                await connection.commit()
            except Exception:
                await connection.rollback()
                raise
        if row is None:
            raise RuntimeError("Digest schedule could not be loaded after configuration")
        return _schedule_from_row(row)

    async def disable(self, user_id: int, *, now: datetime | None = None) -> bool:
        self._validate_user(user_id)
        timestamp = _aware_utc(now or _utc_now(), "now").isoformat()
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = await connection.execute(
                    "UPDATE digest_schedules SET enabled = 0, next_run_at = NULL, updated_at = "
                    "? WHERE telegram_user_id = ? AND enabled = 1",
                    (timestamp, user_id),
                )
                if cursor.rowcount:
                    await connection.execute(
                        "UPDATE digest_schedule_runs SET state = 'skipped_disabled' "
                        "WHERE telegram_user_id = ? AND state = 'claimed'",
                        (user_id,),
                    )
                await connection.commit()
                return cursor.rowcount == 1
            except Exception:
                await connection.rollback()
                raise

    async def get(self, user_id: int) -> DigestSchedule | None:
        self._validate_user(user_id)
        async with self._connection() as connection:
            async with connection.execute(
                "SELECT * FROM digest_schedules WHERE telegram_user_id = ?", (user_id,)
            ) as cursor:
                row = await cursor.fetchone()
        return _schedule_from_row(row) if row is not None else None

    async def claim_due(
        self, *, now: datetime | None = None, limit: int = 100
    ) -> tuple[DueDigestSchedule, ...]:
        """Claim due schedule slots once, advancing each schedule in the same transaction."""
        current = _aware_utc(now or _utc_now(), "now")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        claimed: list[DueDigestSchedule] = []
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                history_cutoff = (current - timedelta(days=90)).isoformat()
                await connection.execute(
                    "DELETE FROM digest_schedule_runs WHERE scheduled_for < ? "
                    "AND state <> 'claimed'",
                    (history_cutoff,),
                )
                async with connection.execute(
                    "SELECT * FROM digest_schedules WHERE enabled = 1 AND next_run_at <= "
                    "? ORDER BY next_run_at, telegram_user_id LIMIT ?",
                    (current.isoformat(), limit),
                ) as cursor:
                    rows = await cursor.fetchall()
                for row in rows:
                    schedule = _schedule_from_row(row)
                    if schedule.next_run_at is None:
                        continue
                    zone = ZoneInfo(schedule.timezone)
                    next_run = _next_occurrence(
                        current,
                        schedule.cadence,
                        _validate_local_time(schedule.local_time),
                        zone,
                        schedule.weekday,
                    )
                    occurrence = datetime.fromisoformat(schedule.next_run_at)
                    occurrence = _aware_utc(occurrence, "next_run_at")
                    run_id = str(uuid.uuid4())
                    await connection.execute(
                        """INSERT OR IGNORE INTO digest_schedule_runs(
                            id, telegram_user_id, scheduled_for, state, created_at
                        ) VALUES (?, ?, ?, 'claimed', ?)""",
                        (
                            run_id,
                            schedule.telegram_user_id,
                            occurrence.isoformat(),
                            current.isoformat(),
                        ),
                    )
                    async with connection.execute(
                        "SELECT id FROM digest_schedule_runs WHERE telegram_user_id = ? "
                        "AND scheduled_for = ?",
                        (schedule.telegram_user_id, occurrence.isoformat()),
                    ) as cursor:
                        existing = await cursor.fetchone()
                    await connection.execute(
                        """UPDATE digest_schedules SET next_run_at = ?, last_run_at = ?, updated_at = ?
                           WHERE telegram_user_id = ? AND next_run_at = ?""",
                        (
                            next_run.isoformat(),
                            occurrence.isoformat(),
                            current.isoformat(),
                            schedule.telegram_user_id,
                            schedule.next_run_at,
                        ),
                    )
                    if existing is not None and existing["id"] == run_id:
                        claimed.append(DueDigestSchedule(schedule, occurrence.isoformat(), run_id))
                await connection.commit()
            except Exception:
                await connection.rollback()
                raise
        return tuple(claimed)

    async def list_claimed_runs(self, *, limit: int = 100) -> tuple[DueDigestSchedule, ...]:
        """Return unfinished claims so process restarts do not lose an occurrence."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        async with self._connection() as connection:
            async with connection.execute(
                """SELECT r.id AS run_id, r.telegram_user_id, r.scheduled_for, s.*
                   FROM digest_schedule_runs AS r
                   JOIN digest_schedules AS s USING (telegram_user_id)
                   WHERE r.state = 'claimed'
                   ORDER BY r.scheduled_for LIMIT ?""",
                (limit,),
            ) as cursor:
                rows = await cursor.fetchall()
        return tuple(
            DueDigestSchedule(_schedule_from_row(row), row["scheduled_for"], row["run_id"])
            for row in rows
        )

    async def finish_run(self, run_id: str, state: str, *, job_id: str | None = None) -> None:
        if state not in {
            "queued",
            "skipped_busy",
            "skipped_no_sources",
            "skipped_disabled",
            "skipped_reconfigured",
            "failed",
        }:
            raise ValueError("Invalid digest schedule run state")
        async with self._connection() as connection:
            cursor = await connection.execute(
                "UPDATE digest_schedule_runs SET state = ?, job_id = ? "
                "WHERE id = ? AND state = 'claimed'",
                (state, job_id, run_id),
            )
            await connection.commit()
            if cursor.rowcount != 1:
                raise ValueError("Digest schedule run is not in the claimed state")

    async def list_runs(self, user_id: int, *, limit: int = 10) -> tuple[dict[str, object], ...]:
        self._validate_user(user_id)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        async with self._connection() as connection:
            async with connection.execute(
                "SELECT scheduled_for, state, job_id, created_at FROM digest_schedule_runs "
                "WHERE telegram_user_id = ? ORDER BY scheduled_for DESC LIMIT ?",
                (user_id, limit),
            ) as cursor:
                rows = await cursor.fetchall()
        return tuple(dict(row) for row in rows)
