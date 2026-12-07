# Application-state database and export persistence foundation

**Status (2026-12-02):** Steps 1–2, Steps 3a–3e, Step 4a, Steps 4b-1/4b-2, Step 4b-3 snapshot/collecting foundations, primary ZIP packaging, primary Telegram document delivery, durable cleanup/runtime integration, the central Bot API update-ingestion foundation, and Telegram source registration/subscription workflows are implemented. Migration 6 stores the processed Telegram update checkpoint; migration 7 adds the current private-source manager and frozen-management state; migration 8 adds message-linked media-asset metadata; migration 9 adds durable per-user daily/weekly archive schedules and unique occurrence records. The collecting slice adds configurable rolling retention, a persisted request-time retention boundary (migration 5), active subscription and schedule-preference export records, fenced invalidation with durable staging cleanup, private generation-isolated staging, and queued/collecting handlers with deterministic schema-v1 JSON/report output. The primary packaging slice builds a deterministic ZIP containing README, export JSON, report, and a SHA-256 manifest, then verifies paths, file types, CRC, export identity, sizes, and checksums before returning package metadata. The media slice downloads authorized Telegram binaries under a 20 MB per-file limit and 1 GiB default total quota into private opaque-key storage. The generated companion ZIP is capped at 50 MB to match Bot API upload limits; over-limit media is omitted with a report reason. It does not persist Telegram file IDs or original filenames. Collection adds export-local media references only for included files, creates a deterministic companion ZIP with a separate manifest, and leaves the primary ZIP independent. Media delivery follows confirmed primary delivery and is independently tracked/expired. Telegram edits that replace or remove attachments refresh or invalidate the captured binary, delete superseded bytes, and account for replaced bytes when enforcing the storage quota. Focused collecting/package/snapshot tests: **41 passed**; focused delivery repository + handler tests: **25 passed**. Latest full suite after media-edit refresh: **865 passed, 7 skipped**, **88.56% coverage**; including unsupported-media and private-root overlap regressions. `./pj check`, Pylint (**9.82/10** across the full `src/` and `tests/` trees), Bandit, Vulture, `pre-commit run --all-files`, and `git diff --check` passed. Bot API message/edit ingestion now persists normalized updates for registered eligible sources. Public/private source registration, Telegram administrator verification, private-source sharing, manager takeover, and subscription lifecycle commands are implemented. Linked-session historical backfill remains future work; media binary collection/packaging/delivery and user-facing multi-user `/export`, `/export_status`, `/cancel_export`, and `/export_recovery` commands are implemented. Cancellation is deliberately limited to queued, unclaimed jobs; ambiguous delivery remains manual-review-only. The production export runtime registers the queued/collecting/packaging handlers, primary delivery, cleanup loop, expired-READY maintenance, and due per-user archive-schedule processing; it starts after Bot API initialization and drains before shutdown.
**Approved design:** Phase 1 export-persistence migration proposal in telegram-hybrid-ingestion.md

## Scope

Establish a required application-state SQLite database independently from the optional legacy message-history store. The initial slices add the database configuration, versioned migration runner, initial export-persistence schema, and application startup integration. Export-job, delivery-attempt, cleanup-task, worker-lease, fair-claim scheduling, and the initial lease-aware worker orchestration service are implemented as separate slices. Application startup wiring, real phase implementations, commands, archive generation, and Telegram delivery remain separate work. In particular, a production collection handler must not read the legacy message-history store: existing rows lack reliable ownership and stable source/message identity, and automatic backfill is prohibited.

## Step 1 — database foundation

