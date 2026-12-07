# Chatbrief implementation checklist

> **Current checkpoint — 2026-12-02:** Documentation reconciliation, compatible dependency upgrades, source refactoring, collecting phase, primary ZIP packaging, private media capture and companion ZIP delivery, primary Telegram delivery handler, durable cleanup executor, production export runtime, central Bot API update ingestion, and Telegram source registration/subscription workflows, owner-scoped export commands, queued-job cancellation, exact-message DELIVERY_UNKNOWN receipt reconciliation, authorized media collection/storage, media ZIP generation/delivery, media retention cleanup, and durable per-user scheduled archive exports are implemented. Focused Telegram ingestion regression suite: **14 passed**; latest full suite: **869 passed, 7 skipped**, **88.23% coverage**; Telegram edited-attachment replacement/removal refresh is implemented; Graphify refreshed after scheduled archive implementation; `./pj check` passed Ruff, Pyright, and pytest; `pre-commit run --all-files` passed all configured hooks, including Pylint and Bandit. Vulture continues to report heuristic false positives/fixture symbols; `git diff --check` passed. Graphify refreshed after scheduled archive implementation; diagnostics found zero dangling endpoints, duplicate edges, or self-loops. Generated graph changes and dated curated backups remain uncommitted. The application package targets Python 3.15+, while the standalone `pj` helper supports Python 3.14+.

Use this checklist for non-trivial work. Check an item only when its completion is supported by inspected source, a diff, or actual command output.

## Inspect and decide before implementation

- [ ] Verify repository, intended branch, latest GitHub commit, and available local worktree state.
- [ ] Read `AI_README.md`, `CHATGPT_CONTEXT.md`, `docs/AI_WORKFLOW.md`, `docs/handover/current.md`, `docs/GRAPHIFY.md`, README, relevant ADRs/plans, source, and tests.
- [ ] Use the existing Graphify graph when it materially helps navigate an unfamiliar area; request a refresh only if the graph is stale and updating it would help the implementation. Graph artifacts are not a product deliverable or a routine completion gate.
- [ ] Trace graph findings against source, tests, configuration, and ADRs; identify existing conventions and architecture boundaries.
- [ ] List material design/implementation decisions. Research current external options online where relevant, cite evidence, compare trade-offs, recommend an option, and ask the developer to choose.
- [ ] Agree on scope, acceptance criteria, non-goals, risks, and implementation steps before changing application code.

## Implementation

- [ ] Implement only the approved scope, one small step at a time.
- [ ] After each step, review the complete diff, update directly related docs/tests/ADRs, and commit that step before proceeding (when direct Git commits are authorized).
- [ ] Keep platform-specific behavior in adapters and domain/digest logic platform-neutral.
- [ ] Preserve existing behavior and configuration compatibility unless a change is explicitly approved.
- [ ] Add or migrate tests for changed behavior; do not delete coverage merely to make imports pass.
- [ ] Update documentation and this checklist as implementation progresses.
- [ ] If source relationships changed, ask the developer to run `./pj graph refresh` and `./pj graph diff`; review and commit portable graph artifacts with the source revision they describe before treating the shared graph as current.
- [ ] Confirm Graphify Git hooks are installed when automatic post-commit/branch-switch refresh is desired (`./pj graph hooks status`).
- [ ] Keep secrets, local sessions, generated caches, and machine-specific files out of Git; Graphify's documented project graph artifacts are intentionally tracked.

## Validation

- [ ] Confirm the developer has declared the refactor/implementation ready for tests.
- [ ] Run the relevant Ruff checks and formatter check.
- [ ] Run Pyright and applicable Pylint/Bandit/Vulture checks.
- [ ] Run pytest and record the exact result and coverage.
- [ ] Review the complete source/test/documentation diff, CI results, and whitespace; inspect graph artifacts only when they are part of the requested work.
- [ ] Distinguish passed, failed, skipped, and not-run checks.

## Completion and handover

