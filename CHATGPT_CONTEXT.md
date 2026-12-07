# Chatbrief — persistent project context

## Current checkpoint — 2026-12-02

The current local branch is `refactor/chatbrief-package-layout` at `05a7d55` with uncommitted source, tests, documentation, lockfile, pre-commit updates, and Graphify output. The application-state schema is at migration 9, including a durable Telegram Bot API update checkpoint, private-source manager state, message-linked media-asset metadata, and per-user digest schedule preferences/run records. The collecting slice implements configurable 14-day-default `collected_at` retention, immutable request-time retention boundaries, active subscription snapshot records, lease-fenced invalidation with durable staging cleanup, private generation-isolated staging, queued/collecting handlers, and deterministic schema-v1 JSON/report serialization. The primary package builder adds README + ZIP + SHA-256 manifest, writes atomically into private staging, and verifies archive paths, file types, CRC, export identity, sizes, and checksums; it does not mark a job READY. Latest full `./pj check` after scheduled archive implementation: **869 passed, 7 skipped**, **88.23% coverage** (the unsupported-media regression and private-root overlap validation are included in this full check); `./pj check` passed Ruff lint/format, Pyright, and pytest. Pylint (**9.82/10** across the full `src/` and `tests/` trees), Bandit, Vulture, `pre-commit run --all-files`, and `git diff --check` passed. Graphify after scheduled archive implementation: **3,419 nodes, 8,599 edges, 133 communities**; zero missing/dangling endpoints, duplicate edges, or self-loops. The report is cluster-only; optional LLM label refresh was not run. Per-user daily/weekly archive schedules are now persisted and included in owner exports; other personal preferences and a portable historical delivery archive do not exist. Per-owner export attempts are persisted for operational recovery/status, while global operator settings and legacy delivery tracker IDs are excluded. Authorized Telegram media binaries are now captured during Bot API ingestion into a private opaque-key storage root. No Telegram file IDs or original filenames are persisted. Default limits are 20 MB per file, 1 GiB total storage, and 50 MB per delivered media companion ZIP. Retention maintenance removes binaries when parent messages expire or are deleted. Export collection emits media refs only for included binaries and builds a separate deterministic media ZIP with a portable manifest; the primary ZIP remains independent. Media delivery occurs only after primary confirmation, is tracked independently, and is never automatically resent after an ambiguous outcome. The primary Telegram delivery handler and durable `ExportCleanupExecutor` are implemented and tested; both are registered in the production `ExportRuntime` worker composition. Cleanup performs idempotent staging deletion and scheduled Telegram message deletion; retries are persisted with 1-minute-to-1-hour exponential backoff for known transient network/I/O errors, longer Telegram `retry_after` is honored, already-deleted messages count as success, and permanent/unclassified errors are abandoned. Cleanup executor tests are in `tests/test_application_cleanup.py`. The central Bot API update-ingestion slice is now implemented: sequential polling with per-update durable checkpointing, crash replay, normalized message/edit upserts, bot-membership access-state handling, and active-subscription/private-authorization checks. Public/private source registration, administrator verification, sharing, manager takeover, and subscription lifecycle commands are implemented. `/export`, `/export_status`, and `/cancel_export` now expose owner-scoped export creation/status and queued-only cancellation; `/export_recovery` now reconciles a received DELIVERY_UNKNOWN document only when the owner replies to the exact bot-sent document. It verifies bot sender, private chat, document filename, and export ID in the caption, then atomically persists the Telegram receipt and 24-hour cleanup task. Primary receipt reconciliation moves the job to READY; media receipt reconciliation resolves only the companion outcome. A missing document remains ambiguous; no blind resend. If receipt is reconciled after Telegram’s 48-hour deletion deadline, the owner must delete the document manually. Linked-session historical backfill remains future work. Stickers/other media types are intentionally not downloaded. Telegram edits that replace an attachment now refresh its private binary/checksum; edits that remove an attachment invalidate and delete the previous binary. Historical media backfill remains unsupported. Individual updates do not prove coverage intervals; Telegram's pending-update retention is limited, so downtime can leave explicit coverage gaps. Latest Graphify refresh after scheduled archive implementation: **3,419 nodes, 8,599 edges, 133 communities**; structural diagnostics are recorded below. Never backfill the legacy message-history database automatically.


Repository: https://github.com/hosmaznazfar/Chatbrief  
Active branch: `refactor/chatbrief-package-layout`  
Primary package: `src/chatbrief/`  
Python: `>=3.15` for the application package; `./pj` itself supports Python 3.14+; package/dependency manager: `uv`

## Historical project status — 2026-11-02

