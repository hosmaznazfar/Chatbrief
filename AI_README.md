# Chatbrief — AI development guide

This is the operational guide for AI-assisted work in Chatbrief. Project facts below are based on the repository manifests, source layout, existing documentation, and CI configuration. Re-check GitHub before relying on a prior handover.

## Start every session with repository verification

1. Confirm repository `hosmaznazfar/Chatbrief`, intended branch, and current GitHub HEAD.
2. Read `CHATGPT_CONTEXT.md`, `docs/AI_WORKFLOW.md`, `docs/handover/current.md`, `FEATURE_IMPLEMENTATION_CHECKLIST.md`, the root `README.md`, relevant ADRs/plans, and the source/tests related to the task.
3. Read [`docs/GRAPHIFY.md`](docs/GRAPHIFY.md) for the shared code-graph workflow. Check the graph artifacts on the exact branch/commit being inspected.
4. Reconcile the handover with current source. GitHub state does not reveal the developer's local uncommitted work; ask for local `git status` when it matters.
5. Inspect the current implementation and existing conventions before proposing changes. Do not infer that a planned feature or architecture is already implemented.
6. Use `docs/CHATGPT_NEW_CHAT_STARTER.md` when starting a new chat.

## Project facts and stack

- Python package: `chatbrief`, located under `src/chatbrief/`.
- Python requirement: `>=3.15`. The standalone `./pj` helper itself remains compatible with Python 3.14+.
- Python environment and dependency management: `uv`; `uv.lock` is committed.
- Backend/application: asynchronous Python Telegram digest application, with AI provider integrations, scheduling, storage, extensibility hooks, and an optional MCP server.
- Packaging: setuptools with src-layout package discovery.
- Development tools declared in `pyproject.toml`: Ruff, Pyright, Pylint, Bandit, Vulture, pytest, pytest-cov, pytest-asyncio, and pre-commit.
- CI: `.github/workflows/ci.yml`; inspect it before changing validation assumptions.

Do not add dependencies or change package managers just to fit the workflow. Graphify is optional development tooling, not an application/runtime dependency and not a required `pj` check.

## Required feature/fix workflow

For every feature request, bug fix, or codebase investigation, follow [docs/AI_WORKFLOW.md](docs/AI_WORKFLOW.md): inspect the current branch and code relationships; request/review a local graph refresh when useful; then implement already-approved work in small reviewed steps. Research and ask for a decision only when a genuinely unresolved material choice or implementation contradiction appears. Do not repeat approval rounds for decisions already approved. Update related documentation alongside each step. After implementation is complete, finalize the migration and planning Markdown files and update the handover.

For non-trivial changes, request these commands when the graph needs refreshing; do not block implementation on an unchanged or machine-local graph rebuild. The developer reviews any generated changes before staging:

```bash
./pj graph refresh
./pj graph diff
```

Do not treat an uncommitted local graph as visible on GitHub. Verify the new graph commit and source revision before relying on it.

## Graph-assisted development (Graphify)

Chatbrief uses the standalone Graphify CLI locally. Its generated graph artifacts are committed to GitHub so ChatGPT can inspect the same architecture map alongside source code.

- Follow [docs/GRAPHIFY.md](docs/GRAPHIFY.md) for the local CLI, pj automation, Git hooks, privacy, and commit workflow.
- Follow [docs/AI_WORKFLOW.md](docs/AI_WORKFLOW.md) for the complete project AI workflow adapted from AIWorkFlow.
- No Codex integration, editor skill, MCP server, or assistant-specific Graphify installation is required.
- Install the standalone CLI with **./pj graph install**.
- Use **./pj graph refresh** to update/build the graph, generate the report and HTML, and print status; use **./pj graph diff** to inspect Git changes to graph artifacts. The developer reviews and commits portable graph outputs before implementation decisions.
- Lower-level operations remain available as **./pj graph build**, **./pj graph update**, and **./pj graph sync**.
- Query locally with **./pj graph query "question"**, **./pj graph path "A" "B"**, and **./pj graph explain "symbol"**.
- Install Graphify's local Git automation with **./pj graph hooks install**; inspect it with **./pj graph hooks status**.
- Commit **graphify-out/graph.json**, **graphify-out/GRAPH_REPORT.md**, and **graphify-out/graph.html** with the source revision they describe. Keep known machine-local state ignored.
- The default pj graph build/update operations are code-only and set **GRAPHIFY_BACKEND=none**; semantic document extraction is opt-in with **--semantic**.
- For ChatGPT sessions using GitHub, read the committed report and relevant graph JSON on the selected branch. The assistant cannot run the developer's local CLI or inspect uncommitted files.
- Use graph relationships to guide exploration and impact analysis, then verify them against current source, tests, and ADRs. Inferred/ambiguous edges are leads, not facts.
- If the graph is missing or may be stale, state that explicitly and trace the source directly.