- [ ] After all implementation steps are complete, update the relevant migration and planning Markdown files to describe actual completed work, deferred items, and remaining migration tasks.
- [ ] Update `docs/handover/current.md` with verified branch/commit and completed work.
- [ ] Record Graphify artifact availability and freshness only when verified.
- [ ] Record actual validation output, deferred checks, blockers, and exact next steps.
- [ ] Commit each reviewed implementation step when the task authorizes direct Git commits; ask before pushing, merging, deploying, publishing, or running migrations.


## Application-state database foundation — steps 1–2

- [x] Add independent application database configuration with a safe default path.
- [x] Add versioned transactional SQLite migration runner and checksum validation.
- [x] Add the approved export persistence schema and constraints as migration 1.
- [x] Add focused migration and configuration tests.
- [x] Run Step 1 focused tests, full suite, Ruff lint/format, and Pyright; results were confirmed by the developer.
- [x] Initialize the required application database in root `main.py` before constructing platform/application services.
- [x] Retain the initialized database object on `ChatbriefApp` for future repository/service injection.
- [x] Add lifecycle tests for startup ordering and fail-closed behavior when database initialization fails.
- [x] Preserve the independent optional legacy message-history store; no legacy schema/data changes.
- [x] Run the lifecycle-focused tests; the developer confirmed the focused run passed after the pytest import-path correction.
- [x] Run the full suite after lifecycle integration; the developer confirmed it passed (exact follow-up counts were not provided).
- [x] Run Graphify sync, review/update the portable graph, and push commit `ab53ac1` (developer-confirmed).


## Export persistence — Step 3a: job repository and atomic transitions

- [x] Add typed export job and lifecycle-state models.
- [x] Add job creation with opaque IDs and database-enforced per-user blocking-job uniqueness.
- [x] Add owner-scoped job reads and active-job lookup.
- [x] Add short transactional compare-and-set state transitions with an explicit lifecycle graph.
- [x] Reject premature `ready` transitions unless a successful primary delivery attempt is already persisted.
- [x] Add focused tests for ownership, uniqueness, state transitions, terminal release, and metadata validation.
- [x] Run focused export/storage/config/lifecycle pytest tests locally — developer-confirmed **109 passed**.
- [x] Run Ruff lint and Pyright locally — developer-confirmed; Pyright **0 errors, 0 warnings, 0 informations**.
- [x] Run Ruff format locally — developer formatted the application-storage and export test files; Ruff format check then reported **8 files already formatted**.
- [x] Run full suite after Step 3a — developer-confirmed **612 passed, 7 skipped**, coverage **94.42%**.
- [x] Refresh and commit the graph after Step 3a — developer reported the updated graph was committed; exact commit not yet recorded here.

## Export persistence — Step 3c: worker claims and lease fencing

- [x] Add atomic selection and claiming of the next due queued/collecting/packaging job.
- [x] Assign worker owner, bounded lease expiry, and incremented generation on each claim/reclaim.
- [x] Add live-owner/generation-checked lease renewal and release with optional retry scheduling.
- [x] Add lease-generation-fenced worker state transitions; clear leases when work reaches ready or a terminal state.
- [x] Add focused tests for competing claims, expiry/reclaim, stale-worker rejection, renewal/release, scheduling, and invalid parameters.
- [x] Run focused tests, Ruff lint/format, Pyright, and full pytest locally — developer-confirmed **627 passed, 7 skipped**, coverage **93.38%**; Ruff lint/format and Pyright passed.

## Export persistence — Step 3b: delivery attempts and cleanup tasks