- Active branch: `refactor/chatbrief-package-layout`; fast-forward to the latest snapshot implementation before local validation.
- Package-layout/platform refactor and dependency upgrades are complete.
- Major architecture decisions and proposals are approved, including Telegram hybrid ingestion and Phase 1 export persistence. Do not reopen them without a concrete implementation contradiction.
- Application-state SQLite database foundation, migration runner, export schema, and startup integration are implemented and developer-validated. The optional legacy message-history database remains independent and unchanged.
- Export persistence Steps 3a–3b are implemented and developer-validated. Step 3b results: focused tests **119 passed**; Ruff lint and format passed; Pyright **0 errors, 0 warnings, 0 informations**; full suite **622 passed, 7 skipped**, coverage **94.07%**.
- Step 3c worker lease operations are implemented and developer-validated: atomic due-job claims, bounded lease expiry, generation increments, renewal/release, retry scheduling, and generation-fenced state transitions. Latest full suite: **627 passed, 7 skipped**, coverage **93.38%**; Ruff lint/format and Pyright passed.
- Step 3d fair per-user claim scheduling is implemented and developer-validated: focused tests **33 passed**, Ruff lint/format and Pyright passed, full suite **629 passed, 7 skipped**, coverage **93.39%**.
- Step 3e delivery-attempt lease fencing is implemented and developer-validated. Focused delivery/storage tests: **19 passed**; full suite: **631 passed, 7 skipped**, coverage **93.40%**; Ruff lint/format passed; Pyright **0 errors, 0 warnings, 0 informations**. Each new attempt persists its creating worker ID and lease generation; start/finish require a live matching lease.
- Step 4a adds an un-wired `ExportWorker` service with state-based injected handlers, bounded concurrency, lease heartbeats, stale-handler cancellation, retry backoff, and bounded graceful shutdown. Developer validation on 2026-11-02: Ruff lint passed, Ruff format reported **102 files already formatted**, Pyright reported **0 errors, 0 warnings, 0 informations**, and pytest collected **652 tests**, with **7 skipped** and **93.19% coverage**. The pasted output omitted pytest's final passed count, so do not invent it. Migration 4 establishes identity-only users, sources, technical access, explicit user authorizations, subscriptions, normalized messages, and collection-coverage tables. Step 4b-2 typed repositories are developer-tested: focused tests **62 passed**; full suite **658 passed, 7 skipped**, coverage **93.52%**; Pyright passed. One Ruff unused import and one Ruff-format issue were fixed in follow-up commits and need a rerun. Step 4b-3 implements `ExportSnapshotRepository`: active-subscription scope at fixed cutoff, explicit private-source authorization, Bot API-only ongoing access, rolling-retention boundary, cutoff/deletion filtering, privacy-safe message/source records, and Bot API coverage-gap omissions. Snapshot local validation is pending. Telethon remains for explicitly requested one-time historical backfill only, never as an ongoing-subscription fallback. Legacy message-history rows cannot safely serve export collection and must not be backfilled automatically. Real collection, packaging/delivery, cleanup, startup wiring, and user-facing export commands remain future work.
- Graphify is optional development tooling used to navigate code relationships; generated graph artifacts are not application features or a prerequisite for implementation. Verify source and tests directly.
- Continue in small dependency-ordered implementation slices, with focused tests and documentation updates.
## Read first

At the start of a new session, verify the repository and branch, then read:

1. `AI_README.md`
2. `docs/handover/current.md`
3. `FEATURE_IMPLEMENTATION_CHECKLIST.md`
4. `README.md`
5. `docs/AI_WORKFLOW.md`
6. `docs/GRAPHIFY.md`
7. Relevant ADRs in `docs/adr/`, plans in `docs/plans/`, and the current source/tests.

The handover is a snapshot, not proof of current state. GitHub does not expose the developer's local uncommitted work.

## Product and stack

Chatbrief is an asynchronous, AI-powered digest application. The current implementation collects Telegram messages, summarizes/groups them using configurable AI providers, and delivers digests. It also has scheduling, storage, extension hooks, and an optional MCP server. Bale is a future platform target, not an implemented adapter.

The repository includes:
- Python application/package under `src/chatbrief/`
- Root entry point/composition root: `main.py`
- Python dependencies and tool configuration: `pyproject.toml`, `uv.lock`
- Tests: `tests/`
- CI: `.github/workflows/ci.yml`
- Architecture decisions and plans: `docs/adr/`, `docs/plans/`

## Architectural decisions to preserve

- Domain/digest logic must not import or know Telegram/Bale SDK details.
- Platform adapters own authentication, fetching, sending, URL construction, and platform-specific behavior.
- `Message` contains intrinsic generic message data only; do not add platform-specific channel metadata to it.
- `Message.link` is the individual message link. Channel/source attribution is handled at the grouped digest/platform boundary.
- `MessageSource.get_channel_url(ChannelConfig)` owns channel URL generation; formatters must not parse Telegram URL syntax.
- Services receive `MessageSource` / `MessageSender` dependencies rather than constructing platform clients.
- `PlatformBuilder` and root `main.py` compose concrete platform services.
- `src/core.py` was removed after its responsibilities were migrated to focused modules.
- Keep the standard `src/chatbrief` package layout. Root `main.py` remains the executable composition root.
- Do not implement Bale configuration/credentials as if the adapter already exists.
- Keep existing ADRs authoritative; record material architecture changes explicitly.

## Approved target direction: hybrid Telegram ingestion

The approved future direction is documented in [docs/plans/telegram-hybrid-ingestion.md](docs/plans/telegram-hybrid-ingestion.md). This is a plan, not implemented functionality.