## Chat workflow conventions

These are assistant workflow conventions, not native ChatGPT slash-command registrations.

- `/help`: explain the available workflows and safety rules.
- `/status`: inspect branch, GitHub HEAD, local worktree (only when local output is available), graph artifact availability/freshness, and validation state.
- `/feature <goal>`: inspect graph/source/docs/tests; request a graph refresh and review graph changes (commit only if artifacts changed); research material options and ask the developer to decide; then implement approved steps as focused commits, update related docs, and finalize migration/planning files after implementation.
- `/fix <problem>`: trace graph and source to establish root cause; research material fix options and ask the developer to decide; then implement approved changes in reviewed, focused commits.
- `/trace <area>`: use committed Graphify artifacts when available to follow imports/calls/dependencies, then verify every relevant relationship against actual source and tests.
- `/review`: inspect the complete diff for architecture, correctness, security, data integrity, localization, tests, and whether graph artifacts need updating.
- `/test`: run only relevant checks when execution access is available; otherwise provide exact commands and request their output.
- `/branch <name>`: verify the target and preserve work; never discard or switch away from uncommitted changes silently.
- `/merge <source> -> <target>`: compare branches, inspect conflicts and validation, and require explicit final approval.
- `/handover`: update `docs/handover/current.md` with verified GitHub state, completed work, actual validation, graph availability/freshness, blockers, and next steps.
- `/sync`: request `./pj graph refresh` and `./pj graph diff` when local execution is unavailable; inspect the graph commit on GitHub before relying on it.
- `/create`: use the plan-first process for new features or components.

## Architecture guardrails

- Keep platform-specific behavior inside platform adapters. Digest/domain logic should not depend on Telegram or a future platform SDK.
- Keep composition and dependency wiring in the root `main.py` and platform builder; avoid recreating service construction in domain modules.
- Use the existing `MessageSource` / `MessageSender` abstractions for platform interactions.
- Keep `Message` limited to intrinsic, platform-neutral message data. Platform-specific channel metadata belongs to the adapter/configuration boundary.
- Preserve the current source layout and imports rooted at `chatbrief`; do not reintroduce imports from a top-level `src` package.
- Preserve the existing configuration validation and backwards-compatibility decisions. Do not change credentials or introduce a new platform's config requirements before its adapter is implemented.
- Respect the existing ADRs and plans. If a new decision conflicts with them, explain the trade-off and update/add an ADR rather than silently changing direction.
- Avoid speculative abstractions. Add a protocol/model only when it expresses a real domain contract or removes a concrete coupling.

## Current implementation status

The current branch has migrated tests to `chatbrief.*`, moved legacy core behavior tests into `tests/test_digest.py`, removed the obsolete platform factory, and made `PlatformBuilder`/root `main.py` the platform composition path. `TelegramBot` requires an injected `CommandService`; the service receives `MessageSource` and `MessageSender` dependencies. Coverage configuration targets the `chatbrief` package. The default prompt template resolves from the packaged resource while older `src/prompts/base_summary.txt` configuration remains compatible. The completed extensibility and storage plans are archived under `docs/plans/completed/`.