- [x] Add typed delivery document-kind, attempt-outcome, cleanup-task-type/state models.
- [x] Add owner-scoped delivery-attempt creation with sequential per-document attempt numbers and unresolved-attempt protection.
- [x] Allow retry only after a known failed attempt; prevent automatic retry after ambiguous delivery.
- [x] Require confirmed primary delivery before media delivery and before the job can transition to `ready`.
- [x] Add one-time finalization of started attempts with restricted Telegram identifiers and stable error metadata.
- [x] Persist media delivery outcomes on the export job.
- [x] Add owner-checked Telegram-message and staging-object cleanup task creation.
- [x] Add due-task listing, task lookup, retry/result recording, and parent-job deletion survival.
- [x] Add focused tests for delivery attempts, ownership, retries, media outcome, cleanup scheduling, and orphan cleanup.
- [x] Rerun focused Step 3b tests after fix commit `44ec74e` — developer-confirmed **119 passed**.
- [x] Rerun Ruff lint and Pyright after fix commit `44ec74e` — Ruff passed; Pyright **0 errors, 0 warnings, 0 informations**.
- [x] Rerun Ruff format check after fix commit `44ec74e` — developer-confirmed pass (**8 files already formatted**).
- [x] Rerun full pytest suite after fix commit `44ec74e` — developer-confirmed **622 passed, 7 skipped**, coverage **94.07%**.
- [x] Format Step 3a files and rerun the application-storage/export formatter check — developer-confirmed **8 files already formatted**.
- [x] Review and fix the Step 3b implementation issues; Graphify is development tooling and is not a project implementation deliverable.


## Export persistence — Step 3d: fair per-user claim scheduling

- [x] Add a migration-backed persisted last-claimed marker to export jobs.
- [x] Prefer users never previously served, then rotate by least-recently-claimed order.
- [x] Keep candidate selection, lease assignment, and fairness-marker update in one short transaction.
- [x] Add focused multi-user rotation and existing-database migration-upgrade tests.
- [x] Run focused tests, Ruff lint/format, Pyright, and full pytest locally — developer-confirmed **33 focused passed**, **629 passed, 7 skipped** overall, coverage **93.39%**.


## Export persistence — Step 3e: delivery-attempt lease fencing

- [x] Require a live worker lease and generation to start a delivery attempt.
- [x] Persist the creating worker ID and lease generation on each new attempt.
- [x] Require both the current job lease and the attempt's original worker/generation to finish an attempt.
- [x] Add migration 3 without inferring ownership for pre-existing attempts.
- [x] Test stale-worker rejection after lease release and reclaim.
- [x] Run focused delivery/storage tests, Ruff lint/format, Pyright, and full pytest locally — developer-confirmed **19 passed**, **631 passed, 7 skipped** overall, coverage **93.40%**; Ruff lint/format passed and Pyright reported **0 errors, 0 warnings, 0 informations**.


## Export worker orchestration — Step 4a: worker service foundation

- [x] Add state-based async phase-handler dispatch around durable job claims.
- [x] Bound worker concurrency to a validated maximum of 32 active jobs.
- [x] Renew active leases while handlers run; cancel a handler when its lease is lost.
- [x] Release leases after phase completion and schedule backoff for no-op, missing, or failed handlers.
- [x] Stop new claims on shutdown, wait for a configurable grace period, then cancel remaining handlers.
- [x] Add focused tests for dispatch, bounded concurrency, lease renewal/loss, cooperative shutdown, and retry scheduling.
- [x] Run Ruff lint, Ruff format, Pyright, and the full pytest suite locally — developer-confirmed on 2026-11-02: Ruff passed; **102 files already formatted**; Pyright **0 errors, 0 warnings, 0 informations**; pytest collected **652 tests**, with **7 skipped** and **93.19% coverage**. The pasted output omitted pytest's final passed count.
- [x] Keep startup wiring deferred until at least one real phase handler is implemented.
- [x] Add migration 4 for identity-only users, sources, technical source access, explicit user authorizations, subscriptions, normalized deduplicated messages, and known-complete collection coverage intervals.
- [x] Validate migration 4 upgrade/idempotency, foreign keys, uniqueness, and constraints locally; developer confirmed the migration tests and validation checks passed (seven optional PostgreSQL tests skipped without `TELEBRIEF_TEST_PG_URL`).
- [x] Add typed repository operations for user/source/access/authorization/subscription/message/coverage records.
- [x] Add an authorization-aware export snapshot query that enforces source access and user grants independently of subscription state (Step 4b-3).
- [ ] Implement the collecting phase handler only after the snapshot query exists; use cancellation-safe checkpoints and lease-generation-fenced transitions. Do not backfill legacy message-history rows.


## Shared archive — Step 4b-1: schema foundation