- Default database path: `data/application.db`, configurable through top-level `application_storage.path`.
- Existing optional storage configuration and `data/messages.db` behavior remain unchanged.
- `schema_migrations` records the positive migration version, UTC application timestamp, and SHA-256 checksum of the immutable SQL statement sequence.
- Each migration runs inside `BEGIN IMMEDIATE`; schema changes and the version/checksum record commit atomically. Failed migrations roll back. Applied checksum drift and unknown migration versions fail closed.
- SQLite foreign-key enforcement is enabled and verified during initialization and on every connection opened through `ApplicationDatabase.connect()`.
- Migration SQL executes statement-by-statement rather than through `executescript`, preserving transaction boundaries.
- Migration 1 creates only `export_jobs`, `export_delivery_attempts`, `export_cleanup_tasks`, their approved checks/foreign keys/indexes, and migration metadata.
- Migration 7 adds `source_managers`, a single current manager identity and `active`/`frozen` state per private source. The manager row is separate from source access, user authorization, and subscription rows.
- No legacy message rows are copied, inferred, renamed, or modified. No PostgreSQL schema is added in this slice.

## Step 2 — application lifecycle integration

- Root `main.py` constructs `ApplicationDatabase` from `config.application_storage.path`.
- The database is initialized after configuration and logging are ready, but before platform services, the scheduler, the command service, the bot, or the optional MCP server are constructed.
- A migration or database initialization failure follows the existing initialization-failure path and prevents the application from starting with missing required persistence.
- The initialized database object is retained on `ChatbriefApp` for injection into future application services/repositories.
- The legacy optional message-history store remains a separate subsystem and is not initialized, closed, or otherwise changed by this integration.
- `ApplicationDatabase.initialize()` uses a scoped SQLite connection and closes it before returning. The database object does not own a persistent connection or pool, so there is no artificial shutdown `close()` method. Future repository connections must be scoped and closed by their owners.

## Tests added

- Startup initializes the application database using the configured path before platform construction.
- Database initialization failure aborts startup before platform services are created.
- Existing migration/configuration tests continue to cover schema creation, idempotency, foreign keys, partial uniqueness, checksum drift, rollback, and path validation.

## Step 2 — local verification

The developer confirmed that the focused lifecycle/migration/configuration tests and the full pytest suite passed after the `pytest.ini` repository-root import-path correction. Ruff lint, Ruff formatting, and Pyright had also passed. Exact pytest counts for this follow-up were not included in the confirmation, so no counts are recorded here.

The developer subsequently reported updating Git with the refreshed graph after Step 3a. A further Graphify refresh is required after Step 3b source changes; the assistant cannot run or verify the local graph CLI.

## Step 3a — export-job repository and atomic state transitions

Implemented and developer-validated. Focused export/storage/config/lifecycle tests: **109 passed**; Ruff lint passed; Pyright **0 errors, 0 warnings, 0 informations**; full suite **612 passed, 7 skipped**, coverage **94.42%**; Ruff format check passed after formatting.

- `ExportRepository.create_job()` creates an opaque internal job UUID and a separate opaque export UUID, assigns the authenticated Telegram user as owner, and starts the job in `queued`.
- The database partial unique index remains the final concurrency guard enforcing one blocking export per user. The repository translates that specific uniqueness conflict into `ActiveExportExistsError`.
- `get_job()` supports owner-scoped reads; `get_active_job()` returns the user's blocking job, including a `ready` job within its availability period.
- `transition_job()` requires the owner ID and uses a short `BEGIN IMMEDIATE` transaction with expected-state compare-and-set. Invalid lifecycle edges are rejected; a stale or wrong-owner transition returns `None`. The generic method permits forward progress/failure only; cancellation, invalidation, and expiry must use cleanup-aware operations in a later slice.
- Mutable fields are allowlisted, JSON metadata is checked before persistence, and terminal timestamps are assigned atomically.
- A job cannot become `ready` unless a successful primary delivery attempt is already recorded, and the persisted primary-delivery timestamp must match that attempt. The delivery-attempt repository is a subsequent slice; this guard intentionally prevents premature `ready` transitions in the meantime.
- Worker claims, lease renewal/generation fencing, cancellation cleanup orchestration, and workers remain out of scope for this slice.