The required application-state SQLite database, migration runner, export persistence, lease-fenced worker foundation, migration-4 shared archive schema, typed archive repositories, authorization-aware snapshot, collecting handler, deterministic primary ZIP builder, and optional media companion archive are implemented. Migration 8 adds private media-asset metadata linked to retained messages. Primary document delivery is now implemented as a lease-fenced `PrimaryDocumentDeliveryHandler`: it sends the verified ZIP through the installed python-telegram-bot 22.8 `Bot.send_document` API, persists confirmed chat/message/file identifiers, transitions to `READY` only after a confirmed receipt, sets expiry to exactly 24 hours after delivery, and queues idempotent Telegram-message and staging cleanup tasks. Telegram `RetryAfter` responses use persisted exponential backoff (5–30 seconds, honoring longer server delays; three attempts maximum). Network/timeouts, cancellation, incomplete receipts, and interrupted in-flight attempts become `delivery_unknown`; the handler never blindly resends them and discards local staged bytes after preserving cleanup intent. Permanent Telegram rejections fail the job. The handler is now registered in the production `ExportRuntime` worker composition. `ExportCleanupExecutor` now processes durable Telegram-message and staging-deletion tasks: staging deletion is idempotent; Telegram deletion is scheduled for 24 hours after delivery and abandoned at its 48-hour API deadline; confirmed already-deleted messages count as success; rate limits and positively identified network/I/O failures are retried with persisted 1-minute-to-1-hour exponential backoff while honoring longer Telegram `retry_after`; permanent or unclassified failures are not retried. Cleanup is implemented, tested, and scheduled by the production runtime. Expired READY jobs are purged only after their durable Telegram deletion intent exists; cleanup tasks survive job deletion. The runtime starts after Telegram Bot API initialization and drains worker handlers before the Bot API client shuts down. Authorized Telegram media binaries are now captured during Bot API ingestion. Files use opaque random names in a private media root; the database stores no reusable Telegram file IDs or original filenames. The default per-file cap is 20,000,000 bytes, the default total storage quota is 1 GiB, and the media companion ZIP is capped at 50 MB for Bot API upload. Expired/deleted-message binaries are removed by maintenance while metadata is retained as expired. The central Bot API update-ingestion path is now implemented: sequential long polling, persisted per-update checkpoints, crash replay, normalized message/edit persistence, and active-subscription/private-authorization enforcement for already registered sources. Individual updates do not establish complete collection coverage. Public/private source registration, administrator verification, private-source sharing, manager takeover, and subscription lifecycle commands are now implemented. User-facing `/export`, `/export_status`, and `/cancel_export` commands now connect owner-scoped Telegram requests to the production export worker. `/export_recovery` reconciles a received DELIVERY_UNKNOWN document only when the owner replies to the exact bot-sent document; the handler verifies bot sender, private chat, generated filename, and embedded export ID, then atomically persists the Telegram receipt and 24-hour deletion task. Primary reconciliation transitions the job to READY; media reconciliation resolves only the companion outcome. If the owner cannot find the document, the outcome remains ambiguous and no resend is enabled. Reconciliation after Telegram’s 48-hour deletion deadline records the receipt but requires manual document deletion. When eligible binaries exist, collection creates a separate deterministic `media.zip` with a privacy-safe `media-manifest.json`; it is sent only after primary delivery succeeds. Media delivery has its own outcome and 24-hour deletion task; ambiguous sends are never retried automatically. Owner-approved Telethon fallback is implemented for channels the Bot API cannot read: per-channel decisions and account connection state are persisted, approved owner-only sources receive a scoped 24-hour history import, and the live listener ingests new posts only for approved sources. The legacy message-history database remains separate and is never backfilled.

Bale remains unimplemented. The current platform adapter supports Telegram only.

## Validation commands

Install/synchronize the locked Python environment:

```bash
uv sync --locked
```

Relevant Python checks (use focused subsets during implementation and the full set at integration milestones):

```bash
uv run ruff check src tests
uv run ruff format --check src tests
uv run pyright
uv run pylint src tests --fail-under=8.0
uv run bandit -c pyproject.toml -r src
uv run vulture src vulture_whitelist.py --min-confidence 80
uv run pytest tests/ -v
```