- [x] Add migration 4 for identity-only users, sources, technical access, explicit authorizations, subscriptions, messages, and collection coverage.
- [x] Enforce source/message and per-user relationship uniqueness, access ownership shape, media metadata shape, and foreign-key deletion behavior.
- [x] Preserve the legacy message-history database and prohibit automatic legacy backfill.
- [x] Run focused migration tests and the developer's validation checks — developer confirmed all checks passed; seven PostgreSQL integration tests were skipped because `TELEBRIEF_TEST_PG_URL` was not configured.

## Shared archive — Step 4b-2: typed repositories

- [x] Add identity-only user and stable source repositories.
- [x] Add distinct Bot API and user-owned Telethon access persistence.
- [x] Add explicit source authorization grant/revocation persistence, separate from subscriptions.
- [x] Add subscription lifecycle persistence without treating subscriptions as access grants.
- [x] Add source-scoped message upsert/deduplication, edit metadata preservation, and reliable deletion markers.
- [x] Add method-specific known-complete coverage interval persistence and coalescing without filling gaps.
- [x] Add focused repository tests for identity, ownership, authorization/subscription separation, message edits/deletions, media consistency, and coverage.
- [x] Run focused archive and migration tests locally — developer-confirmed focused set: **62 passed**.
- [x] Run Pyright and full pytest locally — developer-confirmed Pyright **0 errors, 0 warnings, 0 informations**; full suite **658 passed, 7 skipped**, coverage **93.52%**.
- [x] Apply the Ruff lint and formatting corrections in the current branch (commits cefa8f0 and 018c8b4 / 48578c5); revalidate them during the 2026-12-01 maintenance pass.
- [x] Review the final source/test/documentation diff and whitespace; GitHub CI is recorded separately as not run.

## Shared archive — Step 4b-3: authorization-aware export snapshot

- [x] Add a single read-transaction snapshot repository scoped to the requesting user's active subscriptions at the fixed cutoff.
- [x] Require public visibility or an active explicit pre-cutoff grant for private sources; unknown visibility is omitted fail-closed, and missing/revoked/post-cutoff private grants invalidate the snapshot.
- [x] Require available central Bot API access verified by cutoff; never substitute a user's Telethon session for an ongoing subscription.
- [x] Apply the system rolling-retention boundary and fixed cutoff; exclude deleted messages, later-collected messages, and future source timestamps.
- [x] Exclude sender labels, message links, Telegram chat IDs, and Telegram message IDs from snapshot records.
- [x] Report uncovered Bot API collection intervals as omissions; do not infer completeness from message presence or Telethon-only coverage.
- [x] Add focused tests for authorization, access method, user/subscription isolation, cutoff/retention, deletion, and coverage behavior.
- [x] Run snapshot-focused tests, Ruff lint/format, Pyright, and full pytest locally — full suite **701 passed, 7 skipped**, coverage **94.41%**; Ruff, Pyright, Pylint, Bandit, Vulture, and pre-commit passed.
- [ ] Review CI results; GitHub CI was not run from this local session.


## Step 4c — export collection and primary ZIP packaging (implemented; follow-on phases pending)