Focused tests cover owner scoping, per-user uniqueness, terminal-state release, allowed/forbidden transitions, stale compare-and-set behavior, metadata validation, and the confirmed-primary-delivery guard.

## Step 3b — delivery-attempt and cleanup-task repositories

Implemented and developer-validated. Focused Step 3b tests: **119 passed**; Ruff lint passed; Ruff format check passed; Pyright **0 errors, 0 warnings, 0 informations**; full suite **622 passed, 7 skipped**, coverage **94.07%**. No migration or schema change was required because migration 1 already defines both tables.

- Added typed delivery-attempt/document-kind models and `ExportDeliveryRepository`.
- `start_attempt()` appends a per-job/per-document attempt number in a short `BEGIN IMMEDIATE` transaction, requires an owner-owned job in `packaging`, and prevents concurrent unresolved attempts. Media attempts require a confirmed successful primary attempt.
- Failed attempts may be retried with a new attempt number. `started`, `succeeded`, and `delivery_unknown` block automatic retries; ambiguous delivery is not retried automatically because it could duplicate a Telegram document.
- `finish_attempt()` resolves a started attempt once, stores only restricted Telegram delivery identifiers, retry metadata, and stable error codes, and updates the job's media outcome for media attempts. The existing `ready` transition now has the persisted successful-primary record it requires.
- Added `ExportCleanupRepository` for owner-checked creation of Telegram-message and opaque-staging deletion tasks, due-task listing for an internal worker, task lookup, and compare-and-set attempt/result updates.
- Cleanup tasks retain their target data when the parent job is deleted (`ON DELETE SET NULL`); they can still be read and completed afterward. Deadline-expired pending tasks remain visible to the cleanup worker so it can mark them abandoned instead of silently losing them.
- Added focused tests for primary/media delivery, owner checks, retries and attempt numbering, unknown outcomes, terminal resolution, cleanup scheduling/retries, and parent-job deletion.
- No worker leases, external Telegram calls, archive/staging filesystem operations, or user-facing commands were added.

## Step 3c — worker claims and lease-generation fencing

Implemented and developer-validated. Ruff lint and format passed; Pyright passed; full suite **627 passed, 7 skipped**, coverage **93.38%**. The existing migration-1 lease columns and lease-expiry index are reused; no schema migration is required.

- `claim_next_job()` atomically selects the earliest due queued/collecting/packaging job whose lease is absent or expired, assigns the worker, sets the expiry, and increments the generation.
- `renew_lease()` and `release_lease()` require the current worker ID, generation, and an unexpired lease. Release can set a future `next_run_at` for backoff.
- `transition_claimed_job()` fences state transitions by worker ID, generation, and live expiry. A stale worker cannot transition a job after expiry or after another worker reclaims it. Transitions to ready or a terminal state clear the lease.
- Lease timestamps must be timezone-aware ISO 8601 values and are normalized to UTC. Worker IDs are opaque, non-empty identifiers; lease durations are bounded to 1–3600 seconds.
- Focused tests cover competing claims, generation increments after expiry, stale-worker rejection, lease renewal/release, scheduled retry eligibility, and invalid lease parameters.
- This slice adds persistence primitives only. It does not start a worker loop, perform external work, or change delivery-attempt writes to require a lease token.

## Step 3d — fair per-user claim scheduling

Implemented in source; local validation is pending. Migration 2 adds nullable `export_jobs.last_claimed_at` and an index for fair claim selection.

- Claims prefer users who have never been served; after that, the least recently claimed eligible user's job is selected.
- `created_at`, owner Telegram user ID, and job ID provide deterministic tie ordering. The existing one-blocking-export-per-user constraint means at most one eligible blocking job currently exists per user; if that constraint changes, per-user queue-head selection must be revisited.
- Claim selection and lease assignment remain in the same `BEGIN IMMEDIATE` transaction. The selected job's `last_claimed_at` is updated atomically with its lease, so fairness survives process restarts and competing workers.
- Reclaiming an expired job counts as serving that user again.
- No priority tiers, external queue, in-memory-only round robin, or additional user profile data are introduced.
- Focused tests exercise rotation across three users and upgrade an existing version-1 database to migration 2.

