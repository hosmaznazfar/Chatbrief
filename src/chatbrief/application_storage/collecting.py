"""Queued-to-collecting transition and deterministic export snapshot staging."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from .digest_scheduling import DigestSchedule, DigestScheduleRepository
from .exports import ExportJob, ExportJobState, ExportRepository
from .media import PrivateMediaStorage
from .media_packaging import MediaPackageBuilder, MediaPackageTooLargeError
from .snapshot import (
    ExportSnapshot,
    ExportSnapshotRepository,
    SnapshotAuthorizationError,
    SnapshotStateChangedError,
    SnapshotUserNotFoundError,
)
from .staging import PrivateExportStaging
from .worker import ExportLeaseLostError


class CollectingLeaseLostError(ExportLeaseLostError):
    """Raised when a collecting attempt no longer owns its job generation."""


class MissingRetentionBoundaryError(RuntimeError):
    """An export job has no request-time retention boundary persisted."""


def calculate_retention_start_at(cutoff_at: str, retention_days: int) -> str:
    """Calculate the immutable lower boundary from the configured retention policy."""
    if (
        isinstance(retention_days, bool)
        or not isinstance(retention_days, int)
        or not 1 <= retention_days <= 3650
    ):
        raise ValueError("retention_days must be an integer from 1 to 3650")
    cutoff = datetime.fromisoformat(cutoff_at.replace("Z", "+00:00"))
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:
        raise ValueError("cutoff_at must include a timezone")
    return (cutoff.astimezone(timezone.utc) - timedelta(days=retention_days)).isoformat()


def _utc(value: str) -> str:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Export timestamps must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


_MEDIA_DIRECTORIES = {
    "image": "images",
    "video": "videos",
    "document": "documents",
    "audio": "audio",
}
_MEDIA_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/webm": ".webm",
    "audio/mpeg": ".mp3",
    "audio/ogg": ".ogg",
    "audio/mp4": ".m4a",
    "audio/wav": ".wav",
    "application/pdf": ".pdf",
    "text/plain": ".txt",
    "application/zip": ".zip",
}


def _ordered_messages(snapshot: ExportSnapshot) -> tuple[list, dict[str, str]]:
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
    return messages, source_refs


def _media_omission_reason(message) -> str:
    if message.media_type not in _MEDIA_DIRECTORIES:
        return "unsupported"
    if not message.media_assets:
        return "missing_content"
    status = message.media_assets[0].status
    return {
        "skipped_too_large": "size_limit",
        "skipped_quota": "unavailable",
        "failed": "unavailable",
        "unavailable": "unavailable",
        "expired": "expired",
    }.get(status, "missing_content")


def _build_documents(
    job: ExportJob, snapshot: ExportSnapshot, schedule: DigestSchedule | None = None
) -> tuple[dict, dict, dict]:
    """Build deterministic export documents and a privacy-safe media manifest."""
    sources = sorted(snapshot.sources, key=lambda item: (item.display_name.casefold(), item.id))
    source_refs = {source.id: f"src-{index:06d}" for index, source in enumerate(sources, 1)}
    source_records = [
        {
            "source_ref": source_refs[source.id],
            "platform": source.platform,
            "display_name": source.display_name,
        }
        for source in sources
    ]
    subscriptions = sorted(
        snapshot.subscriptions,
        key=lambda item: (source_refs[item.source_id], item.created_at, item.updated_at),
    )
    subscription_records = [
        {
            "source_ref": source_refs[item.source_id],
            "state": item.state,
            "created_at": _utc(item.created_at),
            "updated_at": _utc(item.updated_at),
        }
        for item in subscriptions
    ]
    messages, _ = _ordered_messages(snapshot)
    message_records: list[dict[str, object]] = []
    media_manifest_items: list[dict[str, object]] = []
    media_omissions: dict[str, int] = {}
    media_bytes = 0
    for index, item in enumerate(messages, 1):
        message_ref = f"msg-{index:06d}"
        record: dict[str, object] = {
            "message_ref": message_ref,
            "source_ref": source_refs[item.source_id],
            "text": item.text,
        }
        if item.source_timestamp is not None:
            record["timestamp"] = _utc(item.source_timestamp)
        if item.has_media:
            asset = next(
                (asset for asset in item.media_assets if asset.status == "downloaded"), None
            )
            if (
                asset is not None
                and item.media_type in _MEDIA_DIRECTORIES
                and asset.storage_key
                and asset.sha256
                and asset.size_bytes
            ):
                media_index = len(media_manifest_items) + 1
                media_ref = f"media-{media_index:06d}"
                directory = _MEDIA_DIRECTORIES[item.media_type]
                extension = _MEDIA_EXTENSIONS.get(asset.mime_type or "", "")
                archive_path = f"media/{directory}/{media_ref}{extension}"
                entry: dict[str, object] = {
                    "media_ref": media_ref,
                    "message_ref": message_ref,
                    "archive_path": archive_path,
                    "category": item.media_type,
                    "byte_size": asset.size_bytes,
                    "sha256": asset.sha256,
                }
                if asset.mime_type is not None:
                    entry["mime_type"] = asset.mime_type
                media_manifest_items.append(entry)
                media_bytes += asset.size_bytes
                record["media"] = {"media_refs": [media_ref]}
            else:
                reason = _media_omission_reason(item)
                media_omissions[reason] = media_omissions.get(reason, 0) + 1
        message_records.append(record)

    created_at = _utc(job.created_at)
    media_manifest = {
        "schema_version": 1,
        "export_id": job.export_id,
        "created_at": created_at,
        "items": media_manifest_items,
    }
    schedule_records = []
    if schedule is not None:
        schedule_records.append(
            {
                "cadence": schedule.cadence,
                "enabled": schedule.enabled,
                "local_time": schedule.local_time,
                "timezone": schedule.timezone,
                "weekday": schedule.weekday,
                "next_run_at": schedule.next_run_at,
                "last_run_at": schedule.last_run_at,
                "updated_at": _utc(schedule.updated_at),
            }
        )
    export_document = {
        "schema_version": 1,
        "export_id": job.export_id,
        "created_at": created_at,
        "cutoff_at": _utc(job.cutoff_at),
        "preferences": {},
        "schedules": schedule_records,
        "subscriptions": subscription_records,
        "delivery_history": [],
        "sources": source_records,
        "messages": message_records,
    }
    omissions = [
        {
            "category": item.category,
            "reason_code": item.reason_code,
            "count": item.count,
            "message": item.explanation,
        }
        for item in snapshot.omissions
    ]
    for reason, count in sorted(media_omissions.items()):
        message = {
            "size_limit": "Some media attachments exceeded the configured per-file limit.",
            "unavailable": (
                "Some media attachments could not be downloaded or exceeded the storage quota."
            ),
            "expired": "Some media attachments expired under the archive retention policy.",
            "unsupported": (
                "Some Telegram media payloads are not binary-exportable in this version."
            ),
            "missing_content": "Some retained media messages have no available binary content.",
        }[reason]
        omissions.append(
            {
                "category": "media",
                "reason_code": reason,
                "count": count,
                "message": message,
            }
        )
    omissions.append(
        {
            "category": "delivery_history",
            "reason_code": "not_exportable",
            "count": 1,
            "message": "Legacy delivery tracking is not a safe user-scoped export source.",
        }
    )
    warnings = [
        {
            "code": "personal_preferences_not_configured",
            "message": (
                "No additional user-scoped preferences are configured; "
                "global operator settings are excluded."
            ),
        },
        {
            "code": "delivery_history_not_exported",
            "message": "Legacy delivery tracking contains Telegram transport identifiers and is excluded.",
        },
    ]
    report = {
        "schema_version": 1,
        "export_id": job.export_id,
        "created_at": created_at,
        "result": "complete_with_omissions" if omissions else "complete",
        "counts": {
            "preferences": 0,
            "schedules": len(schedule_records),
            "subscriptions": len(subscription_records),
            "delivery_history": 0,
            "sources": len(source_records),
            "messages": len(message_records),
            "media_files": len(media_manifest_items),
            "media_bytes": media_bytes,
            "omitted_media_items": sum(media_omissions.values()),
        },
        "omissions": omissions,
        "warnings": warnings,
    }
    _validate_documents(export_document, report, media_manifest)
    _validate_media_manifest(job, export_document, media_manifest)
    if report["counts"]["media_bytes"] != sum(
        item["byte_size"] for item in media_manifest["items"]
    ):
        raise ValueError("Media report byte count does not match included binaries")
    if report["counts"]["omitted_media_items"] != sum(
        item["count"] for item in report["omissions"] if item["category"] == "media"
    ):
        raise ValueError("Media report omission count does not match omission records")
    return export_document, report, media_manifest


def _validate_media_manifest(job: ExportJob, export_document: dict, manifest: dict) -> None:
    if set(manifest) != {"schema_version", "export_id", "created_at", "items"}:
        raise ValueError("Media manifest fields are invalid")
    if (
        manifest["schema_version"] != 1
        or manifest["export_id"] != job.export_id
        or manifest["created_at"] != export_document["created_at"]
    ):
        raise ValueError("Media manifest metadata is invalid")
    items = manifest["items"]
    if not isinstance(items, list):
        raise ValueError("Media manifest items must be a list")
    refs: set[str] = set()
    paths: set[str] = set()
    message_refs = {message["message_ref"] for message in export_document["messages"]}
    for item in items:
        if set(item) - {
            "media_ref",
            "message_ref",
            "archive_path",
            "category",
            "mime_type",
            "byte_size",
            "sha256",
        }:
            raise ValueError("Media manifest item contains private or unknown fields")
        if (
            item.get("message_ref") not in message_refs
            or item.get("category") not in _MEDIA_DIRECTORIES
            or not isinstance(item.get("media_ref"), str)
            or not isinstance(item.get("byte_size"), int)
            or isinstance(item.get("byte_size"), bool)
            or item["byte_size"] <= 0
            or not isinstance(item.get("sha256"), str)
            or len(item["sha256"]) != 64
        ):
            raise ValueError("Media manifest item metadata is invalid")
        media_ref = item["media_ref"]
        path = item.get("archive_path")
        if (
            not isinstance(media_ref, str)
            or re.fullmatch(r"media-[0-9]{6}", media_ref) is None
            or media_ref in refs
            or path in paths
            or not isinstance(path, str)
        ):
            raise ValueError("Media manifest references or paths are duplicated or invalid")
        expected_path = re.fullmatch(
            rf"media/{_MEDIA_DIRECTORIES[item['category']]}/{re.escape(media_ref)}(\.[a-z0-9]{{1,8}})?",
            path,
        )
        if expected_path is None:
            raise ValueError("Media manifest archive path is unsafe")
        mime_type = item.get("mime_type")
        if mime_type is not None and (
            not isinstance(mime_type, str)
            or re.fullmatch(r"[a-z0-9.+-]+/[a-z0-9.+-]+", mime_type) is None
        ):
            raise ValueError("Media manifest MIME type is invalid")
        refs.add(media_ref)
        paths.add(path)


def _validate_documents(export_document: dict, report: dict, media_manifest: dict) -> None:
    required = {
        "schema_version",
        "export_id",
        "created_at",
        "cutoff_at",
        "preferences",
        "schedules",
        "subscriptions",
        "delivery_history",
        "sources",
        "messages",
    }
    if set(export_document) != required:
        raise ValueError("Export document does not match schema-v1 top-level fields")
    if export_document["schema_version"] != 1 or report["schema_version"] != 1:
        raise ValueError("Unsupported export schema version")
    if (export_document["export_id"], export_document["created_at"]) != (
        report["export_id"],
        report["created_at"],
    ):
        raise ValueError("Export and report metadata do not match")
    source_refs = [item["source_ref"] for item in export_document["sources"]]
    if len(source_refs) != len(set(source_refs)):
        raise ValueError("Duplicate source references in export")
    source_ref_set = set(source_refs)
    for record in (*export_document["subscriptions"], *export_document["messages"]):
        if record["source_ref"] not in source_ref_set:
            raise ValueError("Export record references an unknown source")
    message_refs = [item["message_ref"] for item in export_document["messages"]]
    if len(message_refs) != len(set(message_refs)):
        raise ValueError("Duplicate message references in export")
    for category in (
        "preferences",
        "schedules",
        "subscriptions",
        "delivery_history",
        "sources",
        "messages",
    ):
        expected = (
            len(export_document[category]) if isinstance(export_document[category], list) else 0
        )
        if report["counts"][category] != expected:
            raise ValueError("Export report counts do not match exported records")
    _validate_media_records(export_document, report, media_manifest)


def _validate_media_records(export_document: dict, report: dict, media_manifest: dict) -> None:
    media_refs: list[str] = []
    for message in export_document["messages"]:
        media = message.get("media")
        if media is None:
            continue
        if not isinstance(media, dict) or set(media) != {"media_refs"}:
            raise ValueError("Export message media references are invalid")
        refs = media["media_refs"]
        if not isinstance(refs, list) or not refs or any(not isinstance(ref, str) for ref in refs):
            raise ValueError("Export message media references are invalid")
        media_refs.extend(refs)
    manifest_refs = [item["media_ref"] for item in media_manifest["items"]]
    if (
        len(media_refs) != len(set(media_refs))
        or set(media_refs) != set(manifest_refs)
        or len(media_refs) != report["counts"]["media_files"]
    ):
        raise ValueError("Media manifest references do not match exported messages")


class QueuedToCollectingHandler:
    """Perform only the fenced QUEUED -> COLLECTING transition."""

    def __init__(self, repository: ExportRepository) -> None:
        self.repository = repository

    async def __call__(self, job: ExportJob) -> None:  # noqa: C901
        if job.state is not ExportJobState.QUEUED:
            raise ValueError("Queued transition handler received a non-queued job")
        if not job.lease_owner or job.lease_generation <= 0:
            raise ValueError("Queued job is missing its live lease identity")
        transitioned = await self.repository.transition_claimed_job(
            job.id,
            job.lease_owner,
            job.lease_generation,
            (ExportJobState.QUEUED,),
            ExportJobState.COLLECTING,
        )
        if transitioned is None:
            raise CollectingLeaseLostError("Export lease was lost before collection")


class CollectingPhaseHandler:
    """Build a fixed-cutoff export snapshot and publish it to private staging."""

    def __init__(
        self,
        snapshots: ExportSnapshotRepository,
        repository: ExportRepository,
        staging: PrivateExportStaging,
        *,
        media_storage: PrivateMediaStorage | None = None,
        max_media_archive_bytes: int = 50_000_000,
        clock: Callable[[], datetime] | None = None,
        digest_schedules: DigestScheduleRepository | None = None,
    ) -> None:
        self.snapshots = snapshots
        self.repository = repository
        self.staging = staging
        if (
            isinstance(max_media_archive_bytes, bool)
            or not 1 <= max_media_archive_bytes <= 50_000_000
        ):
            raise ValueError("max_media_archive_bytes must be between 1 and 50000000")
        self.media_storage = media_storage
        self.max_media_archive_bytes = max_media_archive_bytes
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.digest_schedules = digest_schedules

    async def __call__(self, job: ExportJob) -> None:  # noqa: C901
        if job.state is not ExportJobState.COLLECTING:
            raise ValueError("Collecting handler received a job outside COLLECTING")
        if not job.lease_owner or job.lease_generation <= 0:
            raise ValueError("Collecting job is missing its live lease identity")
        if job.retention_start_at is None:
            raise MissingRetentionBoundaryError(
                "Export job has no request-time retention boundary; recreate the request"
            )

        try:
            snapshot = await self.snapshots.create_snapshot(
                job.owner_telegram_user_id,
                job.cutoff_at,
                retention_start_at=job.retention_start_at,
            )
        except (
            SnapshotAuthorizationError,
            SnapshotStateChangedError,
            SnapshotUserNotFoundError,
        ) as error:
            error_code = (
                "requester_missing"
                if isinstance(error, SnapshotUserNotFoundError)
                else "snapshot_authorization_changed"
            )
            invalidated = await self.repository.invalidate_claimed_job(
                job.id,
                job.lease_owner,
                job.lease_generation,
                error_code=error_code,
            )
            if invalidated is None:
                raise CollectingLeaseLostError(
                    "Export lease was lost during invalidation"
                ) from error
            return

        schedule = (
            await self.digest_schedules.get(job.owner_telegram_user_id)
            if self.digest_schedules is not None
            else None
        )
        export_document, report, media_manifest = _build_documents(job, snapshot, schedule)
        staging_key = self.staging.create_generation()
        try:
            self.staging.write_json(staging_key, "export.json", export_document)
            self.staging.write_json(staging_key, "export-report.json", report)
            self.staging.write_json(staging_key, "media-manifest.json", media_manifest)
            if media_manifest["items"]:
                if self.media_storage is None:
                    raise RuntimeError("Media binaries exist but media storage is not configured")
                try:
                    MediaPackageBuilder(self.staging, self.media_storage).build(
                        staging_key,
                        snapshot,
                        media_manifest,
                        max_archive_bytes=self.max_media_archive_bytes,
                    )
                except MediaPackageTooLargeError:
                    omitted_count = len(media_manifest["items"])
                    for record in export_document["messages"]:
                        record.pop("media", None)
                    report["counts"]["media_files"] = 0
                    report["counts"]["media_bytes"] = 0
                    report["counts"]["omitted_media_items"] += omitted_count
                    report["omissions"].append(
                        {
                            "category": "media",
                            "reason_code": "size_limit",
                            "count": omitted_count,
                            "message": (
                                "The combined media companion exceeded the configured "
                                "Telegram upload limit."
                            ),
                        }
                    )
                    media_manifest["items"] = []
                    _validate_documents(export_document, report, media_manifest)
                    _validate_media_manifest(job, export_document, media_manifest)
                    self.staging.write_json(staging_key, "export.json", export_document)
                    self.staging.write_json(staging_key, "export-report.json", report)
                    self.staging.write_json(staging_key, "media-manifest.json", media_manifest)
            transitioned = await self.repository.transition_claimed_job(
                job.id,
                job.lease_owner,
                job.lease_generation,
                (ExportJobState.COLLECTING,),
                ExportJobState.PACKAGING,
                updated_at=_utc(self.clock().isoformat()),
                updates={
                    "staging_key": staging_key,
                    "report_json": json.dumps(
                        report, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                    ),
                    "media_manifest_json": json.dumps(
                        media_manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                    ),
                },
            )
            if transitioned is None:
                raise CollectingLeaseLostError("Export lease was lost before staging publication")
        except asyncio.CancelledError:
            self.staging.delete_generation(staging_key)
            raise
        except Exception:
            self.staging.delete_generation(staging_key)
            raise