- [x] Align retention filtering with the approved `collected_at` policy; add configurable `application_storage.message_retention_days` (default 14, range 1–3650) and persist the request-time boundary in migration 5.
- [x] Extend the single-transaction snapshot with active subscription records. User schedule preferences are now persisted and included in owner exports; other global operator settings remain excluded, as does the legacy Telegram-ID delivery tracker.
- [x] Add lease-fenced invalidation with an atomic durable staging-cleanup task. Generic transitions cannot bypass this operation.
- [x] Add validated `application_storage.export_staging_path` and private generation-isolated staging (`0700` directories, `0600` files, 32-character opaque keys, atomic JSON writes).
- [x] Implement the transition-only `QUEUED -> COLLECTING` handler and the `COLLECTING -> PACKAGING` collecting handler with deterministic schema-v1 serialization and fenced publication.
- [x] Build a deterministic primary ZIP in the private staging generation with README, export JSON, report, and SHA-256 manifest; atomically publish the archive and verify member paths, file types, CRC, export identity, sizes, and checksums.
- [x] Build a separately versioned privacy-safe `media-manifest.json` containing only included media binaries, export-local `media_ref`/`message_ref` references, generated paths, exact sizes, and SHA-256 checksums. Keep internal storage keys out of portable documents.
- [x] Add regression tests for retention policy, snapshot authorization/coverage, subscription serialization, media metadata/manifest, binary-unavailable omissions, schema/privacy, staging safety, invalidation, stale lease generations, deterministic ZIP bytes, archive integrity, and checksum tampering.
- [x] Run full validation after receipt reconciliation: `./pj check` passed Ruff lint/format, Pyright (**0 errors, 0 warnings, 0 informations**), and pytest (**865 passed, 7 skipped**, **88.56% coverage**). Pylint scored **9.82/10** across the full `src/` and `tests/` trees; Bandit reported no issues; `pre-commit run --all-files` passed all configured hooks.
- [ ] Run/inspect GitHub CI; it was not run in this local session.
- [x] Add migration 6 for the durable Telegram Bot API polling checkpoint; add a platform-neutral normalized message contract and an authorization-aware archive ingestion service.
- [x] Add sequential Bot API long polling that processes each update before advancing its durable offset; retry uncheckpointed updates after failure and preserve idempotent message/edit upserts.
- [x] Normalize supported channel/group/supergroup messages and edits; ignore bot commands, bot-authored messages, private chats, and content-free service messages; track bot membership loss without assuming group visibility when added.
- [x] Enforce pre-registered source, active subscription, public/private visibility, and per-subscriber private authorization before persisting updates. Do not auto-register unknown chats or infer complete coverage from isolated updates.
- [x] Add fake-update, authorization, edit/deduplication, checkpoint, polling-order, crash-replay, membership, and normalization tests. No real Telegram API call was made.
- [x] Add migration 7 and transactional source management for public registration, private registration, explicit authorization, subscriptions, and frozen/current manager state.
- [x] Add public `/subscribe @username`; private-group `/register_source`; private-channel `/register_channel` using a forwarded channel post; and Bot API verification of bot plus initiating administrator roles.
- [x] Add `/share`, `/unshare`, `/subscribe <chat_id>`, `/sources`, `/unsubscribe`, and `/claim_source`. Verify the current manager before sharing/new private subscriptions; freeze management when they lose admin status; preserve existing grants/subscriptions during takeover.
- [x] Make `/start`/`/help` register the Chatbrief Telegram identity and show source onboarding to users outside the legacy single-account digest allowlist.
- [x] Add repository and fake-Bot tests for registration, authorization, manager takeover, subscription lifecycle, verification failures, and onboarding. No real Telegram API call was made.
- [x] Implement user-facing multi-user `/export`, `/export_status`, and `/cancel_export` commands with owner-scoped repository operations.
- [x] Add `/export_recovery` exact-message receipt reconciliation for DELIVERY_UNKNOWN; validates bot sender, private chat, generated filename and export ID; persists receipt and deletion task atomically; missing-document outcomes remain unresolved without resend.
- [x] Add migration 8 and bounded authorized Telegram media collection: private storage (`0700` directories, `0600` files), no persisted Telegram file IDs/original filenames, 20 MB per-file cap, 1 GiB default storage quota, 50 MB companion ZIP cap, MIME allowlist for extension mapping, and failure/size/quota omission metadata.
- [x] Generate and integrity-verify a deterministic `chatbrief-media.zip` companion with generated category paths and no original filenames; omit the ZIP entirely when no eligible binary exists. Primary ZIP remains independent.
- [x] Deliver media companion only after confirmed primary delivery, persist its independent outcome/receipt, schedule its 24-hour Telegram deletion, and never automatically resend an ambiguous media delivery.
- [x] Add periodic media retention cleanup for expired/deleted parent messages and tests for storage permissions, limits, ingestion, export references, ZIP integrity, delivery, and retention.


## Maintenance audit and dependency refresh — 2026-12-01

