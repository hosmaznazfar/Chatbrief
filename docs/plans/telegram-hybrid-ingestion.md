# Telegram Hybrid Ingestion and Multi-User Support

> **Owner-approved Telethon fallback checkpoint — 2026-12-04:** Migration 12 stores owner-scoped personal Telegram fallback consent/connection state and per-channel decisions. Bot API remains primary; a forwarded channel (public username or private) that the bot cannot read can request personal-account fallback. Approval and decline are persisted separately for each channel; new channels require their own decision. Mixed batches ask only about channels without an effective approval, and declining a new channel does not revoke a previously approved channel. `/settings` lists and edits decisions and links to the existing subject-group and personal-schedule wizards. The in-bot login flow handles phone number, Telegram code, and optional 2FA, deletes submitted login messages, and restricts the Telethon session file/directory permissions. An approved channel is registered as an owner-only source, its recent 24-hour history is imported, and Telethon live ingestion is restricted to explicitly approved fallback sources. If Bot API access is later restored, the Telethon listener excludes that source. On restart, the listener starts only for an enabled and connected owner session. `/register_channel` collects multiple forwarded channel posts, including public usernames, checks Bot API access per channel, registers Bot-API-accessible channels normally, and presents one combined owner consent prompt for channels the bot cannot read. Approved owner-only sources use Telethon for scoped 24-hour history import and live fallback ingestion. Numeric Telegram chat IDs are converted to integers before Telethon entity lookup. Durable polling requests `callback_query` updates, enabling the inline-button wizards; a live Finish and verify callback was exercised. Decisions are persisted per channel; transient Telegram errors do not trigger fallback consent.

> **Implementation checkpoint — 2026-12-04:** The current branch includes migrations through version 12, typed shared-archive/source-management repositories, authorization-aware snapshot/collecting, deterministic primary ZIP packaging and delivery, durable cleanup/runtime integration, central Bot API update ingestion, Telegram source onboarding, owner-approved Telethon fallback, and bounded media binary collection/storage/optional ZIP delivery. Public and registered sources are subscribed through `/subscribe`'s guided selection/text flow (the positional identifier form remains supported); private groups use `/register_source` in-chat with an explicit confirmation; channels use `/register_channel` in the bot's private chat, forward one or more posts, and tap Finish and verify; Bot API access is checked per channel and channels the bot cannot read are grouped into one owner consent prompt. Current Telegram administrators can grant/revoke private-source access through guided `/share` and `/unshare` steps (source chat ID, then target user ID; positional forms remain supported), and take over after a previous manager is verified inactive with `/claim_source`. `/sources` lists subscriptions and `/unsubscribe` presents a selectable list. Bot and human administrator status are checked through the Bot API; private management and new subscriptions freeze when the current manager is no longer an administrator. Bot API collection remains forward-only. An owner-only `/backfill [hours]` command (1–720 hours) can explicitly import recent history through the linked Telethon session into the same normalized, authorization-checked archive; startup never performs this backfill. Multi-user digest scheduling remains separate. Per-user archive export request/status/cancel commands and safe ambiguous-delivery guidance are implemented. Do not backfill the legacy message-history database automatically.

> Earlier sections below retain historical design decisions and implementation notes; where they conflict with the current 2026-12-04 checkpoint above, the current checkpoint is authoritative.

**Historical status (2026-12-02):** Approved direction; implementation includes migration 8, typed archive/source/message/coverage/source-management repositories, authorization-aware snapshots and collecting handlers, primary ZIP packaging/delivery, durable cleanup and production runtime integration, central Bot API long polling with durable per-update checkpoints, and Telegram source registration/subscription commands. Incoming messages/edits are normalized and upserted only for registered sources with active public subscriptions or active private-source authorization while the source manager remains verified. Individual updates do not establish coverage intervals, so snapshot gaps remain visible. Explicit Telethon history backfill is available through `/backfill [hours]`; it does not establish Bot API coverage. Media binary collection/optional media ZIP and user-facing multi-user export commands are implemented with owner-scoped creation/status, queued-only cancellation, and manual-review-only recovery for ambiguous delivery.
**Scope:** Future Telegram architecture evolution  
**Existing libraries:** Keep `python-telegram-bot` and Telethon



### Current implementation policy — Bot API first, per-channel Telethon fallback

The active ChatBrief channel-registration workflow uses a Bot API-first policy:
- Verify whether the bot can read each forwarded channel. Channels readable through the Bot API are registered with Bot API access and do not require personal-account consent.
- If Bot API access cannot be verified because the bot is not an administrator/member with sufficient access, offer the configured owner's linked Telethon account as an alternative. This applies to both public and private channels; public usernames do not disqualify a channel from Telethon.
- Ask for explicit consent independently for each channel. Batch registration may present one combined approval prompt, but persists a separate decision for every channel. Previously approved or declined decisions are reused; a global fallback toggle must never silently approve a new channel.
- Verify the channel through the connected Telethon session before registration. Store the channel's actual public/private visibility independently from its access method.
- Keep Bot API as the default reader and delivery transport. Telethon live ingestion and history import are enabled only for channels with an active per-channel approval and verified Telethon access. If Bot API access later becomes available, it takes precedence and the Telethon listener excludes that source.
- Channel registration, consent review, account connection, and channel management remain guided Telegram wizard flows; no channel administrator grant is required when the personal account can read the channel.

## Implementation update — central Bot API update ingestion (2026-12-02)

The local implementation now adds the first central Bot API ingestion slice:

- `NormalizedMessage` and `MessageIngestionService` define the application/storage ingestion boundary. Telegram SDK objects remain in `platforms/telegram/ingestion.py` and do not enter the application-storage service.
- `ArchiveRepository.get_ingestible_source()` resolves only an already registered Telegram source with at least one active eligible subscription. Public sources need an active subscription; private sources additionally require an active authorization for that same subscriber. Unknown visibility, unknown chats, ended/suspended subscriptions, and unauthorized private sources are rejected. Updates never auto-register a source or create a subscription.
- The Telegram adapter normalizes channel/group/supergroup messages, edits, public links, and media metadata. It ignores private bot conversations, bot-authored messages, bot commands, and content-free service messages. Authorized media binaries are downloaded into private opaque-key storage with a configurable 20 MB maximum per file, 1 GiB default total quota, and 50 MB companion ZIP upload cap. Telegram file IDs and original filenames are not persisted.
- `my_chat_member` updates mark a known source inaccessible when the bot is removed/kicked and unknown when it is added/restricted; receiving an eligible message itself confirms current Bot API access. Merely being added to a group does not prove that privacy settings allow ordinary-message visibility.
- Telegram polling is now sequential long polling through the initialized `python-telegram-bot` application. The custom poller requests only message/edit and bot-membership update types, ingests before advancing the offset, dispatches normal command handlers, then persists the processed `update_id` in migration 6. If ingestion or checkpoint persistence fails, the same update is requested again; message upserts are idempotent. The last checkpoint is advanced after each item in a returned batch, so a later item failure does not replay already-processed commands from that batch.
- The optional legacy message-history database is untouched. Telethon remains disconnected from ongoing ingestion and is not used as a fallback. The implementation does not claim coverage from isolated updates: only a separately proven complete interval may be recorded. Telegram retains pending updates for a limited period (up to 24 hours), so downtime beyond that window can still create coverage gaps; the archive remains the durable store once updates have been processed.

The ingestion slice was initially validated with only pre-provisioned source records; the subsequent source-management implementation below now provides the user-facing registration and subscription paths. No real Telegram API call was made during development validation.

## Implementation update — source registration and administrator verification (2026-12-02)

Migration 7 adds `source_managers`, a single current manager per private source with `active`/`frozen` state and the last successful Telegram administrator-verification timestamp. `SourceManagementRepository` performs source creation, Bot API access confirmation, first subscription, manager assignment, and the manager's initial private-source authorization in one SQLite transaction. Public source registration/subscription is likewise atomic. Repeated registration by the same manager is idempotent; an active different manager cannot be displaced through ordinary registration.

The Telegram adapter now exposes these commands:

- `/start` and `/help` register the Telegram identity in the application database and show onboarding instructions to users even though legacy `/digest` remains restricted to its configured account.
- `/subscribe` opens a guided choice between a public username and a registered source chat ID, then applies the same verification and authorization checks as the legacy positional forms. The bot must be a Telegram administrator so the implementation can verify message visibility conservatively.
- `/register_source` must be invoked inside a private group/supergroup. The user confirms the inline prompt; the callback then verifies both the initiating user and Chatbrief as current administrators. The initiating administrator becomes the source manager, receives an explicit private-source grant, and is subscribed.
- `/register_channel` must be used in the bot's private conversation. Forward one or more posts from public or private channels, then tap Finish and verify. The bot and initiating user are checked as current channel administrators for each Bot-API-accessible channel. Channels inaccessible to the Bot API are grouped into one owner consent prompt; personal-account decisions are stored per channel. Protected-content posts that cannot be forwarded are not supported by this registration path.
- `/share` and `/unshare` are private-chat guided flows: enter a private source chat ID, then the target Telegram user ID. Both are restricted to the currently verified source manager. Their former two-ID forms remain supported. Revocation immediately ends that user's active subscription.
- The registered-source branch of `/subscribe` accepts a chat ID and subscribes only when the requester has an active private-source grant (if private), the bot has verified administrator access, and the current source manager is still a Telegram administrator.
- `/sources` lists only the requester's active subscriptions and only private sources for which their grant remains active. `/unsubscribe` presents that same owner-scoped list for selection; the legacy chat-ID form remains supported. Unsubscribe ends only the requester's subscription; it does not delete shared archive data.
- `/claim_source` is invoked inside a private group or as a reply to a forwarded private-channel post. It verifies the new administrator and bot status, checks the previous manager's current administrator status, freezes an inactive manager, and transfers management without revoking existing grants or subscriptions. It refuses to displace a manager who is still a Telegram administrator.

If a manager is found to have lost administrator status, management is frozen. Existing authorized subscriptions and archived messages are preserved, but new subscriptions and sharing changes are blocked until a current administrator claims or restores management. Bot API access and human manager status are checked separately; losing bot-admin status does not incorrectly revoke a human manager. API verification failures fail closed and do not expose raw Telegram errors to users.

No live Telegram calls were made during development. Command/media tests use fake Bot API responses; source repository tests exercise SQLite transactions and migrations through version 8. Focused source-management and Telegram command tests: **26 passed**; latest full `./pj check`: **834 passed, 7 skipped**, **89.08% coverage**; Pyright reported zero errors/warnings/informations. Pylint scored **9.82/10** across the full `src/` and `tests/` trees; pre-commit and Bandit passed. Graphify now contains **3,302 nodes, 8,232 edges, and 129 communities**, with no dangling endpoints, duplicate edges, or self-loops. Collection begins with newly received updates after registration; historical import is an explicit owner-only `/backfill [hours]` operation. User-facing digest scheduling remains outstanding; owner-scoped export request/status/cancel and ambiguous-delivery manual-review commands are implemented.

## Goal

Evolve Chatbrief from its current single-user, Telethon-backed collection flow into a multi-user service with two complementary Telegram ingestion paths:

1. **Central Bot API ingestion (default):** users can use Chatbrief without linking a personal Telegram account or providing a phone number.
2. **Optional user-account integration (historical access):** a user may explicitly link their own Telegram account through the existing Telethon integration to backfill history from chats that account can access.

Both paths must feed one platform-neutral message-processing and persistence pipeline. Digest generation must not depend on which Telegram API collected a message.

This document combines the target architecture with dated implementation checkpoints. The checkpoint sections above describe the current implemented subset; requirements elsewhere in this plan remain targets unless explicitly marked implemented.

## Decisions

### 0. Chatbrief user identity and registration

- **Use Telegram identity as the Chatbrief user identity.** A user starts a private conversation with the central bot, and their Telegram user ID identifies their Chatbrief user record.
- Do not introduce a separate email/password account system for this Telegram-first product.
- Keep optional Telethon account linking separate from Chatbrief identity. Linking a personal Telegram account is an explicit capability for historical backfill, not a registration requirement and not a replacement for the bot identity used for Chatbrief authorization and delivery.
- Scope subscriptions, source permissions, digest preferences, schedules, and delivery records to the Chatbrief user identified by that Telegram user ID.
- Treat the Telegram user ID as an external identity key; do not use usernames or display names as stable identifiers.


### 0.1 Optional Telethon account-linking constraints

- A linked Telethon account must be the **same Telegram account** as the Chatbrief identity established through the central bot. During linking, compare the authenticated Telethon user's numeric Telegram ID with the Chatbrief user's Telegram ID; reject a mismatch.
- A Chatbrief user may have at most one active Telethon account/session link.
- Replacing an existing link requires explicit user confirmation. The replacement flow must revoke and invalidate the previous session so it cannot continue to be used.
- Linking and unlinking Telethon must not create, replace, or delete the user's Chatbrief identity, subscriptions, or digest preferences.
- This is an approved target policy; implementation details for safely rotating session credentials and handling failed re-link attempts remain part of the session-lifecycle design.

### 1. Retain the current libraries and implementation

- Keep `python-telegram-bot` for Bot API commands, updates, and message delivery.
- Keep Telethon for optional user-account authentication and historical retrieval.
- Do not introduce aiogram, Hydrogram, TDLib, GoyGram, or another Telegram client as part of this work.
- Preserve the current working Telegram behavior while introducing the new ingestion path incrementally.

### 2. Separate ingestion from digest generation

- Both Bot API updates and Telethon history results must be normalized into the same internal, platform-neutral `Message` representation.
- Introduce or refine an ingestion boundary only after inspecting the existing collector, message model, storage interfaces, and tests.
- Keep Telegram SDK types, update objects, MTProto entities, authentication, session management, and Telegram-specific identifiers inside the Telegram adapter/integration boundary.
- Digest collection, filtering, grouping, summarization, formatting, and delivery must not depend on Bot API or Telethon objects.

### 3. Central Bot API is the default

- The central bot is the default way to use Chatbrief.
- A user must be able to register, configure sources, and receive digests without linking a personal account.
- The bot must be added to a group/supergroup with sufficient message visibility (privacy mode disabled or bot administrator, as appropriate) and to channels it should ingest.
- Bot API ingestion is forward-looking. Telegram does not provide bots with arbitrary historical chat retrieval.
- Chatbrief must continuously receive and persist updates itself. Telegram's pending Bot API updates are retained for a limited period (currently up to 24 hours); this is not a substitute for Chatbrief's own durable storage.
- A requested lookback window can be served from Chatbrief's own stored messages only when collection coverage is known to be complete.

### 4. Telethon is optional and user-owned

- Linking a Telegram user account is explicit opt-in and is not required for normal bot use.
- Each linked account/session belongs to exactly one Chatbrief user.
- A linked account can backfill historical messages only from chats the Telegram account itself can access.
- Telethon history backfill and Bot API live ingestion must converge on the same normalization and persistence path.
- Bot-token MTProto authorization is not a substitute for user authorization for history methods restricted to users.

### 5. Separate chat access, subscriptions, and digest organization

These are distinct concepts and must not be conflated:

- **Chat/source access:** whether the central bot or a linked user account can read a Telegram chat.
- **User subscription:** whether a Chatbrief user has selected that chat as one of their digest sources.
- **Digest preferences:** lookback, filters, prompt overrides, delivery settings, and other per-user choices.
- **Digest grouping:** how a user's subscribed sources are grouped in their digest (including the existing channel/topic grouping concepts).

A Telegram group/supergroup is a source chat. A `DigestGroupConfig` grouping is an application-level digest organization feature; they are not the same thing.

### 6. Deduplicate across ingestion paths

- Define a stable source-message identity using the Telegram chat identifier and Telegram message identifier (with platform/source namespace where needed).
- Enforce uniqueness in persistent storage so overlapping Bot API ingestion and Telethon backfill cannot create duplicate messages.
- Handle edits, deletions, media metadata, and messages without text deliberately; do not assume message text is a safe identity.
- Confirm the correct key and update semantics against the existing schema before implementing migrations.

### 8. Shared archive and source-access policy

