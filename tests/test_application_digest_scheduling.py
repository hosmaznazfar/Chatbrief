"""Tests for durable per-user digest preferences and scheduled export runs."""

import asyncio
from datetime import datetime, timezone

import pytest
import pytest_asyncio

from chatbrief.application_storage import (
    ActiveExportExistsError,
    ApplicationDatabase,
    DigestScheduleRepository,
    ExportRepository,
)


@pytest_asyncio.fixture
async def schedule_context(tmp_path):
    database = ApplicationDatabase(str(tmp_path / "application.db"))
    await database.initialize()
    schedules = DigestScheduleRepository(database)
    exports = ExportRepository(database)
    return database, schedules, exports


@pytest.mark.asyncio
async def test_configure_daily_schedule_uses_local_timezone_and_persists(schedule_context):
    database, schedules, _exports = schedule_context
    connection = await database.connect()
    try:
        await connection.execute(
            "INSERT INTO users(telegram_user_id, created_at) VALUES (101, ?)",
            ("2026-12-01T00:00:00+00:00",),
        )
        await connection.commit()
    finally:
        await connection.close()

    schedule = await schedules.configure(
        101,
        "daily",
        "08:30",
        "Europe/Berlin",
        now=datetime(2026, 12, 2, 6, 0, tzinfo=timezone.utc),
    )

    assert schedule.enabled is True
    assert schedule.next_run_at == "2026-12-02T07:30:00+00:00"
    assert await schedules.get(101) == schedule


@pytest.mark.asyncio
async def test_weekly_schedule_selects_requested_weekday(schedule_context):
    _database, schedules, _exports = schedule_context
    connection = await schedules._database.connect()
    try:
        await connection.execute(
            "INSERT INTO users(telegram_user_id, created_at) VALUES (102, ?)",
            ("2026-12-01T00:00:00+00:00",),
        )
        await connection.commit()
    finally:
        await connection.close()

    schedule = await schedules.configure(
        102,
        "weekly",
        "09:00",
        "UTC",
        weekday=0,
        now=datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc),
    )
    assert schedule.next_run_at == "2026-12-07T09:00:00+00:00"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("cadence", "local_time", "zone", "weekday"),
    [
        ("monthly", "08:00", "UTC", None),
        ("daily", "25:00", "UTC", None),
        ("daily", "08:00", "Not/A_Zone", None),
        ("weekly", "08:00", "UTC", None),
        ("daily", "08:00", "UTC", 1),
    ],
)
async def test_invalid_schedule_preferences_are_rejected(
    schedule_context, cadence, local_time, zone, weekday
):
    _database, schedules, _exports = schedule_context
    connection = await schedules._database.connect()
    try:
        await connection.execute(
            "INSERT INTO users(telegram_user_id, created_at) VALUES (103, ?)",
            ("2026-12-01T00:00:00+00:00",),
        )
        await connection.commit()
    finally:
        await connection.close()
    with pytest.raises(ValueError):
        await schedules.configure(
            103,
            cadence,
            local_time,
            zone,
            weekday=weekday,
            now=datetime(2026, 12, 2, tzinfo=timezone.utc),
        )


@pytest.mark.asyncio
async def test_due_occurrence_is_claimed_once_and_next_run_advanced(schedule_context):
    _database, schedules, _exports = schedule_context
    connection = await schedules._database.connect()
    try:
        await connection.execute(
            "INSERT INTO users(telegram_user_id, created_at) VALUES (104, ?)",
            ("2026-12-01T00:00:00+00:00",),
        )
        await connection.commit()
    finally:
        await connection.close()
    await schedules.configure(
        104,
        "daily",
        "08:00",
        "UTC",
        now=datetime(2026, 12, 1, 8, 1, tzinfo=timezone.utc),
    )

    first = await schedules.claim_due(now=datetime(2026, 12, 2, 8, 1, tzinfo=timezone.utc))
    second = await schedules.claim_due(now=datetime(2026, 12, 2, 8, 2, tzinfo=timezone.utc))

    assert len(first) == 1
    assert second == ()
    pending = await schedules.list_claimed_runs()
    assert len(pending) == 1
    assert pending[0].run_id == first[0].run_id
    assert pending[0].scheduled_for == first[0].scheduled_for
    current = await schedules.get(104)
    assert current is not None
    assert current.next_run_at == "2026-12-03T08:00:00+00:00"