- [x] Reconcile the application Python requirement to 3.15+ while documenting the separate Python 3.14+ requirement for `pj`.
- [x] Upgrade all compatible locked Python packages; 92 packages resolved and 31 upgraded.
- [x] Refresh pre-commit hook revisions and scope Bandit to production source files (tests intentionally contain assertions).
- [x] Confirm `uv sync --locked` succeeds and no compatible dependency updates remain; HTTPX 0.28.1 is constrained by python-telegram-bot's `httpx<0.29` requirement.
- [x] Refactor snapshot validation/query helpers, UTC timestamp handling, delivery retry guards, cleanup deadline selection, migration-history validation, and worker task exception retrieval.
- [x] Add regression tests for snapshot cutoff/coverage, timestamp validation, retry deadlines, cleanup expiry, migration gaps, concurrent export creation/delivery attempts, worker shutdown races, and unexpected worker task failures.
- [x] Pre-packaging maintenance checkpoint: **726 passed, 7 skipped**, **93.84% coverage**; Pyright 0 errors/warnings/informations; Ruff, Pylint, Bandit, Vulture source scan, and pre-commit passed.
- [x] Refresh Graphify after scheduled archive implementation; **3,419 nodes, 8,599 edges, 133 communities**; diagnostics found zero missing/dangling endpoints, exact duplicate edges, or self-loops. Preserve generated changes and dated curated-graph backups for explicit review before staging.
- [ ] Run/inspect GitHub CI before considering the branch ready to push.


## Step 4d — primary Telegram document delivery (handler implemented; wiring pending)

- [x] Send the verified primary ZIP to the requesting user's private Telegram chat using the installed Bot API client; inject the Bot surface for tests and do not send live messages during development validation.
- [x] Persist confirmed Telegram chat/message/file identifiers and delivery timestamps; only transition `PACKAGING -> READY` after the successful attempt is durably recorded.
- [x] Anchor export availability to exactly 24 hours after confirmed delivery and persist the Telegram deletion task with the applicable 48-hour deletion deadline.
- [x] Apply three total document attempts, exponential backoff (5–30 seconds), and longer Telegram `retry_after` delays; fail permanent Telegram rejection without retry.
- [x] Treat network ambiguity, cancellation, incomplete receipts, and interrupted in-flight attempts as `delivery_unknown`; never automatically resend. Recover interrupted `STARTED` attempts under a newer lease generation and finalize already-confirmed attempts without resending.
- [x] Persist idempotent staging cleanup intent and discard local staged bytes after confirmed delivery or ambiguous delivery once cleanup metadata is durable.
- [x] Add fake-Bot tests for success, expiry, retry-after, ambiguous delivery/no resend, interrupted-send recovery, post-send crash recovery, and cancellation.
- [x] Run focused delivery tests, Ruff, and Pyright — latest focused delivery/repository suite **25 passed**; Pyright **0 errors, 0 warnings, 0 informations**; Ruff passed.
- [x] Run full `./pj check`: **780 passed, 7 skipped**, **91.88% coverage**; Ruff lint/format and Pyright passed. Pre-commit Pylint/Bandit hooks passed; `git diff --check` passed. Vulture's repository scan reported heuristic unused-symbol/test-fixture findings, not new delivery-specific defects.
- [x] Graphify latest refresh after media integration: **3,302 nodes, 8,232 edges, 129 communities**; no missing endpoints, duplicate edges, or self-loops. The cluster-only report is current; 36 labels were renamed by hub and the optional LLM label refresh was not run. Preserve the generated graph changes and dated backup; do not stage them without review.
- [x] Implement the durable cleanup executor for Telegram message deletion and private staging removal; make staging deletion idempotent, persist retry state, respect Telegram `retry_after`, and abandon permanent/unclassified failures.
- [x] Add cleanup executor tests for successful and already-completed deletion, idempotent staging removal, rate limits, transient network retries, forbidden/rejected deletion, and deadline expiry.
- [x] Register collecting/packaging/delivery handlers and cleanup processing in the production export runtime, with graceful shutdown and READY-expiry maintenance.
- [x] Implement user-facing `/export`, `/export_status`, and `/cancel_export`; source registration and subscription lifecycle are implemented.

- [x] Receipt-based `DELIVERY_UNKNOWN` reconciliation: exact bot document reply validation, atomic receipt + cleanup persistence, primary/media-specific resolution, and no blind resend.


