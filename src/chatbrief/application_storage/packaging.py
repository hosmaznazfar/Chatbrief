"""Deterministic, integrity-checked primary export ZIP packaging."""

from __future__ import annotations

import hashlib
import io
import json
import re
import stat
import zipfile
from dataclasses import dataclass
from typing import BinaryIO

from .exports import ExportJob, ExportJobState
from .staging import PrivateExportStaging, StagingError

_PACKAGE_FILES = ("README.md", "export.json", "export-report.json")
_ARCHIVE_NAME = "export.zip"
_MANIFEST_NAME = "manifest.json"
_EXPORT_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,80}")


class ExportPackageError(RuntimeError):
    """The primary export package could not be safely built or verified."""


@dataclass(frozen=True, slots=True)
class ExportPackage:
    """Verified metadata for a generated primary export archive."""

    filename: str
    size_bytes: int
    sha256: str
    files: tuple[str, ...]


def _canonical_json(payload: dict) -> bytes:
    return (
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode("utf-8")


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _readme(export_document: dict, report: dict) -> bytes:
    counts = report["counts"]
    lines = [
        "# ChatBrief export",
        "",
        f"- Export ID: `{export_document['export_id']}`",
        f"- Created at: {export_document['created_at']}",
        f"- Snapshot cutoff: {export_document['cutoff_at']}",
        f"- Result: **{report['result']}**",
        "",
        "## Included data",
        "",
        f"- Sources: {counts['sources']}",
        f"- Messages: {counts['messages']}",
        f"- Subscriptions: {counts['subscriptions']}",
        f"- Preferences: {counts['preferences']}",
        f"- Schedules: {counts['schedules']}",
        f"- Delivery history: {counts['delivery_history']}",
        "",
        "## Files",
        "",
        "- `export.json`: portable export data (schema version 1)",
        "- `export-report.json`: machine-readable counts, omissions, and warnings",
        "- `manifest.json`: SHA-256 checksums and byte sizes for the data files and this README",
        "",
        "## Limitations",
        "",
    ]
    if report["omissions"]:
        lines.extend(
            f"- **{item['category']}** ({item['reason_code']}): {item['message']}"
            for item in report["omissions"]
        )
    else:
        lines.append("- No omitted categories were reported.")
    if report["warnings"]:
        lines.extend(("", "## Warnings", ""))
        lines.extend(f"- {item['message']}" for item in report["warnings"])
    lines.extend(
        (
            "",
            "This archive contains the primary text/data export only. Message media metadata "
            "is represented in export.json. The separate media manifest is not included in "
            "this primary archive, and media binaries are not included in this package.",
            "",
            "Verify file integrity with the SHA-256 values in `manifest.json`.",
            "",
        )
    )
    return "\n".join(lines).encode("utf-8")


def _zip_info(filename: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(filename, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o600) << 16
    info.flag_bits |= 0x800
    return info


class ExportPackageBuilder:
    """Build and verify a deterministic primary ZIP in a private staging generation.

    The builder deliberately does not transition a job to READY. That state is
    reserved for a later delivery phase after Telegram confirms primary delivery.
    """

    def __init__(self, staging: PrivateExportStaging) -> None:
        self.staging = staging

    def build(self, job: ExportJob) -> ExportPackage:
        """Create and verify the primary ZIP without retaining archive bytes in RAM."""
        if job.state is not ExportJobState.PACKAGING:
            raise ExportPackageError("Only a PACKAGING export job can be packaged")
        if not job.staging_key:
            raise ExportPackageError("Packaging job has no published staging generation")
        if not _EXPORT_ID_PATTERN.fullmatch(job.export_id):
            raise ExportPackageError("Export ID is not safe for package metadata")

        try:
            export_document = self.staging.read_json(job.staging_key, "export.json")
            report = self.staging.read_json(job.staging_key, "export-report.json")
            self._validate_documents(job, export_document, report)
            readme = _readme(export_document, report)
            file_metadata = []
            for name in ("export.json", "export-report.json"):
                with self.staging.open_file(job.staging_key, name) as source:
                    digest = hashlib.sha256()
                    size = 0
                    while chunk := source.read(1024 * 1024):
                        digest.update(chunk)
                        size += len(chunk)
                file_metadata.append(
                    {"path": name, "size_bytes": size, "sha256": digest.hexdigest()}
                )
            file_metadata.append(
                {"path": "README.md", "size_bytes": len(readme), "sha256": _sha256(readme)}
            )
            manifest = {
                "schema_version": 1,
                "export_id": job.export_id,
                "algorithm": "sha256",
                "files": sorted(file_metadata, key=lambda item: item["path"]),
            }
            self.staging.write_generated_file(
                job.staging_key,
                _ARCHIVE_NAME,
                lambda stream: self._write_zip(stream, job.staging_key, readme, manifest),
            )
            size_bytes = self.staging.file_size(job.staging_key, _ARCHIVE_NAME)
            with self.staging.open_file(job.staging_key, _ARCHIVE_NAME) as archive:
                digest = hashlib.sha256()
                while chunk := archive.read(1024 * 1024):
                    digest.update(chunk)
                archive.seek(0)
                verified_files = self.verify(archive, expected_export_id=job.export_id)
                archive_sha256 = digest.hexdigest()
        except (StagingError, KeyError, TypeError, ValueError, zipfile.BadZipFile) as error:
            raise ExportPackageError("Primary export package failed validation") from error

        return ExportPackage(
            filename=_ARCHIVE_NAME,
            size_bytes=size_bytes,
            sha256=archive_sha256,
            files=verified_files,
        )

    @staticmethod
    def _validate_documents(job: ExportJob, export_document: dict, report: dict) -> None:
        if export_document.get("schema_version") != 1 or report.get("schema_version") != 1:
            raise ExportPackageError("Unsupported export document schema")
        if export_document.get("export_id") != job.export_id:
            raise ExportPackageError("Export document belongs to another job")
        if report.get("export_id") != job.export_id:
            raise ExportPackageError("Export report belongs to another job")
        if not isinstance(report.get("counts"), dict):
            raise ExportPackageError("Export report counts are missing")
        if not isinstance(report.get("omissions"), list) or not isinstance(
            report.get("warnings"), list
        ):
            raise ExportPackageError("Export report warnings or omissions are invalid")

    def _write_zip(
        self,
        stream: BinaryIO,
        staging_key: str,
        readme: bytes,
        manifest: dict,
    ) -> None:
        """Copy staged JSON files into ZIP in bounded chunks."""
        small_files = {"README.md": readme, _MANIFEST_NAME: _canonical_json(manifest)}
        with zipfile.ZipFile(
            stream, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
        ) as archive:
            for filename in sorted((*_PACKAGE_FILES[1:], "README.md", _MANIFEST_NAME)):
                info = _zip_info(filename)
                if filename in small_files:
                    archive.writestr(info, small_files[filename])
                    continue
                with self.staging.open_file(staging_key, filename) as source:
                    with archive.open(info, "w") as target:
                        while chunk := source.read(1024 * 1024):
                            target.write(chunk)

    @staticmethod
    def _validate_archive_members(infos: list[zipfile.ZipInfo]) -> tuple[str, ...]:
        names = [item.filename for item in infos]
        expected_names = {*_PACKAGE_FILES, _MANIFEST_NAME}
        if len(names) != len(set(names)) or set(names) != expected_names:
            raise ExportPackageError("ZIP contains missing, duplicate, or unexpected files")
        for info in infos:
            parts = info.filename.split("/")
            mode = info.external_attr >> 16
            if (
                info.filename.startswith("/")
                or "\\" in info.filename
                or any(part in {"", ".", ".."} for part in parts)
                or stat.S_ISLNK(mode)
                or not stat.S_ISREG(mode)
            ):
                raise ExportPackageError("ZIP contains an unsafe archive member")
        return tuple(sorted(names))

    @staticmethod
    def _validate_manifest(archive: zipfile.ZipFile, expected_export_id: str) -> None:
        manifest = json.loads(archive.read(_MANIFEST_NAME))
        if (
            manifest.get("schema_version") != 1
            or manifest.get("algorithm") != "sha256"
            or manifest.get("export_id") != expected_export_id
        ):
            raise ExportPackageError("ZIP manifest metadata is invalid")
        entries = manifest.get("files")
        if not isinstance(entries, list):
            raise ExportPackageError("ZIP manifest file list is invalid")
        actual_names = {item.get("path") for item in entries if isinstance(item, dict)}
        if len(entries) != len(_PACKAGE_FILES) or actual_names != set(_PACKAGE_FILES):
            raise ExportPackageError("ZIP manifest file list does not match archive")
        for entry in entries:
            digest = hashlib.sha256()
            size = 0
            with archive.open(entry["path"]) as member:
                while chunk := member.read(1024 * 1024):
                    digest.update(chunk)
                    size += len(chunk)
            if entry.get("size_bytes") != size or entry.get("sha256") != digest.hexdigest():
                raise ExportPackageError("ZIP member checksum or size mismatch")
        with archive.open("export.json") as export_stream:
            export_document = json.load(export_stream)
        if export_document.get("export_id") != expected_export_id:
            raise ExportPackageError("ZIP export document belongs to another job")

    @staticmethod
    def verify(archive_bytes: bytes | BinaryIO, *, expected_export_id: str) -> tuple[str, ...]:
        """Reject corrupt, unsafe, duplicate, or checksum-mismatched ZIP members."""
        try:
            source = io.BytesIO(archive_bytes) if isinstance(archive_bytes, bytes) else archive_bytes
            source.seek(0)
            with zipfile.ZipFile(source, "r") as archive:
                names = ExportPackageBuilder._validate_archive_members(archive.infolist())
                if archive.testzip() is not None:
                    raise ExportPackageError("ZIP CRC validation failed")
                ExportPackageBuilder._validate_manifest(archive, expected_export_id)
                return names
        except (
            zipfile.BadZipFile,
            json.JSONDecodeError,
            KeyError,
            TypeError,
            AttributeError,
        ) as error:
            raise ExportPackageError("ZIP archive is corrupt or has an invalid manifest") from error