The aggregate Makefile targets are also available:

```bash
make lint
make test
make check
```

Do not claim any command ran unless its output is available. The existing CI workflow is authoritative for CI commands; check it before changing this list.

**Current project state (2026-12-04):** the application package requires Python 3.15+; the standalone `./pj` helper remains Python 3.14+ compatible. The dependency lock was refreshed with `uv lock --upgrade` (92 resolved packages; 31 packages upgraded), and `uv sync --locked` succeeds. `uv tree --outdated` reports only `httpx 0.28.1`, constrained by python-telegram-bot 22.8's `httpx<0.29` requirement. Migrations 5–9 persist each export's request-time retention boundary, the durable Telegram Bot API polling checkpoint, current private-source manager state, message-linked media metadata, and per-user daily/weekly archive schedules with unique run records. `application_storage.message_retention_days` defaults to 14 and filters `collected_at`; `export_staging_path` configures private generation-isolated staging; `media_storage_path`, `max_media_file_bytes`, `max_media_storage_bytes`, and `max_media_archive_bytes` configure private bounded media storage (20 MB per file, 1 GiB total, and 50 MB maximum companion ZIP for Telegram delivery by default). The authorization-aware snapshot includes active subscriptions. Queued and collecting handlers create deterministic schema-v1 JSON/report files plus a separately versioned media manifest and publish through lease-fenced transitions. Only actually stored media binaries receive export-local media references; omissions are aggregated in the primary report. The separate media manifest contains included files only and never contains original filenames, Telegram IDs, or storage keys. `ExportPackageBuilder` adds README, primary ZIP, and a SHA-256 manifest, writes atomically, and validates paths, file types, CRC, export identity, sizes, and checksums; the primary ZIP is independent of the optional media artifact and packaging does not transition a job to READY. Per-user daily/weekly archive schedules are persisted and included in owner exports; other personal preferences remain future work. Export delivery attempts are persisted per owner for recovery/status, but they are not a portable historical delivery archive; global settings and legacy Telegram tracker IDs remain excluded. The primary Telegram delivery handler and durable cleanup executor are implemented and covered by focused fake-Bot tests; both are wired into the production export runtime. The runtime starts after Telegram Bot API initialization, runs queued/collecting/packaging handlers, processes cleanup and expired-READY metadata purge every 15 seconds, and drains before Bot API shutdown. The unit test suite uses mocked Telegram interactions; live Telegram API checks are recorded in `docs/handover/current.md`. Supported binary media categories are image, video, document, and audio; stickers/other media are recorded as unsupported without downloading. A Telegram edit that replaces an attachment refreshes the private binary and checksum; an edit that removes the attachment invalidates and deletes the old binary. Replacement accounts for the previous asset when enforcing the storage quota. Historical media backfill is not implemented. Cleanup retries transient failures from 1 minute to 1 hour, honors longer Telegram `retry_after`, and does not retry permanent/unclassified failures. Focused cleanup/delivery/repository suite: **35 passed**; full validation after the latest channel-registration and Telethon-ID fixes: **952 passed, 7 skipped**, **81.82% coverage** (including unsupported-media and private-root overlap regressions); Ruff lint/format and Pyright (**0 errors, 0 warnings, 0 informations**) passed. Source registration/subscription is implemented through `/subscribe`, `/register_source`, `/register_channel`, `/share`, `/unshare`, `/claim_source`, `/sources`, and `/unsubscribe`. Owner-approved Telethon fallback is implemented for channels the Bot API cannot read; it is not activated for channels without per-channel consent. The legacy message-history database is never backfilled. User-facing multi-user export request/status/cancel commands and optional media collection/packaging/delivery are implemented. The core Bot API update receiver and normalized archive ingestion receive sources provisioned by the source-management commands. Pre-commit passed all configured hooks, including Pylint and Bandit. Vulture reported its existing heuristic false positives/unused test-fixture symbols; no newly introduced findings were specific to the delivery handler. Never backfill the legacy message-history database automatically. Graphify was refreshed locally after scheduled archive implementation: **3,419 nodes, 8,599 edges, 133 communities**; no missing/dangling endpoints, duplicate edges, or self-loops. Its report is cluster-only, and the optional LLM label refresh was not run. Latest scheduled-archive refresh: **3,419 nodes, 8,599 edges, 133 communities**; direct diagnostics found zero missing endpoints, duplicate edges, or self-loops. Graphify renamed 35 communities from their hubs; optional LLM label refresh was not run. Preserve generated graph changes and dated curated backups; nothing is staged or committed.

