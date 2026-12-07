"""Private binary media storage and retention-aware archive metadata."""

from __future__ import annotations

import hashlib
import os
import stat
import uuid
from collections.abc import AsyncIterator, Iterable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

import aiosqlite

from .migrations import ApplicationDatabase


@dataclass(frozen=True, slots=True)
class MediaAsset:
    """Safe metadata for one stored or omitted message attachment."""

    id: str
    message_id: str
    media_type: str
    mime_type: str | None
    size_bytes: int | None
    sha256: str | None
    storage_key: str | None
    status: str
    error_code: str | None
    stored_at: str


class MediaStorageError(RuntimeError):
    """A media storage operation failed a safety or filesystem check."""


class PrivateMediaStorage:
    """Opaque, owner-private media files with no user-controlled filesystem paths."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().absolute()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._assert_root()
        os.chmod(self.root, 0o700)

    def _assert_root(self) -> None:
        if self.root.is_symlink() or not self.root.is_dir():
            raise MediaStorageError("Media storage root must be a real directory")
        if self.root.stat().st_mode & 0o077:
            raise MediaStorageError("Media storage root permissions are not private")

    @staticmethod
    def _validate_key(key: str) -> None:
        if (
            not isinstance(key, str)
            or len(key) != 32
            or any(c not in "0123456789abcdef" for c in key)
        ):
            raise MediaStorageError("Invalid media storage key")

    def write(self, payload: bytes) -> tuple[str, str]:
        """Atomically persist bytes and return opaque key plus SHA-256."""
        if not isinstance(payload, bytes) or not payload:
            raise ValueError("Media payload must be non-empty bytes")
        self._assert_root()
        key = uuid.uuid4().hex
        temporary = self.root / f".{key}.tmp"
        target = self.root / f"{key}.bin"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(temporary, flags, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            os.chmod(target, 0o600)
            directory_fd = os.open(self.root, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        return key, hashlib.sha256(payload).hexdigest()

    @contextmanager
    def open_file(self, key: str) -> Iterator[BinaryIO]:
        """Open one opaque media object without following symlinks."""
        self._assert_root()
        self._validate_key(key)
        path = self.root / f"{key}.bin"
        flags = os.O_RDONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            descriptor = os.open(path, flags)
        except OSError as error:
            raise MediaStorageError("Media file is missing or unsafe") from error
        try:
            metadata = os.fstat(descriptor)
            if not stat.S_ISREG(metadata.st_mode):
                raise MediaStorageError("Media file is missing or unsafe")
            if path.resolve().parent != self.root.resolve():
                raise MediaStorageError("Media file escaped its configured root")
            with os.fdopen(descriptor, "rb") as stream:
                descriptor = -1
                yield stream
        finally:
            if descriptor >= 0:
                os.close(descriptor)

    def read(self, key: str) -> bytes:
        """Read one stored media object (for small callers/tests only)."""
        with self.open_file(key) as stream:
            return stream.read()

    def delete(self, key: str) -> None:
        self._assert_root()
        self._validate_key(key)
        path = self.root / f"{key}.bin"
        if path.is_symlink():
            raise MediaStorageError("Refusing to delete a symlink as media")
        path.unlink(missing_ok=True)


class MediaAssetRepository:
    """Persist attachment metadata without retaining reusable Telegram file IDs."""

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
    def _asset(row: aiosqlite.Row) -> MediaAsset:
        return MediaAsset(
            id=row["id"],
            message_id=row["message_id"],
            media_type=row["media_type"],
            mime_type=row["mime_type"],
            size_bytes=row["size_bytes"],
            sha256=row["sha256"],
            storage_key=row["storage_key"],
            status=row["status"],
            error_code=row["error_code"],
            stored_at=row["stored_at"],
        )

    async def get_for_message(self, message_id: str) -> MediaAsset | None:
        async with self._connection() as connection:
            async with connection.execute(
                "SELECT * FROM media_assets WHERE message_id = ?", (message_id,)
            ) as cursor:
                row = await cursor.fetchone()
        return self._asset(row) if row is not None else None

    async def total_stored_bytes(self) -> int:
        async with self._connection() as connection:
            async with connection.execute(
                "SELECT COALESCE(SUM(size_bytes), 0) FROM media_assets WHERE status = 'downloaded'"
            ) as cursor:
                row = await cursor.fetchone()
        return int(row[0]) if row else 0

    async def record(
        self,
        message_id: str,
        *,
        media_type: str,
        mime_type: str | None,
        size_bytes: int | None,
        sha256: str | None,
        storage_key: str | None,
        status: str,
        error_code: str | None,
        stored_at: str,
    ) -> MediaAsset:
        allowed = {"downloaded", "skipped_too_large", "skipped_quota", "unavailable", "failed"}
        if status not in allowed:
            raise ValueError("Unsupported media asset status")
        if status == "downloaded" and (not storage_key or not sha256 or not size_bytes):
            raise ValueError("Downloaded media requires storage key, checksum, and size")
        if status != "downloaded" and storage_key is not None:
            raise ValueError("Omitted media cannot have a storage key")
        identifier = str(uuid.uuid4())
        async with self._connection() as connection:
            await connection.execute(
                """
                INSERT INTO media_assets(
                    id, message_id, media_type, mime_type, size_bytes, sha256,
                    storage_key, status, error_code, stored_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(message_id) DO UPDATE SET
                    media_type = excluded.media_type, mime_type = excluded.mime_type,
                    size_bytes = excluded.size_bytes, sha256 = excluded.sha256,
                    storage_key = excluded.storage_key, status = excluded.status,
                    error_code = excluded.error_code, stored_at = excluded.stored_at
                """,
                (
                    identifier,
                    message_id,
                    media_type,
                    mime_type,
                    size_bytes,
                    sha256,
                    storage_key,
                    status,
                    error_code,
                    stored_at,
                ),
            )
            async with connection.execute(
                "SELECT * FROM media_assets WHERE message_id = ?", (message_id,)
            ) as cursor:
                row = await cursor.fetchone()
            await connection.commit()
        if row is None:
            raise RuntimeError("Media metadata could not be read after save")
        return self._asset(row)

    async def list_for_messages(self, message_ids: Iterable[str]) -> dict[str, MediaAsset]:
        identifiers = tuple(dict.fromkeys(message_ids))
        if not identifiers:
            return {}
        result: dict[str, MediaAsset] = {}
        async with self._connection() as connection:
            for offset in range(0, len(identifiers), 400):
                batch = identifiers[offset : offset + 400]
                placeholders = ",".join("?" for _ in batch)
                query = "SELECT * FROM media_assets WHERE message_id IN (" + placeholders + ")"  # nosec B608
                async with connection.execute(query, batch) as cursor:
                    for row in await cursor.fetchall():
                        result[row["message_id"]] = self._asset(row)
        return result

    async def list_expired(self, cutoff_at: str, limit: int = 200) -> tuple[MediaAsset, ...]:
        async with self._connection() as connection:
            async with connection.execute(
                """
                SELECT media_assets.* FROM media_assets
                JOIN messages ON messages.id = media_assets.message_id
                WHERE media_assets.status = 'downloaded'
                  AND (messages.collected_at < ? OR messages.deleted_at IS NOT NULL)
                ORDER BY messages.collected_at LIMIT ?
                """,
                (cutoff_at, limit),
            ) as cursor:
                rows = await cursor.fetchall()
        return tuple(self._asset(row) for row in rows)

    async def mark_expired(self, asset_id: str) -> None:
        async with self._connection() as connection:
            await connection.execute(
                """UPDATE media_assets SET status = 'expired', storage_key = NULL,
                   error_code = 'retention_expired' WHERE id = ? AND status = 'downloaded'""",
                (asset_id,),
            )
            await connection.commit()


class MediaRetentionExecutor:
    """Remove binary media whose parent message has expired or been deleted."""

    def __init__(self, repository: MediaAssetRepository, storage: PrivateMediaStorage) -> None:
        self.repository = repository
        self.storage = storage

    async def run_once(self, cutoff_at: str, limit: int = 200) -> int:
        assets = await self.repository.list_expired(cutoff_at, limit)
        completed = 0
        for asset in assets:
            if asset.storage_key is not None:
                self.storage.delete(asset.storage_key)
            await self.repository.mark_expired(asset.id)
            completed += 1
        return completed