- The approved personal data export design is implemented as two Telegram-delivered ZIPs (primary text plus optional media), durable per-user asynchronous jobs, 24-hour initial availability, authorization checks, queued-only cancellation, restart recovery, and safe manual review for ambiguous delivery. Automatic `/export retry` remains intentionally unsupported because Telegram cannot prove whether an ambiguous upload was received.
- The primary `export.json` uses separate top-level data sections (preferences, schedules, subscriptions, delivery history, messages, and source relationship records) with explicit export-scoped relationships; exact fields and reference format remain in detailed schema design.
- Primary `export.json` has a top-level integer `schema_version` starting at `1`, independent of the Chatbrief app version; increment for incompatible export-format changes. Exact fields and compatibility rules remain open in schema design.
- `export-report.json` also has its own top-level integer `schema_version` starting at `1`, independent of both `export.json` and the Chatbrief app version; increment it for incompatible report-format changes. The two documents can evolve independently.
- Optional `media-manifest.json` also has its own top-level integer `schema_version` starting at `1`, independent of both primary-archive documents and the Chatbrief app version; increment it for incompatible manifest-format changes. All three export documents can evolve independently.
- Both export ZIPs use `README.md` (not `README.txt`). Each README explains archive contents/usage and the `schema_version` of each JSON document it contains, including that document versions evolve independently and increment for incompatible format changes.
- Export JSON schema compatibility is conservative and independent per document: adding optional fields is compatible; removing/renaming fields, changing existing field types, or changing existing field meanings/semantics requires incrementing that document's `schema_version`. Additional edge cases remain for detailed schema design.
- Export-job persistence uses a hybrid relational design: separate job, delivery-attempt, and cleanup-task records, with JSON for evolving metadata/reports and no ZIP binaries in the database. Exact schema details remain open.
- Export workers use database-backed renewable leases with atomic claims and stale-worker fencing, allowing bounded concurrent jobs for different users in the initial single application instance. Telegram send ambiguity still requires explicit `DeliveryUnknown` reconciliation; exact lease/concurrency values remain open.
- Export queue scheduling is fair across users, with FIFO order within each user's queue; scheduling state must survive restarts and work with leased atomic claims. No priority tiers initially.
- Export worker concurrency is configurable via a global export-specific setting (provisionally `export.max_concurrent_jobs`), with a conservative default chosen after resource inspection; it is separate from the per-user active-export rule and does not auto-scale.
- Export workers shut down cooperatively: stop new claims, allow a bounded grace period, stop at safe checkpoints, and preserve durable recovery/cleanup state. Never blindly resend an ambiguous Telegram delivery after shutdown.
- Export-job metadata is deleted when its lifecycle ends: on Ready expiry, or after cleanup for Cancelled/Failed/Invalidated jobs. Retain only minimal durable cleanup/reconciliation records while actionable; do not keep archives or long-term delivery history.
- Telegram document delivery uses at most three attempts (initial plus two retries) for transient failures, with exponential backoff from 5 to 30 seconds and Telegram `retry_after` respected when longer. Permanent failures are not retried; ambiguous results remain `DeliveryUnknown` and require reconciliation.
- Export-message deletion cleanup retries temporary failures with bounded exponential backoff from 1 minute to 1 hour, respects longer Telegram `retry_after` delays, and stops on permanent errors or the 48-hour deletion-window boundary. Persist next-retry state for restart recovery; this does not extend export availability.
- Export progress is queried through `/export status` with named states only; send no intermediate-state notifications or percentages. Notify only on primary export `Ready`, `Failed`, or `Invalidated`.
- Temporary export archives use a dedicated private staging directory (`0700` directories, `0600` files, Chatbrief service-account access only); rely on host disk encryption where available, add no application-managed archive-encryption keys initially, and delete temporary files promptly when no longer needed.
- Media ZIP entries use predefined category directories and deterministic generated basenames derived from export-local `media_ref` values, with only validated safe extensions where known. Do not preserve original filenames in the ZIP or manifest because they may contain personal/third-party information. Validate generated paths; resolve any collision deterministically without overwriting. Exact safe-extension mapping and path validation remain implementation-review items.
- Retry only clearly transient export failures (such as temporary network/service outages or rate limits). Invalid input/data, authorization/access failures, unsupported media, size rejection, and configuration errors are permanent; unknown errors fail safely without automatic retry. Preserve the separate Telegram send/deletion retry rules and ambiguous-delivery handling. Verify exact exception mapping and phase-specific retry limits against installed dependencies and architecture before implementation.
- If the complete primary text export alone exceeds the configured archive/upload limit, fail clearly; never truncate, split, or silently omit primary structured data/messages. Narrowing export scope is not part of the initial design unless separately approved.
- Account deletion cancels queued/running exports, removes staging files, and immediately invalidates Ready exports; best-effort delete delivered primary/media Telegram messages. Retain only minimum actionable deletion metadata independent of the deleted user record, then remove job/attempt/cleanup metadata when cleanup is complete or no longer actionable. Telegram deletion cannot revoke downloaded/forwarded copies.
- If an included source or retained data item is removed (including by retention cleanup) before all applicable export Telegram deliveries finish, invalidate the entire export, stop remaining work, and remove staging files; do not deliver a partial or stale snapshot. Unrelated removals do not affect the job. If the primary was already sent while optional media remains, best-effort delete already-delivered export documents under the approved cleanup policy and retain only actionable cleanup metadata. A fresh request uses a new cutoff/current authorization. Exact event hooks and race/cleanup integration remain open.

