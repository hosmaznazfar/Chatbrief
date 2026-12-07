"""Build a separate deterministic ZIP for authorized, retained media binaries."""

from __future__ import annotations

import hashlib
import io
import json
import re
import stat
import zipfile
from typing import BinaryIO

from .media import PrivateMediaStorage
from .snapshot import ExportSnapshot
from .staging import PrivateExportStaging


class MediaPackageError(RuntimeError):
    """The optional media archive could not be built or verified."""


class MediaPackageTooLargeError(MediaPackageError):
    """The generated companion archive exceeds Telegram's upload limit."""


class MediaPackageBuilder:
    """Create media.zip independently from the primary text/data archive."""

    def __init__(self, staging: PrivateExportStaging, storage: PrivateMediaStorage) -> None:
        self.staging = staging
        self.storage = storage

    def build(
        self,
        staging_key: str,
        snapshot: ExportSnapshot,
        manifest: dict,
        *,
        max_archive_bytes: int = 50_000_000,
    ) -> int:
        """Stream manifest-listed binaries into a deterministic archive."""
        entries = manifest.get("items")
        if not isinstance(entries, list):
            raise MediaPackageError("Media manifest item list is invalid")
        if not entries:
            return 0
        estimated_size = (
            sum(item.get("byte_size", 0) for item in entries) + len(entries) * 512 + 1_048_576
        )
        if estimated_size > max_archive_bytes:
            raise MediaPackageTooLargeError(
                "Media companion estimate exceeds configured Telegram upload limit"
            )
        sources = sorted(snapshot.sources, key=lambda item: (item.display_name.casefold(), item.id))
        source_refs = {source.id: f"src-{index:06d}" for index, source in enumerate(sources, 1)}
        messages = sorted(
            snapshot.messages,
            key=lambda item: (
                source_refs[item.source_id],
                item.source_timestamp or "",
                item.id,
            ),
        )
        message_by_ref = {f"msg-{index:06d}": message for index, message in enumerate(messages, 1)}
        files: list[tuple[str, str, int, str]] = []
        seen_paths: set[str] = set()
        for entry in entries:
            path = entry.get("archive_path")
            message = message_by_ref.get(entry.get("message_ref"))
            if (
                not isinstance(path, str)
                or re.fullmatch(
                    r"media/(images|videos|documents|audio)/media-[0-9]{6}(\.[a-z0-9]{1,8})?", path
                )
                is None
                or path in seen_paths
                or message is None
            ):
                raise MediaPackageError("Media manifest contains an unsafe or unknown file")
            seen_paths.add(path)
            asset = next(
                (item for item in message.media_assets if item.status == "downloaded"), None
            )
            if (
                asset is None
                or asset.storage_key is None
                or asset.sha256 is None
                or asset.size_bytes is None
            ):
                raise MediaPackageError("Media manifest references a missing binary")
            if entry.get("byte_size") != asset.size_bytes or entry.get("sha256") != asset.sha256:
                raise MediaPackageError("Media manifest size or checksum is invalid")
            files.append((path, asset.storage_key, asset.size_bytes, asset.sha256))

        portable_manifest = manifest
        readme = (
            "# ChatBrief media companion\n\n"
            "This archive contains only authorized, retained media binaries listed in "
            "`media-manifest.json`. Paths are generated and do not preserve source filenames.\n\n"
            "The manifest has its own schema version, independent of the primary export schema. "
            "Each item links to a message in the primary export through an export-local "
            "reference.\n"
        ).encode("utf-8")
        manifest_bytes = (
            json.dumps(portable_manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            + "\n"
        ).encode("utf-8")
        self.staging.write_generated_file(
            staging_key,
            "media.zip",
            lambda stream: self._write_zip(stream, files, readme, manifest_bytes),
        )
        archive_size = self.staging.file_size(staging_key, "media.zip")
        if archive_size > max_archive_bytes:
            self.staging.delete_file(staging_key, "media.zip")
            raise MediaPackageTooLargeError(
                "Media companion exceeds configured Telegram upload limit"
            )
        with self.staging.open_file(staging_key, "media.zip") as archive_stream:
            self.verify(archive_stream, portable_manifest)
        return archive_size

    def _write_zip(
        self,
        stream: BinaryIO,
        files: list[tuple[str, str, int, str]],
        readme: bytes,
        manifest_bytes: bytes,
    ) -> None:
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
            for path, payload in (("README.md", readme), ("media-manifest.json", manifest_bytes)):
                archive.writestr(self._zip_info(path), payload)
            for path, storage_key, expected_size, expected_hash in sorted(files):
                digest = hashlib.sha256()
                total = 0
                with self.storage.open_file(storage_key) as source, archive.open(
                    self._zip_info(path), "w", force_zip64=True
                ) as target:
                    while chunk := source.read(1024 * 1024):
                        digest.update(chunk)
                        total += len(chunk)
                        target.write(chunk)
                if total != expected_size or digest.hexdigest() != expected_hash:
                    raise MediaPackageError(
                        "Stored media size or checksum does not match metadata"
                    )

    @staticmethod
    def _zip_info(path: str) -> zipfile.ZipInfo:
        info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.create_system = 3
        info.external_attr = (stat.S_IFREG | 0o600) << 16
        info.flag_bits |= 0x800
        return info

    @staticmethod
    def verify(payload: bytes | BinaryIO, manifest: dict) -> tuple[str, ...]:
        source = io.BytesIO(payload) if isinstance(payload, bytes) else payload
        try:
            with zipfile.ZipFile(source, "r") as archive:
                names = archive.namelist()
                if len(names) != len(set(names)) or not {
                    "README.md",
                    "media-manifest.json",
                }.issubset(names):
                    raise MediaPackageError("Media ZIP has duplicate members or no manifest/readme")
                for name in names:
                    if (
                        name.startswith("/")
                        or "\\" in name
                        or any(part in {"", ".", ".."} for part in name.split("/"))
                    ):
                        raise MediaPackageError("Media ZIP contains an unsafe path")
                with archive.open("media-manifest.json") as manifest_stream:
                    stored = json.load(manifest_stream)
                if stored != manifest:
                    raise MediaPackageError("Media ZIP manifest does not match staged metadata")
                expected = {entry["archive_path"] for entry in manifest["items"]}
                if set(names) != expected | {"README.md", "media-manifest.json"}:
                    raise MediaPackageError("Media ZIP members do not match manifest")
                for entry in manifest["items"]:
                    digest = hashlib.sha256()
                    total = 0
                    with archive.open(entry["archive_path"]) as member:
                        while chunk := member.read(1024 * 1024):
                            digest.update(chunk)
                            total += len(chunk)
                    if total != entry["byte_size"] or digest.hexdigest() != entry["sha256"]:
                        raise MediaPackageError("Media ZIP checksum or size mismatch")
                return tuple(sorted(names))
        except (zipfile.BadZipFile, KeyError, TypeError, ValueError) as error:
            raise MediaPackageError("Media ZIP failed integrity validation") from error