## Step 3e — delivery-attempt lease fencing

Implemented and developer-validated. Migration 3 adds nullable `worker_id` and `lease_generation` columns to delivery attempts. Focused delivery/storage tests: **19 passed**; full suite: **631 passed, 7 skipped**, coverage **93.40%**; Ruff lint/format passed; Pyright **0 errors, 0 warnings, 0 informations**.

- Starting an attempt requires the caller's current worker ID and lease generation, and the export job must still be in `packaging` with that live lease.
- The attempt persists the exact worker ID and generation that created it.
- Finishing an attempt requires both the current live job lease and an exact match with the worker ID/generation recorded on that attempt. A replacement worker cannot finalize an earlier worker's attempt merely by presenting its newer lease.
- The lease check uses the repository operation's current UTC time, not a caller-supplied historical delivery timestamp.
- Existing attempts from before migration 3 receive NULL fencing fields and are not silently assigned to a worker. They cannot be finalized through the new fenced API; no ownership inference is performed.
- All checks and attempt writes remain inside short `BEGIN IMMEDIATE` transactions.
- Focused tests cover current-lease writes and stale-worker rejection after lease release/reclaim.

## Step 4a — export worker orchestration foundation

Implemented and developer-validated. On 2026-11-02 the developer reported Ruff lint passed, Ruff format reported **102 files already formatted**, Pyright reported **0 errors, 0 warnings, 0 informations**, and pytest collected **652 tests** with **7 skipped** and **93.19% coverage**. The pasted terminal output omitted the final pytest passed count, so it is intentionally not recorded.

- `ExportWorker` claims due jobs and dispatches injected handlers by the claimed state.
- Active work is bounded by configured concurrency; lease heartbeats renew active claims and cancel handlers when fencing is lost.
- Failed/no-op work is rescheduled with backoff; shutdown stops claims, waits for a grace period, then cancels remaining work.
- The worker remains deliberately unwired to application startup because no production phase handler exists yet.

## Step 4b-1 — shared archive schema foundation

Migration 4 adds the identity-only user table and the first shared source/message domain tables. The developer confirmed migration validation passed; seven optional PostgreSQL integration tests were skipped because `TELEBRIEF_TEST_PG_URL` was not configured.

- `users` stores only the Telegram user ID and account creation timestamp; no profile fields are introduced.
- `sources` stores a platform-qualified source identity, safe display label, source type, and public/private/unknown visibility.
- `source_access` separates technical Bot API or user-owned Telethon access from user authorization and subscriptions. The central Bot API has one access record per source; Telethon access is scoped to one Chatbrief user.
- `source_authorizations` records explicit user grants independently of subscriptions. Public-source eligibility and private-source grants will be enforced by repository/service queries, not inferred from subscription existence.
- `subscriptions` records each user's active/suspended/ended relationship with a source; one row per user/source can be reactivated without creating duplicate active subscriptions.
- `messages` stores normalized content with a unique `(source_id, platform_message_id)` key, so overlapping Bot API and Telethon observations converge on one logical message. Deleted messages are represented with `deleted_at`; export/digest queries must exclude them.
- `source_collection_coverage` stores only known-complete time intervals, independently of message rows. A future coverage writer must split intervals at any known gap; a row must never be interpreted as proof beyond its exact interval.
- Source-owned rows cascade when a source is deleted. User deletion removes that user's subscriptions, authorizations, and linked-access records; a deleted grantor is nulled rather than blocking cleanup.
- The migration is additive. It does not alter or backfill the legacy `messages` store, JSON delivery tracking, configuration, or Telethon session files. It does not yet add repository APIs, Bot API ingestion, linked-session storage, media binaries, source-manager/admin verification, or export snapshot queries.

