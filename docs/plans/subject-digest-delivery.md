# Subject-based scheduled digests

> **Telegram access update — 2026-12-04:** Bot API is the primary source reader. An owner-approved Telethon fallback now supports forwarded private channels when Bot API verification fails, including a bounded 24-hour initial import and live collection for those explicitly authorized sources. See `telegram-hybrid-ingestion.md` for the consent policy and current batch-registration limitation.

## Goal

Add recurring, per-user digests for independently configured subject groups without changing the existing archive-export workflow. Incoming Telegram updates are persisted as they arrive; they must never trigger an AI request. A digest run reads the accumulated messages for one subject group and one completed time window, then produces exactly one batch output for that group.

## Output modes

Each subject group has an explicit delivery mode:

- **AI digest**: pass the complete eligible batch to one summarization request for that subject and window. Do not summarize individual posts during ingestion. If the batch exceeds the provider context budget, apply deterministic batching/chunking with an explicit merge strategy; never silently drop older messages.
- **Regular digest**: do not instantiate or call an AI provider. Deliver the original posts in chronological order with source name, source timestamp, and original Telegram link when available. Split long Telegram deliveries without losing posts.

Both modes consume the same persisted message records and the same immutable window boundaries.

## Subject groups and schedules

- A user can create multiple named subject groups (for example Technology, Jobs, Politics).
- A group can include multiple sources; a source can be included in more than one group.
- Each group owns its delivery mode and independent recurrence interval.
- The group schedule records the exact start/end window for every run. Claims have worker-owned expiring leases. Pre-delivery failures retry with a 30-second delay, up to three total attempts; expired pre-delivery claims are recoverable. A run whose Telegram send began but whose outcome was not confirmed becomes `delivery_unknown` and is never automatically resent.
- Source membership and subscription/authorization are checked at execution time. A user must not receive messages from a source they are no longer authorized to access.
- Empty windows are recorded as empty/skipped runs and do not call AI or send empty digests.

## Collection and processing flow

1. Telegram updates are normalized and stored by the existing ingestion service. No AI work occurs here.
2. A durable scheduler claims due subject-group occurrences and records their immutable time windows.
3. The processor loads all non-deleted messages in the window from the group's currently authorized sources, ordered by source timestamp and stable message identity.
4. AI mode invokes one complete-batch summarization operation. Oversized windows are split into bounded message fragments, summarized in chronological chunks, and hierarchically merged; every source-text fragment is included. Regular mode formats the original posts directly.
5. Immediately before Telegram delivery, the run persists a `delivery_started_at` marker. Confirmed delivery is finalized as `delivered`; a failure before that marker is retryable, while any failure after it is treated as ambiguous and cannot be blindly resent.
6. Retention cleanup remains governed by the existing archive retention policy and must not delete messages needed by an outstanding digest window.

## Separation from existing features

- Keep `/export`, its ZIP packaging, media companion, retention, cleanup, and personal archive schedule behavior unchanged.
- Keep the legacy configured-account `/digest` and global daily scheduler available during migration; do not silently repurpose them.
- The new subject digest scheduler is a separate runtime concern, even if it shares the application database, Telegram Bot API client, and message archive repositories.

## User-facing behavior

The Telegram `/subjects` flow lets a user create and delete subject groups, choose from currently active subscribed sources, choose AI or regular output, configure a recurrence interval (1, 3, 6, 12, or 24 hours, or a custom number of minutes), disable a schedule, and inspect its next run and recent run outcomes. `/subjects status` provides a compact overview; `/subjects new` starts group creation. The regular digest contains original post text (not just titles), with source/time/link metadata. AI output language follows the configured output-language preference. A schedule can be re-enabled by choosing an interval again.

## Acceptance criteria