- Use one shared, deduplicated archive of source messages rather than a separate message copy for every subscriber.
- Per-user subscriptions reference source chats; subscription state and source-access authorization are separate.
- Enforce strict source-level access checks on every message/history/digest query. Shared storage must never imply shared user access.
- Public channels and public groups may be subscribed to by any Chatbrief user without channel/group administrator approval, provided the central bot can access the source.
- Private channels and groups require established access through the central bot or a linked Telegram user account.
- Any current Telegram administrator may register a private channel or private group and initially control its Chatbrief sharing policy; the creator does not have exclusive authority. For private groups, registration is initiated inside the group and the initiating user must be verified as a current administrator. For private channels, use the separate administrator-verification flow. Other Chatbrief users require explicit authorization before subscribing.
- If the registering administrator later loses administrator status or leaves a private channel/group, their Chatbrief management authority is revoked. Any current administrator of that Telegram chat may claim management of the existing Chatbrief source. The claim must verify current administrator status, preventing a source from becoming permanently orphaned.
- When management is transferred through this takeover process for either a private channel or private group, preserve existing user sharing authorizations and subscriptions. The new administrator inherits management authority and may subsequently change sharing policy; takeover alone must not silently revoke existing users.
- If Chatbrief cannot verify any current Telegram administrator for a private source, freeze its Chatbrief management operations: do not allow sharing-policy changes, new sharing authorizations, or new subscriptions until a current administrator is verified again. Preserve existing authorized subscriptions and archived messages; do not revoke existing users solely because management is temporarily unavailable. Continue or stop live ingestion according to the separate central-bot-access and authorized-subscription rules. Once an administrator is verified, restore management without requiring existing users to subscribe again.
- A user's membership/access through their own linked Telegram account does not automatically grant the central bot access, or grant other Chatbrief users access.
- Keep public-source discovery/availability distinct from the question of whether a particular ingestion path can technically read the source.

### 9. Subscription-driven ingestion and configurable retention

- Start collecting a source when its first authorized Chatbrief user subscribes.
- Continue collection while at least one authorized subscription remains active.
- Stop collection when the last authorized subscription ends or loses access.
- When the last authorized subscription ends, retain already archived messages for a configurable grace period; the default is **14 days**.
- If an authorized subscription is restored before the grace period expires, cancel the pending expiry and resume collection.
- If the grace period expires with no authorized subscribers, delete the archived messages for that source, subject to any separately approved legal/operational retention requirements.
- Revoking a user's authorization takes effect immediately. The grace period governs archive retention, not continued access for the revoked user.
- Make the grace period configurable; do not hardcode 14 days into deletion logic.

### 9.1 Rolling per-source message retention

- Bound the shared message archive with a rolling retention window for each source. The default is **14 days**: retain messages collected within the most recent 14 days and automatically delete older message records, even while the source has active authorized subscribers.
- Make this message-retention duration configurable; do not hardcode 14 days into cleanup logic.
- Apply the rolling message-retention rule independently of subscription state. Active subscriptions do not cause an unlimited accumulation of raw source messages.
- Keep the existing last-subscriber grace period as a separate source-lifecycle rule. When the last authorized subscription ends, start the configurable source-archive grace period (14 days by default). If an authorized user resubscribes before it expires, cancel full-source archive deletion; if it expires without an authorized subscriber, delete the source's remaining archived messages and source archive data.
- The source grace period does not extend the age of individual messages: messages older than the rolling message-retention window are still deleted. Resubscription cannot recover messages already expired under that policy.
- Digest lookback and AI summarization inputs must respect the retained archive window. Do not accumulate an unbounded raw-message corpus merely to provide context to the AI.
- Track collection coverage for the retained window separately from message rows, so pruning old messages does not make incomplete recent collection appear complete.

Implementation status (2026-12-02): rolling message retention is configured through `application_storage.message_retention_days` (14 days by default), and export snapshots filter on `collected_at` using a request-time boundary persisted with each job. Source registration, explicit authorization, and per-user subscribe/unsubscribe are implemented, but the last-subscriber grace period remains a separate policy; automated archive pruning, transactional source-message deletion, and cleanup scheduling are not implemented yet.

### 10. Telethon scope: explicit historical backfill only

- Telethon is optional and is used only for historical backfill explicitly requested by a user.
- The central Bot API is the only continuous ingestion path in this architecture.
- Do not use Telethon as a continuous collector or automatic fallback when the central bot cannot access a source.
- A source readable only through a user's linked account may be backfilled, but it will not receive ongoing collection under this policy.
- **Central-bot access is required for an active subscription.** If the bot cannot access a source, Chatbrief may offer a one-time historical backfill and summary through the linked account, but must not activate an ongoing subscription. The user must arrange central-bot access before an active, continuously updated subscription can begin.
- Users without linked accounts remain fully supported for sources the central bot can access; their historical lookback is limited to the shared archive's available messages.

### 7. Secure linked user sessions

- Treat Telethon session data as account credentials.
- Associate every session with its owning Chatbrief user; never share one user's session with another.
- Encrypt session material at rest and restrict access to the process/components that require it.
- Never log session contents, login codes, passwords, or other authentication secrets.
- Provide disconnect/revocation and session deletion flows.
- Define retention, backup, key management, and recovery behavior before enabling multi-user session storage in production.

### 10.1 Message edits, deletions, and overlapping backfill

- When Telegram reports an edit to an already archived source message, update the existing archived record to the latest known message content and metadata. Do not create a second logical message for the edit.
- When Telegram explicitly reports that a source message was deleted, reflect that deletion in the archive (for example, by marking the record deleted or removing it according to the eventual retention/audit design).
- Do not claim complete deletion detection: only apply deletion handling when the relevant Telegram integration actually receives reliable deletion information. Absence of a deletion event must not be interpreted as proof that a message still exists.
- When Telethon historical backfill overlaps with a message already collected through the Bot API, reconcile both observations against the same stable source-message identity and update the existing record rather than inserting a duplicate.
- The exact soft-delete versus hard-delete representation, edit history/audit requirements, and conflict-resolution rules remain schema/design decisions for the migration proposal.

The central Bot API ingestion path now upserts edits and deduplicates by stable source/message identity. Telegram deletion updates and linked-session overlap reconciliation remain unimplemented; exact soft-delete/audit semantics are still open.

### 11. Central bot access loss and restoration

- If the central bot loses access to a private source, mark it inaccessible and suspend live Bot API ingestion.
- Preserve existing subscriptions and sharing authorizations in a suspended state; do not cancel subscriptions merely because bot access was lost.
- Preserve the shared archive. Access loss does not itself trigger archive deletion or change the configurable retention policy.
- Notify affected subscribers that live updates are paused because the central bot cannot access the source. Notification delivery and retry behavior remain implementation-design details.
- Do not use Telethon as a fallback collector. Telethon remains limited to explicit, user-requested historical backfill.
- When central-bot access is restored, automatically resume live ingestion if at least one authorized subscription remains and the source's management/sharing rules permit it.
- Restoring bot access does not bypass a frozen management state: if no current administrator can be verified, the existing no-admin policy still blocks new subscriptions and sharing-policy changes.
- If all subscriptions end while ingestion is suspended, apply the normal last-subscription lifecycle and configurable archive-retention grace period.

**Implementation status — 2026-12-02:** `my_chat_member` updates persist bot access loss/addition states. Registration, sharing, new private subscriptions, and manager takeover independently verify bot administrator access. The current manager's Telegram administrator status is rechecked before private sharing changes and new private subscriptions; loss of that status freezes management and new private subscriptions while preserving existing grants/subscriptions. Automatic subscriber notifications, last-subscriber grace-period deletion, and automatic restoration notifications remain unimplemented.

## Digest scheduling, incremental windows, and one-time requests

The user has approved the following product behavior direction. These are target requirements,
not implemented capabilities.

### Scheduled digest configuration

- Users configure digest schedules independently for their own digest groups (each group may contain one or more subscribed source chats).
- Require each user to configure a valid IANA timezone explicitly before allowing them to create a digest schedule. Provide a bot command such as `/timezone Europe/Berlin`; users may change the configured timezone manually at any time. Do not silently default scheduled digests to UTC when the user has not configured a timezone.
- If `/timezone` is invoked without an argument, show the user's currently configured timezone and explain how to set or change it. If the supplied timezone is not a valid IANA identifier, return a clear error with valid examples and leave the existing timezone unchanged.
- Support user-selected schedules such as every hour, daily, and a selected weekday/time (for example, Saturdays at 07:00). The scheduling model must be flexible enough for these patterns rather than assuming one global daily job.
- Define the hourly schedule as an elapsed-time interval: execute every 60 elapsed minutes, rather than once at each local clock-hour boundary. Daylight-saving transitions do not skip or duplicate an hourly execution; the user's configured timezone affects how execution timestamps are displayed, not the 60-minute interval.
- Store a timezone per Chatbrief user, configured explicitly by that user through bot commands. Use an IANA timezone identifier so daylight-saving and other timezone-rule changes can be handled by timezone-aware scheduling rather than a fixed UTC offset.
- Never infer or automatically change a user's configured timezone from IP address, VPN exit location, device location, Telegram metadata, or other environmental signals. The configured timezone remains in effect until the user explicitly changes it.
- Normalize and persist message timestamps and internal event timestamps in UTC. Use UTC as the universal storage/comparison basis; do not store source timestamps as user-local wall-clock values.
- Interpret that user's digest-group schedules in their explicitly configured timezone, and convert UTC timestamps into that timezone when presenting dates/times in digests or other user-facing output.
- When a user explicitly changes their timezone, apply the new timezone to all future schedule calculations and user-facing time conversions. If a digest execution is already in progress when the timezone changes, allow that execution to complete under the schedule occurrence that triggered it; apply the new timezone only to future occurrences. Do not cancel or restart an in-progress digest. Keep stored UTC timestamps unchanged; do not shift historical records. Recalculate future schedule occurrences using the new timezone. Preserve each existing schedule's configured local wall-clock time when changing timezone: for example, a daily 07:00 schedule remains at 07:00 in the newly configured timezone. Recalculate future occurrences under the new timezone; do not alter past digest boundaries, completed executions, or stored UTC timestamps.
- Resolve daylight-saving transitions in the user's configured timezone consistently: if a scheduled local time does not exist during the spring-forward transition, run once at the next valid local time; if it occurs twice during the fall-back transition, run once at the first occurrence. This avoids missing a scheduled digest or delivering it twice.
- For each scheduled digest group, summarize only the messages collected since that group's previous successful digest boundary, up to the current run. Do not repeatedly feed the entire retained 14-day archive to the AI on every scheduled run.
- Advance the group's processed/digest boundary only after the complete digest has been delivered successfully. If delivery fails, keep the previous successful boundary unchanged.
- Persist or otherwise retain the already-generated digest for delivery retries; retry delivery without regenerating the AI summary.
- Track delivery progress within a multi-message digest. If delivery fails partway through, resume from the first message not yet confirmed delivered rather than resending the entire digest. Advance the digest group's successful boundary only after every message in the digest has been delivered. Account for ambiguous send outcomes, where the platform may have accepted a message even though the client did not receive confirmation, and minimize duplicate delivery where possible.
- Use a configurable retry policy. Initial defaults: up to 3 retries after the initial attempt (4 total attempts), with delays of 1 minute, 5 minutes, and 15 minutes between retries.
- Make the retry count and delay policy configurable so they can be changed later without redesigning the scheduler.
- If all configured attempts fail, move the delivery into a pending-recovery state and notify the user. Preserve the already-generated digest and confirmed delivery progress; keep the successful digest boundary unchanged.
- After retry exhaustion, do not retry continuously. Automatically resume delivery when the system detects that the relevant delivery service is operational again, continuing from the first message not yet confirmed delivered.
- Retain the pending-recovery record until delivery completes or an explicitly designed user/admin resolution path handles it. Never silently discard it or skip its undelivered interval.
- Make retries idempotent where possible. Telegram does not provide a universal idempotency key for sending messages, so an ambiguous network failure may still occasionally cause duplicate delivery; implementation must account for and minimize this risk.
- The source archive's rolling retention remains independently bounded (14 days by default). If a scheduled digest has not run successfully for longer than the retained window, older messages may already have expired; the product must not imply they are still available.

### Raw collection mode (no AI summarization)

- Offer a per-digest-group mode that does not invoke an AI model.
- In this mode, collect messages from the group's sources during the configured interval and deliver them together in the user's configured destination chat.
- **Use copied messages, not Telegram forwards.** The delivered copies must not carry Telegram's forwarded-message header.
- Add source attribution separately to each copied message or message batch, and include a source link where available. The copy presentation must make the originating source clear even though the native forwarded-message attribution is absent.
- Copy supported media along with text messages, preserving the original media where Telegram's Bot API permits it. This includes photos, videos, documents, audio, and voice messages; verify the exact supported copy behavior and limits during implementation design.
- Add source attribution separately to copied media messages as well as text messages, with a source link where available.
- If an individual message or media item cannot be copied, skip that item and notify the user that the raw result is incomplete. Never silently present a partial result as complete.
- Exact attribution formatting, batching, per-media failure reporting, and Bot API capability/limit handling remain implementation-design details.

### One-time digest requests

- A user can request a one-time digest for a selected digest group, independently of its recurring schedule.
- The one-time request supports an AI-summarized mode and the raw collection mode.
- The requested time range can start at the present/current point or reach back to a user-selected point no more than 14 days in the past. The upper bound is the configured rolling archive-retention window; do not promise older data.
- One-time requests must respect source authorization, available collection coverage, and the same per-source access boundaries as scheduled digests.
- A one-time request must not silently change the recurring schedule or the group's next scheduled digest boundary.

## Important constraints and risks

- Bot API cannot backfill messages from before the bot had access or recover updates after Telegram's pending-update retention window expires.
- A linked user account cannot read chats that account has not joined or otherwise cannot access.
- A single central bot does not by itself make the application multi-tenant. The current single-user authorization and global source configuration must be replaced with explicit user ownership and authorization.
- Existing storage is currently optional and append-oriented. Its current schema and collection-coverage behavior must be reviewed before it can support reliable continuous ingestion, deduplication, and multi-user queries.
- The existing storage-completeness ADR states that stored rows alone do not prove collection completeness and that live collection remains authoritative. Any cache-first or stored-history digest behavior must preserve that guarantee by tracking successful collection coverage.
- Bot access to group messages depends on Telegram group privacy settings and bot membership/administration.
- This plan does not promise identical access to all messages across Bot API and user-account MTProto. Telegram permissions and method restrictions remain authoritative.

## Implementation sequence

Implement incrementally. Do not rewrite the existing Telegram source, sender, or bot as a single step.

### Phase 1 — Inspect current storage and digest lifecycle

- Trace the complete path from Telegram collection through normalization, filtering, storage, digest generation, and delivery.
- Inspect the current `Message` model, `MessageSource` / `MessageSender` protocols, collector/orchestration, storage backends and schema, configuration loader, command authorization, scheduler, and tests.
- Verify how message links, chat identifiers, message identifiers, media, timestamps, and sender metadata are currently represented.
- Identify the existing single-user assumptions, especially `target_user_id`, global `config.channels`, and user-specific sender tracking.
- Review ADR 0002 (storage completeness) and any storage/digest plans before proposing schema changes.
- Produce a concrete migration proposal with data model, ownership boundaries, compatibility impact, migration/backfill strategy, and acceptance criteria.
- Do not change application code or database schema during this inspection phase.

### Application-state database foundation — implementation status

**Steps 1–2: implemented in source; Step 2 local validation pending.**

- Added a separate required application-state database configuration with default path `data/application.db` and top-level `application_storage.path` override.
- Added a versioned SQLite migration runner and `schema_migrations(version, applied_at, checksum)` metadata.
- Migrations are applied one at a time under `BEGIN IMMEDIATE`; migration DDL and its checksum record commit atomically. Checksum drift and unknown applied versions fail closed.
- Foreign-key enforcement is enabled and verified during initialization and on every connection opened through the application database boundary.
- Added migration 1 for `export_jobs`, `export_delivery_attempts`, and `export_cleanup_tasks`, including state/value checks, foreign keys, operational indexes, and the one-blocking-job-per-user partial unique index.
- Added focused tests for schema creation/idempotency, FK activation, the partial unique index, checksum drift, rollback, and application database path parsing.
- Root `main.py` now initializes the required application database after configuration/logging and before platform services, scheduler, command service, bot, or MCP server construction.
- The initialized database object is retained on `ChatbriefApp` for future repository/service injection. Initialization failure prevents the remaining application components from being constructed.
- Added lifecycle tests for initialization order and fail-closed startup behavior.
- `ApplicationDatabase.initialize()` owns and closes its scoped SQLite connection. It does not retain a connection/pool, so no separate database shutdown close operation is required; future repository connections remain caller-owned and must be scoped.
- The optional legacy message-history store and its `messages` schema remain unchanged. No legacy rows are backfilled.

**Validation:** Step 1's focused/full tests and static checks were confirmed by the developer. Step 2 code and tests were committed through the GitHub editing environment, which cannot run local `uv` commands. Run the Step 2 focused tests, Ruff checks, Pyright, and full suite recorded in `docs/plans/application-state-database.md` from the local checkout before proceeding to repositories.

### Phase 1 findings — verified 2026-10-31

Phase 1 source inspection is complete. These findings describe the implementation at the
inspection revision; they are not implementation changes.

#### Current lifecycle and boundaries

- `Message` currently contains `text`, `sender`, `timestamp`, `link`,
  `channel_name`, `has_media`, and `media_type`. It has no platform namespace,
  stable chat/source ID, or message ID.
