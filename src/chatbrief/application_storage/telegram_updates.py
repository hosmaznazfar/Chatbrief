"""Durable Telegram long-polling update offset checkpoint."""

from __future__ import annotations

from datetime import datetime, timezone

from .migrations import ApplicationDatabase


class TelegramUpdateCheckpointRepository:
    """Persist the highest Telegram update fully processed by this application."""

    def __init__(self, database: ApplicationDatabase) -> None:
        self._database = database

    async def get_last_update_id(self) -> int | None:
        connection = await self._database.connect()
        try:
            async with connection.execute(
                "SELECT last_update_id FROM telegram_bot_poll_state WHERE singleton_id = 1"
            ) as cursor:
                row = await cursor.fetchone()
        finally:
            await connection.close()
        return int(row[0]) if row is not None else None

    async def advance(self, update_id: int) -> int:
        if isinstance(update_id, bool) or not isinstance(update_id, int) or update_id < 0:
            raise ValueError("update_id must be a non-negative integer")
        timestamp = datetime.now(timezone.utc).isoformat()
        connection = await self._database.connect()
        try:
            await connection.execute(
                """
                INSERT INTO telegram_bot_poll_state(singleton_id, last_update_id, updated_at)
                VALUES (1, ?, ?)
                ON CONFLICT(singleton_id) DO UPDATE SET
                    last_update_id = MAX(
                        telegram_bot_poll_state.last_update_id, excluded.last_update_id
                    ),
                    updated_at = excluded.updated_at
                """,
                (update_id, timestamp),
            )
            await connection.commit()
            async with connection.execute(
                "SELECT last_update_id FROM telegram_bot_poll_state WHERE singleton_id = 1"
            ) as cursor:
                row = await cursor.fetchone()
        finally:
            await connection.close()
        if row is None:
            raise RuntimeError("Telegram update checkpoint could not be read after update")
        return int(row[0])