## Next steps (current checkpoint — 2026-12-02)

1. **Graphify refresh/review complete after cleanup/runtime changes:** latest graph counts are recorded in `docs/handover/current.md`; direct graph JSON diagnostics found zero missing/dangling endpoints, duplicate edges, or self-loops. The report is in cluster-only mode, so corpus/file statistics are unavailable. Graphify renamed 28 communities from their hubs; optional LLM label refresh was not run. Keep generated graph changes and dated curated backups uncommitted until explicitly reviewed for staging.
2. Implement linked-session historical backfill only through a separately approved authorization/source design. Media binary collection, storage, companion ZIP, delivery, and retention cleanup are implemented.
3. Implement primary Telegram document delivery using the existing delivery-attempt persistence and only transition to `READY` after confirmed delivery. **Implemented 2026-12-02** in `PrimaryDocumentDeliveryHandler` and registered in `ExportRuntime`.
4. Implement durable cleanup execution for staging generations and Telegram messages, READY-expiry metadata purge, and production worker startup. **Implemented 2026-12-02** in `ExportCleanupExecutor` and `ExportRuntime`.
5. Add user-facing export request/status/cancel commands and tests after the service lifecycle is complete.
6. Do not read or automatically backfill the legacy message-history store: its rows lack trustworthy owner, stable source identity, and message identity.


## Step 4b-2 — typed shared-archive repositories

Implemented in source and developer-tested. This slice adds persistence APIs over migration 4 without changing the schema or wiring a collector/worker.

- `ArchiveRepository` provides identity-only user creation/lookup; stable source upsert/lookup; Bot API and user-owned Telethon access upserts; explicit source authorization grant/revocation; and subscription state upserts/lookups.
- Bot API access records have no user owner. Telethon access records require the owning Chatbrief Telegram user. Updating access state preserves the last successful verification timestamp unless a new timestamp is supplied.
- Authorization rows are independent from subscriptions. A subscription upsert never creates or changes a grant. Public/private/unknown eligibility and technical-access checks are enforced by the Step 4b-3 snapshot query, not by assuming that a relationship row alone grants access.
- `ArchiveContentRepository` upserts messages by the database-enforced source/platform-message identity, preserving the logical row ID and original collection time across edits. Known optional message metadata is retained when a later update omits it.
- Reliable deletion events set `deleted_at` once. Subsequent message edits do not clear the deletion marker, so later snapshot reads can reliably exclude deleted content.
- Message media metadata is validated as a consistent pair: `has_media=false` requires a null media type; `has_media=true` requires one of the schema's allowed media types.
- Coverage records are scoped by source and ingestion method. The repository coalesces overlapping or adjacent known-complete intervals but leaves gaps separate. The caller must establish completeness before recording coverage; message presence is never treated as proof.
- All timestamps accepted by these repositories must be offset-aware ISO 8601 values and are normalized to UTC. Foreign keys remain enabled through the database connection factory.
- Added focused tests for identity idempotency, stable source identity, user-scoped technical access, authorization revocation, subscription/authorization separation, message deduplication/edit/deletion behavior, media consistency, and coverage interval merging/gaps.
- No Bot API or Telethon network calls, source discovery, linked-session storage, media binary storage, legacy-store reads/backfill, snapshot query, worker handler, or startup wiring is added.
- Developer validation on 2026-11-02: focused archive/storage/export/worker/lifecycle tests **62 passed**; full suite **658 passed, 7 skipped**, coverage **93.52%**; Pyright **0 errors, 0 warnings, 0 informations**. Ruff identified one unused import and Ruff format identified one existing test-file formatting issue; the corrections were applied and revalidated during the 2026-12-01 maintenance pass. Seven PostgreSQL tests remain skipped without `TELEBRIEF_TEST_PG_URL`.

## Step 4b-3 — authorization-aware retained-message snapshot