## Subject-based scheduled digests — implementation in progress

- [x] Add per-user subject groups with independently selected source subscriptions (migration 10 and repository foundation).
- [x] Persist per-group delivery mode (`ai` or `regular`) and configurable recurrence interval.
- [x] Persist immutable run windows and terminal delivery outcomes; source authorization is rechecked at execution time.
- [x] AI mode: one complete-batch summarization operation, with bounded fragments and hierarchical merging when a window exceeds the prompt budget.
- [x] Regular mode: deliver original post text with source, UTC timestamp, and link; tests assert zero AI calls.
- [x] Add migration 11 lease ownership/expiry, pre-delivery retry scheduling, and a durable marker that prevents blind replay after Telegram sending begins.
- [x] Add an independent polling runtime with lease heartbeats, one-at-a-time claims, graceful shutdown, and application startup/shutdown wiring.
- [x] Add `/subjects` Telegram wizard for group creation/deletion, subscribed-source membership, AI/regular mode, interval presets/custom intervals, schedule disable, and run status.
- [x] Keep ZIP archive schedules and the legacy global `/digest` scheduler separate and unchanged.
- [x] Test authorization revocation, empty windows, fixed boundaries, batch chunk completeness, regular-mode zero AI calls, safe retries, expired leases, and ambiguous-delivery recovery.
- [~] Controlled live integration test: fetched 7 real posts from `@VahidOnline`; AI subject processor delivered one digest to the configured Telegram chat; regular-mode processor preserved all 7 original posts across 4 Telegram chunks with zero AI calls. A separate Telegram sender probe succeeded. One earlier full regular-send attempt ended `delivery_unknown`; it was not retried, and the user later confirmed receiving it.
- [x] Wire explicit owner-only `/backfill [hours]` Telethon history import into the shared archive. It only reads the configured user’s active subscriptions, rechecks that user’s private-source authorization at ingestion time, uses stable Telegram message IDs for idempotent upserts, and records Telethon access separately from Bot API access. Historical media metadata is retained; historical binary downloads and coverage claims are intentionally omitted.
- [x] Use the existing shared `PROXY_URL` environment setting for Telethon, Bot API polling, Bot API requests/sends, and HTTPS clients. The local `.env` already has `PROXY_URL` configured; no proxy value is duplicated in application configuration.
- [x] User confirmed receipt of the earlier multi-part regular delivery that returned `delivery_unknown`; it was not replayed, avoiding duplicate messages.
- [x] Raise `max_tokens_per_summary` in `config.yaml` from 1500 to 4500 after the live Groq test demonstrated truncation at 1500 and a complete summary at 4500.

Design and acceptance criteria: `docs/plans/subject-digest-delivery.md`.

### Validation — subject management and runtime implementation (2026-12-03)

- [x] Migration 11 upgrades an existing version-10 database without modifying earlier migration checksums.
- [x] Full automated suite after shared-proxy and explicit-backfill integration: **925 passed, 7 skipped**, **85.26% coverage**.
- [x] Ruff lint and format checks passed; Pyright reported **0 errors, 0 warnings, 0 informations**; `git diff --check` passed.
- [x] Live read-only connectivity verified through `.env` `PROXY_URL`: Bot API `getMe` succeeded and Telethon connected with the existing session authorized.
- [x] Live Groq source-language check: 7 recent Persian posts produced a summary containing 598 Persian/Arabic-script characters versus 182 Latin characters. No Telegram message was sent; the 4500-token budget was applied in memory only.
- [!] Actual source onboarding remains blocked for the configured test source: Bot API `getChat` returned `BadRequest`, and the application database currently has 0 registered sources and 0 active subscriptions. No database rows were changed during these checks.
- [x] Controlled live AI delivery: 7 source posts, 1 Telegram message, terminal state `delivered` (test-only database).
- [x] Controlled regular-mode processing: 7/7 original posts, 4 Telegram chunks, zero AI calls (capture sender); independent Telegram sender probe returned success.
- [x] The full regular multi-part send initially returned `delivery_unknown`; user subsequently confirmed receipt. No automatic retry or duplicate send was made. The actual application database was not changed by the test.