- Ingesting any number of new posts causes zero AI provider calls.
- One due AI subject run invokes one complete-batch summarization operation for its complete eligible batch (internally chunking and merging only when needed); regular mode causes zero AI calls.
- A source with no active user subscription/authorization contributes no messages.
- Message ordering and window boundaries are deterministic, UTC-aware, and inclusive/exclusive consistently (`start < timestamp <= end`).
- Failed, interrupted, and ambiguous-delivery runs cannot silently advance the watermark or trigger blind duplicate Telegram sends.
- Different subject groups have independent modes, schedules, source membership, and run history.
- Existing archive exports, media delivery, cleanup, and legacy digest behavior remain regression-tested.


## Controlled integration test — 2026-12-03

- Retrieved 7 real text posts from the configured public channel using the existing authorized Telethon session and SOCKS5 proxy.
- Used a temporary SQLite database; the real application database, source registrations, subscriptions, and subject groups were left unchanged.
- AI subject processor completed and delivered one digest to the configured Telegram destination. This test temporarily raised the summarizer output-token budget to 4500; after the successful live check and an earlier truncation at 1500, `config.yaml` was updated to 4500.
- Regular-mode processor produced all 7 original posts in chronological order, requiring 4 Telegram-sized chunks, and ran with no summarizer configured (zero AI calls). A separate short sender probe succeeded through the SOCKS5 proxy.
- An earlier attempt to send the full regular multi-part digest returned `delivery_unknown`. It was deliberately not retried because some parts may already have reached Telegram; the user later confirmed receiving it, so no replay was necessary.
- Integration blockers found at the time of the test: the application database had no registered source subscriptions, and the bot could not verify administrator access to `@VahidOnline`. Follow-up work added the shared archive Telethon history backfill path, available only on explicit owner request via `/backfill [hours]`, and consolidated Bot API polling/sending and Telethon behind one `PROXY_URL`. The actual source still requires registration, an active subscription, and verified Bot API administrator access before scheduled ongoing digests can run.


## Source-language preservation — 2026-12-03

Subject AI digest processing now sets `preserve_source_language=True`. The summarizer explicitly overrides the application's global `output_language` instruction for these runs, asks the model to identify the dominant language among substantive source posts, and requires output in that language's native script (e.g. Persian source posts produce Persian/Farsi text in Persian script). Hierarchical merge prompts carry the same requirement so chunked summaries do not switch back to the configured language. Existing legacy digest flows continue to honor `output_language` as configured.

Regression coverage: Persian input with global output language set to English; merge-stage language instruction; AI subject processor passes the preservation flag. Initial live Groq verification timed out, but the follow-up on 2026-12-04 succeeded through the shared `PROXY_URL`: seven recent Persian posts produced a summary with 598 Persian/Arabic-script characters versus 182 Latin characters. The test did not send a Telegram message and changed the token budget only in memory. The production `config.yaml` was subsequently raised to the same 4500-token cap based on this successful result.


## Integration follow-up — 2026-12-04

- Added a single `PROXY_URL` setting in `.env`; Telegram Bot API requests (normal API and long polling) and Telethon share it. The URL is also exported as `HTTPS_PROXY` for HTTPX-based HTTPS provider clients. SOCKS transport support is declared in the dependency lockfile.
- Wired the existing Telethon history ingestor into the bot as an explicit owner-only `/backfill [hours]` command (1–720 hours). Startup no longer imports historical messages. Backfill uses the shared archive ingestion service and its per-owner Telethon authorization check; it does not establish Bot API coverage or ongoing collection.
- Full validation after these changes: **925 passed, 7 skipped**, **85.26% coverage**; Ruff lint/format passed; Pyright **0 errors, 0 warnings, 0 informations**; `git diff --check` passed.
- Live Bot API `getMe` and Telethon session authorization both succeeded through the shared SOCKS5 proxy. A read-only source-access check returned `BadRequest`; the actual application database still has 0 registered sources and 0 active subscriptions. No application DB rows were changed. Scheduled subject-digest delivery against a real source remains blocked until bot administrator access and subscription are established.