Implemented and locally validated on 2026-12-01. This slice adds `ExportSnapshotRepository` as a single read-transaction boundary over the shared archive.

- The snapshot is scoped to the requesting user's active subscriptions at the fixed cutoff. An existing subscription modified after the cutoff cannot be reconstructed because subscription history is not stored; the query fails closed with `SnapshotStateChangedError`. A source metadata change after cutoff also fails closed.
- Public visibility is sufficient for source authorization. A private source requires an active explicit grant created no later than the cutoff; missing, revoked, or post-cutoff grants raise `SnapshotAuthorizationError`, invalidating the snapshot rather than silently omitting protected data. Unknown visibility is excluded with a `not_exportable` omission.
- An active subscription requires available central Bot API access verified by the cutoff. Telethon access, including the requester's own session, is not a substitute: the approved architecture reserves Telethon for explicitly requested one-time historical backfill, not ongoing subscriptions. Bot API access that is unavailable or cannot be established by cutoff is omitted as `unavailable`.
- The snapshot includes non-deleted messages whose `collected_at` is within the configured rolling-retention boundary and no later than cutoff. Source timestamps are preserved as event metadata and future source timestamps are excluded, but an old event timestamp does not expire a recently collected message. The request-time `retention_start_at` is persisted with the export job and is not a user-selectable export lookback.
- Message snapshots contain retained text/captions and source timestamps only; they omit sender labels, message links, collection timestamps, media flags/types, Telegram message IDs, and Telegram chat IDs. Source snapshots expose only platform and safe display label plus internal archive IDs for in-process relationship mapping. The later media phase must independently add only binaries actually included to the media manifest.
- Coverage is evaluated only from Bot API intervals across the retained collection-time window `[retention_start_at, cutoff_at)`. Coverage writers must record intervals on the same collection-time basis as `messages.collected_at`; source event timestamps are message metadata, not the retention clock. A proof is usable only when its `recorded_at` is no later than the fixed cutoff and is not earlier than `covered_until`; later-recorded backfill cannot retroactively prove the cutoff snapshot complete. Telethon coverage does not prove completeness for an ongoing subscription. Every uncovered interval is returned and aggregated into a safe `unavailable` messages omission; missing coverage is never treated as an empty source.
- Added tests for cutoff/retention filtering, deletion exclusion, private/public/unknown visibility, grant timing/revocation, Bot API versus Telethon access, user/subscription isolation, changed post-cutoff state, and coverage gaps.
- No media binary reads, network calls, serializers/ZIP generation, worker phase handler, startup wiring, or legacy-store reads/backfill are added.

**Local validation — passed 2026-12-01:** snapshot regression tests pass as part of the full suite (**726 passed, 7 skipped**, **93.84% coverage**); Ruff lint/format, Pyright (**0 errors, 0 warnings, 0 informations**), Pylint, Bandit, Vulture source scan, and configured pre-commit hooks pass.


## Step 4c — export collecting and primary packaging phases: implementation status (2026-12-01)
### Verified execution path

- `ExportRepository.create_job()` creates jobs in `QUEUED`. `ExportWorker` claims `QUEUED`, `COLLECTING`, and `PACKAGING` jobs and dispatches a handler by the claimed state. A transition-only `QUEUED -> COLLECTING` handler is therefore required alongside the `COLLECTING` handler; otherwise queued jobs are repeatedly retried without entering collection.
- The worker passes an `ExportJob` containing `lease_owner` and `lease_generation`. Every worker-owned state/metadata mutation must use those values with `transition_claimed_job()`; the final `COLLECTING -> PACKAGING` transition can atomically publish `staging_key` and `report_json`.
- `ExportSnapshotRepository.create_snapshot()` already reads active subscriptions, authorization/access state, retained messages, and Bot API coverage gaps in one read transaction at the fixed `cutoff_at`. It excludes deleted/future/post-cutoff content and omits sender labels, links, and Telegram transport IDs. Its in-process snapshot records still carry internal source/message IDs for relationship mapping; the serializer must replace these with export-local references and never emit them.
- `ExportWorker` renews leases and cancels handlers on lease loss. Filesystem writes are not fenced by the database lease, so each lease generation must write to an isolated staging namespace; only the current generation may publish its opaque `staging_key` through the fenced database transition.
- The collecting phase creates validated JSON payloads in private staging. The primary packaging builder adds a README and creates a deterministic ZIP with a SHA-256 manifest. Media binaries remain a separate optional phase/archive.

