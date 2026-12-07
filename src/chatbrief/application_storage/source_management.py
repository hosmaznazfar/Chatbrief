"""Transactional source registration, subscription, and manager persistence."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import AsyncIterator

import aiosqlite

from .archive import (
    AccessState,
    ArchiveSource,
    ArchiveSubscription,
    SourceType,
    SourceVisibility,
    SubscriptionState,
    _source,
    _subscription,
    _timestamp,
    _user_id,
)
from .migrations import ApplicationDatabase


@dataclass(frozen=True, slots=True)
class SourceManager:
    """Current verified Telegram administrator responsible for a private source."""

    source_id: str
    telegram_user_id: int
    state: str
    verified_at: str
    updated_at: str


class SourceAlreadyManagedError(ValueError):
    """A different verified manager already controls this source."""


class SourceNotAuthorizedError(ValueError):
    """The user is not authorized to subscribe to or manage the source."""


class SourceManagementFrozenError(ValueError):
    """Private-source management is frozen pending administrator verification."""


class SourceManagementRepository:
    """Persist source-management policy without conflating access and subscription."""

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
    def _source_type(value: SourceType) -> SourceType:
        return SourceType(value)

    async def ensure_user(self, user_id: int, *, created_at: str | None = None) -> None:
        """Create the Telegram-backed Chatbrief identity idempotently."""
        _user_id(user_id)
        now = _timestamp(created_at, "created_at")
        async with self._connection() as connection:
            await self._ensure_user(connection, user_id, now)
            await connection.commit()

    async def _ensure_user(self, connection: aiosqlite.Connection, user_id: int, now: str) -> None:
        await connection.execute(
            "INSERT INTO users(telegram_user_id, created_at) VALUES (?, ?) "
            "ON CONFLICT(telegram_user_id) DO NOTHING",
            (user_id, now),
        )

    # pylint: disable=too-many-positional-arguments
    async def _upsert_source(
        self,
        connection: aiosqlite.Connection,
        chat_id: str,
        title: str,
        source_type: SourceType,
        visibility: SourceVisibility,
        now: str,
        *,
        allow_visibility_change: bool = False,
    ) -> str:
        async with connection.execute(
            "SELECT id, source_type, visibility FROM sources "
            "WHERE platform = 'telegram' AND platform_chat_id = ?",
            (chat_id,),
        ) as cursor:
            existing = await cursor.fetchone()
        if existing is None:
            source_id = str(uuid.uuid4())
            await connection.execute(
                """INSERT INTO sources(
                    id, platform, platform_chat_id, display_name, source_type,
                    visibility, created_at, updated_at
                ) VALUES (?, 'telegram', ?, ?, ?, ?, ?, ?)""",
                (source_id, chat_id, title, source_type.value, visibility.value, now, now),
            )
            return source_id
        if existing["source_type"] != source_type.value or (
            existing["visibility"] != visibility.value and not allow_visibility_change
        ):
            raise ValueError(
                "The Telegram chat is already registered with different source metadata"
            )
        await connection.execute(
            "UPDATE sources SET display_name = ?, visibility = ?, updated_at = ? WHERE id = ?",
            (title, visibility.value, now, existing["id"]),
        )
        return str(existing["id"])

    async def _confirm_bot_access(
        self, connection: aiosqlite.Connection, source_id: str, now: str
    ) -> None:
        async with connection.execute(
            "SELECT id FROM source_access WHERE source_id = ? AND access_method = 'bot_api'",
            (source_id,),
        ) as cursor:
            existing = await cursor.fetchone()
        if existing is None:
            await connection.execute(
                """INSERT INTO source_access(
                    id, source_id, access_method, owner_telegram_user_id,
                    state, verified_at, created_at, updated_at
                ) VALUES (?, ?, 'bot_api', NULL, 'available', ?, ?, ?)""",
                (str(uuid.uuid4()), source_id, now, now, now),
            )
        else:
            await connection.execute(
                """UPDATE source_access SET state = 'available', verified_at = ?, updated_at = ?
                   WHERE id = ?""",
                (now, now, existing["id"]),
            )

    async def _upsert_subscription(
        self,
        connection: aiosqlite.Connection,
        user_id: int,
        source_id: str,
        now: str,
    ) -> None:
        await connection.execute(
            """INSERT INTO subscriptions(
                id, telegram_user_id, source_id, state, created_at, updated_at, ended_at
            ) VALUES (?, ?, ?, 'active', ?, ?, NULL)
            ON CONFLICT(telegram_user_id, source_id) DO UPDATE SET
                state = 'active', updated_at = excluded.updated_at, ended_at = NULL""",
            (str(uuid.uuid4()), user_id, source_id, now, now),
        )

    async def register_public_and_subscribe(
        self,
        chat_id: str,
        title: str,
        source_type: SourceType,
        user_id: int,
        *,
        verified_at: str | None = None,
    ) -> ArchiveSource:
        """Register a public source and subscribe the requesting Chatbrief user."""
        _user_id(user_id)
        if not chat_id or not title.strip():
            raise ValueError("Telegram chat ID and title are required")
        kind = self._source_type(source_type)
        now = _timestamp(verified_at, "verified_at")
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                await self._ensure_user(connection, user_id, now)
                source_id = await self._upsert_source(
                    connection, chat_id, title.strip(), kind, SourceVisibility.PUBLIC, now
                )
                await self._confirm_bot_access(connection, source_id, now)
                await self._upsert_subscription(connection, user_id, source_id, now)
                async with connection.execute(
                    "SELECT * FROM sources WHERE id = ?", (source_id,)
                ) as cursor:
                    row = await cursor.fetchone()
                await connection.commit()
            except Exception:
                await connection.rollback()
                raise
        if row is None:
            raise RuntimeError("Registered source could not be loaded")
        return _source(row)

    async def register_private_and_subscribe(
        self,
        chat_id: str,
        title: str,
        source_type: SourceType,
        manager_user_id: int,
        *,
        verified_at: str | None = None,
    ) -> ArchiveSource:
        """Register a private source, assign its verified manager, and subscribe them."""
        _user_id(manager_user_id)
        if not chat_id or not title.strip():
            raise ValueError("Telegram chat ID and title are required")
        kind = self._source_type(source_type)
        now = _timestamp(verified_at, "verified_at")
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                await self._ensure_user(connection, manager_user_id, now)
                source_id = await self._upsert_source(
                    connection, chat_id, title.strip(), kind, SourceVisibility.PRIVATE, now
                )
                async with connection.execute(
                    "SELECT telegram_user_id, state FROM source_managers WHERE source_id = ?",
                    (source_id,),
                ) as cursor:
                    manager = await cursor.fetchone()
                if manager is not None and manager["telegram_user_id"] != manager_user_id:
                    raise SourceAlreadyManagedError(
                        "A different administrator manages this source; use /claim_source "
                        "after verifying administrator status"
                    )
                await connection.execute(
                    """INSERT INTO source_managers(
                        source_id, telegram_user_id, state, verified_at, updated_at
                    ) VALUES (?, ?, 'active', ?, ?)
                    ON CONFLICT(source_id) DO UPDATE SET
                        state = 'active', verified_at = excluded.verified_at,
                        updated_at = excluded.updated_at""",
                    (source_id, manager_user_id, now, now),
                )
                await self._confirm_bot_access(connection, source_id, now)
                await connection.execute(
                    """INSERT INTO source_authorizations(
                        source_id, telegram_user_id, granted_by_telegram_user_id,
                        state, granted_at, revoked_at
                    ) VALUES (?, ?, ?, 'active', ?, NULL)
                    ON CONFLICT(source_id, telegram_user_id) DO UPDATE SET
                        granted_by_telegram_user_id = excluded.granted_by_telegram_user_id,
                        state = 'active', granted_at = excluded.granted_at, revoked_at = NULL""",
                    (source_id, manager_user_id, manager_user_id, now),
                )
                await self._upsert_subscription(connection, manager_user_id, source_id, now)
                async with connection.execute(
                    "SELECT * FROM sources WHERE id = ?", (source_id,)
                ) as cursor:
                    row = await cursor.fetchone()
                await connection.commit()
            except Exception:
                await connection.rollback()
                raise
        if row is None:
            raise RuntimeError("Registered private source could not be loaded")
        return _source(row)

    async def register_telethon_private_and_subscribe(
        self,
        chat_id: str,
        title: str,
        source_type: SourceType,
        user_id: int,
        *,
        visibility: SourceVisibility = SourceVisibility.PRIVATE,
        verified_at: str | None = None,
    ) -> ArchiveSource:
        """Register a channel readable by the consenting personal account."""
        _user_id(user_id)
        if not chat_id or not title.strip():
            raise ValueError("Telegram chat ID and title are required")
        kind = self._source_type(source_type)
        now = _timestamp(verified_at, "verified_at")
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                await self._ensure_user(connection, user_id, now)
                source_id = await self._upsert_source(
                    connection,
                    chat_id,
                    title.strip(),
                    kind,
                    SourceVisibility(visibility),
                    now,
                    allow_visibility_change=True,
                )
                # A verified Telethon fallback is only selected after Bot API access failed.
                # Mark any stale Bot API grant inaccessible so the reader query can select
                # this personal-account path; a later Bot API verification restores priority.
                await connection.execute(
                    """UPDATE source_access SET state = 'inaccessible', updated_at = ?
                       WHERE source_id = ? AND access_method = 'bot_api'""",
                    (now, source_id),
                )
                async with connection.execute(
                    "SELECT id FROM source_access WHERE source_id = ? AND access_method = 'telethon' AND owner_telegram_user_id = ?",
                    (source_id, user_id),
                ) as cursor:
                    existing = await cursor.fetchone()
                if existing is None:
                    await connection.execute(
                        """INSERT INTO source_access(
                            id, source_id, access_method, owner_telegram_user_id,
                            state, verified_at, created_at, updated_at
                        ) VALUES (?, ?, 'telethon', ?, 'available', ?, ?, ?)""",
                        (str(uuid.uuid4()), source_id, user_id, now, now, now),
                    )
                else:
                    await connection.execute(
                        """UPDATE source_access SET state = 'available', verified_at = ?, updated_at = ?
                           WHERE id = ?""",
                        (now, now, existing["id"]),
                    )
                await connection.execute(
                    """INSERT INTO source_authorizations(
                        source_id, telegram_user_id, granted_by_telegram_user_id,
                        state, granted_at, revoked_at
                    ) VALUES (?, ?, ?, 'active', ?, NULL)
                    ON CONFLICT(source_id, telegram_user_id) DO UPDATE SET
                        granted_by_telegram_user_id = excluded.granted_by_telegram_user_id,
                        state = 'active', granted_at = excluded.granted_at, revoked_at = NULL""",
                    (source_id, user_id, user_id, now),
                )
                await self._upsert_subscription(connection, user_id, source_id, now)
                async with connection.execute(
                    "SELECT * FROM sources WHERE id = ?", (source_id,)
                ) as cursor:
                    row = await cursor.fetchone()
                await connection.commit()
            except Exception:
                await connection.rollback()
                raise
        if row is None:
            raise RuntimeError("Telethon source could not be loaded after registration")
        return _source(row)

    async def subscribe(
        self, user_id: int, source_id: str, *, changed_at: str | None = None
    ) -> ArchiveSubscription:
        """Subscribe only when technical access and per-user authorization are active."""
        _user_id(user_id)
        now = _timestamp(changed_at, "changed_at")
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                async with connection.execute(
                    """SELECT s.visibility, a.state, a.verified_at, m.state AS manager_state
                       FROM sources AS s
                       LEFT JOIN source_access AS a
                         ON a.source_id = s.id AND a.access_method = 'bot_api'
                       LEFT JOIN source_managers AS m ON m.source_id = s.id
                       WHERE s.id = ?""",
                    (source_id,),
                ) as cursor:
                    source = await cursor.fetchone()
                if source is None or source["visibility"] == "unknown":
                    raise SourceNotAuthorizedError(
                        "This source is not registered for Bot API collection"
                    )
                if source["state"] != "available" or source["verified_at"] is None:
                    raise SourceNotAuthorizedError(
                        "The Chatbrief bot does not currently have verified access to this source"
                    )
                if source["visibility"] == "private":
                    if source["manager_state"] != "active":
                        raise SourceManagementFrozenError(
                            "Private-source management is frozen until a current chat "
                            "administrator claims it"
                        )
                    async with connection.execute(
                        """SELECT 1 FROM source_authorizations
                           WHERE source_id = ? AND telegram_user_id = ? AND state = 'active'""",
                        (source_id, user_id),
                    ) as cursor:
                        authorized = await cursor.fetchone()
                    if authorized is None:
                        raise SourceNotAuthorizedError(
                            "The source administrator has not authorized your account"
                        )
                await self._ensure_user(connection, user_id, now)
                await self._upsert_subscription(connection, user_id, source_id, now)
                async with connection.execute(
                    "SELECT * FROM subscriptions WHERE telegram_user_id = ? AND source_id = ?",
                    (user_id, source_id),
                ) as cursor:
                    row = await cursor.fetchone()
                await connection.commit()
            except Exception:
                await connection.rollback()
                raise
        if row is None:
            raise RuntimeError("Subscription could not be loaded")
        return _subscription(row)

    async def unsubscribe(
        self, user_id: int, source_id: str, *, changed_at: str | None = None
    ) -> bool:
        """End only the requesting user's subscription; retain shared source data."""
        _user_id(user_id)
        now = _timestamp(changed_at, "changed_at")
        async with self._connection() as connection:
            cursor = await connection.execute(
                """UPDATE subscriptions SET state = 'ended', updated_at = ?, ended_at = ?
                   WHERE telegram_user_id = ? AND source_id = ? AND state != 'ended'""",
                (now, now, user_id, source_id),
            )
            await connection.commit()
            return cursor.rowcount == 1

    async def list_telethon_source_ids(self, user_id: int) -> frozenset[str]:
        """Return active sources explicitly readable by this user's Telethon session."""
        _user_id(user_id)
        async with self._connection() as connection:
            async with connection.execute(
                """SELECT s.platform_chat_id
                   FROM sources AS s
                   JOIN subscriptions AS sub ON sub.source_id = s.id
                   JOIN source_access AS access ON access.source_id = s.id
                   WHERE sub.telegram_user_id = ? AND sub.state = 'active'
                     AND access.access_method = 'telethon'
                     AND access.owner_telegram_user_id = ? AND access.state = 'available'
                     AND EXISTS (
                         SELECT 1 FROM source_authorizations AS auth
                         WHERE auth.source_id = s.id AND auth.telegram_user_id = ?
                           AND auth.state = 'active'
                     )
                     AND NOT EXISTS (
                         SELECT 1 FROM source_access AS bot_access
                         WHERE bot_access.source_id = s.id
                           AND bot_access.access_method = 'bot_api'
                           AND bot_access.state = 'available'
                     )
                     AND NOT EXISTS (
                         SELECT 1 FROM telegram_access_decisions AS decision
                         WHERE decision.telegram_user_id = ?
                           AND decision.source_id = s.platform_chat_id
                           AND decision.decision = 'declined'
                     )""",
                (user_id, user_id, user_id, user_id),
            ) as cursor:
                rows = await cursor.fetchall()
        return frozenset(str(row[0]) for row in rows)

    async def list_user_subscriptions(
        self, user_id: int
    ) -> tuple[tuple[ArchiveSource, ArchiveSubscription], ...]:
        _user_id(user_id)
        async with self._connection() as connection:
            async with connection.execute(
                """SELECT s.*, sub.id AS sub_id, sub.telegram_user_id AS sub_user_id,
                          sub.source_id AS sub_source_id, sub.state AS sub_state,
                          sub.created_at AS sub_created_at, sub.updated_at AS sub_updated_at,
                          sub.ended_at AS sub_ended_at
                   FROM subscriptions AS sub JOIN sources AS s ON s.id = sub.source_id
                   WHERE sub.telegram_user_id = ? AND sub.state = 'active'
                     AND s.visibility IN ('public', 'private')
                     AND (s.visibility = 'public' OR EXISTS (
                         SELECT 1 FROM source_authorizations AS auth
                         WHERE auth.source_id = s.id
                           AND auth.telegram_user_id = sub.telegram_user_id
                           AND auth.state = 'active'
                     ))
                   ORDER BY s.display_name COLLATE NOCASE""",
                (user_id,),
            ) as cursor:
                rows = await cursor.fetchall()
        result = []
        for row in rows:
            source = _source(row)
            subscription = ArchiveSubscription(
                row["sub_id"],
                row["sub_user_id"],
                row["sub_source_id"],
                SubscriptionState(row["sub_state"]),
                row["sub_created_at"],
                row["sub_updated_at"],
                row["sub_ended_at"],
            )
            result.append((source, subscription))
        return tuple(result)

    async def get_source_by_platform_chat_id(self, chat_id: str) -> ArchiveSource | None:
        async with self._connection() as connection:
            async with connection.execute(
                "SELECT * FROM sources WHERE platform = 'telegram' AND platform_chat_id = ?",
                (str(chat_id),),
            ) as cursor:
                row = await cursor.fetchone()
        return _source(row) if row is not None else None

    async def confirm_bot_access(self, source_id: str, *, verified_at: str | None = None) -> None:
        """Record a fresh, externally verified Bot API membership check."""
        now = _timestamp(verified_at, "verified_at")
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                await self._confirm_bot_access(connection, source_id, now)
                await connection.commit()
            except Exception:
                await connection.rollback()
                raise

    async def get_manager(self, source_id: str) -> SourceManager | None:
        async with self._connection() as connection:
            async with connection.execute(
                "SELECT * FROM source_managers WHERE source_id = ?", (source_id,)
            ) as cursor:
                row = await cursor.fetchone()
        if row is None:
            return None
        return SourceManager(
            row["source_id"],
            row["telegram_user_id"],
            row["state"],
            row["verified_at"],
            row["updated_at"],
        )

    async def verify_manager(
        self, source_id: str, expected_user_id: int, *, verified_at: str | None = None
    ) -> bool:
        """Refresh the timestamp only for the currently active manager identity."""
        now = _timestamp(verified_at, "verified_at")
        async with self._connection() as connection:
            cursor = await connection.execute(
                """UPDATE source_managers SET verified_at = ?, updated_at = ?
                   WHERE source_id = ? AND telegram_user_id = ? AND state = 'active'""",
                (now, now, source_id, expected_user_id),
            )
            await connection.commit()
            return cursor.rowcount == 1

    async def freeze_manager(
        self, source_id: str, expected_user_id: int, *, changed_at: str | None = None
    ) -> bool:
        now = _timestamp(changed_at, "changed_at")
        async with self._connection() as connection:
            cursor = await connection.execute(
                """UPDATE source_managers SET state = 'frozen', updated_at = ?
                   WHERE source_id = ? AND telegram_user_id = ? AND state = 'active'""",
                (now, source_id, expected_user_id),
            )
            await connection.commit()
            return cursor.rowcount == 1

    async def claim_manager(
        self, source_id: str, new_manager_user_id: int, *, verified_at: str | None = None
    ) -> SourceManager:
        """Transfer management only after the previous manager has been frozen."""
        _user_id(new_manager_user_id)
        now = _timestamp(verified_at, "verified_at")
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                await self._ensure_user(connection, new_manager_user_id, now)
                async with connection.execute(
                    """SELECT m.state, s.visibility, a.state AS access_state, a.verified_at
                       FROM sources AS s
                       LEFT JOIN source_managers AS m ON m.source_id = s.id
                       LEFT JOIN source_access AS a
                         ON a.source_id = s.id AND a.access_method = 'bot_api'
                       WHERE s.id = ?""",
                    (source_id,),
                ) as cursor:
                    existing = await cursor.fetchone()
                if existing is None or existing["visibility"] != SourceVisibility.PRIVATE.value:
                    raise SourceNotAuthorizedError(
                        "Only a registered private source can be claimed"
                    )
                if (
                    existing["access_state"] != AccessState.AVAILABLE.value
                    or existing["verified_at"] is None
                ):
                    raise SourceNotAuthorizedError(
                        "The central bot does not have verified access to this source"
                    )
                if existing["state"] is None:
                    await connection.execute(
                        """INSERT INTO source_managers(
                            source_id, telegram_user_id, state, verified_at, updated_at
                        ) VALUES (?, ?, 'active', ?, ?)""",
                        (source_id, new_manager_user_id, now, now),
                    )
                else:
                    if existing["state"] != "frozen":
                        raise SourceAlreadyManagedError(
                            "The current manager has not been verified as inactive"
                        )
                    await connection.execute(
                        """UPDATE source_managers SET telegram_user_id = ?, state = 'active',
                           verified_at = ?, updated_at = ?
                           WHERE source_id = ? AND state = 'frozen'""",
                        (new_manager_user_id, now, now, source_id),
                    )
                async with connection.execute(
                    "SELECT * FROM source_managers WHERE source_id = ?", (source_id,)
                ) as cursor:
                    row = await cursor.fetchone()
                await connection.commit()
            except Exception:
                await connection.rollback()
                raise
        if row is None:
            raise RuntimeError("Source manager could not be loaded")
        return SourceManager(
            row["source_id"],
            row["telegram_user_id"],
            row["state"],
            row["verified_at"],
            row["updated_at"],
        )

    async def set_authorization(
        self,
        source_id: str,
        user_id: int,
        granted_by_user_id: int,
        *,
        active: bool,
        changed_at: str | None = None,
    ) -> None:
        """Grant/revoke a private-source share; revocation ends that user's subscription."""
        _user_id(user_id)
        _user_id(granted_by_user_id, "Grantor Telegram user ID")
        now = _timestamp(changed_at, "changed_at")
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                async with connection.execute(
                    "SELECT telegram_user_id, state FROM source_managers WHERE source_id = ?",
                    (source_id,),
                ) as cursor:
                    manager = await cursor.fetchone()
                if (
                    manager is None
                    or manager["state"] != "active"
                    or manager["telegram_user_id"] != granted_by_user_id
                ):
                    raise SourceManagementFrozenError(
                        "Only the active source manager may change sharing"
                    )
                await self._ensure_user(connection, granted_by_user_id, now)
                if active:
                    await self._ensure_user(connection, user_id, now)
                    await connection.execute(
                        """INSERT INTO source_authorizations(
                            source_id, telegram_user_id, granted_by_telegram_user_id,
                            state, granted_at, revoked_at
                        ) VALUES (?, ?, ?, 'active', ?, NULL)
                        ON CONFLICT(source_id, telegram_user_id) DO UPDATE SET
                            granted_by_telegram_user_id = excluded.granted_by_telegram_user_id,
                            state = 'active', granted_at = excluded.granted_at,
                            revoked_at = NULL""",
                        (source_id, user_id, granted_by_user_id, now),
                    )
                else:
                    await connection.execute(
                        """UPDATE source_authorizations SET state = 'revoked', revoked_at = ?
                           WHERE source_id = ? AND telegram_user_id = ? AND state = 'active'""",
                        (now, source_id, user_id),
                    )
                    await connection.execute(
                        """UPDATE subscriptions SET state = 'ended', updated_at = ?, ended_at = ?
                           WHERE source_id = ? AND telegram_user_id = ? AND state != 'ended'""",
                        (now, now, source_id, user_id),
                    )
                await connection.commit()
            except Exception:
                await connection.rollback()
                raise