@pytest.mark.asyncio
async def test_disable_schedule_is_idempotent_and_clears_next_run(schedule_context):
    _database, schedules, _exports = schedule_context
    connection = await schedules._database.connect()
    try:
        await connection.execute(
            "INSERT INTO users(telegram_user_id, created_at) VALUES (105, ?)",
            ("2026-12-01T00:00:00+00:00",),
        )
        await connection.commit()
    finally:
        await connection.close()
    await schedules.configure(
        105,
        "daily",
        "08:00",
        "UTC",
        now=datetime(2026, 12, 1, 7, 0, tzinfo=timezone.utc),
    )

    assert await schedules.disable(105, now=datetime(2026, 12, 1, 7, 1, tzinfo=timezone.utc))
    assert not await schedules.disable(105)
    current = await schedules.get(105)
    assert current is not None and not current.enabled and current.next_run_at is None


@pytest.mark.asyncio
async def test_scheduled_job_creation_is_atomic_and_idempotent(schedule_context):
    database, schedules, exports = schedule_context
    connection = await database.connect()
    try:
        await connection.execute(
            "INSERT INTO users(telegram_user_id, created_at) VALUES (106, ?)",
            ("2026-12-01T00:00:00+00:00",),
        )
        await connection.commit()
    finally:
        await connection.close()
    await schedules.configure(
        106,
        "daily",
        "08:00",
        "UTC",
        now=datetime(2026, 12, 1, 8, 1, tzinfo=timezone.utc),
    )
    await schedules.claim_due(now=datetime(2026, 12, 2, 8, 1, tzinfo=timezone.utc))
    occurrence = (await schedules.list_claimed_runs())[0]

    job = await exports.create_scheduled_job(
        occurrence.run_id,
        106,
        "2026-12-02T08:01:00Z",
        retention_start_at="2026-11-18T08:01:00Z",
    )
    repeated = await exports.create_scheduled_job(
        occurrence.run_id,
        106,
        "2026-12-02T08:02:00Z",
        retention_start_at="2026-11-18T08:02:00Z",
    )

    assert repeated.id == job.id
    assert (await schedules.list_runs(106))[0]["state"] == "queued"
    assert (await schedules.list_runs(106))[0]["job_id"] == job.id


@pytest.mark.asyncio
async def test_scheduled_job_respects_existing_user_export(schedule_context):
    database, schedules, exports = schedule_context
    connection = await database.connect()
    try:
        await connection.execute(
            "INSERT INTO users(telegram_user_id, created_at) VALUES (107, ?)",
            ("2026-12-01T00:00:00+00:00",),
        )
        await connection.commit()
    finally:
        await connection.close()
    await schedules.configure(
        107,
        "daily",
        "08:00",
        "UTC",
        now=datetime(2026, 12, 1, 8, 1, tzinfo=timezone.utc),
    )
    await schedules.claim_due(now=datetime(2026, 12, 2, 8, 1, tzinfo=timezone.utc))
    occurrence = (await schedules.list_claimed_runs())[0]
    await exports.create_job(107, "2026-12-02T08:00:00Z")

    with pytest.raises(ActiveExportExistsError):
        await exports.create_scheduled_job(
            occurrence.run_id,
            107,
            "2026-12-02T08:01:00Z",
            retention_start_at="2026-11-18T08:01:00Z",
        )


@pytest.mark.asyncio
async def test_nonexistent_dst_local_time_moves_forward_by_dst_gap(schedule_context):
    _database, schedules, _exports = schedule_context
    connection = await schedules._database.connect()
    try:
        await connection.execute(
            "INSERT INTO users(telegram_user_id, created_at) VALUES (108, ?)",
            ("2026-03-01T00:00:00+00:00",),
        )
        await connection.commit()
    finally:
        await connection.close()

    schedule = await schedules.configure(
        108,
        "daily",
        "02:30",
        "Europe/Berlin",
        now=datetime(2026, 3, 28, 12, 0, tzinfo=timezone.utc),
    )
    assert schedule.next_run_at == "2026-03-29T01:30:00+00:00"