## Multi-user digest preferences and scheduling — migration 9

- [x] Add per-user daily/weekly schedule preferences with validated local time and IANA timezone; compute next runs using timezone/DST rules.
- [x] Add durable unique schedule-occurrence records and transactional due-slot claiming; unfinished claims are recovered after restart.
- [x] Make schedule reconfiguration/disable invalidate unprocessed claims so stale work cannot run after user changes.
- [x] Atomically create and attach one owner-scoped export job per claimed schedule occurrence; repeated processing returns the same job rather than duplicating it.
- [x] Integrate due schedule processing into `ExportRuntime`; only users with active subscriptions are queued, while busy users and users without sources receive explicit skipped run states.
- [x] Add the `/digest_schedule` interactive daily/weekly settings wizard plus status/off Telegram commands and include the user's schedule in their portable export JSON.
- [x] Add repository, runtime, Telegram command, timezone/DST, restart-recovery, idempotency, and export-serialization regression tests.
- [ ] Multi-user AI-generated summary delivery remains a separate follow-on; scheduled jobs currently deliver personal archive ZIP exports.


### Validation — multi-user scheduled archive exports (2026-12-02)

- [x] `./pj check`: Ruff lint/format passed; Pyright **0 errors, 0 warnings, 0 informations**; full pytest **869 passed, 7 skipped**; coverage **88.23%**.
- [x] Focused schedule/runtime/collecting/export/Telegram regression suite: **118 passed** before the final two concurrency/migration-upgrade regressions; those final schedule + migration tests: **28 passed**.
- [x] Graphify refreshed after this stage: **3,419 nodes, 8,599 edges, 133 communities**; graph JSON diagnostics: zero missing endpoints, duplicate edges, or self-loops.
- [x] `pre-commit run --all-files`: all hooks passed, including Pylint and Bandit.


### Telegram schedule settings wizard (2026-12-02)

- [x] Replace positional schedule setup with an inline-keyboard guided flow.
- [x] Daily/weekly cadence and weekday selection.
- [x] 24-hour hour/minute selector with all minutes selectable; custom `HH:MM` entry.
- [x] Hierarchical IANA timezone region and paginated city selection.
- [x] Review/confirm before saving; cancel/start-over do not mutate the existing schedule.
- [x] Preserve `/digest_schedule status` and `/digest_schedule off`.
- [x] `./pj check`: **869 passed, 7 skipped**, **88.23% coverage**; Ruff and Pyright passed (0 errors); `pre-commit run --all-files` passed, including Pylint and Bandit.


### Telegram source-management wizards (2026-12-02)

- [x] `/subscribe` guided public-vs-registered source selection and identifier entry, retaining positional shortcuts.
- [x] `/unsubscribe` owner-scoped active-subscription picker with cancellation and legacy chat-ID shortcut.
- [x] `/share` and `/unshare` guided source-ID then user-ID entry, preserving current-manager verification and legacy positional shortcuts.
- [x] `/register_source` and `/register_channel` explicit confirmation before fresh bot/user administrator checks and persistence; required group/forwarded-post context remains enforced.
- [x] Add focused tests for guided subscription, subscription selection, manager-authorized sharing, registration confirmation, and rejection paths; full `./pj check` passes.
- [x] Refresh Graphify and run all-file pre-commit hooks; all configured hooks passed and graph diagnostics are clean.


### Subject digest language behavior — 2026-12-03

- [x] Subject AI digests now explicitly override the global `output_language` setting and ask the model to detect the dominant source-post language, use its native script, and preserve that language through hierarchical chunk merges. This is scoped to subject digests; legacy digest output-language configuration is unchanged.
- [x] Regression test covers Persian source text while global output language is English, and verifies that the merge stage also preserves the source language.
- [x] Full automated suite after this change: **903 passed, 7 skipped**. Focused suite: **74 passed**. Ruff passed; Pyright: **0 errors, 0 warnings, 0 informations**.
- [x] Live Groq language verification passed on 2026-12-04 through the shared proxy; the summary used Persian script for the Persian source batch. No digest was sent during the verification.