## Project workflow helper

The root `./pj` is a Python 3.14+ script implemented with the Python standard library only. It does not require Cargo, Rust, or third-party Python packages. Graphify is an optional external CLI used by the separate pj graph command group.

Runtime/tool requirements:
- Python 3.14+ to execute `pj`.
- `uv` to synchronize the environment and run the configured Python checks.

Read-only commands:

```bash
./pj --help
./pj doctor
./pj workflow validate
./pj check --list
./pj check --dry-run
```

`./pj doctor` verifies that the current interpreter is Python 3.14+, that `uv` is available, and that the workflow configuration exists and validates. `./pj workflow validate` only validates `.pj/workflow.toml`; it does not orchestrate feature/fix stages. `./pj check` runs the configured Python quality checks, while `./pj graph refresh` and `./pj graph diff` support the graph-first development process. It exits non-zero when a required prerequisite or the configuration is missing/invalid. `./pj check` runs the configured checks in order. Run focused tests for each implementation slice and the full suite at appropriate integration milestones; the earlier refactor validation gate has been cleared. The project and quality-check workflow are Python-only. Graphify is not a check prerequisite: its independent pj graph commands are optional local graph operations.

## Git and change safety

- Inspect before editing. Preserve user changes and unrelated project conventions.
- Keep changes scoped to the requested task and branch.
- For an authorized feature/fix task, commit each reviewed implementation step and its related documentation directly to the intended branch. Ask before pushing, merging, deploying, publishing, or running migrations. When the local Graphify CLI is unavailable to the assistant, ask the developer to refresh, review, and commit graph artifacts locally.
- Do not overwrite existing docs/config wholesale; make focused updates and preserve project-specific content.
- Never put credentials, tokens, private session files, or real local config in tracked files.
- Distinguish verified GitHub state from unknown local worktree state.
- Report validation as passed, failed, skipped, or not run; never blur those categories.

## End-of-session handover

Update `docs/handover/current.md` when meaningful work is completed. Record the exact repository/branch/commit if verified, decisions, files changed, checks actually run, checks deliberately deferred, graph artifact availability/freshness, blockers, and the next concrete action. Do not invent local state or test results.


## Graphify artifact completion and hook verification

The current `pj graph build` and `pj graph sync` commands perform code extraction. Graphify may finish that step with only `graphify-out/graph.json` and its internal analysis state, and print a recommendation to run `cluster-only`. That means the graph can exist while `pj graph status` still reports it as incomplete because the human-readable report and visualization have not been generated.

From the repository root, complete the graph artifacts explicitly:

```bash
./pj graph build
graphify cluster-only .
./pj graph status
```

After source changes or a pull/merge, use:

```bash
./pj graph sync
graphify cluster-only .
./pj graph status
```

Confirm that `graphify-out/GRAPH_REPORT.md` and `graphify-out/graph.html` exist before treating the shared graph as complete. Review all generated files before staging; the portable graph/report/visualization and manifest are candidates for Git, while internal analysis files, absolute-path markers, caches, and machine-local state must not be committed unless their portability has been verified.

Graphify's post-commit hook can launch a background rebuild. Check its completion and `git status --short` afterward. If tracked graph artifacts changed, inspect the diff, commit the reviewed graph update with the matching source revision, and only then push. Hooks never replace explicit review.