- Retain the existing `python-telegram-bot` and Telethon libraries and preserve the current implementation while evolving it incrementally.
- Use the central Bot API integration as the default for continuous ingestion; ordinary Chatbrief users must not need to link a personal Telegram account.
- Keep Telethon as an explicit, optional per-user integration for historical backfill from chats accessible to that user's account.
- Normalize both ingestion paths into the same platform-neutral message pipeline; digest generation must not depend on the collection mechanism.
- Separate Telegram chat access, per-user source subscriptions, digest preferences, and digest grouping.
- Deduplicate overlapping Bot API and Telethon collection using a stable Telegram message identity and persistent uniqueness constraint.
- Treat each Telethon session as a credential owned by exactly one Chatbrief user; secure it at rest and provide disconnect/revocation.
- Before implementation, inspect the current storage/digest lifecycle and single-user assumptions, then propose the minimum data-model and migration changes. Do not assume the final schema in advance.
- Preserve the storage-completeness guarantee: stored rows alone do not prove a collection window is complete. Track collection coverage before using stored messages as an authoritative lookback source.

The current implementation remains single-user and Telethon-backed until these planned phases are implemented and verified. Do not describe multi-user hybrid ingestion as an available feature.

## Current refactor status (2026-10-30)

The package/platform implementation migration is complete on `refactor/chatbrief-package-layout`. The developer confirmed that tests have passed and all package/dependency upgrades are complete. Major architecture decisions and proposals are approved; the project is in the implementation stage.

Completed:
- Migrated test imports to `chatbrief.*` and moved legacy `tests/test_core.py` behavior coverage into `tests/test_digest.py`.
- Added platform-builder tests and updated the shared test configuration to include `Platform.TELEGRAM`.
- Removed the obsolete platform factory; the standalone summarizer now obtains platform services through `PlatformBuilder`.
- Made `TelegramBot` require an injected `CommandService`; root `main.py` remains the application composition root.
- Updated `CommandService` to use injected `MessageSource` and `MessageSender` dependencies.
- Fixed the remaining type-checking-only legacy package import.
- Aligned coverage targets with the `chatbrief` package.
- Updated current README/config/Docker instructions, moved the default prompt template to the package path while preserving the legacy config sentinel, and archived the completed extensibility/storage plans.

Remaining:
- Review the committed changes in the developer's local checkout without overwriting local work.
- Wait for explicit authorization to run Ruff, Pyright, Pylint, Bandit, Vulture, and the full pytest suite.
- Fix any validation findings and record actual results before declaring the refactor complete.

Do not treat the historical pre-refactor test baseline as evidence that the current branch passes.

## Graphify — local CLI, pj automation, and Git-shared graph

Graphify is the selected optional code-graph tool. It runs locally as a standalone CLI; no Codex/editor skill, MCP server, or assistant-specific integration is part of this workflow.

- Operational guide: `docs/GRAPHIFY.md`.
- Full AI workflow: `docs/AI_WORKFLOW.md`.
- The local `./pj graph refresh` completed against this worktree after primary Telegram delivery changes: 2,909 nodes, 6,908 edges, 124 communities. Direct `graph.json` diagnostics found zero missing/dangling endpoints, duplicate edges, and self-loops. Graphify renamed 28 communities from their hubs; no LLM label refresh was run. The report is cluster-only, so corpus/file statistics are unavailable.
- Graphify query/path results are navigation aids only; some inferred paths connect through broad documentation nodes and were checked against source/tests. The report is cluster-only. The latest delivery-phase refresh renamed 28 communities from their hubs; optional LLM label refresh was not run. Generated graph files and the dated `graphify-out/2026-12-02/` curated backup remain uncommitted.
- `.graphify_analysis.json` and `.graphify_root` are currently tracked. Review their portability separately; they are not blockers for the package/platform implementation.
- Graphify is not an application dependency and is not part of `.pj/workflow.toml`. It must not enter `pyproject.toml`, `uv.lock`, Docker, or application startup.
- ChatGPT using GitHub reads committed artifacts on the selected branch and verifies relationships against source, tests, and ADRs. It cannot run the developer's local CLI or see uncommitted changes.
- Treat graph relationships as navigation aids; verify important relationships against current source and tests.

## Development workflow contract

Follow `docs/AI_WORKFLOW.md` for the developer's required sequence: inspect the code and graph; request `./pj graph refresh` and `./pj graph diff` at the start of each non-trivial feature/fix/review; review and commit the graph artifacts; research material design options and ask for the developer's decision; implement approved changes in small reviewed commits; update related documentation per step; and finalize migration/planning Markdown files after implementation. Do not skip decision gates or claim local Graphify execution from a GitHub-only session.