### Design gates resolved in this implementation slice

1. **Retention:** `application_storage.message_retention_days` defaults to 14 and accepts 1–3650 days. The message query now filters `collected_at`, while source timestamps remain event metadata and future source timestamps remain excluded. Migration 5 persists `export_jobs.retention_start_at`; `ExportRepository.create_job(..., retention_days=...)` freezes the boundary at request creation so retries do not shift when configuration changes.
2. **Subscriptions and personal schedule preferences:** the snapshot includes the requester's active subscription records, and the collecting handler adds the requester's persisted digest schedule (when configured) to the portable `schedules` section. Other global operator config remains excluded. The legacy delivery tracker is not a safe personal export source because it contains Telegram transport IDs; `delivery_history` is emitted empty and reported as a `not_exportable` omission.
3. **Invalidation:** `ExportRepository.invalidate_claimed_job()` fences the transition by live lease owner/generation and atomically enqueues a `staging_delete` cleanup task for an already-published staging key. Only `COLLECTING` jobs can use this operation.
4. **Staging:** `application_storage.export_staging_path` defaults to `data/export-staging`. `PrivateExportStaging` uses opaque UUID keys, generation-isolated directories, root/directory mode `0700`, file mode `0600`, atomic JSON writes, symlink/path validation, and safe per-generation deletion. Host disk encryption, service-account ownership, backup policy, and operational cleanup remain deployment concerns.
5. **Handlers:** `QueuedToCollectingHandler` performs the fenced `QUEUED -> COLLECTING` transition. `CollectingPhaseHandler` creates the authorized snapshot, serializes and validates schema-v1 JSON/report documents, writes them to staging, and atomically publishes `staging_key` plus `report_json` through the live lease transition to `PACKAGING`. A stale generation cannot publish and removes only its own staging directory.

### Remaining gates

- [x] Add durable user-scoped schedule preferences and export the requester's schedule configuration. Other personal preferences are not yet modeled. Keep safe delivery-history persistence separate; do not read legacy tracker JSON or export its Telegram IDs.
- [x] Implement bounded authorized media collection/storage, privacy-safe media manifest, deterministic companion ZIP, separate post-primary delivery, independent delivery outcome/expiry, and retention cleanup. See migration 8.
- [x] Implement the primary Telegram document delivery handler, bounded retry-after/backoff, confirmed receipt persistence, 24-hour expiry, idempotent deletion/staging cleanup scheduling, interrupted-send recovery, and `delivery_unknown` no-resend protection. Focused delivery tests pass; no live Telegram call was made.
- Implement the durable cleanup executor and register the delivery/cleanup handlers in production worker startup. **Completed 2026-12-02.**
- Keep production worker startup disabled until all required phase handlers exist. **The queued, collecting, and packaging/delivery handlers are now registered; archive ingestion and user-facing export requests remain separate gates.**
- Do not claim that the export is ready or delivered: this slice ends at `PACKAGING` with the JSON, report, and primary ZIP staged; Telegram delivery has not occurred.

### Implemented handler contract

