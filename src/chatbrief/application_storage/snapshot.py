"""Authorization-aware, cutoff-bounded snapshots of the shared message archive."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone

import aiosqlite

from .migrations import ApplicationDatabase


class SnapshotError(RuntimeError):
    """Base class for a snapshot that cannot be safely constructed."""


class SnapshotUserNotFoundError(SnapshotError):
    """The requesting Chatbrief user is not registered."""


class SnapshotAuthorizationError(SnapshotError):
    """A selected private source is not currently authorized for the requester."""


class SnapshotStateChangedError(SnapshotError):
    """Current relationship state cannot prove the state at the fixed cutoff."""


@dataclass(frozen=True, slots=True)
class SnapshotSource:
    """Safe source metadata; no Telegram chat identifiers are exposed."""

    id: str
    platform: str
    display_name: str


@dataclass(frozen=True, slots=True)
class SnapshotSubscription:
    """Safe user-owned subscription data linked to an export-local source."""

    source_id: str
    state: str
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class SnapshotMediaAsset:
    """Internal media metadata; storage keys never enter portable export documents."""

    media_type: str
    mime_type: str | None
    size_bytes: int | None
    sha256: str | None
    storage_key: str | None
    status: str
    error_code: str | None


@dataclass(frozen=True, slots=True)
class SnapshotMessage:
    """Exportable message fields, excluding sender and transport identifiers."""

    id: str
    source_id: str
    text: str
    source_timestamp: str | None
    has_media: bool
    media_type: str | None
    media_assets: tuple[SnapshotMediaAsset, ...] = ()


@dataclass(frozen=True, slots=True)
class SnapshotCoverageGap:
    source_id: str
    missing_from: str
    missing_until: str


@dataclass(frozen=True, slots=True)
class SnapshotOmission:
    category: str
    reason_code: str
    count: int
    explanation: str


@dataclass(frozen=True, slots=True)
class ExportSnapshot:
    cutoff_at: str
    retention_start_at: str
    sources: tuple[SnapshotSource, ...]
    subscriptions: tuple[SnapshotSubscription, ...]
    messages: tuple[SnapshotMessage, ...]
    coverage_gaps: tuple[SnapshotCoverageGap, ...]
    omissions: tuple[SnapshotOmission, ...]


def _timestamp(value: str, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be a non-empty timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{field} must be an ISO 8601 timestamp") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat()


def _user_id(value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("Telegram user ID must be a positive integer")


def _coverage_gaps(
    source_id: str,
    retention_start: datetime,
    cutoff: datetime,
    intervals: Iterable[aiosqlite.Row],
) -> list[SnapshotCoverageGap]:
    """Return uncovered half-open intervals within the retained archive window."""
    gaps: list[SnapshotCoverageGap] = []
    cursor = retention_start

    for interval in intervals:
        start = datetime.fromisoformat(interval["covered_from"])
        end = datetime.fromisoformat(interval["covered_until"])
        if end <= retention_start or start >= cutoff:
            continue
        start = max(start, retention_start)
        end = min(end, cutoff)
        if start > cursor:
            gaps.append(SnapshotCoverageGap(source_id, cursor.isoformat(), start.isoformat()))
        if end > cursor:
            cursor = end
        if cursor >= cutoff:
            break

    if cursor < cutoff:
        gaps.append(SnapshotCoverageGap(source_id, cursor.isoformat(), cutoff.isoformat()))
    return gaps


def _source_omission_reason(row: aiosqlite.Row, cutoff_text: str) -> str | None:
    """Return a safe omission reason, or raise when historical authorization is unknown."""
    if row["source_updated_at"] > cutoff_text:
        raise SnapshotStateChangedError("A subscribed source changed after the export cutoff")

    visibility = row["visibility"]
    if visibility == "unknown":
        return "not_exportable"
    if visibility == "private":
        if (
            row["authorization_state"] != "active"
            or row["authorization_granted_at"] is None
            or row["authorization_granted_at"] > cutoff_text
        ):
            raise SnapshotAuthorizationError("A private source is not authorized for this user")
    elif visibility != "public":
        return "not_exportable"

    # Active subscriptions require verified central Bot API access. Telethon
    # access is reserved for explicitly requested one-time historical backfills.
    if (
        row["bot_access_state"] != "available"
        or row["bot_verified_at"] is None
        or row["bot_verified_at"] > cutoff_text
        or row["bot_access_updated_at"] > cutoff_text
    ):
        return "unavailable"
    return None


async def _validate_snapshot_owner(
    connection: aiosqlite.Connection,
    owner_telegram_user_id: int,
    cutoff_text: str,
) -> None:
    async with connection.execute(
        "SELECT 1 FROM users WHERE telegram_user_id = ?",
        (owner_telegram_user_id,),
    ) as cursor:
        user = await cursor.fetchone()
    if user is None:
        raise SnapshotUserNotFoundError("Requesting user is not registered")

    # Relationship rows have no history table. A post-cutoff update makes
    # the subscription state at the fixed cutoff unknowable.
    async with connection.execute(
        """
        SELECT 1 FROM subscriptions
        WHERE telegram_user_id = ? AND created_at <= ? AND updated_at > ?
        LIMIT 1
        """,
        (owner_telegram_user_id, cutoff_text, cutoff_text),
    ) as cursor:
        changed_subscription = await cursor.fetchone()
    if changed_subscription is not None:
        raise SnapshotStateChangedError("A subscription changed after the export cutoff")


async def _load_subscribed_sources(
    connection: aiosqlite.Connection,
    owner_telegram_user_id: int,
    cutoff_text: str,
) -> list[aiosqlite.Row]:
    async with connection.execute(
        """
        SELECT
            s.id, s.platform, s.display_name, s.visibility,
            sub.state AS subscription_state, sub.created_at AS subscription_created_at,
            sub.updated_at AS subscription_updated_at,
            s.updated_at AS source_updated_at,
            access.state AS bot_access_state,
            access.verified_at AS bot_verified_at,
            access.updated_at AS bot_access_updated_at,
            auth.state AS authorization_state,
            auth.granted_at AS authorization_granted_at
        FROM subscriptions AS sub
        JOIN sources AS s ON s.id = sub.source_id
        LEFT JOIN source_access AS access
            ON access.source_id = s.id AND access.access_method = 'bot_api'
        LEFT JOIN source_authorizations AS auth
            ON auth.source_id = s.id
            AND auth.telegram_user_id = sub.telegram_user_id
        WHERE sub.telegram_user_id = ?
          AND sub.state = 'active'
          AND sub.created_at <= ?
          AND sub.updated_at <= ?
        ORDER BY s.display_name COLLATE NOCASE, s.id
        """,
        (owner_telegram_user_id, cutoff_text, cutoff_text),
    ) as cursor:
        return list(await cursor.fetchall())


async def _load_source_messages(
    connection: aiosqlite.Connection,
    source_id: str,
    retention_text: str,
    cutoff_text: str,
) -> list[SnapshotMessage]:
    """Load ordered messages while bounding temporary SQLite row/asset batches."""
    messages: list[SnapshotMessage] = []
    async with connection.execute(
        """
        SELECT id, source_id, text, source_timestamp, has_media, media_type
        FROM messages
        WHERE source_id = ?
          AND deleted_at IS NULL
          AND collected_at >= ?
          AND collected_at <= ?
          AND (source_timestamp IS NULL OR source_timestamp <= ?)
        ORDER BY
            CASE WHEN source_timestamp IS NULL THEN 1 ELSE 0 END,
            source_timestamp, collected_at, id
        """,
        (source_id, retention_text, cutoff_text, cutoff_text),
    ) as cursor:
        while rows := await cursor.fetchmany(400):
            message_ids = [row["id"] for row in rows]
            assets: dict[str, list[SnapshotMediaAsset]] = {
                message_id: [] for message_id in message_ids
            }
            placeholders = ",".join("?" for _ in message_ids)
            query = (
                "SELECT message_id, media_type, mime_type, size_bytes, sha256, "
                "storage_key, status, error_code FROM media_assets WHERE message_id IN ("
                + placeholders
                + ")"
            )
            async with connection.execute(query, message_ids) as asset_cursor:
                async for asset in asset_cursor:
                    assets[asset["message_id"]].append(
                        SnapshotMediaAsset(
                            media_type=asset["media_type"],
                            mime_type=asset["mime_type"],
                            size_bytes=asset["size_bytes"],
                            sha256=asset["sha256"],
                            storage_key=asset["storage_key"],
                            status=asset["status"],
                            error_code=asset["error_code"],
                        )
                    )
            messages.extend(
                SnapshotMessage(
                    id=row["id"],
                    source_id=row["source_id"],
                    text=row["text"],
                    source_timestamp=row["source_timestamp"],
                    has_media=bool(row["has_media"]),
                    media_type=row["media_type"],
                    media_assets=tuple(assets[row["id"]]),
                )
                for row in rows
            )
    return messages


async def _load_bot_api_coverage(
    connection: aiosqlite.Connection,
    source_id: str,
    cutoff_text: str,
) -> list[aiosqlite.Row]:
    async with connection.execute(
        """
        SELECT covered_from, covered_until
        FROM source_collection_coverage
        WHERE source_id = ? AND ingestion_method = 'bot_api'
          AND recorded_at >= covered_until
          AND recorded_at <= ?
        ORDER BY covered_from
        """,
        (source_id, cutoff_text),
    ) as cursor:
        return list(await cursor.fetchall())


def _build_omissions(
    omission_counts: dict[tuple[str, str], int],
) -> tuple[SnapshotOmission, ...]:
    return tuple(
        SnapshotOmission(
            category=category,
            reason_code=reason,
            count=count,
            explanation=(
                "Some retained message history has no confirmed collection coverage."
                if reason == "unavailable"
                else "A subscribed source could not be safely included."
            ),
        )
        for (category, reason), count in sorted(omission_counts.items())
    )


class ExportSnapshotRepository:  # pylint: disable=too-few-public-methods
    """Build one consistent, authorization-aware view of retained archive data.

    Active subscriptions are the source-selection boundary. Public visibility is
    sufficient for source authorization; private visibility requires an active
    explicit grant. Ongoing subscriptions require available central Bot API
    access; a user's Telethon session is never treated as a substitute.
    """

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

    async def create_snapshot(
        self,
        owner_telegram_user_id: int,
        cutoff_at: str,
        *,
        retention_start_at: str,
    ) -> ExportSnapshot:
        """Read all retained messages for active subscriptions up to the cutoff.

        `retention_start_at` is the lower boundary imposed by the archive's
        rolling-retention policy, not a user-selectable export lookback. The
        caller must calculate it from the configured retention policy.
        """
        _user_id(owner_telegram_user_id)
        cutoff_text = _timestamp(cutoff_at, "cutoff_at")
        retention_text = _timestamp(retention_start_at, "retention_start_at")
        cutoff = datetime.fromisoformat(cutoff_text)
        retention_start = datetime.fromisoformat(retention_text)
        if retention_start > cutoff:
            raise ValueError("retention_start_at must not be after cutoff_at")

        async with self._connection() as connection:
            await connection.execute("BEGIN")
            await _validate_snapshot_owner(connection, owner_telegram_user_id, cutoff_text)
            source_rows = await _load_subscribed_sources(
                connection, owner_telegram_user_id, cutoff_text
            )

            sources: list[SnapshotSource] = []
            subscriptions: list[SnapshotSubscription] = []
            messages: list[SnapshotMessage] = []
            coverage_gaps: list[SnapshotCoverageGap] = []
            omission_counts: dict[tuple[str, str], int] = {}

            def omit(category: str, reason: str) -> None:
                key = (category, reason)
                omission_counts[key] = omission_counts.get(key, 0) + 1

            for row in source_rows:
                source_id = row["id"]
                omission_reason = _source_omission_reason(row, cutoff_text)
                if omission_reason is not None:
                    omit("messages", omission_reason)
                    continue

                sources.append(
                    SnapshotSource(
                        id=source_id,
                        platform=row["platform"],
                        display_name=row["display_name"],
                    )
                )
                subscriptions.append(
                    SnapshotSubscription(
                        source_id=source_id,
                        state=row["subscription_state"],
                        created_at=row["subscription_created_at"],
                        updated_at=row["subscription_updated_at"],
                    )
                )
                messages.extend(
                    await _load_source_messages(connection, source_id, retention_text, cutoff_text)
                )
                coverage_gaps.extend(
                    _coverage_gaps(
                        source_id,
                        retention_start,
                        cutoff,
                        await _load_bot_api_coverage(connection, source_id, cutoff_text),
                    )
                )

            if coverage_gaps:
                omit("messages", "unavailable")

            # Each missing interval contributes one omission to the aggregate.
            if coverage_gaps:
                omission_counts[("messages", "unavailable")] += len(coverage_gaps) - 1

            return ExportSnapshot(
                cutoff_at=cutoff_text,
                retention_start_at=retention_text,
                sources=tuple(sources),
                subscriptions=tuple(subscriptions),
                messages=tuple(messages),
                coverage_gaps=tuple(coverage_gaps),
                omissions=_build_omissions(omission_counts),
            )