## Tooling and commands

Use `uv` and the committed lockfile. Configured tools include Ruff, Pyright, Pylint, Bandit, Vulture, pytest, pytest-cov, pytest-asyncio, and pre-commit. The project is Python-only; Python dependencies and tooling are managed with `uv`.

Do not add Graphify to the Python check pipeline: .pj/workflow.toml remains Python-only. Graphify is available through its separate optional pj graph command group.

## Project-local workflow

- `./pj` is a Python standard-library helper; it does not need a compiler or third-party Python package.
- The Python workflow prerequisites are Python 3.14+ and `uv`. Graphify is an optional separately installed CLI.
- `./pj doctor` checks the Python version, `uv` availability, and workflow configuration validity; it returns non-zero when a required prerequisite or configuration is missing/invalid.
- `.pj/workflow.toml` defines Ruff lint, Ruff format check, Pyright, and pytest, all executed through `uv run`.
- Do not add Rust/Cargo or Graphify to the Python check pipeline. The optional Graphify CLI is managed separately through pj graph commands.

## Safety

No automatic staging, committing, pushing, merging, deployment, publishing, or migrations. Ask before application-code changes when the task is exploratory or feature-oriented. For approved implementation, work in small reviewable phases and keep docs/checklist/handover aligned. Do not run tests before the current refactor is complete unless the developer changes that instruction.

## Export schema unknown-field handling — approved (Option A)

Consumers of `export.json`, `export-report.json`, and `media-manifest.json` ignore unrecognized fields instead of rejecting a document solely for containing them. This keeps consumers forward-compatible with optional fields added in compatible revisions. It does not relax validation of required fields, malformed values, or other schema constraints. Approved target behavior, not implemented; documentation-only.

## Export schema required-field handling — approved (Option A)

Consumers reject `export.json`, `export-report.json`, or `media-manifest.json` when a field required by that document's schema is missing; they do not silently substitute defaults. Optional fields may be absent according to their documented semantics. Exact required/optional field sets remain open for detailed schema design. Approved target behavior, not implemented; documentation-only.

## Export schema null-value handling — approved (Option A)

For `export.json`, `export-report.json`, and `media-manifest.json`, `null` is valid only for fields explicitly declared nullable by that document's schema; otherwise the document is invalid. An omitted optional field is distinct from an explicit `null`. Exact nullable field sets remain open for detailed schema design. Approved target behavior, not implemented; documentation-only.

## Unsupported export schema versions — approved (Option A)

Consumers reject any of `export.json`, `export-report.json`, or `media-manifest.json` whose `schema_version` they do not support, and report the unsupported version; they do not attempt best-effort parsing. Unknown fields are ignored only within a supported schema version. Approved target behavior, not implemented; documentation-only.

## Export JSON root shape — approved (Option A)

`export.json`, `export-report.json`, and `media-manifest.json` each require a top-level JSON object containing that document's `schema_version` and document-specific fields. Top-level arrays and scalar JSON values (including null) are invalid. Approved target behavior, not implemented; documentation-only.


### Duplicate JSON object keys — approved (Option A)

- Reject a JSON document if any object contains duplicate member names, at any nesting level.
- Treat duplicate keys as invalid input rather than relying on parser-specific behavior such as keeping the first or last value.
- Apply this rule independently to `export.json`, `export-report.json`, and `media-manifest.json`.
- This prevents ambiguous interpretation and inconsistent validation across parsers. Approved target behavior, not implemented; documentation-only; no application code, schema, migrations, or tests changed/run.


### `schema_version` value validation — approved (Option A)

- In `export.json`, `export-report.json`, and `media-manifest.json`, `schema_version` must be a JSON integer greater than zero.
- Reject zero, negative numbers, decimal/fractional values (including `1.0`), strings (including `"1"`), booleans, null, and any other non-integer or non-positive value.
- Do not coerce or normalize values into integers; validate the JSON value's actual type and value.
- Apply this rule independently to each document. Approved target behavior, not implemented; documentation-only; no application code, schema, migrations, or tests changed/run.


### Missing `schema_version` — approved (Option A)

- `export.json`, `export-report.json`, and `media-manifest.json` are invalid if the top-level `schema_version` field is missing.
- Consumers must not infer a default version, including version `1`.
- Apply this requirement independently to each document. Approved target behavior, not implemented; documentation-only; no application code, schema, migrations, or tests changed/run.


### JSON object member-name case sensitivity — approved (Option A)

- JSON object member names are case-sensitive; consumers match documented field names exactly (`schema_version` and `Schema_Version` are different names).
- A differently cased name does not satisfy a required field; the exact required spelling must be present.
- Apply at every object level in `export.json`, `export-report.json`, and `media-manifest.json`.
- Approved target behavior, not implemented; documentation-only; no application code, schema, migrations, or tests changed/run.


### JSON object member-name Unicode handling — approved (Option A)