@pytest.mark.asyncio
async def test_disabling_schedule_cancels_unprocessed_claim(schedule_context):
    _database, schedules, _exports = schedule_context
    connection = await schedules._database.connect()
    try:
        await connection.execute(
            "INSERT INTO users(telegram_user_id, created_at) VALUES (109, ?)",
            ("2026-12-01T00:00:00+00:00",),
        )
        await connection.commit()
    finally:
        await connection.close()
    await schedules.configure(
        109,
        "daily",
        "08:00",
        "UTC",
        now=datetime(2026, 12, 1, 8, 1, tzinfo=timezone.utc),
    )
    await schedules.claim_due(now=datetime(2026, 12, 2, 8, 1, tzinfo=timezone.utc))

    assert await schedules.disable(109)
    assert await schedules.list_claimed_runs() == ()
    assert (await schedules.list_runs(109))[0]["state"] == "skipped_disabled"


@pytest.mark.asyncio
async def test_reconfiguring_schedule_invalidates_old_claim(schedule_context):
    _database, schedules, _exports = schedule_context
    connection = await schedules._database.connect()
    try:
        await connection.execute(
            "INSERT INTO users(telegram_user_id, created_at) VALUES (110, ?)",
            ("2026-12-01T00:00:00+00:00",),
        )
        await connection.commit()
    finally:
        await connection.close()
    await schedules.configure(
        110,
        "daily",
        "08:00",
        "UTC",
        now=datetime(2026, 12, 1, 8, 1, tzinfo=timezone.utc),
    )
    await schedules.claim_due(now=datetime(2026, 12, 2, 8, 1, tzinfo=timezone.utc))

    await schedules.configure(
        110,
        "weekly",
        "09:00",
        "UTC",
        weekday=4,
        now=datetime(2026, 12, 2, 8, 2, tzinfo=timezone.utc),
    )
    assert await schedules.list_claimed_runs() == ()
    assert (await schedules.list_runs(110))[0]["state"] == "skipped_reconfigured"


@pytest.mark.asyncio
async def test_concurrent_due_claims_create_one_occurrence(schedule_context):
    _database, schedules, _exports = schedule_context
    connection = await schedules._database.connect()
    try:
        await connection.execute(
            "INSERT INTO users(telegram_user_id, created_at) VALUES (111, ?)",
            ("2026-12-01T00:00:00+00:00",),
        )
        await connection.commit()
    finally:
        await connection.close()
    await schedules.configure(
        111,
        "daily",
        "08:00",
        "UTC",
        now=datetime(2026, 12, 1, 8, 1, tzinfo=timezone.utc),
    )
    due_time = datetime(2026, 12, 2, 8, 1, tzinfo=timezone.utc)

    results = await asyncio.gather(
        schedules.claim_due(now=due_time),
        schedules.claim_due(now=due_time),
    )

    assert sum(len(result) for result in results) == 1
    assert len(await schedules.list_claimed_runs()) == 1


@pytest.mark.asyncio
async def test_ambiguous_dst_local_time_uses_first_occurrence(schedule_context):
    _database, schedules, _exports = schedule_context
    connection = await schedules._database.connect()
    try:
        await connection.execute(
            "INSERT INTO users(telegram_user_id, created_at) VALUES (112, ?)",
            ("2026-10-01T00:00:00+00:00",),
        )
        await connection.commit()
    finally:
        await connection.close()

    schedule = await schedules.configure(
        112,
        "daily",
        "02:30",
        "Europe/Berlin",
        now=datetime(2026, 10, 24, 22, 0, tzinfo=timezone.utc),
    )
    assert schedule.next_run_at == "2026-10-25T00:30:00+00:00"


@pytest.mark.asyncio
async def test_fall_back_second_fold_does_not_schedule_in_the_past(schedule_context):
    _database, schedules, _exports = schedule_context
    connection = await schedules._database.connect()
    try:
        await connection.execute(
            "INSERT INTO users(telegram_user_id, created_at) VALUES (113, ?)",
            ("2026-10-01T00:00:00+00:00",),
        )
        await connection.commit()
    finally:
        await connection.close()

    schedule = await schedules.configure(
        113,
        "daily",
        "02:30",
        "Europe/Berlin",
        now=datetime(2026, 10, 25, 1, 15, tzinfo=timezone.utc),
    )
    assert schedule.next_run_at == "2026-10-26T01:30:00+00:00"