- `MessageSource` exposes connection lifecycle, all-channel and single-channel history
  fetching, and channel URL lookup. `TelegramMessageSource` implements it with one
  hard-coded Telethon session at `sessions/user.session`.
- `TelegramBot` is a python-telegram-bot command adapter. It registers command handlers
  and polls for updates, but it does not currently ingest ordinary group/channel messages.
- `PlatformBuilder` creates one Telegram source and one Telegram sender. `main.py`
  composes one source, sender, scheduler, command service, bot, and optional MCP server.
- The current digest flow fetches live messages, applies configured filters, optionally
  writes the filtered messages to storage, then summarizes and sends them. Storage writes
  are best-effort and are not a continuous update-ingestion mechanism.
- The scheduled digest is one global daily job. Manual commands and the sender both enforce
  the single configured `target_user_id`. Digest delivery tracking is stored in a local
  JSON file keyed by recipient ID, not in the message database.

#### Current persistence behavior

- SQLite and PostgreSQL use the same logical `messages` table fields: generated row ID,
  `channel_name`, `sender`, `text`, `timestamp`, `link`, `has_media`,
  `media_type`, and `collected_at`.
- Neither schema stores platform, Telegram chat ID, Telegram message ID, Chatbrief user
  ownership, ingestion path, edit state, or collection coverage.
- There is no uniqueness constraint for source messages. The SQLite tests explicitly verify
  that saving the same message twice inserts two rows.
- The read API filters by channel name and time only; it has no tenant/source identity filter.
- ADR 0002 remains authoritative: stored rows do not establish complete collection coverage,
  so digest/MCP collection continues to fetch from the live source.

#### Configuration and identity constraints

- `Config.channels` is a single global source list; `ChannelConfig.group` is digest
  organization, not Telegram group membership.
- `Settings.target_user_id` is mandatory in the configuration loader and is the only
  authorized recipient.
- The configuration loader currently requires `TELEGRAM_API_ID`,
  `TELEGRAM_API_HASH`, and `TELEGRAM_BOT_TOKEN` together. This conflicts with the
  target requirement that Bot API-only users must not need personal-account integration
  credentials. API ID/hash should become conditional on enabling/linking Telethon, while the
  bot token remains required for the central bot.
- The Telethon source requires an existing authorized local session file. There is no
  per-user session-linking, encryption, revocation, or ownership lifecycle.

#### Migration proposal — design direction, not an approved schema

The smallest coherent target appears to require these separate concepts:

1. **Chat/source identity:** a platform-qualified stable chat ID, with display metadata and
   access state. Telegram's human-readable name must not be the primary key.
2. **Message identity:** a platform-qualified chat ID plus platform message ID, with a
   uniqueness constraint. The normalized message content should remain platform-neutral;
   Telegram-specific IDs and update metadata belong at the ingestion/persistence boundary.
3. **Ingestion/access provenance:** record whether the central bot or a particular linked
   account can currently read a chat, and represent ingestion progress/coverage independently
   from the messages themselves.
4. **User subscriptions:** associate a Chatbrief user with a source chat, separately from
   the fact that the bot or a linked account can access that chat.
5. **Per-user digest preferences:** store lookback, filters, prompt overrides, grouping,
   schedule, and delivery target per user rather than on one global `Config`.
6. **Linked Telegram accounts:** store each user's Telethon session independently, encrypted
   at rest, with explicit connect/revoke/delete lifecycle.
7. **Delivery tracking:** move sent-message tracking from the local JSON file to durable,
   recipient-scoped records before supporting multiple recipients.

**Decision: use a shared, deduplicated message archive.** Per-user subscriptions reference
source chats rather than owning separate copies of each message. This avoids duplicate
message storage and supports cross-path deduplication. Enforce subscription- and
source-authorization checks on every read so shared storage never grants implicit access.
A user's ability to access a source, and the central bot's ability to ingest it, do not
automatically authorize other Chatbrief users to read it.

No final database schema, migration, or code change is approved by this inspection.

#### Phase 1 verification scope

Inspected the current message model, platform protocols and builder, Telegram source/bot/sender,
configuration models and loader, storage implementations, digest collector/service/builder,
scheduler, composition root, storage/digest/scheduler tests, ADR 0002, and the current
hybrid plan. No application tests or quality checks were run; this phase was source inspection
only. Local uncommitted Graphify rebuild output is not visible to this GitHub inspection.

### Phase 2 — Establish a normalized ingestion boundary

- Keep the current Telethon implementation operational.
- Define the smallest useful contract for delivering normalized messages and source metadata into the application/storage layer.
- Keep the contract platform-neutral; avoid exposing Telegram SDK objects or adding speculative generic abstractions.
- Add tests proving that existing Telethon collection still produces the same digest-relevant message data.
- Decide how ingestion outcomes and collection coverage are represented before enabling storage-backed lookback.

### Phase 3 — Add central Bot API ingestion

- Use the existing `python-telegram-bot` dependency and application lifecycle where appropriate.
- Receive new group/supergroup and channel messages with the required Telegram permissions.
- Normalize and persist incoming updates through the shared ingestion boundary.
- Handle retries, reconnects, duplicate updates, update ordering, service messages, media, edits, and graceful shutdown.
- Ensure ingestion is continuous and durable; do not rely on Telegram's pending-update queue as the message archive.
- Add integration tests for group/channel access assumptions and update normalization.

### Phase 4 — Introduce multi-user ownership and subscriptions

- Replace single-user-only authorization with explicit Chatbrief user identity and authorization.
- Replace the single global source list with user-owned subscriptions/preferences while keeping shared Telegram chat access distinct from each user's subscription.
- Define how a chat becomes available to users, who can authorize it, and how access is removed when the bot or linked account loses access.
- Scope digest queries, filters, grouping, scheduling, and delivery tracking to the correct user.
- Review the existing command throttling and sender tracking for tenant isolation.
- Design and test database constraints that prevent cross-user data exposure.

### Phase 5 — Adapt Telethon as an optional historical-backfill integration

- Add an explicit account-linking lifecycle for each Chatbrief user.
- Store each user's Telethon session securely and independently.
- Use Telethon only when a user explicitly requests historical backfill for a source accessible to that linked account.
- Send backfilled messages through the same normalization, deduplication, and persistence path as Bot API updates.
- Do not run Telethon as a continuous or fallback ingestion worker. Ongoing collection belongs to the central Bot API path.
- Require central-bot access before activating an ongoing subscription. If a source is accessible only through the linked Telethon account, offer a one-time historical backfill/summary only; do not activate an ongoing subscription. If central-bot access is later established, the user may then activate an ongoing subscription.
- Support cancellation, rate limits/flood waits, partial failures, progress, retry/resume, and disconnect/revocation.
- Keep users without linked sessions fully functional through Bot API ingestion; their historical summaries are limited to messages already available in the Chatbrief archive.

### Phase 6 — Reliability, security, and acceptance

- Enforce stable message uniqueness across Bot API and Telethon.
- Track collection coverage so missing/incomplete ingestion is never mistaken for an empty chat.
- Test restart recovery, duplicate delivery, overlapping backfill/live ingestion, partial failures, and authorization boundaries.
- Test that one user's sources, filters, linked sessions, digests, and delivery records cannot leak to another user.
- Add operational monitoring for ingestion lag, last successful update, backfill progress, and collection failures.
- Update configuration, deployment documentation, privacy/security documentation, and user-facing commands.
- Run migrations only after the schema design and migration plan are reviewed and explicitly approved.

## Acceptance criteria

- A user can use Chatbrief through the central bot without a personal Telegram session or phone-number login.
- The central bot can continuously ingest messages from groups/supergroups and channels where it has the necessary access.
- Digests use the common normalized message pipeline regardless of ingestion path.
- A user can optionally link their own Telegram account for historical backfill.
- Backfill is limited to chats accessible to that linked account.
- Bot API and Telethon overlap does not create duplicate stored messages.
- Collection completeness is represented explicitly; incomplete ingestion is not reported as a complete empty result.
- Source access, user subscriptions, digest preferences, and digest grouping are independent concepts.
- User data and Telegram sessions are isolated by Chatbrief user ownership.
- Existing Telegram digest behavior remains covered by regression tests throughout the migration.

## Non-goals

- Replacing `python-telegram-bot` or Telethon.
- Rewriting the digest/summarization pipeline around Telegram SDK types.
- Making Telethon mandatory for registration or ordinary use.
- Using a central bot token to bypass Telegram's user-only history restrictions.
- Assuming Bot API can retrieve arbitrary historical messages.
- Implementing Bale as part of this Telegram architecture work.
- Designing the final database schema before Phase 1 inspection.

## Documentation and decision tracking

- Update this plan as each phase is implemented; distinguish completed, deferred, and not-started work.
- Add or revise ADRs for material decisions such as message identity/deduplication, tenant ownership, session storage, and collection-coverage semantics.
- Update `CHATGPT_CONTEXT.md`, `AI_README.md`, and the current handover when the target architecture or implementation status materially changes.
- Keep README feature claims aligned with what is actually implemented; planned multi-user and hybrid capabilities must not be described as currently available.


## Manual pending-digest recovery command — approved

Provide a user-facing `/retry` command so a user can request recovery of a digest delivery that remains pending after automatic retries are exhausted.

- The command may retry only pending-recovery deliveries owned by the requesting Chatbrief user.
- Resume the existing persisted digest from the first message not confirmed delivered. Preserve confirmed delivery progress and existing duplicate-prevention safeguards.
- Do not generate a new AI summary, create a new digest interval, or advance the successful digest boundary until the complete existing digest is delivered.
- When a delivery enters pending recovery, notify the affected user and include clear, actionable instructions for invoking `/retry`.
- Include `/retry` in the bot's help/command guidance so users can discover it before they need it.
- If the user has exactly one pending delivery, `/retry` retries it directly.
- If the user has multiple pending deliveries, `/retry` lists them with stable, user-facing identifiers; the user selects one with `/retry <id>`.
- Pending-recovery notifications must include the delivery identifier and the exact `/retry <id>` command when the user needs to select among multiple pending deliveries. When only one delivery is pending, the notification may simply instruct the user to run `/retry`. The identifier must be sufficient to select the intended pending delivery and must not expose internal database identifiers or another user's data.

This is an approved target behavior, not an implemented capability. No application code, database schema, or migrations have changed.


## Delivery status and diagnostics command — approved

Keep ordinary user recovery separate from operational diagnostics.

- Provide `/status <id>` as an **administrator-only** command for inspecting a pending or failed delivery.
- Do not publish or advertise `/status` in ordinary user-facing bot help, command menus, or recovery notifications.
- Enforce administrator authorization server-side on every invocation using an explicitly configured allowlist of Telegram administrator user IDs. Hiding the command is not an authorization control.
- Unauthorized users must not receive delivery details or learn whether another user's delivery identifier exists.
- The administrator-facing response may show sanitized operational details, such as delivery state, attempt count, last-attempt time, and a safe high-level failure category. Do not expose raw exception text, stack traces, credentials, tokens, or sensitive API response data through the bot.
- Keep full technical errors and stack traces in application terminal logs, subject to normal secret-redaction rules. The bot is not a remote terminal/log viewer.
- Ordinary users continue to use `/retry` only for their own pending deliveries; user-facing notifications and retry listings remain concise and non-technical.

This is an approved target behavior, not an implemented capability. No application code, database schema, or migrations have changed.


### Media-aware AI summarization — future capability; design open

- Preserve media type metadata on normalized messages and distinguish a message that merely has media metadata from one whose actual media content is available for AI analysis.
- Keep three distinct per-digest-group modes: **raw collection (no AI)**, **AI text-only summarization**, and **AI text-plus-images summarization**.
- Raw collection remains the previously approved no-AI mode: copy supported messages/media with separate source attribution; it is not an AI summarization scope.
- For AI modes, text-only is the default. Text-plus-images may let a vision-capable model describe relevant available images alongside message text.
- The initial AI media-analysis capability should support images only (photos and image documents). Video, audio, and voice analysis are explicitly deferred; they may be added as future capabilities.
- Design a clear, extensible media-processing boundary so additional processors (for example, video/key-frame analysis, audio transcription/summarization, and voice-message processing) can be added independently without restructuring core ingestion, message persistence, or digest orchestration.
- Keep media-type identification and availability separate from media-specific processing. Unsupported or unavailable media must not break text summarization or supported image analysis; the digest should handle such items according to an explicit, user-visible omission/fallback policy.
- Image analysis is a future capability, not part of the currently approved raw-copy behavior and not an implemented feature.
- Do not assume that recording an image/media tag means the image bytes are retained or available to a model. Media download, storage, retention, access control, size/format limits, model capability, cost, and failure behavior remain open design decisions.
- The existing rolling per-source message retention policy does not yet define binary media retention. Decide whether and how media files are retained separately before implementation.

### Media-file storage and retention — approved

- Store retained binary media files separately from message records. Message metadata and the media-file lifecycle must remain distinct.
- Apply a configurable media-retention period, initially **14 days**.
- Delete a retained media file when its associated message expires. Media must not outlive the message record's retention lifecycle.
- Do not download or persist media that is not needed for an enabled/selected product operation. Retrieve or retain media only when required for raw copying, supported AI media analysis, or another explicitly supported workflow; avoid unnecessary collection.
- Enforce the same source-authorization rules for media access as for the associated message. Shared media storage must not grant access to users who are not authorized to read that source.
- Keep media retention independently configurable from message retention, while ensuring message expiry triggers deletion of its associated media. The initial 14-day media default aligns with the current rolling message-retention default.
- This policy defines the target behavior; exact storage backend, temporary-file handling, cleanup scheduling, deletion guarantees, and access-control implementation remain schema/implementation-design details.

### AI image-analysis failures and omissions — approved

- In the **AI text + images** mode, an image that cannot be analyzed must not fail the entire digest. Continue using the available message text and any images that were analyzed successfully.
- Skip an image when it cannot be retrieved, its format/content is unsupported by the selected AI provider, it exceeds the provider's input limits (for example, file-size, resolution, or other documented constraints), or image analysis otherwise fails.
- Include a concise user-visible note in the digest whenever one or more images were skipped. Explain the reason when it is known, distinguishing provider format/support limitations and provider input-limit violations from retrieval or processing failures. Do not imply that all images were analyzed.
- Keep sensitive or low-level technical failure details, including raw provider errors, in application logs with normal secret-redaction protections; do not expose raw exceptions or provider response payloads in the digest.
- Provider-specific supported formats, limits, and error classification must be verified for the selected model/provider during implementation. Do not invent or assume universal limits.
  
This is an approved target behavior, not an implemented capability. No application code, schema, migrations, or tests have changed.

### Chatbrief-side image limits before provider upload — approved

Before uploading images for AI analysis, Chatbrief must enforce configurable local
processing limits to control resource use, processing time, and provider costs:

- Configure a maximum image file size.
- Configure maximum image dimensions/resolution.
- Configure a maximum number of images included in one digest's AI image-analysis input.
- Support optional compression or resizing when an image exceeds a preferred processing
  size but remains within the applicable hard limits and can be transformed safely.
- Skip an image that exceeds a hard Chatbrief-side limit and report the omission in the
  digest, following the approved image-analysis failure/omission policy.

These Chatbrief-side limits are distinct from provider/model-specific input constraints.
Check the selected provider/model's documented requirements separately; do not assume
that passing local limits guarantees provider acceptance. Exact numeric defaults, supported
transformation formats/quality settings, and configuration interfaces remain to be designed
and verified during implementation.

This is an approved target behavior, not an implemented capability. No application code,
schema, migrations, or tests have changed.

#### Initial Chatbrief-side image-limit defaults — approved

The initial configurable defaults for AI image processing are:

- Maximum original image file size: **20 MB**.
- Maximum image width or height: **4096 pixels**.
- Maximum images included in one digest's AI image-analysis input: **10**.
- Preferred maximum dimension after resizing: **2048 pixels**.
- JPEG compression quality when compression is needed: **85%**.

Treat these as initial application defaults, not universal provider limits or immutable
constraints. Keep them configurable. Provider/model-specific constraints remain separate
and take precedence whenever they are stricter. Apply resizing/compression only when the
image can be transformed safely; skip and report images that exceed hard limits or cannot
be processed safely.

This is an approved target configuration, not an implemented capability. No application
code, schema, migrations, or tests have changed.


#### Image selection when the per-digest limit is reached — approved

When more eligible images are available than the configured maximum number of images for one digest's AI image-analysis input:

- Select the **most recent images** by their associated message timestamps, up to the configured limit.
- After selection, preserve chronological order among the selected images when supplying them to the AI model.
- Continue including all eligible message text; reaching the image limit must not exclude message text.
- Include a concise note in the digest stating how many images were omitted because the per-digest image limit was reached.
- Apply this selection deterministically. If implementation encounters equal timestamps, define a stable tie-breaker using source-message identity so repeated processing selects the same images.