- Compare JSON object member names by their exact Unicode code-point sequences; do not normalize before comparison.
- Visually identical names with different code-point sequences are distinct.
- Apply at every object level in `export.json`, `export-report.json`, and `media-manifest.json`, in addition to case-sensitive matching.
- Approved target behavior, not implemented; documentation-only; no application code, schema, migrations, or tests changed/run.


### JSON object member-name whitespace handling — approved default (Option A)

- Compare JSON object member names exactly; do not trim leading or trailing whitespace.
- Whitespace is part of the name: `" schema_version"` and `"schema_version "` do not match `schema_version` and cannot satisfy that required field.
- Apply at every object level in all three export JSON documents, alongside case-sensitive and exact Unicode code-point matching.
- Approved target behavior, not implemented; documentation-only; no application code, schema, migrations, or tests changed/run.



## Export schema conventions — working defaults

Use one opaque UUID `export_id` and common RFC 3339 UTC `created_at` across all included export JSON documents; `export.json` additionally records the request acceptance `cutoff_at`. Timestamps are UTC strings ending in `Z`, preserving sub-second precision where present. Relationships use export-local `src-`, `msg-`, and `media-` references, never internal/Telegram IDs; references are valid only within one export. Arrays and ZIP entries use deterministic ordering except where user-configured order is meaningful. Exact fields and shapes remain open. Recommended working defaults; not implemented.



## Export JSON document shapes — working defaults

In schema v1, require common metadata and all primary sections: `preferences` object; `schedules`, `subscriptions`, `delivery_history`, `messages`, and `sources` arrays. Empty sections are `{}`/`[]`, never omitted or null. Report structure: result, included-record counts, structured omissions, warnings. Media manifest lists only included files and records media/message references, safe ZIP-relative path, type/content type, byte size, and SHA-256. Validate shared export metadata, counts, ZIP paths, and references. Exact domain fields, author/privacy rules, and model alignment remain open; not implemented.



## Export report and media validation — working defaults

Report result is `complete` or `complete_with_omissions`; omissions carry stable reason codes, category, count, and explanation. Counts and byte sizes are non-negative integers. Media entries use SHA-256, exact uncompressed size, known MIME type when available, and predefined media categories. Archive paths are safe relative paths; filenames are sanitized and collisions receive deterministic suffixes. Manifest entries and ZIP binaries must match one-to-one. Source authorization revocation invalidates the export rather than being reported as an ordinary omission. Not implemented.



## Exported message privacy — approved

Export authorized retained message content/captions/timestamps, but no third-party profile data or identity fields (sender names/usernames/Telegram IDs, photos, phone numbers, participant/contact lists, forwarded/quoted author identities). No Telegram transport IDs. Message content remains exportable when authorized. Approved; not implemented.

## Export schema v1 message/source/media defaults — working recommendations

Repository inspection on `refactor/chatbrief-package-layout` found the current `Message` fields are text, sender, timestamp, link, channel_name, has_media, and media_type; the Telegram adapter derives sender names, Telegram links, and localized media labels. `ChannelConfig` has source id/name plus lookback/prompt/filter/group settings. `Settings` mixes user-facing preferences with operational values and target_user_id. Current storage is optional and is not the export-job store.

Working recommendations:
- Export authorized text/captions and source timestamps; exclude sender/author profile identity, Telegram IDs and links, and synthetic author references.
- Keep v1 message content plain text; do not invent entities, reply/forward/reaction/edit/deletion/service-event fields absent from the retained model.
- Use stable media categories, not localized labels. Media-only messages should not gain invented user-authored placeholder text; conversion of legacy placeholders remains a migration-design issue.
- Source records use a safe configured display label and platform only; no Telegram IDs, usernames, invite/deep links, internal keys, or sessions.
- Export an allowlist of user-owned preferences, not raw config. Exclude target_user_id, credentials, sessions, storage paths, internal class paths, and operational settings.
- Recommended media privacy: generated deterministic ZIP filenames based on export-local media refs; omit original filenames from the manifest.
- Recommended v1 purpose: archival/inspection snapshot, not automatic restore/import or account migration. Future import needs separate design.
- Exact v1 field mapping and legacy-data conversion remain open for Phase 1 migration proposal. No code/tests/migrations changed or run.

## Export report and media-only message semantics — working defaults

Repository inspection confirmed the current Telethon adapter synthesizes localized placeholder text (for example `[Photo]`) for media-only messages. This is display text, not author content. Recommended v1:
- Keep message `text` as retained plain text/caption; allow empty string for media-only messages. Never replace with a synthetic placeholder.
- Remove a legacy placeholder only when its synthetic origin is reliably known; if provenance is ambiguous, preserve stored text rather than risk deleting genuine authored text.
- A retained/authorized media-only message remains in the primary export even if its binary is unavailable. Manifest items represent only binaries actually included in the companion ZIP.
- Source event timestamp may be absent only if genuinely unavailable; never substitute export creation or collection time.
- Binary media categories: image, video, document, audio. Poll/location/other interactive or service payloads are not media binaries in v1; report unsupported eligible payloads as media omissions when applicable.
- Do not export a `has_media` flag that implies a binary was included. Message-to-media refs point only to actual companion ZIP items; manifest is authoritative.