Do not add assistant-specific integrations as part of this project's Graphify workflow. In particular, review any newly generated `.codex/` configuration or agent-instruction files rather than assuming they are required; the intended integration is the local Graphify CLI, `pj`, and Git hooks only.


## Latest implementation update — 2026-12-02: per-user archive schedules

Application-state migration 9 adds one durable daily/weekly schedule per Telegram user plus unique occurrence/run records. Telegram `/digest_schedule` starts a private-chat inline-keyboard wizard: choose daily/weekly, weekday when weekly, hour and minute, timezone region, then city; review and confirm before persistence. Exact `HH:MM` entry is also supported. `/digest_schedule status` displays the saved settings and `/digest_schedule off` disables them. Due occurrences are transactionally claimed, schedule advancement is persisted, and unfinished claims are retried after restart. Reconfiguration and disable cancel stale unprocessed claims. `ExportRuntime` queues owner-scoped ZIP export jobs only for users with active subscriptions; existing blocking jobs are recorded as `skipped_busy`, and users without active sources as `skipped_no_sources`. A claimed occurrence and its export job are linked atomically/idempotently. The owner's configured schedule is included in their export JSON. These scheduled jobs are archive ZIP exports, not multi-user AI-generated summaries; legacy `/digest` remains limited to its configured account. See `docs/plans/application-state-database.md` and `FEATURE_IMPLEMENTATION_CHECKLIST.md`.


### Telegram source-management settings wizards (2026-12-02)

`/subscribe` now opens an inline choice between a public username and a previously registered source chat ID, then accepts the identifier as private-chat text. `/unsubscribe` lists only the requesting user's currently active subscriptions and ends the selected subscription after a button press. `/share` and `/unshare` guide the manager through a private-source chat ID and a target Telegram user ID; the existing manager/admin verification is performed before the authorization is changed. `/register_source` (invoked inside the private group) and `/register_channel` (in the bot's private chat) show guided registration. `/register_channel` collects one or more forwarded channel posts (public usernames and private channels), deduplicates by chat ID, and verifies Bot API access for each when Finish is pressed. Bot-API-accessible channels are registered normally; channels the Bot API cannot read are listed together and trigger one owner consent prompt. Per-channel approval/decline is persisted separately, and mixed batches never overwrite decisions for previously approved channels. Channels requiring fallback use the existing phone → login-code → optional-2FA wizard only when the personal account is not already connected, then register through Telethon with their actual public/private visibility preserved, import the recent 24-hour history, and join the live fallback listener. Public channels are eligible for Telethon when Bot API access is unavailable. Each channel requires its own saved approval; the global fallback toggle never grants consent to a new channel. Numeric Telegram chat IDs are converted to integers before Telethon entity resolution. Durable Bot API polling explicitly requests `callback_query` updates, so the inline-button registration, settings, subject, and schedule wizards receive their actions. Temporary Telegram errors are reported separately and never trigger personal-account consent. /channels and /channel_status open a guided channel list with per-channel visibility and configured reader details; /sync_channels opens a confirmation wizard that rechecks Bot API access first and retries only previously approved Telethon fallbacks; /settings remains the inline wizard for editing individual access decisions and connecting the personal account. Cancel clears the transient wizard draft without changing repository state. Existing positional `/subscribe`, `/unsubscribe`, `/share`, and `/unshare` forms remain supported. The registration commands retain their required Telegram context; protected-content posts that Telegram will not forward remain unsupported.

Focused Telegram command-wizard validation: **74 passed**. Full `./pj check` after the source-management wizard change: **872 passed, 7 skipped**, **87.68% coverage**; Ruff lint/format and Pyright (**0 errors, 0 warnings, 0 informations**) passed. The seven skips are PostgreSQL integration tests requiring `TELEBRIEF_TEST_PG_URL`. All Telegram tests use fakes; no live Telegram API calls were made. Pre-commit passed all configured hooks, including Pylint and Bandit. Graphify was refreshed: **3,433 nodes, 8,642 edges, 142 communities**; direct diagnostics found zero missing endpoints, duplicate edges, or self-loops. Optional LLM label refresh was not run.