This policy works with the approved initial maximum of 10 images while keeping the limit configurable. It is an approved target behavior, not implemented. Documentation-only update: no application code, schema, migrations, or tests changed/run.


#### Initial image formats for AI analysis — approved

The initial AI image-analysis capability must support these image formats:

- JPEG/JPG
- PNG
- WebP

Defer GIF support from the initial implementation. Animated-image frame selection/extraction is a separate concern and can be designed if GIF support is added later. Other formats may be considered in future extensions.

Local format support does not guarantee acceptance by a selected AI provider/model. Check provider/model-specific supported formats independently and apply the previously approved graceful omission behavior when a provider cannot accept an image.

This is an approved target scope, not implemented. Documentation-only update: no application code, schema, migrations, or tests changed/run.


#### Safe image transformations for AI analysis — approved

When preparing an image for AI analysis (including resizing to the preferred dimensions or compression):

- Preserve the original image format whenever the required transformation can be performed safely without changing formats.
- Convert PNG or WebP to JPEG only when necessary to satisfy the selected provider/model's requirements or to reduce image size.
- Preserve transparency when the source format supports it. Do not silently flatten transparent content onto an arbitrary background; if conversion to a format without transparency is necessary, use an explicitly defined safe handling policy or skip the conversion and report the omission.
- Never modify the retained original media file. Perform transformations on a separate processing copy, such as a temporary working file, and apply the approved temporary-file cleanup/security requirements.

These rules supplement the approved size, dimension, format, and provider-limit policies. This is an approved target behavior, not implemented. Documentation-only update: no application code, schema, migrations, or tests changed/run.


#### Temporary processing files — approved

Temporary files created while retrieving, resizing, or compressing media for an operation
must follow this policy:

- Use a dedicated temporary directory, separate from permanent/retained media storage.
- Generate unpredictable temporary filenames. Never use Telegram-provided filenames
  directly as filesystem paths.
- Apply restrictive filesystem permissions so other local users cannot read temporary
  originals or transformed copies.
- Delete temporary downloaded originals and transformed copies after processing, on both
  successful and failed processing paths.
- Design cleanup to account for interrupted processing and application restarts, not only
  normal completion (for example, by identifying and removing abandoned temporary files
  safely).

This is an approved target policy, not an implemented capability. Exact directory
placement, permission details, cleanup scheduling/recovery, and implementation mechanics
remain to be specified during implementation. No application code, schema, migrations,
or tests have changed.


#### Recovery cleanup for abandoned temporary files — approved

Temporary-file cleanup must cover both normal operation and interrupted processing:

- Run a cleanup pass at application startup to identify and remove abandoned files in the
  dedicated temporary directory.
- Also run periodic cleanup while the application is running so abandoned files do not
  accumulate until the next restart.
- Protect files belonging to active processing operations. Cleanup must distinguish active
  work from abandoned files using a reliable mechanism (for example, operation ownership/
  leases together with an age threshold); it must not delete a file merely because an
  operation is taking longer than expected.
- Keep cleanup scoped to Chatbrief's dedicated temporary directory and avoid touching
  unrelated files.

This is an approved target behavior, not implemented. The exact active-operation tracking,
age threshold, cleanup cadence, and failure handling remain implementation details. No
application code, schema, migrations, or tests have changed.

#### Media access authorization at every operation — approved

Enforce the same source-authorization rules for media as for its associated message at
every media operation, not only when a user initially requests a digest:

- Check the requesting user's authorization before downloading or retrieving media.
- Check authorization before reading, processing, or sending retained media.
- Do not expose permanent or temporary media paths or internal storage identifiers to users.
- Ensure that one user's authorization or access context cannot be reused to retrieve another
  user's media.
- Recheck authorization when executing delayed or queued media jobs. A job created while a
  user was authorized must not continue to access or deliver media if that authorization has
  since been revoked.

This is an approved target security policy, not an implemented capability. Exact enforcement
boundaries, authorization representation, and implementation mechanics remain to be specified
during implementation. Documentation-only update: no application code, schema, migrations,
or tests have changed or been run.

#### Revocation when media is shared by multiple authorized users — approved

When one Chatbrief user's authorization to a source is revoked, but the retained media
belongs to a shared source archive that other users remain authorized to access:

- Revoke the affected user's media access immediately.
- Do not delete the shared media solely because one user's authorization was revoked;
  preserve it for other currently authorized users and workflows.
- Ensure the revoked user cannot retrieve or use the media through previously created
  jobs, cached references, or previously obtained storage identifiers.
- Delete retained media according to the existing message/media retention and deletion
  lifecycle, or when it is no longer needed by any authorized workflow. Message expiry
  continues to trigger deletion of its associated media.

This is an approved target policy, not an implemented capability. Exact reference
invalidation, cache/job handling, and deletion coordination remain implementation details.
Documentation-only update: no application code, schema, migrations, or tests have changed
or been run.

#### Source removal and retained media lifecycle — approved

When a source is removed from Chatbrief:

- Stop new ingestion and new media retrieval for that source.
- Revoke subscriptions and source access immediately; the retention grace period does not
  preserve user access.
- Retain the source's remaining archived messages and associated retained media during the
  configurable last-subscriber/source-archive grace period (14 days by default), consistent
  with the approved source-retention policy.
- If an authorized user subscribes again before the grace period expires, cancel pending
  archive deletion and resume collection subject to the normal access rules.
- If the grace period expires without an authorized subscription, delete the source's
  remaining archived messages and associated retained media.

This keeps source lifecycle, message retention, and media retention consistent. The existing
rolling message-retention rule and message-expiry-triggered media deletion continue to apply
independently. This is an approved target policy, not implemented. Exact deletion scheduling,
coordination, and recovery behavior remain implementation details. Documentation-only
update: no application code, schema, migrations, or tests have changed or been run.

#### Media deletion failure and recovery — approved

Media deletion failures must not be silently discarded:

- Record failed deletions as durable pending-cleanup work.
- Retry automatically using bounded retries with increasing delays.
- After automatic retries are exhausted, continue reconciliation through a scheduled cleanup
  process so pending deletions are revisited.
- Pending deletion never grants access: authorization revocation and access checks remain
  effective while deletion is pending.
- Log sanitized technical failure details; do not expose filesystem paths, storage identifiers,
  or raw low-level errors to users.
- Track deletion state so application restarts do not lose pending cleanup work.

This policy applies to deletion triggered by message expiry, source removal, and retention
cleanup. Exact retry counts, delays, reconciliation cadence, and storage-specific deletion
semantics remain implementation details. This is approved target behavior, not implemented.
Documentation-only update: no application code, schema, migrations, or tests changed or run.

#### Message expiry when associated media deletion fails — approved

A media-storage deletion failure must not extend message-content retention:

- Delete expired message content on schedule according to the applicable retention policy.
  This includes readable text, sender details, and other user-facing message content.
- Preserve only a minimal internal cleanup record needed to retry and reconcile binary-media
  deletion, including an opaque storage reference, deletion state, and retry metadata.
- Keep this cleanup record inaccessible through normal message and media APIs.
- Remove the cleanup record after storage confirms that the associated media has been deleted.
- If deletion remains unsuccessful, retain the minimal record for later reconciliation rather
  than losing track of potentially orphaned media.

This separates message-content retention from reliable media-cleanup tracking. Exact cleanup
record fields and storage-specific confirmation semantics remain implementation details.
This is approved target behavior, not implemented. Documentation-only update: no application
code, schema, migrations, or tests changed or run.

#### User-requested account/data deletion — approved

Users must be able to request deletion of their own Chatbrief data through the bot:

- Revoke the requesting user's access and subscriptions immediately.
- Stop collection for any source for which that user was the last authorized subscriber,
  applying the existing source lifecycle and retention rules.
- Delete the user's personal preferences, schedules, delivery/recovery records, and other
  user-specific data.
- Revoke any linked Telethon session and delete its stored credentials/session data.
- Do not delete shared source messages or media still needed by other authorized subscribers.
  Shared archives follow the existing source lifecycle and retention rules when no authorized
  subscribers remain.
- Track deletion work until it completes, including failed cleanup, without retaining
  unnecessary personal data.
- Clearly explain what is deleted immediately and what shared data may remain temporarily
  under the existing retention policy.

This provides user control without destroying shared archives still legitimately needed by
other authorized subscribers. Exact request confirmation, workflow, deletion tracking, and
handling of legally required records remain design/implementation details. This is approved
target behavior, not implemented. Documentation-only update: no application code, schema,
migrations, or tests changed or run.

#### Account-deletion confirmation flow — approved

Account deletion requires an explicit two-step confirmation:

1. The user initiates the request with `/delete_account`.
2. The bot explains the consequences, including deletion of personal data and linked sessions,
   immediate loss of access, and the possibility that shared archives remain temporarily for
   other authorized subscribers.
3. The bot requests explicit confirmation through a short-lived confirmation action.
4. Deletion begins only after valid confirmation.
5. If the user cancels or the confirmation expires, no deletion takes place.
6. Once confirmed, deletion is irreversible. A returning user must create a new account.

The confirmation lifetime and exact interaction mechanics remain implementation details.
This is approved target behavior, not implemented. Documentation-only update: no application
code, schema, migrations, or tests changed or run.

#### Personal data export — approved

Users must be able to request an export of their own Chatbrief data through the bot:

- Include the user's preferences, schedules, subscriptions, delivery history, and messages
  they are currently authorized to access.
- Include shared-source messages only while the requesting user is currently authorized to
  access the corresponding sources.
- Exclude other users' personal information, credentials, Telethon sessions, and internal
  storage paths or identifiers.
- Deliver the completed ZIP directly to the requesting user's private Telegram chat as a
  document, rather than providing a web download link or using long-lived local archive storage.
- Keep the generated ZIP in local staging only while it is being built and uploaded; remove
  the local archive after Telegram confirms successful delivery.
- Treat the Telegram document message as the user-facing export. Its initial configurable
  availability period defaults to 24 hours; then attempt to delete the bot's message.
- Exporting must not change subscriptions, retention, or account state.

Authorization must be enforced when selecting content and immediately before Telegram
 delivery. Telegram cannot enforce Chatbrief authorization after delivery or revoke a copy
already downloaded by the user. Exact staging, delivery, expiry, and cleanup mechanics remain
design/implementation details. This is approved target behavior, not implemented.
Documentation-only update: no application code, schema, migrations, or tests changed or run.

#### Include retained media in personal exports — approved (Option B)

Personal data exports include actual retained binary media files when the requesting user is
currently authorized to access them:

- Apply the existing media retention, source authorization, and per-operation media-access
  checks. Shared storage does not grant access.
- Include only media that remains retained and available at export time.
- Apply configurable export size limits.
- Omit media that has expired, is unavailable, or exceeds export limits, and clearly report
  the omission and its reason where known.
- Do not expose internal storage paths or identifiers in the archive or report.
- The completed archive is delivered to the requesting user's private Telegram chat and
  the bot's delivery message is subject to the 24-hour initial expiry policy.

Exact size limits remain open; the approved archive layout and reporting requirements are specified in the detailed design below. This is
approved target behavior, not implemented. Documentation-only update: no application code,
schema, migrations, or tests changed or run.

#### Personal data export — detailed approved design

This section consolidates the approved export decisions in this existing implementation plan.
It supersedes any earlier wording that described these now-approved choices as undecided.
It is a target specification, not evidence that export functionality is implemented.

##### Scope and authorization

Include the requesting user's preferences, schedules, subscriptions, delivery history,
and **all currently accessible retained messages**, not only messages previously included
in digests. Include actual retained binary media when the requester is authorized.

- Include shared-source messages and media only while the requesting user is authorized
  to access the corresponding source. Shared storage alone does not grant access.
- Exclude other users' personal information, credentials (including Telethon sessions and
  authentication secrets), internal filesystem paths/storage identifiers, and content the
  requester is not authorized to access.
- Apply existing retention rules and per-operation media access checks. Export does not
  extend retention, delete source media, or modify subscriptions, messages, or account state.
- Check authorization when selecting content and before every archive download.

##### Archive structure

Create two separate ZIP archives and deliver them automatically in sequence when each
is eligible and within Telegram's upload limit. The text archive is primary; the media
archive is a separate optional companion.

Primary archive, `chatbrief-export.zip`:

```text
chatbrief-export.zip
├── README.md
├── export.json
└── export-report.json
```

- `export.json`: structured personal data and authorized retained messages.
  It must include a top-level integer `schema_version`, starting at `1`, that versions the
  export document structure independently of the Chatbrief application release. Increment
  it when a future format change is incompatible with consumers of the prior schema; keep
  the exact field layout and compatibility rules for individual changes in the schema design.
- `export-report.json`: export timestamp, completeness information, and media omissions
  with reasons where known.
  It must include its own top-level integer `schema_version`, starting at `1`, versioned
  independently from both `export.json` and the Chatbrief application release. Increment
  it for incompatible report-format changes so report consumers can evolve independently
  from consumers of the primary data document.
- `README.md`: archive structure, usage, and the schema versions of the JSON document(s) in that archive. Explain that each JSON document's top-level `schema_version` is independent of the other export documents and the Chatbrief application release, and that incompatible format changes increment that document's version.

Optional companion archive, `chatbrief-media.zip`:

```text
chatbrief-media.zip
├── README.md
├── media-manifest.json
└── media/
    ├── images/
    ├── videos/
    ├── documents/
    └── audio/
```

- `media/`: actual retained media binaries that pass authorization, availability, and
  retention checks and fit within the media archive's size limit.
- `media-manifest.json`: included media metadata and omissions/reasons where known, without
  exposing internal storage paths or identifiers.
  It must include its own top-level integer `schema_version`, starting at `1`, versioned
  independently from `export.json`, `export-report.json`, and the Chatbrief application
  release. Increment it for incompatible manifest-format changes so media consumers can
  evolve independently from both primary-archive documents.
- `README.md`: archive structure, usage, and the schema versions of the JSON document(s) in that archive. Explain that each JSON document's top-level `schema_version` is independent of the other export documents and the Chatbrief application release, and that incompatible format changes increment that document's version.

##### Primary export data organization — approved (Option A)

Organize `export.json` as a top-level JSON object with separate sections for the
independent categories of exported user data, rather than nesting the entire export
inside one user object. The initial section categories are:

- `preferences`: the requesting user's exportable preferences.
- `schedules`: the user's schedules.
- `subscriptions`: the user's source subscriptions and their exportable settings.
- `delivery_history`: the user's exportable delivery records.
- `messages`: all currently accessible retained messages within the request cutoff.
- `sources`: source records needed to describe message origins and resolve relationships
  within the export, without exposing internal storage identifiers.

The document also carries its required top-level `schema_version` and export snapshot
metadata. The exact field names, object shapes, required/optional/nullability rules,
relationship-reference format, and any additional sections remain part of the detailed
schema design.

Represent relationships explicitly using export-scoped references where needed. Do not
expose internal database primary keys, filesystem paths, session data, or other internal
identifiers. Keep message records in their own top-level collection so they can be processed
independently of subscriptions and preferences. This structure does not imply that every
section must be populated; empty collections and absent optional sections must follow the
eventual schema's documented semantics.

This is an approved data-organization direction, not an approved complete field schema and
not an implemented format. No application code, database schema, migrations, or tests have
changed or been run.

##### Versioned JSON schema compatibility — approved (Option A)

Apply this compatibility policy independently to `export.json`, `export-report.json`, and
`media-manifest.json`:

- Adding an optional field is a compatible change and does not require a `schema_version`
  increment.
- Removing or renaming an existing field, changing an existing field's type, or changing
  the meaning/semantics of an existing field is incompatible and requires incrementing
  that document's `schema_version`.
- Keep each document's version independent; a change to one document does not by itself
  change either of the other document versions.
- Define any additional compatibility edge cases when the exact fields and consumers are
  designed. Do not treat this policy as permission to silently change existing semantics.

Use safe archive-relative filenames in both archives; never expose internal storage paths
or identifiers. Text data must not depend on the media archive being present.

##### Size limits and omissions

Use separate configurable size limits for the primary text archive and optional media
archive, each respecting Telegram's standard cloud Bot API `sendDocument` upload limit
(currently 50 MB).

- Always build and send the primary text archive first. It contains all eligible structured
  personal data and retained messages; it does not contain binary media.
- Build the companion media archive separately and automatically send it after the text
  archive when eligible media is available and the completed ZIP fits its configured limit.
- If media is expired, unavailable, unauthorized, or cannot fit, omit it from the media ZIP
  and record omissions/reasons in the primary export report and media manifest where known.
  If no media can be included, do not send an empty media archive.