Report recommendations:
- Omission reason codes: `expired`, `unavailable`, `unsupported`, `size_limit`, `missing_content`, `not_exportable`. Remove `unsafe_filename`: original filenames are never used. Unsafe filesystem inputs are never read and are reported as `not_exportable` if otherwise eligible.
- Omission categories: preferences, schedules, subscriptions, delivery_history, messages, media. Aggregate by reason/category with positive count and safe explanatory message; no private IDs, paths, filenames, or omitted content.
- `complete_with_omissions` only when eligible requested content is actually absent. Naturally empty categories are not omissions; invalidated/failed jobs do not produce a successful report.
- Fixed non-negative included counts: preferences, schedules, subscriptions, delivery_history, messages, sources, media_files, media_bytes; include omitted_media_items only when known. Counts describe actual archive contents.
- Warnings are structured `{code,message}`; initial codes: `legacy_media_placeholder_removed`, `media_metadata_incomplete`, `timestamp_unavailable`. Warnings alone do not change result; no source text, identifiers, filenames, paths, traces, or secrets in warning messages.
- These are recommended schema semantics, not implemented. Legacy placeholder provenance and exact field mapping remain Phase 1 migration-design items. No code/tests/migrations changed or run.

## Export preference/source field allowlist — working defaults

- Export only requesting-user-owned, user-meaningful values; never copy current single-user/global config wholesale.
- Potential typed preferences include lookback, output language, digest mode, emoji/statistics choices, topic deduplication, and user-owned digest-group definitions, only when actually stored per user in the future domain model.
- Subscription records may carry the requester's own source-specific lookback, digest-group assignment, and authored prompt override where user-owned. Preserve that prompt text as data.
- Do not export prompt-template paths, composer/filter Python class paths, arbitrary filter dictionaries, executable/plugin code, credentials, provider API keys, service endpoints, deployment limits, timeouts, global model/runtime config, or storage/database config.
- Export filters only via stable versioned data-only allowlists. Unsupported filter configuration is omitted with `not_exportable`, never serialized as arbitrary Python objects/import paths.
- Provider/model choice is included only if Phase 1 establishes it as an explicit user-owned preference rather than operator configuration.
- Source records contain platform enum and safe display label only; no source usernames/IDs/invite links/private URLs/transport IDs. Missing required source linkage is invalid snapshot data, not a dangling/synthetic source ref.
- Exact field keys remain dependent on the future user-scoped model and Phase 1 migration proposal. No code/tests/migrations changed or run.

## Phase 1 export persistence migration proposal — approved for implementation

Repository inspection: existing message storage is optional, uses inline `CREATE TABLE IF NOT EXISTS`, and has no versioned migration runner or application-wide user table. It cannot safely supply export ownership or source identity.

Proposed additive design:
- Introduce required application-state storage independent of optional `StorageBackend`, SQLite first, provisionally `data/application.db`; leave optional `data/messages.db` unchanged.
- Add a minimal versioned migration runner using existing `aiosqlite`/`asyncpg`; `schema_migrations(version, applied_at, checksum)`; transactional application; reject checksum drift; enable SQLite foreign keys on every connection. No new migration dependency.
- `export_jobs`: internal UUID PK, unique opaque export_id, owner_telegram_user_id, constrained lifecycle state, media outcome, cutoff_at (acceptance boundary), created_at/updated_at, primary_delivered_at/expires_at, lease owner/expiry/generation, next_run_at, opaque staging_key, optional validated report/manifest JSON, stable last_error_code. No ZIP bytes or absolute paths.
- `export_delivery_attempts`: job FK, primary/media kind, per-kind attempt number unique per job, started/succeeded/failed/delivery_unknown outcome, timestamps/retry time, restricted Telegram chat/message/file IDs, sanitized error code. Append-only attempts; never overwrite ambiguity.
- `export_cleanup_tasks`: nullable job FK ON DELETE SET NULL, telegram-message-delete/staging-delete type, pending/succeeded/abandoned state, minimal target IDs or opaque staging key, bounded retry/deadline/error metadata. Cleanup survives account/job deletion only while actionable.
- Partial unique index enforces one blocking job per user for queued/collecting/packaging/ready; indexes support queue claims, owner status, leases, expiry, attempts, and cleanup.
- Short atomic transactions; worker writes fenced by lease generation; no DB transaction across archive or Telegram calls.
- Additive migration only. Do not alter old messages, delivery JSON, config, or Telethon session. Do not backfill old message rows: they lack stored owner, stable source ID, and message ID. Any later backfill requires a separate proof-based mapping proposal.
- First migration creates only export tables and migration metadata. PostgreSQL migrations, shared users/sources/subscriptions/messages/coverage/session tables, workers/commands/ZIP/delivery implementation, and legacy backfill remain out of scope.
- Implementation status: approved direction; implement additively in tested slices. The proposal is not yet implemented, and legacy data must remain untouched unless a separately approved proof-based mapping is established.


## 2026-12-02 — production export runtime integration

