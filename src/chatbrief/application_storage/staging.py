"""Private, generation-isolated staging for export payloads."""

from __future__ import annotations

import json
import os
import re
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, BinaryIO

_KEY_PATTERN = re.compile(r"[a-f0-9]{32}")
_ALLOWED_FILES = {
    "export.json",
    "export-report.json",
    "media-manifest.json",
    "README.md",
    "manifest.json",
    "export.zip",
    "media.zip",
}


class StagingError(RuntimeError):
    """A staging operation could not be completed safely."""


class PrivateExportStaging:
    """Store export artifacts in owner-private, generation-isolated directories."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().absolute()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.root.is_symlink() or not self.root.is_dir():
            raise StagingError("Export staging root must be a real directory")
        os.chmod(self.root, 0o700)
        if self.root.stat().st_mode & 0o077:
            raise StagingError("Export staging root permissions are not private")

    def _assert_root(self) -> None:
        if self.root.is_symlink() or not self.root.is_dir():
            raise StagingError("Export staging root must remain a real directory")
        if self.root.stat().st_mode & 0o077:
            raise StagingError("Export staging root permissions are not private")

    def create_generation(self) -> str:
        """Create and return an opaque key for one lease generation."""
        self._assert_root()
        key = uuid.uuid4().hex
        path = self.root / key
        path.mkdir(mode=0o700)
        os.chmod(path, 0o700)
        return key

    def _directory(self, key: str) -> Path:
        self._assert_root()
        if not isinstance(key, str) or _KEY_PATTERN.fullmatch(key) is None:
            raise StagingError("Invalid export staging key")
        path = self.root / key
        if path.is_symlink() or not path.is_dir():
            raise StagingError("Export staging generation does not exist")
        if path.resolve().parent != self.root.resolve():
            raise StagingError("Export staging path escaped its configured root")
        return path

    @staticmethod
    def _validate_filename(filename: str) -> None:
        if filename not in _ALLOWED_FILES:
            raise StagingError("Unsupported export staging filename")

    def write_generated_file(
        self, key: str, filename: str, writer: Callable[[BinaryIO], None]
    ) -> None:
        """Atomically generate a private file; writer receives a binary stream."""
        self._validate_filename(filename)
        directory = self._directory(key)
        target = directory / filename
        temporary = directory / f".{filename}.{uuid.uuid4().hex}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(temporary, flags, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                writer(stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            os.chmod(target, 0o600)
            directory_fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except Exception:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def write_json(self, key: str, filename: str, payload: dict[str, Any]) -> None:
        """Atomically write one canonical JSON document with mode 0600."""
        self._validate_filename(filename)

        def write(stream: BinaryIO) -> None:
            text = (
                json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                + "\n"
            )
            stream.write(text.encode("utf-8"))

        self.write_generated_file(key, filename, write)

    @contextmanager
    def open_file(self, key: str, filename: str) -> Iterator[BinaryIO]:
        """Open a validated staged artifact for bounded-memory streaming."""
        self._validate_filename(filename)
        path = self._directory(key) / filename
        if path.is_symlink() or not path.is_file():
            raise StagingError("Export staging document is missing or unsafe")
        with path.open("rb") as stream:
            yield stream

    def file_size(self, key: str, filename: str) -> int:
        """Return the size of a validated staged artifact without reading it."""
        with self.open_file(key, filename) as stream:
            return os.fstat(stream.fileno()).st_size

    def read_bytes(self, key: str, filename: str) -> bytes:
        """Read a regular, non-symlink artifact from one validated generation."""
        with self.open_file(key, filename) as stream:
            return stream.read()

    def read_json(self, key: str, filename: str) -> dict[str, Any]:
        """Read a validated export document for later phases."""
        try:
            payload = json.loads(self.read_bytes(key, filename))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise StagingError("Export staging document is not valid JSON") from error
        if not isinstance(payload, dict):
            raise StagingError("Export staging document must contain a JSON object")
        return payload

    def delete_file(self, key: str, filename: str) -> None:
        """Remove one allowed artifact from a validated private generation."""
        self._validate_filename(filename)
        directory = self._directory(key)
        path = directory / filename
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise StagingError("Export staging artifact is unsafe")
        path.unlink(missing_ok=True)

    def delete_generation(self, key: str) -> None:
        """Delete one validated generation; an already-removed generation is success."""
        self._assert_root()
        if not isinstance(key, str) or _KEY_PATTERN.fullmatch(key) is None:
            raise StagingError("Invalid export staging key")
        candidate = self.root / key
        # Idempotency is required because a process may crash after unlinking the
        # directory but before acknowledging its durable cleanup task.
        if not candidate.exists() and not candidate.is_symlink():
            return
        directory = self._directory(key)
        for child in directory.iterdir():
            if child.is_symlink() or not child.is_file():
                raise StagingError("Unexpected object in private export staging")
            child.unlink()
        directory.rmdir()
