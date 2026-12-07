"""Persist personal Telegram-account consent and per-source access decisions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import aiosqlite

from .migrations import ApplicationDatabase


def _now(value: str | None = None) -> str:
    return value or datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True, slots=True)
class TelegramAccessDecision:
    source_id: str
    source_name: str
    decision: str
    decided_at: str


@dataclass(frozen=True, slots=True)
class TelegramAccountSettings:
    telegram_user_id: int
    personal_fallback_enabled: bool
    connection_state: str
    phone_hint: str | None
    updated_at: str


class TelegramAccountSettingsRepository:
    """Store explicit consent separately from Telegram's local session file."""

    def __init__(self, database: ApplicationDatabase) -> None:
        self._database = database

    async def get(self, user_id: int) -> TelegramAccountSettings | None:
        connection = await self._database.connect()
        try:
            connection.row_factory = aiosqlite.Row
            async with connection.execute(
                "SELECT * FROM telegram_account_settings WHERE telegram_user_id = ?",
                (user_id,),
            ) as cursor:
                row = await cursor.fetchone()
        finally:
            await connection.close()
        if row is None:
            return None
        return TelegramAccountSettings(
            row["telegram_user_id"],
            bool(row["personal_fallback_enabled"]),
            row["connection_state"],
            row["phone_hint"],
            row["updated_at"],
        )

    async def set_fallback(self, user_id: int, enabled: bool, *, now: str | None = None) -> None:
        timestamp = _now(now)
        connection = await self._database.connect()
        try:
            await connection.execute(
                "INSERT INTO users(telegram_user_id, created_at) VALUES (?, ?) ON CONFLICT DO NOTHING",
                (user_id, timestamp),
            )
            await connection.execute(
                """INSERT INTO telegram_account_settings(
                    telegram_user_id, personal_fallback_enabled, connection_state,
                    phone_hint, updated_at
                ) VALUES (?, ?, 'disconnected', NULL, ?)
                ON CONFLICT(telegram_user_id) DO UPDATE SET
                    personal_fallback_enabled = excluded.personal_fallback_enabled,
                    updated_at = excluded.updated_at""",
                (user_id, int(enabled), timestamp),
            )
            await connection.commit()
        finally:
            await connection.close()

    async def set_connection(
        self, user_id: int, state: str, phone_hint: str | None = None, *, now: str | None = None
    ) -> None:
        if state not in {"disconnected", "connected", "pending"}:
            raise ValueError("Unsupported Telegram account connection state")
        timestamp = _now(now)
        connection = await self._database.connect()
        try:
            await connection.execute(
                "INSERT INTO users(telegram_user_id, created_at) VALUES (?, ?) ON CONFLICT DO NOTHING",
                (user_id, timestamp),
            )
            await connection.execute(
                """INSERT INTO telegram_account_settings(
                    telegram_user_id, personal_fallback_enabled, connection_state,
                    phone_hint, updated_at
                ) VALUES (?, 0, ?, ?, ?)
                ON CONFLICT(telegram_user_id) DO UPDATE SET
                    connection_state = excluded.connection_state,
                    phone_hint = excluded.phone_hint, updated_at = excluded.updated_at""",
                (user_id, state, phone_hint, timestamp),
            )
            await connection.commit()
        finally:
            await connection.close()

    async def record_decision(
        self,
        user_id: int,
        source_id: str,
        decision: str,
        source_name: str = "Private source",
        *,
        now: str | None = None,
    ) -> None:
        if decision not in {"use_personal", "declined"}:
            raise ValueError("Decision must be use_personal or declined")
        timestamp = _now(now)
        connection = await self._database.connect()
        try:
            await connection.execute(
                "INSERT INTO users(telegram_user_id, created_at) VALUES (?, ?) ON CONFLICT DO NOTHING",
                (user_id, timestamp),
            )
            await connection.execute(
                """INSERT INTO telegram_access_decisions(
                    telegram_user_id, source_id, source_name, decision, decided_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(telegram_user_id, source_id) DO UPDATE SET
                    source_name = excluded.source_name, decision = excluded.decision,
                    decided_at = excluded.decided_at""",
                (user_id, source_id, source_name, decision, timestamp),
            )
            await connection.commit()
        finally:
            await connection.close()

    async def get_decision(self, user_id: int, source_id: str) -> str | None:
        connection = await self._database.connect()
        try:
            async with connection.execute(
                """SELECT decision FROM telegram_access_decisions
                   WHERE telegram_user_id = ? AND source_id = ?""",
                (user_id, source_id),
            ) as cursor:
                row = await cursor.fetchone()
        finally:
            await connection.close()
        return str(row[0]) if row is not None else None

    async def list_decisions(self, user_id: int) -> tuple[TelegramAccessDecision, ...]:
        connection = await self._database.connect()
        try:
            connection.row_factory = aiosqlite.Row
            async with connection.execute(
                """SELECT source_id, source_name, decision, decided_at
                   FROM telegram_access_decisions
                   WHERE telegram_user_id = ?
                   ORDER BY source_name COLLATE NOCASE""",
                (user_id,),
            ) as cursor:
                rows = await cursor.fetchall()
        finally:
            await connection.close()
        return tuple(
            TelegramAccessDecision(
                row["source_id"], row["source_name"], row["decision"], row["decided_at"]
            )
            for row in rows
        )