- Export jobs must be created with `retention_days=config.application_storage.message_retention_days` (or an explicitly calculated `retention_start_at`). The persisted boundary is immutable across retries. A job without it fails closed in the collecting handler.
- Both handlers require a claimed job with a non-empty `lease_owner` and positive `lease_generation`; every transition uses the fenced repository API.
- The snapshot uses one read transaction and includes authorized sources, active subscriptions, retained messages, and Bot API coverage omissions. Private-source authorization/state changes invalidate the whole job rather than becoming ordinary omissions.
- JSON schema-v1 documents use deterministic export-local `src-`/`msg-` references. They exclude Telegram chat/message IDs, usernames, links, sender labels, database IDs, credentials, paths, and raw exception text. Unknown optional source timestamps are omitted rather than serialized as `null`.
- The schema-v1 `schedules` section includes the requester's configured daily/weekly archive schedule when present; other preferences remain empty because they are not yet modeled. Global operator configuration is excluded. Delivery history is omitted and reported because the legacy tracker is not safe to export. The report therefore identifies `complete_with_omissions`.
- JSON documents are written into an opaque generation-specific staging directory. One fenced `COLLECTING -> PACKAGING` transition publishes `staging_key` and `report_json`; lease loss removes only the stale generation's directory.
- Cancellation propagates. Authorization/state-change failures use the atomic fenced invalidation/cleanup operation. Transient repository/filesystem failures remain retryable by the worker.

### Regression tests and validation

- [x] Configurable retention default/range, request-time boundary persistence, and UTC retention-boundary calculation.
- [x] `collected_at` retention semantics, future source-timestamp exclusion, active subscription snapshot records, and coverage-gap reporting.
- [x] `QUEUED -> COLLECTING` transition, schema-v1 sections, deterministic references, counts, metadata consistency, and private/transport identifier exclusion.
- [x] Private staging permissions, opaque keys, path traversal/unsafe-entry rejection, atomic writes, and stale-generation isolation.
- [x] Authorization invalidation with atomic durable staging cleanup; stale lease cannot publish `PACKAGING`.
- [x] Primary ZIP contains README, schema-v1 export JSON, report JSON, and SHA-256 manifest; repeated builds are byte-identical and tampered members are rejected.
- [x] No legacy message-history reads/backfill, Telegram network calls, media binary packaging, or production worker startup wiring.
- [x] Media metadata is cutoff/retention bounded and serialized into export-local message references; a separate manifest is persisted in the job and private staging, with explicit `binary_not_collected` omissions and zero claimed binaries.
- Focused collecting/package/snapshot tests: **41 passed**. Full validation: **729 passed, 7 skipped**, **93.55% coverage**; `./pj check` passed Ruff lint/format, Pyright, and pytest. Pylint scored **9.37/10** on the changed collecting/snapshot files, Bandit reported no issues, Vulture reported no findings, pre-commit passed for tracked and explicit new-file paths, and `git diff --check` passed.


## Step 4e — multi-user scheduled archive exports (migration 9)

**Implemented locally and fully validated.** Migration 9 adds `digest_schedules` (one schedule per Telegram user) and `digest_schedule_runs` (one unique record per user/occurrence). The repository validates daily/weekly cadence, `HH:MM`, weekday, and IANA timezone; it calculates local-time occurrences with DST round-trip validation, and due claims advance the schedule and create a unique occurrence in one transaction. Reconfiguration and disable cancel unprocessed claims. Claimed occurrences remain recoverable after process restart.

`ExportRuntime` claims and processes due occurrences. It queues an export only when the user has active subscriptions; an existing blocking export produces `skipped_busy`, and no active subscriptions produce `skipped_no_sources`. Export-job creation and the occurrence's `queued` state/job reference are committed atomically, making restart retries idempotent. `/digest_schedule` opens an interactive private-chat wizard for cadence, weekday, hour/minute, IANA timezone region/city, and explicit confirmation; `/digest_schedule status` and `/digest_schedule off` remain available. Wizard drafts do not mutate the saved schedule before confirmation. A configured schedule is included in the owner's schema-v1 export JSON.

**Scope distinction:** scheduled runs currently create personal archive ZIP exports. They do not yet invoke the legacy AI-generated digest builder for each subscriber; multi-user AI-summary generation/delivery remains a separate design/implementation stage.