Added `src/chatbrief/application_storage/runtime.py` and composed it in `ChatbriefApp`. `ExportRuntime` registers queued-to-collecting, collecting-to-packaging, and packaging/primary-delivery handlers with the lease-aware `ExportWorker`; it runs `ExportCleanupExecutor` and expired-READY maintenance on a periodic loop. The runtime starts only after `TelegramBot.run()` has initialized the PTB Bot API client and is drained before the bot is stopped. `TelegramBot.api_bot` exposes the configured API client to internal application services. `ExportRepository.purge_expired_ready_jobs()` deletes expired READY job metadata only when the durable Telegram deletion task exists; cleanup tasks survive as orphaned tasks via `ON DELETE SET NULL`, while delivery attempts cascade. Runtime tests cover phase registration, background cleanup, expiry purge, and graceful shutdown. The subsequent Bot API ingestion slice now adds normalized update persistence and durable per-update polling checkpoints, but only pre-registered sources with active eligible subscriptions can be ingested. No live Telegram calls were made. User-facing source registration/subscription and export creation/status/cancellation commands remain unimplemented.

## 2026-12-02 — durable export cleanup executor

Implemented `src/chatbrief/application_storage/cleanup.py` with `ExportCleanupExecutor`, exported from `application_storage`. It processes due durable cleanup tasks sequentially. Telegram message deletion is scheduled by the delivery handler for 24 hours after confirmed delivery, with a 48-hour deletion deadline. A confirmed `delete_message` response succeeds; Telegram's explicit “message to delete not found” response is treated as already-cleaned success. Rate limits use the greater of the 1-minute-to-1-hour exponential retry delay and Telegram `retry_after`. Positively identified network and filesystem I/O failures are retried; permanent Telegram rejections, forbidden operations, false deletion responses, and unclassified failures are abandoned rather than blindly retried. Private staging deletion is idempotent, including recovery when a process removed the generation but crashed before recording task completion. Ten executor tests cover success, idempotency, already-deleted, rate limit, transient retry, forbidden/rejected operations, deadline expiry, concurrent invocation, and unconfirmed deletion. Focused cleanup/delivery repository suite: **35 passed**; latest full `./pj check`: **780 passed, 7 skipped**, **91.88% coverage**; Ruff lint/format and Pyright (**0 errors, 0 warnings, 0 informations**) passed. Pre-commit and Graphify refresh also passed. At the time of this cleanup-only checkpoint the executor was not yet wired into startup; the subsequent production-runtime checkpoint above records that integration. Nothing staged/committed/pushed.

## 2026-12-02 — primary Telegram delivery handler

The primary ZIP delivery handler is implemented in `src/chatbrief/application_storage/delivery_handler.py`. It sends the verified archive via PTB 22.8 `send_document`, records the Telegram receipt, transitions to READY only after confirmation, schedules 24-hour deletion and staging cleanup, and uses three total attempts with persisted 5–30 second backoff and Telegram `retry_after`. Ambiguous network/timeouts/cancellation/interrupted sends become `delivery_unknown` and are never automatically resent; staging bytes are discarded after cleanup intent is persisted. Confirmed attempts are finalized after a crash without resending. Cleanup task creation is idempotent. Added `tests/test_application_delivery_handler.py`. No real Telegram send occurred. This handler is not yet wired into production worker startup; cleanup executor and media binaries remain unimplemented. Focused delivery repository + handler suite: **25 passed**; full suite: **745 passed, 7 skipped**, **92.63% coverage**; `./pj check`, pre-commit, Bandit, and `git diff --check` passed. Pylint targeted changed-file score: **9.59/10** with design/test-fixture warnings; the configured pre-commit Pylint hook passed. Nothing staged/committed/pushed.


## Latest implementation update — 2026-12-02: multi-user scheduled archive exports

Migration 9 adds `digest_schedules` and `digest_schedule_runs`. `/digest_schedule` starts an interactive settings wizard; `/digest_schedule status` displays the saved schedule and `/digest_schedule off` disables it. One schedule is stored per Telegram user. Schedules use local wall-clock time with IANA timezone/DST handling. Due occurrences are uniquely claimed and advanced transactionally; unfinished claims survive process restart; reconfiguration/disable invalidates stale unprocessed claims. The export runtime queues owner-scoped ZIP jobs for users with active subscriptions. No-source occurrences are marked `skipped_no_sources`; an existing blocking export yields `skipped_busy`. Job creation and the run's job reference/state are atomic and idempotent. Configured schedule data is included in the owner's export JSON. Important distinction: these schedules currently produce archive ZIP exports, not multi-user AI-generated summaries. Legacy `/digest` remains restricted to its configured account.


### Telegram source-management wizards (2026-12-02)

Source commands now offer guided inline/text flows: `/subscribe` lets the user choose public username vs registered source ID; `/unsubscribe` presents the user's active subscriptions; `/share` and `/unshare` ask for a private source chat ID and then a Telegram user ID; `/register_source` and `/register_channel` require an explicit confirmation before administrator checks and persistence. Legacy positional subscribe/unsubscribe/share forms remain supported. Group context and forwarded private-channel post requirements remain unchanged. Wizard drafts are transient per-user context and are discarded on cancel.