- Never let media size or availability prevent delivery of a valid text archive. Text is the
  primary export; media is an optional companion.
- Never silently truncate JSON or produce a corrupt ZIP. If structured data and messages
  alone exceed the primary archive limit, fail clearly rather than silently dropping or
  truncating personal data.

Exact size limits and the policy for structured data/messages exceeding the primary limit
remain to be confirmed after inspecting realistic data volumes and deployment constraints.

##### Snapshot and authorization revocation

Record a fixed cutoff timestamp when the export request is accepted. Personal data and
message scope is bounded by that timestamp; later-arriving messages are not included.
Media availability is checked during generation and unavailable media is reported as omitted.

If authorization for any source whose content has been selected for the export is revoked
before Telegram delivery, including while generation is running, invalidate the **entire**
export:

- Do not send the ZIP to Telegram.
- Schedule deletion of the local archive and temporary files.
- Notify the user that the export is unavailable because authorization changed.
- Require a new export under current authorization.

Recheck authorization immediately before sending. After Telegram accepts the document,
Chatbrief cannot enforce later authorization changes on a copy the user can already access;
if authorization is revoked before the 24-hour expiry, attempt to delete the bot's Telegram
message, subject to Telegram's deletion limits. Do not imply that this can revoke a copy
already downloaded by the user.

##### Generation workflow and concurrency

Generate exports asynchronously:

1. The user requests an export through the bot.
2. Chatbrief creates and queues the job, records the cutoff timestamp, and acknowledges
   the request without waiting for generation.
3. A background worker collects eligible structured data, messages, and media.
4. Build the primary text ZIP and its completeness report; independently build the optional
   media ZIP when eligible media is available.
5. Immediately before each primary delivery attempt, recheck authorization and send the
   primary text ZIP to the requesting user's private Telegram chat with `sendDocument`.
   Retry transient Telegram/network failures a bounded number of times. Do not retry
   permanent failures; if the retry policy is exhausted, mark the export `Failed` and
   clean up local artifacts. The exact attempt count, backoff, and handling of
   Telegram-provided retry delays remain to be specified during implementation design.
6. After Telegram confirms the primary delivery, persist its chat/message identifiers and
   delivery timestamp. This establishes the overall export's `Ready` state.
7. If a media ZIP exists and fits its limit, recheck authorization and send it as a separate
   document, then persist its delivery identifiers and timestamp. Record media delivery as
   a separate outcome (`Sent`, `Omitted`, `Failed`, or `DeliveryUnknown`) without changing
   the successful primary export's `Ready` state. If Telegram may have accepted the media
   document but Chatbrief cannot durably record its message identifier, do not blindly
   resend it. Delete the local staged media ZIP and temporary files after preserving
   durable attempt metadata; do not retain the archive while waiting for reconciliation.
   Reconcile the outcome where possible and show unresolved uncertainty in `/export status`.
   An explicit user action is required to request a fresh media delivery when the outcome
   cannot be established; regenerate the media archive under current authorization and
   explain that this may produce a duplicate.
8. Remove local ZIPs and temporary files after their respective Telegram deliveries are
   confirmed, or after the corresponding failure/omission cleanup is complete. A media
   upload failure does not fail the text export and does not require the user to regenerate
   the primary archive; show the media outcome in `/export status`.
9. The user can check status or cancel an eligible job.

**Optional media upload retries:** Retry transient Telegram/network failures for the
media companion a small, bounded number of times. Do not retry permanent failures, such as
Telegram rejecting the file because it exceeds the upload-size limit. Exhausting the retry
policy leaves the primary export `Ready` and records the media outcome as `Failed`; it must
not trigger regeneration or retransmission of the primary text archive. The exact attempt
count, backoff, and handling of Telegram-provided retry delays remain to be specified during
implementation design.

Allow at most one active export per user. The concurrency restriction covers both
background generation and the ready-for-download period:

- `Queued`, `Collecting`, and `Packaging` exports are active and block another request.
- A `Ready` export remains active and blocks another request until its delivered Telegram
  document messages reach their 24-hour expiry or are revoked (for example, by cancellation
  or authorization invalidation).
- `Cancelled`, `Failed`, `Invalidated`, and `Expired` exports do not block a new request.

A user may therefore have only one export whose Telegram delivery is within its availability
period. This prevents multiple concurrently available export messages from accumulating for
the same user.

##### User-visible states and notifications

Use these user-visible states:

| State | Meaning |
|---|---|
| `Queued` | Waiting for a worker |
| `Collecting` | Gathering personal data and messages |
| `Packaging` | Building the ZIP and adding media |
| `Ready` | Primary text ZIP was delivered; optional media ZIP was also delivered when eligible and within limits |
| `Cancelled` | User cancelled the export |
| `Failed` | Generation failed |
| `Invalidated` | Authorization changed and the archive is unavailable |
| `Expired` | Download period ended |

Notify the user only when the primary export becomes `Ready`, fails, or is invalidated. A
failure or omission of the optional media delivery does not change the overall export state
or generate a separate terminal export notification. Show the media outcome in `/export
status`; do not send notifications for intermediate state transitions. Internal cleanup and
media-delivery details need not be exposed as top-level export states.

##### Telegram delivery, expiry, and revocation

Deliver the ZIP using the Telegram Bot API `sendDocument` method to the requesting user's
private chat. The user must have an available private bot conversation for delivery.

- Do not create a public URL or download token. The Telegram chat identity is resolved from
the authenticated Chatbrief user; never accept an arbitrary destination chat from a command.
- Persist the Telegram chat ID and separate sent message IDs, returned document `file_id`
  values when available, and delivery/expiry timestamps for the text and media documents as
  job metadata needed for status, cleanup, and recovery.
- Keep each ZIP in local staging only until Telegram confirms successful delivery of that
  document; then remove that archive and its temporary files. Do not treat Telegram's
  `file_id` as a revocable download token.
- The initial configurable availability period defaults to **24 hours** for both delivered
  documents. At expiry, attempt to delete each bot Telegram message and mark the export
  `Expired` when the expiry policy is applied. Retry failed message-deletion attempts where
  possible.
- Telegram's Bot API only permits deleting messages sent less than 48 hours ago. Retry
  temporary deletion failures automatically while deletion remains possible; stop retrying
  once Telegram's 48-hour deletion window has passed or the failure is otherwise permanent.
  Persist deletion/cleanup outcomes and pending retry state durably so application restarts
  do not lose track of outstanding cleanup. A deletion failure must not extend the export's
  user-facing availability period or keep it in `Ready` indefinitely. Treat deletion as
  best-effort, not a guarantee that Telegram will erase the hosted file or all copies.
- Chatbrief cannot revoke a file the user has already downloaded, forwarded, or otherwise
  copied. Do not promise remote deletion of user-held copies.
- Recheck source authorization immediately before delivery. After delivery, a later
  authorization change can trigger a best-effort deletion of the bot message, but cannot
  retroactively prevent access to a copy already obtained.

##### Cancellation and cleanup

Cancellation can stop a queued or in-progress job. If the ZIP has already been delivered,
cancellation requests deletion of the bot's Telegram message and schedules any remaining
local staging cleanup.

- Stop further collection and packaging as soon as practical.
- Schedule deletion of partial archives and temporary files.
- Repeated cancellation is idempotent.
- Repeating cancellation for an already cancelled, expired, invalidated, or failed job
  does not change its state.
- If cancellation and completion/delivery race, make the competing transition atomic so
  only one outcome wins. If delivery has already succeeded, cancellation is best-effort
  Telegram message deletion and cannot revoke a copy already downloaded.
- Cancellation does not alter account data, subscriptions, messages, or retained source media.
- A copy already downloaded by the user cannot be remotely deleted.

Deletion is scheduled, not assumed to have succeeded synchronously.



##### Explicit recovery from ambiguous delivery

Provide `/export retry` for a job whose primary or media document delivery is
`DeliveryUnknown`. Do not make an automatic resend the default: Telegram may already
have accepted the earlier document, so a retry can create a duplicate.

- The command is available only when at least one document delivery for the current job
  is unresolved as `DeliveryUnknown`.
- Before retrying, explain which document has an uncertain outcome and that Telegram may
  already have received it; ask the user to explicitly confirm the retry.
- For an ambiguous primary delivery, regenerate and resend the primary text archive using
  the original request cutoff and current authorization checks. Keep the same export job
  and preserve the earlier attempt and its uncertainty in durable delivery history.
- For an ambiguous media delivery, regenerate and resend only the media archive. Do not
  regenerate or resend the already-confirmed primary text archive.
- Recheck current authorization during regeneration and immediately before delivery, using
  the existing invalidation policy. Do not reuse a staged archive from the ambiguous attempt.
- Persist each retry as a distinct delivery attempt so status and audit history do not erase
  the earlier uncertain result. Resolve the relevant delivery outcome only after the retry
  has a confirmed result; if it is also ambiguous, retain `DeliveryUnknown`.
- Keep the existing job and its original cutoff/expiry semantics; a retry must not silently
  create a new export request or extend an already-established primary delivery expiry.

##### Export-job relational schema direction

Use a **hybrid relational design** for durable export-job persistence:

- `export_jobs` stores the job's identity, owning Chatbrief user, lifecycle state,
  original request cutoff, and lifecycle timestamps/expiry information.
- `export_delivery_attempts` stores each primary-text or media-document delivery attempt,
  its attempt number and outcome, relevant Telegram delivery identifiers, timestamps, and
  retry/reconciliation information. Retries are new rows; never overwrite an earlier
  ambiguous attempt.
- `export_cleanup_tasks` stores durable pending cleanup work, including Telegram message
  deletion and any required local staging cleanup/retry state.
- Keep lifecycle, ownership, relationships, and fields needed for constraints or routine
  queries in relational columns with appropriate keys and indexes.
- Use JSON columns for variable or evolving metadata, archive reports/manifests, and other
  structured payloads that do not need relational querying or integrity constraints.
- Do not store ZIP binaries in the job database. Archives remain in protected temporary
  staging only for the duration required by the approved generation/delivery workflow.
- Keep the persistence behind the previously approved storage interface, independent of
  optional message-history storage, with SQLite as the initial backend and a future
  PostgreSQL implementation possible without changing export business logic.

This approves the logical storage boundary and hybrid modeling approach, not the final
column list, JSON schema, index definitions, foreign-key policy, migration layout, or
transaction boundaries. Those must be finalized against the existing storage conventions
and tested before implementation.

##### Database-backed worker claims and leases

Use **database-backed leases** to coordinate export workers without an external queue:

- A worker claims a queued or recoverable job through an atomic database operation, ensuring
  that only one valid lease holder owns a job at a time.
- Persist the lease owner/worker identity, lease expiry, and a monotonically changing claim
  generation or equivalent fencing value. A stale worker must not commit job transitions or
  delivery-attempt results after its lease has been superseded.
- Workers renew leases while performing long-running collection or packaging work. Exact
  lease duration and renewal cadence remain implementation decisions.
- If a worker exits or crashes without renewing, the lease expires and another worker can
  reclaim the job. Recovery follows the approved restart rules, including partial-artifact
  cleanup, the original request cutoff, and current authorization checks.
- Keep claim, renewal, and state-change transactions short. Never hold a database
  transaction or SQLite write lock during collection, archive generation, or Telegram calls.
- Support bounded concurrent processing of different users' jobs in the initial application instance, controlled by the approved export-specific global concurrency setting. Preserve the per-user active-export rule; choose the conservative default after inspecting deployment resources and realistic export workloads.
- A lease does not make Telegram side effects transactional. If a worker loses its lease
  around a Telegram send, apply the existing ambiguity rules: do not blindly resend an
  attempt whose outcome may be unknown; persist and reconcile it as `DeliveryUnknown`
  where appropriate.
- Keep coordination behind the export persistence boundary for SQLite initially and
  PostgreSQL later. Do not introduce Redis, Celery, or an external queue initially.

This approves the lease-based coordination model, not exact lease duration, heartbeat
interval, concurrency limit, or database implementation details. Finalize those against
the existing application lifecycle, SQLite behavior, and realistic workload.

##### Fair scheduling across users

Use **per-user fair scheduling** for queued export work:

- Preserve FIFO order among a given user's eligible queued jobs.
- Select the next user fairly across users with eligible work, rather than using one global
  FIFO queue that allows a single user's backlog to dominate.
- Keep the scheduler's selection and job claim atomic with respect to competing workers,
  using the approved database-backed claim/lease mechanism.
- A user with an active export remains subject to the existing one-active-export rule;
  fair scheduling does not bypass per-user eligibility or authorization checks.
- Do not introduce user/job priority tiers or configurable priority weights initially.
  The scheduling policy should remain simple and predictable.
- Define the precise fairness mechanism (for example, persisted last-served ordering or a
  monotonically increasing enqueue/dispatch sequence) during implementation after reviewing
  the existing database and concurrency model. It must remain correct across process restarts
  and must not rely solely on in-memory round-robin state.

This approves fair rotation between users and FIFO within each user's queue, not a specific
SQL query or fairness data structure.

##### Configurable worker concurrency

Make the maximum number of simultaneously processed export jobs configurable through an
export-specific application setting, provisionally named `export.max_concurrent_jobs`:

- The setting is a global limit for the running application instance, not a per-user limit.
  The existing one-active-export-per-user rule remains independently enforced.
- Provide a conservative default suitable for the initial deployment. Determine its exact
  value after inspecting deployment memory/CPU constraints and measuring representative
  collection, archive-generation, and upload workloads; do not guess a capacity now.
- Validate the setting as a positive integer and reject invalid configuration at startup
  with a clear configuration error.
- Apply the configured limit to active worker claims/processing, while retaining database
  leases and fair per-user scheduling. Lowering the limit must not invalidate already-running
  leases or interrupt in-flight exports; it should reduce new claims until active work falls
  below the new limit.
- Keep the setting independent of user identity and do not add automatic resource-based
  scaling for the initial implementation.
- Confirm the final setting name, configuration nesting, and integration with existing
  configuration conventions during source inspection.

This approves operator-configurable, globally bounded concurrency, not a numeric default
or a final configuration key until existing configuration conventions and deployment
resources are inspected.

##### Graceful worker shutdown

Use **graceful cooperative shutdown** for the export worker lifecycle:

- On application shutdown, stop claiming new export jobs immediately.
- Allow active jobs a bounded, configurable grace period to finish normally.
- When the grace period is exhausted, request cooperative cancellation at safe checkpoints.
  Collection and packaging should stop promptly where possible and schedule cleanup of
  partial archives and temporary files.
- Do not forcibly abandon an in-flight Telegram send or other external side effect without
  recording/reconciling its outcome. If shutdown or cancellation makes delivery confirmation
  uncertain, preserve the attempt as `DeliveryUnknown` and follow the approved ambiguity
  recovery policy; never blindly resend after restart.
- Ensure workers stop renewing leases when they relinquish a job. Release a lease explicitly
  only when the worker has safely stopped and durable state/artifact cleanup is consistent;
  otherwise allow the lease to expire and let normal recovery take over.
- On restart, apply the existing recovery rules: resume queued work, restart interrupted
  collection/packaging with the original cutoff and current authorization, and preserve
  confirmed delivery/expiry metadata and pending cleanup tasks.
- The grace period is an application shutdown setting, separate from
  `export.max_concurrent_jobs`. Its default and final configuration name must follow
  existing application configuration conventions and deployment shutdown limits.
- Shutdown must remain bounded: after the grace period and safe-stop handling, the
  application may exit with durable state sufficient for recovery. Do not wait indefinitely
  for a slow source or Telegram request.

This approves cooperative shutdown and bounded graceful completion, not a numeric grace
period or exact setting name. Those must be selected after reviewing the deployment
environment, application lifecycle, and cancellation behavior of existing async operations.

##### Export job metadata retention

Use **immediate deletion of export-job records when the export's availability period expires**:

- When a Ready export reaches its configured expiry and the expiry policy is applied, delete its job record and associated delivery-attempt history rather than retaining a separate operational history period.
- For jobs that end without becoming Ready (Cancelled, Failed, or Invalidated), delete their job and attempt records as part of terminal cleanup once required local and Telegram cleanup work has completed or is no longer actionable.
- Do not delete records while they are still needed to resolve an active or ambiguous delivery, enforce the per-user active-export rule, or drive pending cleanup/reconciliation.
- Keep only the minimum durable cleanup-task information required to complete outstanding Telegram-message deletion or local staging cleanup. Remove that task when cleanup completes or becomes permanently non-actionable (including expiry of Telegram's deletion window).
- Do not retain exported message content, archive binaries, media manifests, or unnecessary Telegram delivery identifiers for historical diagnostics. Remove associated cleanup metadata when it is no longer actionable.
- This policy minimizes retained personal metadata. It intentionally gives up long-term export-job troubleshooting and delivery history after the export lifecycle has ended.

The exact transaction ordering and deletion implementation must preserve crash recovery: do not remove the final durable cleanup/reconciliation record before its work is complete or safely abandoned. This is an approved retention policy, not yet implemented.

##### Automatic Telegram delivery retry limits

Use the **conservative bounded retry policy** for primary and optional media document delivery:

- Allow at most **three attempts per document**: one initial attempt and up to two automatic retries.
- Retry only failures classified as transient. Do not retry permanent failures, including Telegram rejection because an archive exceeds the applicable upload-size limit.
- Use exponential backoff between retries, starting at 5 seconds and capped at 30 seconds.
- When Telegram supplies a `retry_after` delay, respect it whenever it is longer than the locally calculated backoff. Do not retry before Telegram's requested delay.
- Exhausting the attempt budget makes primary delivery `Failed`; for optional media, record media delivery as `Failed` without changing an already-`Ready` primary export.
- Preserve each attempt as a distinct durable delivery-attempt record. An outcome that may have succeeded but cannot be confirmed remains `DeliveryUnknown` and must follow the explicit reconciliation/retry policy; it is not treated as an ordinary transient failure and must not be blindly resent.

This approves the attempt count and backoff policy, not the final exception mapping or Telegram error-classification implementation. Those must be verified against the installed `python-telegram-bot` version and tested. Approved target behavior, not implemented.

##### Telegram message deletion retry policy

- Retry temporary Telegram message-deletion failures with bounded exponential backoff, starting at 1 minute and capped at 1 hour.
- If Telegram provides `retry_after` longer than the calculated backoff, schedule the next attempt no earlier than that delay.
- Stop retrying immediately for permanent deletion errors and when the 48-hour Telegram message-deletion window closes. Deletion is best effort; retries must not extend the user's export-availability expiry.
- Persist cleanup-attempt state and the next retry due time in the durable cleanup record so retries survive process restarts. Retain that minimal record only while deletion remains actionable, then remove it under the approved cleanup-metadata retention policy.

##### Temporary export archive staging protection

- Use a dedicated private staging directory for temporary export archives and files.
- Restrict directory permissions to `0700` and staged file permissions to `0600`, accessible only to the Chatbrief service account.
- Rely on host-level disk encryption where available; do not add application-managed archive encryption keys for the initial implementation.
- Delete staged archives and temporary files promptly after confirmed delivery or when generation, packaging, delivery, cancellation, or invalidation cleanup makes them unnecessary. Staging is temporary working storage, never the authoritative archive store.
- Inspect the deployment's filesystem, service account, and host encryption capabilities before implementation. Define audit logging separately without recording exported content or unnecessary personal data.

##### Export behavior on account deletion

- Account deletion cancels any queued or running export and removes its staged archives and temporary files.
- Immediately invalidate any `Ready` export. Best-effort delete its delivered primary and optional media Telegram messages while Telegram's deletion window remains open; use the approved bounded cleanup retry policy.
- Account deletion must not leave an export available to the deleted user. Telegram deletion is best effort and cannot revoke copies already downloaded or forwarded.
- If Telegram deletion remains pending after the account record is removed, retain only the minimum durable cleanup metadata needed to identify the bot-sent destination/messages and complete or safely abandon deletion. The cleanup task must remain actionable without relying on the deleted Chatbrief user record.
- Once cleanup is complete or no longer actionable, remove the export job, delivery-attempt, and cleanup metadata under the approved export metadata-retention policy.

##### Remaining design work before implementation

Resolve these points only after inspecting the existing architecture and deployment constraints:

- Exact archive-size, item-count, generation-duration, and resource limits, respecting the
  Telegram Bot API `sendDocument` upload limit (currently 50 MB for standard cloud Bot API).
- Primary archive oversize policy — approved (Option A): if the complete primary text export alone exceeds the configured archive/upload limit, fail the export clearly and explain that it exceeds the supported limit. Never truncate, split, or silently omit primary structured data/messages. Narrowing export scope is outside the initial design unless approved separately.
Use `/export` with subcommands rather than separate top-level commands:

- `/export request` starts a new export.
- `/export status` shows the current export state and, when ready, confirms primary text
  delivery, the separate media outcome (`Sent`, `Omitted`, `Failed`, or `DeliveryUnknown`), and the expiry time(s)
  of any delivered Telegram messages.
- `/export cancel` cancels generation or revokes a ready archive and schedules its deletion.
- `/export retry` explicitly retries a primary or media document whose delivery is `DeliveryUnknown`, after warning the user that a duplicate may result and obtaining confirmation.

If a request is blocked by an existing active export, explain its current state and, for a
ready export, when its Telegram message is scheduled to expire. Exact argument parsing and bot-framework
handler structure must follow the existing command conventions after source inspection.
- Show state-based progress only, using the existing user-visible states (`Queued`, `Collecting`, `Packaging`, and `Ready`). Do not display numeric percentages because total work cannot be estimated reliably in advance, particularly with variable message and media availability. Users can query the current state with `/export status`. Do not send automatic notifications for intermediate states; notify only when the primary export becomes `Ready`, `Failed`, or `Invalidated`.
- **Export-job persistence is independent of optional message-history storage.** Export
  requests must remain available when the existing message-storage feature is disabled;
  do not store export jobs exclusively in that optional message store.
- Use a dedicated durable job-storage boundary for export lifecycle records. SQLite is the
  recommended default implementation. Keep this persistence independent of message-history
  storage configuration and lifecycle.
- Keep export orchestration and business logic behind a storage interface so a PostgreSQL
  implementation can be added later without changing export behavior. Do not introduce
  PostgreSQL-specific assumptions into the export workflow.
- Run export workers within the existing application lifecycle and coordinate claims with the approved database-backed lease model. Support bounded concurrency across different users; do not add Redis, Celery, or another external queue initially.
- The initial deployment target is one running application instance, **not one user**.
  It must support multiple Chatbrief users concurrently. Export jobs, status, cancellation,
  download tokens, and authorization must be isolated by Chatbrief user identity. The
  one-active-export rule applies independently per user; one user's export must never
  globally block another user's export.
- Do not assume a single-user process model in schemas, job ownership, authorization,
  command handling, or worker coordination. Keep the design extensible to multiple
  application instances/workers later, but do not require distributed execution initially.
- **Single-instance, multi-user deployment and restart recovery.** The initial deployment
  uses one Chatbrief application instance with in-process workers, database-backed leases,
  and bounded concurrency, while supporting multiple users concurrently. Per-user export
  limits and ownership remain isolated.
- On application startup, leave durable `Queued` jobs queued for processing. Recover
  interrupted `Collecting` and `Packaging` jobs by cleaning up their partial attempt
  artifacts and safely restarting the export from the beginning, using the original
  request cutoff and current authorization checks.
- Preserve `Ready` jobs, their original 24-hour expiry, and Telegram delivery identifiers
  across restarts. The local ZIP should already have been deleted after confirmed delivery.
  Resume/retry scheduled Telegram message deletion after expiry or invalidation; never extend
  the original expiry on restart.
- If Telegram may have accepted a document but Chatbrief crashed before durably recording
  the returned message identifier, persist/recover the attempt as `DeliveryUnknown`. Do not
  blindly resend the document, and do not mark the export `Ready` without confirmed delivery
  metadata. Reconcile the outcome where possible using available Telegram/application
  evidence. Delete the local staged ZIP and temporary files after preserving durable
  delivery-attempt metadata; do not retain sensitive archives while waiting for
  reconciliation. Keep the unresolved job visible in status and block another export
  request while reconciliation is pending. If delivery cannot be established, the user
  may explicitly request a fresh export; regenerate it using the original cutoff where
  still valid and current authorization, and explain that this may produce a duplicate
  Telegram document. That explicit action resolves the per-user block. Do not silently
  convert an ambiguous attempt into success or failure.
- Design queue claiming, worker leases, atomic state transitions, and duplicate-worker
  prevention consistently with the initial single-instance deployment while keeping
  boundaries extensible to multiple instances/workers later.
- Complete the atomic state-transition matrix and authorization race handling through
  finalization. Define durable cleanup retries and reconciliation after crashes/restarts.
- Exact export JSON/report/manifest field schemas, message fields, and media metadata; apply the approved per-document compatibility policy and define any additional edge cases for field evolution. Exact relational columns, keys, indexes, JSON payload boundaries, and transaction constraints for the approved hybrid job schema.
- **Media archive filenames — approved privacy default (supersedes earlier filename-preservation wording):** Store files only under the predefined media category directories (`media/images/`, `media/videos/`, `media/documents/`, and `media/audio/`). Generate deterministic basenames from export-local `media_ref` values (for example, `media-000001.jpg`) and append only a validated safe extension where reliably known. Do not preserve original filenames anywhere in the archive or manifest. This prevents personal/third-party information embedded in filenames from leaking and avoids source-path traversal and collision ambiguity. Resolve any remaining archive-path collision deterministically without overwriting. Exact safe-extension mapping and path validation remain implementation/library review items.
##### Export invalidation when included source data is removed — approved (Option A)

- If a source or retained data item included in an export is removed, or its retention cleanup deletes it, before the export's applicable Telegram deliveries are complete, invalidate the entire export. An unrelated source removal does not affect the job.
- Do not continue with a partial archive, silently omit the removed data, or deliver a snapshot that outlives the source-removal decision. Cancel remaining collection/packaging/delivery work and remove staged archives and temporary files.
- If the primary document was already delivered but an optional media delivery remains, invalidate the export and best-effort delete any already-delivered export document using the approved Telegram deletion cleanup policy. Preserve only the minimum durable cleanup metadata while deletion remains actionable.
- Require a new export request to produce another archive; it uses a new cutoff and current source authorization. This does not change the separately approved post-delivery revocation behavior or the account-deletion policy.
- Define the exact source-removal/retention event hooks, atomic race handling, and cleanup integration after inspecting the existing source, retention, and export boundaries.

- Interactions with shutdown and other retention-cleanup lifecycle behavior not covered by the approved source-removal invalidation policy.
- **Export failure classification — approved (Option A):** Automatically retry only failures positively identified as transient, such as temporary network/service unavailability and rate limiting, using the separately approved bounded retry policy for the affected operation. Treat invalid input/data, authorization or access failures, unsupported media, archive/upload size rejection, and configuration errors as permanent; do not retry them automatically. Unknown or unclassified errors fail safely without automatic retry rather than being assumed transient. Preserve the existing separate policies for Telegram document delivery and Telegram message-deletion cleanup; do not let a generation retry bypass their attempt limits or `DeliveryUnknown` handling. Exact exception-to-category mapping and any phase-specific retry limits/backoff must be verified against the installed dependencies and existing architecture before implementation.

Do not introduce new abstractions, schema, or application changes before inspecting the
existing storage, authorization, worker/scheduler, bot, cleanup, and test boundaries.
Implementation must proceed in small reviewable stages with tests and this plan updated
alongside each stage. This documentation change does not alter application code, schema,
migrations, or tests.

### Unknown fields in versioned export documents — approved (Option A)

- Consumers of `export.json`, `export-report.json`, and `media-manifest.json` must ignore fields they do not recognize rather than reject the document solely because it contains an unknown field.
- This preserves forward compatibility when a later compatible schema revision adds optional fields.
- This rule complements the approved per-document compatibility policy: producers may add optional fields without incrementing that document's `schema_version`; consumers must tolerate those additions.
- Required-field validation, malformed values, and other structural validation remain governed by each document's detailed schema and are not relaxed by this rule.

### Missing required fields in versioned export documents — approved (Option A)

- A consumer must reject a versioned export document when a field required by that document's schema is missing; it must not silently substitute a default.
- Optional fields may be absent and are handled according to their documented optional semantics.
- This rule applies independently to `export.json`, `export-report.json`, and `media-manifest.json`.
- The exact required/optional field sets and validation details remain part of the detailed schema design.


### Explicit null values in versioned export documents — approved (Option A)

- Each of `export.json`, `export-report.json`, and `media-manifest.json` may contain `null` only for fields that its own schema explicitly defines as nullable.
- A `null` value for any field not explicitly nullable makes that document invalid; consumers must reject it.
- An omitted optional field remains distinct from an explicitly present `null` value. Optional-field absence follows the field's documented optional semantics.
- The exact nullable field sets remain part of detailed schema design.

### Unsupported schema versions — approved (Option A)

- A consumer must reject `export.json`, `export-report.json`, or `media-manifest.json` when its `schema_version` is not supported by that consumer.
- Report the unsupported schema version clearly; do not attempt best-effort parsing using a different supported schema version.
- Apply this rule independently to each document. Ignoring unknown fields remains permitted only within a supported schema version and does not authorize parsing an unsupported version.

### JSON document root shape — approved (Option A)

- `export.json`, `export-report.json`, and `media-manifest.json` must each have a JSON object as their top-level value.
- The top-level object contains that document's `schema_version` and its document-specific fields.
- Top-level arrays and scalar JSON values (strings, numbers, booleans, or `null`) are invalid.
- Apply this root-shape requirement independently to all three documents.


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

- JSON object member names are case-sensitive. Consumers must match documented field names exactly; for example, `schema_version` and `Schema_Version` are different names.
- A differently cased name does not satisfy a required field. If the exact required spelling is absent, the document is invalid under the required-field and missing-`schema_version` rules.
- Apply this rule at every object level in `export.json`, `export-report.json`, and `media-manifest.json`.
- Approved target behavior, not implemented; documentation-only; no application code, schema, migrations, or tests changed/run.


### JSON object member-name Unicode handling — approved (Option A)

- Compare JSON object member names using their exact Unicode code-point sequences; do not normalize names before comparison.
- Names that look identical but use different Unicode code-point sequences are distinct member names.
- Apply this rule at every object level in `export.json`, `export-report.json`, and `media-manifest.json`, alongside the approved case-sensitive comparison rule.
- Approved target behavior, not implemented; documentation-only; no application code, schema, migrations, or tests changed/run.


### JSON object member-name whitespace handling — approved default (Option A)

- Compare JSON object member names exactly; do not trim leading or trailing whitespace before comparison.
- Whitespace is part of the member name. For example, `" schema_version"` and `"schema_version "` are not the documented `schema_version` field and cannot satisfy that required field.
- Apply at every object level in `export.json`, `export-report.json`, and `media-manifest.json`, alongside case-sensitive and exact Unicode code-point matching.
- Approved target behavior, not implemented; documentation-only; no application code, schema, migrations, or tests changed/run.



## Export schema: shared metadata, references, timestamps, and ordering — recommended defaults

These are the working schema defaults for detailed design. They define representation conventions, not implementation or final field-by-field schemas.

### Shared document metadata

- Each of the three JSON documents has its own required positive-integer `schema_version`, as already specified.
- Each document also has a required `export_id`: an opaque UUID generated for the export job and shared unchanged across `export.json`, `export-report.json`, and (when present) `media-manifest.json`. It is an export correlation value, not a user, database, or source identifier.
- Each document has a required `created_at`, representing the common UTC snapshot/export creation instant. Use the same value in all documents belonging to the same export, rather than independently timestamping each file.
- `export.json` additionally has a required `cutoff_at`, the acceptance cutoff defining the data snapshot. It must not be confused with `created_at`, which may be later because generation is asynchronous.
- Do not include the Chatbrief user’s Telegram ID, username, database keys, filesystem paths, worker/lease identifiers, delivery chat/message IDs, or session/authentication material in these documents.
- The three documents are related by `export_id`; consumers must reject an archive whose documents disagree on that value. A media manifest is only included when a media archive is actually produced.

### Timestamp representation

- Encode timestamps as RFC 3339 date-time strings in UTC, with an explicit trailing `Z` (for example, `2026-11-02T08:15:30Z`).
- Preserve sub-second precision when it exists in the underlying value; do not round timestamps merely for display. Emit a canonical UTC representation and never emit naive/local timestamps or numeric Unix timestamps in the export schema.
- The export cutoff is an instant. Message/source timestamps retain their meaning as source event times, normalized to UTC; do not replace a source timestamp with export-generation time.
- A timestamp that is genuinely unknown or unavailable is omitted only when its field is optional. Use `null` only where the eventual field definition explicitly declares it nullable; do not invent placeholder timestamps.

### Export-scoped relationship references

- Use opaque, export-local references only where another exported record needs to point to an entity: source references use the `src-` namespace, message references use `msg-`, and media entries use `media-`.
- References are unique within one export, stable across all documents in that export, and have no meaning outside it. A new export may assign different references to the same underlying records.
- Message records refer to their source using `source_ref`; media manifest entries refer to the corresponding exported message using `message_ref`. The exact surrounding object fields remain part of detailed schema design.
- Assign references deterministically after sorting their records; use zero-padded sequential values (for example, `src-000001`). Do not derive them from or expose Telegram chat/message IDs, database primary keys, usernames, or internal storage identifiers.
- A reference must resolve within the relevant archive. Reject dangling or duplicate references during consumer validation. Do not include a reference to a message/source that is not included in the same export snapshot.
- Do not add synthetic IDs to standalone records that are never referenced. Add a record reference only when it supports an actual relationship or stable record-level reporting requirement.

### Deterministic ordering

- Emit arrays in a documented deterministic order so equivalent snapshots produce stable, reviewable archives.
- Sort source records by their canonical source identity internally, then assign export-local `source_ref` values in that order; the canonical identity itself is not exported.
- Sort messages by `timestamp` ascending, then by their assigned `source_ref`, then by the source's stable message ordering key internally. Do not expose the internal tie-break key.
- Sort schedules, subscriptions, delivery-history records, and media-manifest entries by their documented stable semantic keys; where no natural key exists, use a deterministic tuple of their exported field values. Never rely on database row order or filesystem enumeration order.
- Preserve meaningful user-configured order only for fields whose semantics are explicitly ordered (for example, an ordered digest-group/source list); do not sort such lists and thereby change their meaning.
- ZIP entry order is deterministic: README first, then JSON documents in the documented order, then media files sorted by archive-relative path. Deterministic ordering must not change the logical meaning of any collection.

These defaults apply across the primary export and optional media archive. Exact field sets, section shapes, source/message identity resolution, and validation rules continue in the detailed schema design. Documentation-only; no application code, schemas, migrations, or tests changed/run.



## Export schema: top-level document and section shapes — recommended defaults

### `export.json`

- Keep the root object flat at the category level, as approved. Require these top-level members in schema version 1: `schema_version`, `export_id`, `created_at`, `cutoff_at`, `preferences`, `schedules`, `subscriptions`, `delivery_history`, `messages`, and `sources`.
- `preferences` is an object grouped by preference domain; use an empty object when there are no exportable preference values.
- `schedules`, `subscriptions`, `delivery_history`, `messages`, and `sources` are arrays; use empty arrays when a category has no records. Require these sections rather than omitting them, so consumers can distinguish an empty collection from an incomplete document without per-section presence rules.
- Do not duplicate the same source's descriptive record inside each subscription or message. Subscriptions and messages refer to the single corresponding record in `sources` through `source_ref`.
- A source record contains only user-exportable descriptive information needed to understand the origin of messages and subscriptions. Never include Telegram chat IDs, invite links, internal source keys, session details, or authorization tokens.
- A message record contains its export-local `message_ref`, required `source_ref`, source event timestamp where available, and the retained content/metadata that the requester is authorized to export. Message field-level privacy rules (especially author identity and quoted/forwarded third-party data) remain a separate design gate; do not infer permission to export other users' personal profile data from access to message content.
- Subscription records describe the requesting user's subscription and its user-controlled settings; they do not embed source data or grant future access merely by appearing in an export.
- Schedule records preserve the user's schedule configuration and its digest-group relationship. Delivery-history records describe the user's own delivery events and may reference the related schedule/source records only through export-local references. Do not export Telegram delivery chat/message IDs, file IDs, or transport credentials.
- Preserve user-configured ordering only for fields whose semantics are ordered. All other arrays use the deterministic ordering rules above.
- Field names and individual fields within these records will be finalized against the actual application model during the schema and Phase 1 migration review; do not invent fields from presumed current implementation.

### `export-report.json`

- Require top-level `schema_version`, `export_id`, and `created_at`, plus `result`, `counts`, `omissions`, and `warnings`.
- `result` is a documented enum distinguishing a complete export from one completed with omissions; a failed or invalidated job does not produce a successful primary archive/report.
- `counts` is an object of non-negative integer counts for exported categories and media outcomes. Counts describe what was actually included, not source database totals.
- `omissions` is an array of structured records containing a stable reason code, affected category, and count; include a human-readable explanation where useful. Include an export-local reference only when it resolves to a record in the same archive. Never include internal IDs or paths.
- `warnings` is an array of concise, non-secret explanatory strings. Do not put credentials, private Telegram identifiers, raw exception traces, or arbitrary source content in warnings.
- Keep report counts and omission reasons self-contained: consumers must not need the optional media ZIP to understand why media was omitted from the export.

### `media-manifest.json`

- Require top-level `schema_version`, `export_id`, and `created_at`, plus `items`; include `omissions` only if there are manifest-specific omission records to report.
- `items` is an array containing only media binaries actually present in the companion ZIP. Each item has a unique export-local `media_ref`, a `message_ref` resolving to a message in the primary export, a safe archive-relative `archive_path`, media category/type, content type when known, byte size, and SHA-256 checksum.
- Do not preserve original filenames as manifest metadata or ZIP paths. Use generated deterministic names based on export-local `media_ref` values under the predefined media category directories; add only a validated safe extension when known.
- Validate every `archive_path` as a relative path confined to the media archive; reject absolute paths, parent traversal, drive prefixes, NUL/control characters, and paths that remain invalid after normalization. Manifest paths must exactly match ZIP entry names.
- The manifest lists included binaries, not missing placeholders. Media omissions and reasons are recorded in the primary report; the manifest may repeat only omissions relevant to media entries it describes.
- Do not include source filesystem paths, storage object keys, Telegram file IDs, or authorization data.

### Cross-document validation and empty-section behavior

- All included JSON documents must have the same `export_id` and `created_at`; the primary document's `cutoff_at` is the authoritative snapshot boundary.
- Every `source_ref` and `message_ref` must resolve uniquely in `export.json`; every manifest `message_ref` must resolve to an exported message. References must not point outside the archive.
- Empty primary categories are represented by empty arrays/objects, not missing keys or `null`. The optional media ZIP is omitted entirely when it contains no eligible binaries; do not create an empty media archive just to carry an empty manifest.
- Report `counts` must agree with the actual number of records and media entries. A mismatch between manifest entries and ZIP files, or between references and primary records, makes the archive invalid.
- These are recommended schema-shape defaults. Exact domain fields, author/privacy treatment, import behavior, and final validation details remain open. Documentation-only; no application code, schemas, migrations, or tests changed/run.



## Export report and media manifest validation details — recommended defaults

### Report result, counts, and omission codes

- Define `result` as `complete` or `complete_with_omissions`. A successful primary archive must never claim completeness if any eligible requested content was omitted.
- Use non-negative JSON integers for counts and byte sizes; reject negative, fractional, string, boolean, or null values.
- Use structured omission records with a stable machine-readable `reason_code`, a `category`, a positive `count`, and an explanatory `message`. Do not rely on parsing prose to determine the reason.
- Initial reason-code vocabulary: `expired`, `unavailable`, `unsupported`, `size_limit`, `missing_content`, and `not_exportable`. Original filenames are not accepted as archive inputs or preserved metadata, so `unsafe_filename` is not a v1 omission reason; unsafe source filesystem entries are rejected before reading and reported as `not_exportable` when an otherwise eligible media item must be omitted. Keep authorization revocation/source deletion that invalidates the whole snapshot as job outcomes, not ordinary omissions.
- Report omissions by category/reason and count rather than exporting private identifiers or copying omitted message contents into the report. Add a reference only when it resolves to an included export record and is necessary to explain the omission.
- `warnings` should be structured as `{code, message}` records with stable warning codes. Warnings are informational and do not replace omission records or change the result by themselves.
- Counts should cover included preferences/records/messages and media files/bytes, plus omitted media item counts where known. Do not report database totals or imply completeness outside the export cutoff and authorized retained scope.

### Media manifest integrity and archive paths

- Use lowercase hexadecimal SHA-256 checksums over the exact bytes written into the ZIP. The checksum is for integrity verification, not a substitute for authorization or encryption.
- `size_bytes` is the exact uncompressed binary length in bytes; it must match the corresponding ZIP entry after extraction.
- `content_type` is a MIME type when reliably known; omit it when unknown rather than guessing. `media_type` is the normalized archive category: `image`, `video`, `document`, or `audio`.
- Archive paths must use forward slashes and start with exactly one predefined category directory: `media/images/`, `media/videos/`, `media/documents/`, or `media/audio/`. Do not include user-controlled directory components.
- Generate the archive basename from the export-local `media_ref`, not from the original filename. Validate the generated path and any extension; omit an uncertain extension rather than deriving it from untrusted filename text.
- Generated `media_ref` basenames should be unique by construction. Still validate archive paths and compare collision candidates case-insensitively; if a collision occurs, resolve it deterministically without overwriting an existing ZIP entry.
- Reject symbolic links and non-regular filesystem entries as media inputs. Resolve and validate the final staging file beneath the dedicated staging root before reading it; do not follow an archive path or manifest path as a source filesystem path.
- Validate ZIP entries against the manifest as a one-to-one set: every manifest path exists exactly once, every media binary entry has exactly one manifest item, and no unexpected binary entries are present. The README and manifest themselves are not media items.
- A media manifest may contain an empty `omissions` array or omit that optional member when there are no manifest-specific omissions. The primary report remains authoritative for the overall omission summary.
- These are recommended validation defaults; exact code names and filename sanitization algorithm should be finalized with the implementation/library review. Documentation-only; no application code, schemas, migrations, or tests changed/run.



## Message content privacy in personal exports — approved

- Export retained message content and relevant message-level metadata only to the extent the requester is authorized to access the message.
- Do not export other Telegram users' profile or identity data: sender display names, usernames, Telegram user IDs, profile photos, phone numbers, participant/contact lists, or equivalent profile fields.
- Do not export forwarded-author identity metadata or quoted/replied-to author profile data. The message's own content may be retained when authorized, but identity/profile fields about third parties are excluded.
- Do not include Telegram chat IDs, message IDs, or other transport identifiers; use the export-local source/message references already defined.
- This privacy boundary does not remove message text/captions or timestamps merely because another person authored the message. It excludes profile/identity data, not the authorized message content itself.
- Apply the same exclusion consistently to `export.json`, `export-report.json`, and `media-manifest.json`; report/manifest entries must not reintroduce excluded identities through warnings, filenames, or metadata.
- This is an approved export privacy policy, not implemented. Exact message fields remain subject to inspection of the actual message model and source-specific metadata.

## Export schema v1 message, source, media, and portability defaults — working recommendations

Repository alignment inspected on `refactor/chatbrief-package-layout`:

- The current platform-neutral `Message` dataclass contains `text`, `sender`, `timestamp`, `link`, `channel_name`, `has_media`, and `media_type`.
- The current Telethon adapter derives sender display names, constructs Telegram message links containing transport identifiers, and stores media types as localized display labels. The storage layer persists those fields when optional message storage is enabled.
- The current `ChannelConfig` contains a source `id`, configured `name`, optional lookback, prompt/filter configuration, and digest-group assignment. The current `Settings` model mixes user-facing digest choices with operational values and a Telegram `target_user_id`; environment credentials are held separately.
- These are observations of the committed code on this branch, not a claim that the future multi-user/export model already exists. The current storage is optional and is not the durable export-job store.

Recommended schema defaults, pending final field-by-field migration alignment:

### Message records

- Retain authorized message text/caption and the source event timestamp. Do not remove message content merely because another Telegram user authored it.
- Do not export sender/author identity, author profile data, Telegram chat/message IDs, Telegram message URLs, or transport-specific links. Do not create synthetic author references or author-grouping identifiers.
- Keep message content as plain text in v1. Do not invent structured text entities, formatting spans, reply/quote links, forward metadata, reactions, edit history, deletion state, or service-event payloads when the retained model does not represent them. Add such fields only with a deliberate model/compatibility design.
- Represent media with stable export vocabulary (image, video, document, audio), not localized UI labels or SDK class names. Preserve a caption as message text. Media-only messages must be representable without inventing user-authored placeholder text; the exact conversion of legacy stored placeholders must be resolved against retained data during migration design.
- Use export-local `message_ref` and `source_ref` only. A message reference is unique within the export and carries no identity outside it.
- A message is included only when it is still retained at the fixed cutoff and the requester is authorized. The export does not infer missing content or reconstruct messages no longer retained.

### Source records

- Include only the minimum user-useful source descriptor: platform identifier and a display label from the user's configured source name (or an equivalent safe label).
- Do not export source numeric IDs, usernames, invite links, private access URLs, Telegram deep links, internal source keys, or account/session identifiers.
- Do not duplicate source details into every message or subscription; use `source_ref`.
- Do not infer a source's public/private classification or current access state from incomplete legacy configuration. Add those fields only if the future domain model defines their semantics and they are useful to the export owner.

### Preferences and configuration

- Export an explicit allowlist of user-owned, user-meaningful preferences, not a raw application config dump.
- Exclude Telegram user IDs, bot tokens, API keys, Telethon session/auth material, database identifiers, storage paths, prompt-template filesystem paths, internal class paths, worker/lease IDs, and operational secrets.
- Keep operational/runtime configuration distinct from user preferences. In particular, the current `target_user_id` is an identity/operational setting and must not be exported as a preference.
- The current single-user `Settings` and `ChannelConfig` classes are evidence for existing concepts only; they are not the final multi-user export contract. Exact preference, schedule, subscription, and delivery-history fields must be mapped to the future user-scoped domain model during Phase 1 migration design.

### Media filenames and metadata

- Do not place original filenames in ZIP paths. Recommended privacy default: generate deterministic archive basenames from export-local `media_ref` values and a validated safe extension where known (for example, `media-000001.jpg`); do not preserve original filenames in the manifest by default.
- This avoids leaking names or other personal details embedded in filenames and makes collision handling deterministic. The manifest retains `media_ref`, `message_ref`, category, optional reliable content type, exact byte size, SHA-256, and safe archive-relative path.
- Derive extensions only from validated media metadata/MIME mappings; if the extension cannot be established safely, use a neutral generated filename without one. Never trust a source path or original filename as an archive path.
- The exact safe-extension mapping and filename algorithm remain implementation/library review items.

### Archive purpose

- Recommended v1 contract: a portable archival/inspection snapshot of the requester's authorized retained Chatbrief data, with documented JSON schemas and media checksums.
- Do not promise automatic restore, round-trip import, account migration, or recreation of live Telegram access/subscriptions from the archive. In particular, the archive contains no credentials or Telegram transport identifiers and cannot recreate source access.
- A future import/restore feature would require a separate explicit compatibility, conflict-resolution, authorization, and security design; it must not be inferred from the existence of the export schema.

These are recommended working defaults for the detailed design, not implemented behavior. Exact v1 fields and legacy-data conversion remain subject to the Phase 1 model/migration proposal. No application code, tests, or migrations were changed or run.

## Export report v1 semantics and media-only message handling — recommended defaults

### Omission records and result

- Use the existing initial reason-code vocabulary after removing `unsafe_filename`: `expired`, `unavailable`, `unsupported`, `size_limit`, `missing_content`, and `not_exportable`.
- `unsafe_filename` is not a v1 reason: original filenames are not used or retained. Unsafe source filesystem entries (including symlinks, non-regular files, or paths outside the private staging root) must never be read; if an otherwise eligible media item is omitted for this reason, report `not_exportable`.
- Use stable category values matching the exported data domains: `preferences`, `schedules`, `subscriptions`, `delivery_history`, `messages`, and `media`. Do not include private IDs, source paths, filenames, message text, or other omitted content in an omission record.
- Each omission record has `reason_code`, `category`, positive integer `count`, and concise `message`. Omit per-record references by default: aggregate by category/reason to avoid leaking identity or creating references to records that are deliberately absent. A reference is permitted only if it resolves to an included record and is genuinely necessary.
- `result=complete_with_omissions` when at least one eligible requested item could not be included. A category that is naturally empty is not an omission. A failed/invalidated export does not produce a successful report.
- Authorization revocation, source deletion, or loss of the snapshot's required authorization remains a whole-job invalidation, never a per-item omission.

### Report counts

- Use fixed non-negative integer fields for included `preferences`, `schedules`, `subscriptions`, `delivery_history`, `messages`, `sources`, `media_files`, and `media_bytes`, plus `omitted_media_items` when the count is known.
- Counts describe actual archive contents, not database totals or estimated eligible totals. `media_files` equals the number of media manifest items and media ZIP binaries; `media_bytes` is the sum of their exact uncompressed byte sizes.
- An omitted count is reported only when known; do not fabricate a count from incomplete metadata. Omission records remain the authoritative explanation.
- Do not add a separate total that can disagree with category counts; consumers can derive totals.

### Warnings

- Keep warnings as structured `{code, message}` records. Initial stable codes: `legacy_media_placeholder_removed` (legacy synthetic display text was not exported as authored content), `media_metadata_incomplete` (nonessential MIME/extension metadata was unavailable), and `timestamp_unavailable` (an optional source timestamp could not be supplied).
- Warnings do not by themselves make `result` equal `complete_with_omissions`; use an omission record whenever eligible requested content is actually absent.
- Warning messages must be fixed-template or carefully bounded explanations. Never include source text, usernames, Telegram identifiers, filenames, paths, exception traces, or secrets. Do not emit a warning for ordinary empty categories or absence of an optional media ZIP.

### Message record v1 content rules

- `text` is the retained message body/caption as plain text. It may be an empty string for a media-only message; do not replace it with a synthetic placeholder.
- The source event timestamp is optional only when genuinely unavailable in retained source data. Never substitute export `created_at`, collection time, or another message's timestamp.
- Media-only messages remain valid primary `messages` records when the message itself is retained and authorized, even if the corresponding binary is unavailable or not retained. The media omission is reported separately when a binary was eligible/requested but could not be included.
- A legacy synthetic body created solely for display (the current Telethon adapter uses localized strings such as `[Photo]`) is not authored message content. Detect and remove it only when its synthetic origin is reliably known; never strip a matching string from genuine user-authored text. If provenance cannot distinguish placeholder from authored text, preserve the stored text rather than guessing and document the limitation.
- v1 media categories are `image`, `video`, `document`, and `audio`. Non-binary Telegram payloads such as polls, locations, and other unsupported interactive/service payloads are not represented as media files in v1. Retain accompanying plain message text when present; report unsupported eligible payloads as `unsupported` in category `media` when the export contract otherwise requires them.
- Do not export `has_media` as a misleading promise that a binary is included. The primary message may optionally carry export-local media references only for binaries actually present in the companion archive; the manifest remains authoritative for included media.

These are recommended v1 schema semantics, not implemented behavior. Exact fields and legacy placeholder provenance must be verified against retained records during Phase 1 migration design. No application code, tests, or migrations were changed or run.

## Preference, subscription, and source field allowlist — recommended defaults

The current configuration model is application-wide/single-user and cannot be copied wholesale into a future multi-user export. For schema v1:

- Export only values that belong to the requesting user and are meaningful for that user's Chatbrief experience. Do not export process-wide deployment settings or service operator configuration.
- The future user-scoped `preferences` allowlist may include typed digest choices such as lookback, output language, digest mode, emoji/statistics choices, topic deduplication, and user-owned digest-group definitions, but only where those values are actually stored per user in the Phase 1 domain model.
- A subscription record may include the requester's own source-specific lookback override, digest-group assignment, and user-authored prompt override when these are part of that subscription's user-owned settings. Do not include source access credentials or other users' subscription/sharing data.
- Preserve user-authored prompt override text as data when it is part of the requester's own settings. Do not export prompt template filesystem paths, composer/filter Python class paths, arbitrary filter configuration dictionaries, or executable/plugin code.
- Export filter settings only through a stable, explicitly versioned, data-only allowlist for supported filter types. If a configured filter has no safe portable representation, omit that filter setting and report it as `not_exportable`; never serialize arbitrary Python objects or class import paths.
- Keep AI-provider credentials, API keys, service endpoints, deployment limits, timeouts, global model/runtime configuration, database/storage configuration, and operational settings out of personal preferences. Provider/model choices are included only if Phase 1 establishes them as an explicit user-owned preference rather than an operator-level setting.
- Source records contain only a stable platform enum and a user-safe display label. The label is descriptive only, not an identifier or access credential. Do not export source usernames, numeric IDs, invite/deep links, private URLs, or Telegram transport IDs.
- Do not create a synthetic source record for a subscription whose source cannot be resolved at the cutoff. Treat missing required source linkage as invalid snapshot data and fail/invalidate the job rather than emitting dangling references.
- These rules define the privacy/portability boundary; exact keys and required/optional fields remain tied to the future user-scoped model and are finalized in the Phase 1 migration proposal.

No application code, tests, or migrations were changed or run.

## Phase 1 export persistence migration proposal — approved for implementation

The developer has approved this additive migration proposal as part of the major architecture decisions confirmed on 2026-11-02. It is approved as the implementation direction; it is not yet implemented. Any remaining numeric/runtime tuning or code-level details explicitly marked for verification below should be resolved during implementation without reopening the approved architecture.

### Existing constraints

- The current SQLite/PostgreSQL message storage is optional (`storage.enabled`) and is initialized with inline `CREATE TABLE IF NOT EXISTS` statements. There is no versioned migration runner or existing application-wide user table.
- The current `messages` table has no trustworthy owner, stable source identity, Telegram message identity, or source-authorization record. It is not a safe source for export-job ownership or cross-user message backfill.
- Export jobs must remain available when optional message-history storage is disabled. They therefore require a separate required application-storage boundary and lifecycle, not an extension of `StorageBackend`.

### Recommended storage boundary and migration mechanism

- Introduce an application-state database/store independent of optional message-history storage. SQLite is the initial implementation; preserve an interface that can later support PostgreSQL without changing export business logic.
- Use a dedicated default SQLite file (provisionally `data/application.db`) and an explicit application-database path setting. Keep the existing optional `data/messages.db` behavior unchanged.
- Add a minimal versioned migration runner using the existing `aiosqlite`/`asyncpg` dependencies; do not add Alembic or another migration dependency for this first slice.
- Track applied migrations in `schema_migrations(version, applied_at, checksum)`. Apply each migration transactionally, reject checksum drift for an already-applied version, and enable SQLite foreign-key enforcement on every connection.
- SQLite is the only required backend for the first export implementation. Keep SQL/repository boundaries backend-neutral; add PostgreSQL migrations and integration coverage as a later explicit compatibility step.
- Do not hold transactions across collection, archive creation, or Telegram network calls.

### Proposed tables

#### `export_jobs`

One row per accepted export request.

- `id`: internal opaque UUID primary key; never exported.
- `export_id`: separate opaque UUID written into all archive JSON documents; unique and immutable.
- `owner_telegram_user_id`: required Telegram identity of the requesting Chatbrief user, used only for authorization/ownership queries; never included in any export archive, report, log, or user-visible identifier.
- `state`: constrained to the approved job states: `queued`, `collecting`, `packaging`, `ready`, `cancelled`, `failed`, `invalidated`, `expired`.
- `media_outcome`: nullable until resolved; then constrained to the approved media outcomes `sent`, `omitted`, `failed`, or `delivery_unknown`.
- `cutoff_at`, `created_at`, `updated_at`, `primary_delivered_at`, `expires_at`, and optional terminal timestamp fields.
- `lease_owner`, `lease_expires_at`, and monotonically increasing `lease_generation` for database-backed worker claims/fencing.
- `next_run_at` for delayed retry/recovery scheduling.
- `staging_key`: opaque generated staging identifier only; never an absolute filesystem path.
- `report_json` and `media_manifest_json`: optional validated JSON snapshots needed for status/recovery. Do not store archive binaries.
- `last_error_code`: bounded stable error code only; no raw exception text or trace.

#### `export_delivery_attempts`

Append-only record for every primary or media Telegram document send/retry.

- Internal primary key and required `job_id` foreign key with cascade deletion when job metadata is removed.
- `document_kind` constrained to `primary` or `media`; positive `attempt_number`; unique pair of job/document-kind/attempt-number.
- `outcome` constrained to `started`, `succeeded`, `failed`, or `delivery_unknown`.
- `started_at`, optional `finished_at`, and optional `retry_after_at`.
- Optional Telegram `chat_id`, `message_id`, and `file_id` needed for delivery reconciliation/cleanup. Treat these as sensitive operational metadata: restrict database/log access and never export them.
- `error_code` and `retry_after_seconds` only; no raw response dumps, exception traces, or credentials.
- Never overwrite an earlier ambiguous attempt; every retry creates a new attempt row.

#### `export_cleanup_tasks`

Durable work queue for deletion and staging cleanup, including cleanup that must survive account/job deletion.

- Internal primary key; nullable `job_id` foreign key using `ON DELETE SET NULL`, so actionable cleanup survives removal of the job.
- `task_type` constrained to `telegram_message_delete` or `staging_delete`; `state` constrained to `pending`, `succeeded`, or `abandoned`.
- For Telegram deletion: target `chat_id` and `message_id`. For staging deletion: opaque `staging_key`, resolved only beneath the configured private staging root.
- `attempt_count`, `next_attempt_at`, optional `deadline_at`, `last_error_code`, `created_at`, and `updated_at`.
- Do not require an owner/user foreign key for cleanup tasks. On account deletion, retain only the minimum target identifiers and task state required to finish or expire cleanup; remove the task once no longer actionable.

### Constraints and indexes

- Enforce at most one blocking export per Telegram user with a partial unique index over `owner_telegram_user_id` for states `queued`, `collecting`, `packaging`, and `ready`. `ready` continues blocking until expiry/revocation under the approved policy.
- Add indexes for job state/next-run selection, owner plus accepted time, lease expiry, ready-job expiry, attempt lookup by job/document kind, and pending cleanup by state/next-attempt/deadline.
- Add checks for valid state/outcome values, positive attempt numbers and lease generations, and non-negative retry/count values.
- Use foreign keys for job-to-attempt and cleanup-to-job relationships. Enable SQLite foreign keys explicitly for every connection.
- Use short atomic transactions for request insertion, per-user active-job enforcement, worker claim/lease renewal, state transitions, and attempt-result persistence. Fence all worker writes with the current lease generation.

### Legacy data and compatibility

- Migration is additive: do not drop, rename, rewrite, or repurpose the existing `messages` table, JSON delivery tracking, configuration file, or Telethon session data in this phase.
- Do not automatically backfill legacy `messages` rows into the future shared archive in this migration. Existing rows have only `channel_name`, no reliable source ID or message ID, and no stored owner; the current configured `target_user_id` cannot prove historical ownership if configuration changed. Guessing would risk cross-user exposure or attaching messages to the wrong source.
- Preserve the legacy message table unchanged. A separate later backfill proposal may migrate only rows whose owner and source can be established unambiguously, with unmatched/ambiguous rows retained in legacy storage and excluded from shared exports until resolved.
- No data migration is needed for export tables because they are new. Existing config values and delivery JSON remain untouched; any later move into user-scoped tables requires its own reviewed mapping and rollback plan.

### Migration order and acceptance checks

1. Create the application database directory/file securely and initialize `schema_migrations`.
2. Apply the first additive migration creating `export_jobs`, `export_delivery_attempts`, `export_cleanup_tasks`, checks, foreign keys, and indexes.
3. Verify idempotent startup, transactional rollback on migration failure, checksum drift rejection, and SQLite foreign-key enforcement.
4. Verify export persistence initializes and operates when `storage.enabled=false`; confirm the legacy message store remains unchanged.
5. Verify two users can have independent jobs concurrently, one user cannot create a second blocking job, and terminal/expired states release the per-user constraint correctly.
6. Verify lease generation fences stale workers; attempt history preserves ambiguous sends; deleting a job preserves actionable cleanup tasks; account deletion leaves no non-actionable personal export metadata.
7. Verify all persisted Telegram identifiers, internal keys, staging keys, and error codes are absent from generated archives and user-facing status output.

### Explicitly out of scope for this migration

- Creating or migrating the future shared `users`, `sources`, `subscriptions`, `messages`, collection-coverage, or linked-session domain tables.
- Backfilling old message rows or changing the existing message-history schema.
- Implementing the worker, commands, ZIP generation, Bot API delivery, retry logic, cleanup, or export JSON serializers.
- PostgreSQL support for the new export tables.
- Choosing numeric lease duration, heartbeat cadence, worker concurrency default, or deployment-specific staging capacity before workload/resource inspection.

**Implementation status — 2026-11-02:**

- The approved application-state database boundary, SQLite migration runner, initial export tables, and root application startup integration are implemented.
- The developer confirmed the focused Step 2 tests and full pytest suite passed after the pytest import-path correction. Ruff lint/format and Pyright had passed in the preceding run.
- Step 3a adds the export-job repository, owner-scoped reads/transitions, active-job lookup, and atomic expected-state progression/failure operations. Cancellation, invalidation, and expiry remain reserved for cleanup-aware operations. Focused tests are added; local validation is pending.
- A `ready` transition requires a persisted successful primary delivery attempt. Delivery-attempt and cleanup-task repository operations are the next implementation slice.
- Worker claims/leases, commands, ZIP generation, Telegram delivery, retries, cleanup orchestration, export JSON serializers, PostgreSQL support, and broader hybrid ingestion are not yet implemented.
- The legacy message-history database remains independent and unchanged. No legacy data backfill has been attempted.

Continue in small tested steps, preserving the legacy-data exclusion and all approved constraints. Exact runtime values and library-specific behavior still marked for verification must be confirmed against the current code/dependencies.


## Implementation update — shared archive schema foundation (2026-11-02)

Migration 4 in the required application-state database establishes the first shared-archive domain tables. This is a schema foundation only; it does not mean Bot API ingestion, multi-user command flows, or export collection are implemented.

- `users` contains only the Telegram user ID and creation timestamp. No username, display name, profile, or other user-profile data is stored.
- `sources` uses a platform-qualified external chat identity and stores a safe display label, source type, and visibility classification.
- `source_access` represents technical readability independently from user authorization: one central Bot API access record per source, plus optional Telethon access scoped to its owning Chatbrief user.
- `source_authorizations` represents explicit per-user grants independently from subscriptions. A public source does not require a grant; a private source requires an active grant. Enforcement belongs in repository/service operations and must not be inferred from a subscription row.
- `subscriptions` stores the user's active, suspended, or ended relationship with a source. It is not an access grant.
- `messages` is a shared, deduplicated, platform-neutral content store. Uniqueness is enforced by source plus platform message ID; edits update the logical record and reliable deletion events set `deleted_at`.
- `source_collection_coverage` stores independently known-complete intervals. Coverage writers must record only contiguous intervals for which collection completeness is established; message presence alone never proves coverage.
- Foreign-key deletion behavior removes source-owned content/access/subscription data with its source and removes a user's own authorization/subscription/Telethon-access rows when that Chatbrief identity is deleted. Grantor references become NULL rather than preventing account cleanup.

This migration is additive. It does not alter or backfill the legacy message-history database, change existing config or delivery JSON, or modify Telethon session files. It does not yet implement repository APIs, authorization queries, source-manager/admin verification, media binary storage, Bot API ingestion, Telethon linking, or an export snapshot.

Local validation is pending. The next slice adds typed repositories and atomic message/source/subscription operations; the following slice adds the authorization-aware snapshot query. The legacy message store remains excluded from shared exports unless a separate proof-based backfill proposal is approved.


#### Primary export Telegram delivery implementation checkpoint — 2026-12-02

The primary document delivery handler is implemented in `chatbrief.application_storage.delivery_handler.PrimaryDocumentDeliveryHandler`. It sends the verified primary ZIP using python-telegram-bot 22.8 `send_document`, persists the confirmed Telegram chat/message/file identifiers and `finished_at`, and transitions `PACKAGING -> READY` only after a confirmed receipt. The expiry is exactly 24 hours after delivery. A durable Telegram deletion task is queued for expiry with a 48-hour post-delivery deadline; staging cleanup intent is persisted before finalization and the local generation is removed promptly. Cleanup task creation is idempotent.

The handler allows three total attempts, persists exponential 5–30-second backoff, and honors longer Telegram `retry_after` values. Explicit Telegram rejection/rate-limit responses are retryable/permanent as appropriate. Network errors/timeouts, cancellation, incomplete receipts, and interrupted `STARTED` attempts are recorded as `delivery_unknown`; they are not automatically resent. An interrupted attempt is marked unknown by a newer lease generation, and a previously confirmed attempt is finalized without another send. Ambiguous delivery causes staged bytes to be discarded after durable staging-cleanup intent is stored.

This checkpoint was validated with fake Bot API responses only; no real Telegram message was sent. Focused delivery/repository tests: **25 passed**. Full `./pj check`: **735 passed, 7 skipped**, **92.85% coverage**; Ruff, Pyright, configured pre-commit Pylint/Bandit, and `git diff --check` passed. The handler is not wired into production worker startup. The cleanup executor, user-facing `/export` commands, and actual media binary collection/storage remain future work.


### Receipt-based ambiguous-delivery reconciliation checkpoint — 2026-12-02

The owner can now reconcile a received primary or media document by replying directly to that exact bot-sent document with `/export_recovery`. New document captions carry the export ID. The handler validates the bot sender, private chat, generated document filename, and export ID before changing persistence. `ExportDeliveryRepository.reconcile_received_attempt` performs a single transaction that resolves only a `delivery_unknown` attempt, records the Telegram receipt identifiers and original message timestamp, and inserts the durable 24-hour deletion task (with the 48-hour Bot API deletion deadline). For a primary document it transitions the packaging job to READY and calculates expiry from the Telegram message timestamp; for media it updates only the companion outcome and leaves primary expiry unchanged. Reconciliation is one-shot. If the owner cannot locate the document, the outcome remains ambiguous and no retry is enabled. If receipt is reconciled after Telegram’s 48-hour deletion deadline, manual deletion is required. No Bot API history search or automatic resend is attempted.
