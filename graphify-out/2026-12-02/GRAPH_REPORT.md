# Graph Report - ChatBrief  (2026-12-02)

## Corpus Check
- 142 files · ~176,247 words
- Verdict: corpus is large enough that graph structure adds value.
- Unclassified: 13 file(s) not represented in the graph (top: (none) 8, .example 2, .toml 1)

## Summary
- 3433 nodes · 8642 edges · 142 communities (111 shown, 31 thin omitted)
- Extraction: 81% EXTRACTED · 19% INFERRED · 0% AMBIGUOUS · INFERRED: 1623 edges (avg confidence: 0.9)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `05a7d557`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- SQLiteBackend
- TelegramBot
- delivery.py
- telegram_sender.py
- TelegramUpdateIngestor
- packaging.py
- load_config
- test_telegram_source_commands.py
- test_telegram_bot.py
- with
- SourceManagementRepository
- load_class
- test_telegram.py
- test_mcp_server.py
- test_summarizer.py
- CommandService
- CollectingPhaseHandler
- with
- unit
- ExportJob
- test_application_storage.py
- ExportCleanupExecutor
- AsyncContextManager
- snapshot.py
- DefaultComposer
- ._build_extractor_prompt
- ChannelConfig
- ExportRepository
- MessageSource
- test_application_snapshot.py
- telebrief
- _quality_gate_filter
- ._build_group_definitions
- .api_bot
- StorageBackend
- attributes
- test_digest.py
- feature_request.yml
- CollectingPhaseHandler
- validation.py
- archive_content.py
- Application-state database and export persistence foundation
- ExportWorker
- summarizer.py
- CommandStatus
- exports.py
- Implementation sequence
- test_ai_providers.py
- unit
- test_application_cleanup.py
- escape_xml_delimiters
- Config
- test_filters.py
- DigestGrouper
- Contributing to Telebrief
- TelegramMessageSender
- KeywordFilter
- hooks
- AGENTS.md
- test_application_delivery.py
- .summarize_all
- current.md
- ADR 0002: Stored Message History Is Not Proof of Collection Completeness
- Summarizer
- ._summarize_channel
- 📊 Example Output
- README.md
- Personal data export — detailed approved design
- .group_summaries
- test_ui_strings.py
- contact_links
- ApplicationDatabase
- ai_providers.py
- asyncio
- test_application_delivery_handler.py
- Decisions
- Chatbrief-side image limits before provider upload — approved
- Delivery status and diagnostics command — approved
- test_telegram_sender.py
- Telegram Hybrid Ingestion and Multi-User Support
- test_formatter.py
- test_grouper.py
- Current status — 2026-11-02 (authoritative update)
- Latest verified implementation — multi-user scheduled archive exports (2026-12-02)
- Chatbrief — AI-assisted development workflow
- GroupedPoint
- create_session.sh script
- unittest_mock
- MigrationError
- Phase 1 export persistence migration proposal — approved for implementation
- Contributor Covenant Code of Conduct
- ._classify_bullets
- _build_grouped_parts
- Chatbrief — AI development guide
- _strip_channel_summary_noise
- Extensibility Architecture: Filters, Prompts, Storage Read API, Plugin Loader
- Chatbrief — persistent project context
- unit
- Export schema: shared metadata, references, timestamps, and ordering — recommended defaults
- Graphify — local CLI and Git-shared code graph
- TestBuildGroupDefinitions
- If the hook produced a new graph diff, review and commit it.
- Chatbrief implementation checklist
- Export report v1 semantics and media-only message handling — recommended defaults
- TelegramMessageSource
- Pull Request
- Security Policy
- chatbrief
- test_application_source_management.py
- 🗄️ Persistent Storage
- Chatbrief-side image limits before provider upload — approved
- .format_group_summary_message
- datetime
- test_poll_once_ingests_processes_and_checkpoints_in_order
- collector.py
- DigestFormatter
- ._format_date
- test_application_archive_content.py
- .format_channel_message
- Export JSON root shape — approved (Option A)
- create_session.py
- ._create_channel_section
- ._create_statistics
- Digest scheduling, incremental windows, and one-time requests
- 🔗 MCP Server
- ⚙️ Per-Channel Configuration
- Export schema: top-level document and section shapes — recommended defaults
- english_config
- _load_and_validate_env_vars
- test_utils.py

## God Nodes (most connected - your core abstractions)
1. `TelegramBot` - 126 edges
2. `load_config()` - 104 edges
3. `Historical status — 2026-11-02 (superseded)` - 89 edges
4. `Message` - 69 edges
5. `Summarizer` - 64 edges
6. `_make_command_service()` - 61 edges
7. `Config` - 58 edges
8. `ApplicationDatabase` - 55 edges
9. `TelegramMessageSender` - 55 edges
10. `ChannelConfig` - 53 edges

## Surprising Connections (you probably didn't know these)
- `2026-12-02 — durable export cleanup executor` --references--> `ExportCleanupExecutor`  [INFERRED]
  CHATGPT_CONTEXT.md → src/chatbrief/application_storage/cleanup.py
- `Primary Telegram document delivery — 2026-12-02` --references--> `PrimaryDocumentDeliveryHandler`  [INFERRED]
  docs/handover/current.md → src/chatbrief/application_storage/delivery_handler.py
- `Primary export Telegram delivery implementation checkpoint — 2026-12-02` --references--> `PrimaryDocumentDeliveryHandler`  [INFERRED]
  docs/plans/telegram-hybrid-ingestion.md → src/chatbrief/application_storage/delivery_handler.py
- `Validation commands` --references--> `ExportPackageBuilder`  [INFERRED]
  AI_README.md → src/chatbrief/application_storage/packaging.py
- `Step 4e — multi-user scheduled archive exports (migration 9)` --references--> `ExportRuntime`  [INFERRED]
  docs/plans/application-state-database.md → src/chatbrief/application_storage/runtime.py

## Import Cycles
- None detected.

## Communities (142 total, 31 thin omitted)

### Community 0 - "SQLiteBackend"
Cohesion: 0.08
Nodes (27): Task 10: Extend StorageBackend Protocol, Context (from discovery), Development Approach, Implementation Steps, Overview, Post-Completion, Progress Tracking, Storage Layer: SQLite (default) + Postgres (advanced) (+19 more)

### Community 2 - "delivery.py"
Cohesion: 0.14
Nodes (14): Delivery-unknown receipt reconciliation, Step 3b — delivery-attempt and cleanup-task repositories, _attempt_from_row(), DeliveryAttemptOutcome, DeliveryDocumentKind, ExportDeliveryAttempt, ExportDeliveryRepository, _retry_not_before() (+6 more)

### Community 3 - "telegram_sender.py"
Cohesion: 0.09
Nodes (11): main(), clear_digest_message_ids(), get_digest_message_ids(), get_lookback_time(), save_digest_message_ids(), setup_logging(), test_cleanup_old_digests_deletion_failure(), test_cleanup_old_digests_message_not_found() (+3 more)

### Community 4 - "TelegramUpdateIngestor"
Cohesion: 0.09
Nodes (21): MediaAsset, MediaAssetRepository, TelegramUpdateIngestor, record(), _message(), test_authorized_media_message_is_downloaded_to_private_storage(), download_to_memory(), test_bot_command_detection_does_not_archive_commands() (+13 more)

### Community 5 - "packaging.py"
Cohesion: 0.13
Nodes (6): _canonical_json(), ExportPackage, ExportPackageError, _readme(), _sha256(), _zip_info()

### Community 6 - "load_config"
Cohesion: 0.04
Nodes (76): load_config(), _mcp_config_file(), _storage_config_file(), test_application_storage_media_and_staging_roots_must_not_overlap(), test_application_storage_media_config_rejects_invalid_values(), test_application_storage_path_can_be_configured(), test_application_storage_path_defaults_to_application_database(), test_application_storage_path_rejects_blank_value() (+68 more)

### Community 7 - "test_telegram_source_commands.py"
Cohesion: 0.30
Nodes (23): SourceManager, _callback(), _handler(), _source(), test_bot_access_loss_does_not_incorrectly_freeze_current_manager(), test_bot_api_verification_error_fails_closed_without_raw_error(), test_claim_source_cannot_replace_a_current_admin(), test_claim_source_transfers_only_after_old_manager_is_no_longer_admin() (+15 more)

### Community 8 - "test_telegram_bot.py"
Cohesion: 0.07
Nodes (43): _make_command_service(), _make_update(), test_cancel_export_only_targets_callers_active_job(), test_cleanup_rate_limited(), test_export_command_queues_for_requesting_user(), test_export_recovery_never_resends_unknown_delivery(), test_export_recovery_reconciles_only_matching_bot_document(), test_export_recovery_rejects_bot_document_for_another_export() (+35 more)

### Community 9 - "with"
Cohesion: 0.06
Nodes (41): name, needs, runs-on, steps, jobs, build, lint, security (+33 more)

### Community 10 - "SourceManagementRepository"
Cohesion: 0.07
Nodes (33): _access(), AccessMethod, AccessState, ArchiveRepository, ArchiveSource, ArchiveSubscription, ArchiveUser, _authorization() (+25 more)

### Community 11 - "load_class"
Cohesion: 0.24
Nodes (9): load_class(), test_load_class_function_not_class(), test_load_class_missing_attribute(), test_load_class_missing_module(), test_load_class_no_dot_raises(), test_load_class_non_class_attribute(), test_load_class_returns_type(), test_load_class_stdlib_class() (+1 more)

### Community 12 - "test_telegram.py"
Cohesion: 0.10
Nodes (38): make_source(), test_connect_dialog_cache_failure(), test_connect_missing_session(), test_connect_success(), test_connect_unauthorized(), test_disconnect(), test_fetch_channel_messages_error(), test_fetch_channel_messages_private_entity() (+30 more)

### Community 14 - "test_mcp_server.py"
Cohesion: 0.09
Nodes (17): message_source(), server(), test_get_channel_messages_defaults(), test_get_channel_messages_renders_messages(), test_get_channel_messages_reports_empty_result(), test_get_channel_messages_surfaces_unknown_channel(), test_get_digest_defaults_to_24_hours(), test_get_digest_rejects_out_of_range_hours() (+9 more)

### Community 15 - "test_summarizer.py"
Cohesion: 0.08
Nodes (14): _make_messages(), test_format_messages_for_prompt(), test_format_messages_includes_link(), test_format_messages_prompt_always_includes_at_least_one(), test_format_messages_prompt_no_truncation_within_budget(), test_format_messages_prompt_truncation_keeps_recent(), test_format_messages_prompt_warns_on_truncation(), test_format_messages_truncate_long() (+6 more)

### Community 16 - "CommandService"
Cohesion: 0.07
Nodes (32): english_config(), _make_command_service(), test_cleanup_failure(), test_cleanup_rate_limited(), test_cleanup_success(), test_digest_exception(), test_digest_failure(), test_digest_rate_limited() (+24 more)

### Community 17 - "CollectingPhaseHandler"
Cohesion: 0.13
Nodes (25): calculate_retention_start_at(), CollectingPhaseHandler, _add_exportable_source(), _create_claimed_collecting_job(), test_calculate_retention_boundary_rejects_invalid_policy(), test_calculate_retention_boundary_uses_utc_and_configured_days(), test_collecting_builds_separate_media_zip_with_verified_binary(), test_collecting_cancellation_removes_unpublished_generation() (+17 more)

### Community 18 - "with"
Cohesion: 0.07
Nodes (29): name, permissions, runs-on, steps, env, IMAGE_NAME, REGISTRY, jobs (+21 more)

### Community 19 - "unit"
Cohesion: 0.14
Nodes (11): AnthropicProvider, test_anthropic_provider_accepts_reasoning_effort_param(), test_anthropic_provider_chat_completion(), test_anthropic_provider_empty_content_array_raises(), test_anthropic_provider_error(), test_anthropic_provider_error_body_truncated(), test_anthropic_provider_logs_response_metadata(), test_anthropic_provider_max_tokens_empty_content_raises_with_guidance() (+3 more)

### Community 20 - "ExportJob"
Cohesion: 0.06
Nodes (47): Step 3a — export-job repository and atomic state transitions, Step 3c — worker claims and lease-generation fencing, Verified execution path, PrimaryDeliveryError, PrimaryDeliveryUnknown, _retry_after_seconds(), ActiveExportExistsError, ExportJob (+39 more)

### Community 21 - "test_application_storage.py"
Cohesion: 0.24
Nodes (14): _connected(), test_applied_migration_checksum_drift_is_rejected(), test_delivery_fencing_migration_upgrades_version_two_database(), test_digest_schedule_migration_upgrades_existing_version_eight_database(), test_failed_migration_rolls_back_schema_and_version_record(), test_fair_claim_migration_upgrades_existing_version_one_database(), test_foreign_key_constraints_reject_orphaned_delivery_attempts(), test_foreign_keys_are_enabled_on_every_database_connection() (+6 more)

### Community 22 - "ExportCleanupExecutor"
Cohesion: 0.07
Nodes (12): Step 3b implementation update — delivery attempts and cleanup tasks, _DeletionNotConfirmed, ExportCleanupExecutor, _is_already_deleted(), _retry_after_seconds(), TelegramMessageDeletionBot, _utc_now(), _cleanup_from_row() (+4 more)

### Community 23 - "AsyncContextManager"
Cohesion: 0.11
Nodes (13): OllamaProvider, _redact_url(), AsyncContextManager, test_ollama_provider_accepts_reasoning_effort_param(), test_ollama_provider_chat_completion(), test_ollama_provider_debug_logging(), test_ollama_provider_empty_content_raises(), test_ollama_provider_error() (+5 more)

### Community 24 - "snapshot.py"
Cohesion: 0.05
Nodes (35): Step 4b-3 — authorization-aware retained-message snapshot, _build_documents(), CollectingLeaseLostError, _media_omission_reason(), MissingRetentionBoundaryError, _ordered_messages(), _utc(), _validate_documents() (+27 more)

### Community 25 - "DefaultComposer"
Cohesion: 0.27
Nodes (14): DefaultComposer, _channel(), _group(), test_base_only_no_group_no_channel_extra(), test_base_plus_channel_extra(), test_base_plus_group_extra(), test_base_plus_group_plus_channel_ordering(), test_default_composer_is_prompt_composer() (+6 more)

### Community 26 - "._build_extractor_prompt"
Cohesion: 0.12
Nodes (3): TestPromptInjectionMitigation, TestStripChannelHeader, TestStripSectionTwo

### Community 27 - "ChannelConfig"
Cohesion: 0.18
Nodes (11): Export schema v1 message/source/media defaults — working recommendations, Context (from discovery), Task 4: FilterConfig parsing, Archive purpose, Export schema v1 message, source, media, and portability defaults — working recommendations, Media filenames and metadata, Message records, Preferences and configuration (+3 more)

### Community 28 - "ExportRepository"
Cohesion: 0.05
Nodes (15): Design gates resolved in this implementation slice, Next steps (current checkpoint — 2026-12-02), QueuedToCollectingHandler, PrimaryDocumentDeliveryHandler, TelegramDocumentBot, _utc_now(), ExportRepository, ExportPackageBuilder (+7 more)

### Community 29 - "MessageSource"
Cohesion: 0.04
Nodes (22): Architecture guardrails, Current implementation status, Architectural decisions to preserve, Current refactor status (2026-10-30), Chatbrief-specific guardrails, Current architecture, Package/platform refactor status, Current lifecycle and boundaries (+14 more)

### Community 31 - "test_application_snapshot.py"
Cohesion: 0.19
Nodes (24): add_source(), test_another_users_telethon_access_never_counts_as_requester_access(), test_bot_api_access_updated_after_cutoff_is_not_accepted(), test_bot_api_verification_after_cutoff_is_not_accepted(), test_coverage_gaps_are_reported_and_telethon_coverage_is_not_counted(), test_coverage_interval_extending_past_window_covers_retained_window(), test_coverage_intervals_outside_retention_window_are_ignored(), test_coverage_recorded_after_cutoff_cannot_prove_snapshot_completeness() (+16 more)

### Community 32 - "telebrief"
Cohesion: 0.10
Nodes (20): build, container_name, env_file, environment, healthcheck, image, logging, restart (+12 more)

### Community 33 - "_quality_gate_filter"
Cohesion: 0.10
Nodes (6): _dedup_extracted(), ExtractedBullet, _qg_has_concrete_entity(), _quality_gate_filter(), TestDedupExtracted, TestQualityGateFilter

### Community 35 - ".api_bot"
Cohesion: 0.08
Nodes (7): 2026-12-02 — production export runtime integration, test_api_bot_exposes_application_bot(), test_api_bot_requires_initialized_application(), test_poll_retry_delay_respects_telegram_retry_after(), test_run_without_application(), test_setup_application(), test_setup_bot_menu_without_application()

### Community 36 - "StorageBackend"
Cohesion: 0.13
Nodes (12): Phase 1 export persistence migration proposal — approved for implementation, ADR 0001: Extensibility Architecture — Filters, Prompts, Storage Read API, Plugin Loader, Alternatives Rejected, Consequences, Context, Decision, Migration, Negative / Risks (+4 more)

### Community 37 - "attributes"
Cohesion: 0.12
Nodes (16): description, label, options, placeholder, render, value, body, attributes (+8 more)

### Community 38 - "test_digest.py"
Cohesion: 0.10
Nodes (40): Task 5: Filter chain wiring in core, FilterSpec, _apply_filters(), collect_messages(), _save_to_storage(), _configure_channel_builder(), _configure_group_builder(), _make_sender() (+32 more)

### Community 40 - "feature_request.yml"
Cohesion: 0.12
Nodes (15): description, label, options, placeholder, body, attributes, id, type (+7 more)

### Community 41 - "CollectingPhaseHandler"
Cohesion: 0.14
Nodes (8): _aware_utc(), DigestSchedule, DigestScheduleRepository, DueDigestSchedule, _next_occurrence(), _schedule_from_row(), _utc_now(), _validate_local_time()

### Community 42 - "validation.py"
Cohesion: 0.07
Nodes (20): ApplicationStorageConfig, McpConfig, Platform, PromptsConfig, parse_application_storage_config(), parse_channel_entry(), parse_channels(), parse_digest_settings() (+12 more)

### Community 43 - "archive_content.py"
Cohesion: 0.11
Nodes (14): Implementation update — central Bot API update ingestion (2026-12-02), ArchiveContentRepository, ArchiveMessage, CollectionCoverage, CollectionMethod, _coverage(), _interval(), _message() (+6 more)

### Community 44 - "Application-state database and export persistence foundation"
Cohesion: 0.13
Nodes (14): Application-state database and export persistence foundation, Implemented handler contract, Regression tests and validation, Remaining gates, Scope, Step 2 — local verification, Step 3d — fair per-user claim scheduling, Step 3e — delivery-attempt lease fencing (+6 more)

### Community 45 - "ExportWorker"
Cohesion: 0.08
Nodes (19): ExportWorker, _create_jobs(), test_shutdown_cancels_handler_after_grace_and_releases_lease(), test_stop_during_claim_releases_lease_without_dispatching_handler(), test_stop_waits_for_active_handlers_to_finish(), handler(), test_worker_cancels_handler_when_lease_is_lost(), test_worker_dispatches_claimed_phase_and_releases_lease() (+11 more)

### Community 46 - "summarizer.py"
Cohesion: 0.09
Nodes (14): Phase 3 — Prompt Composer + Group Binding, Task 6: Extract base prompt template, Task 7: PromptComposer Protocol + DefaultComposer, Task 9: Wire composer into Summarizer, DigestGroupConfig, PromptComposer, __getattr__(), _load_base_template() (+6 more)

### Community 47 - "CommandStatus"
Cohesion: 0.08
Nodes (11): CommandResult, CommandStatus, CommandServiceProtocol, test_handle_cleanup_failure(), test_handle_cleanup_messages_use_output_language(), test_handle_cleanup_rate_limited(), test_handle_cleanup_unauthorized(), test_handle_digest_error_message_uses_output_language() (+3 more)

### Community 48 - "exports.py"
Cohesion: 0.06
Nodes (8): ExportMediaOutcome, _normalize_update_timestamps(), _normalize_updates(), _validate_update_identifiers(), MediaRetentionExecutor, MediaStorageError, PrivateMediaStorage, _restrict_database_permissions()

### Community 49 - "Implementation sequence"
Cohesion: 0.18
Nodes (11): Configuration and identity constraints, Current persistence behavior, Implementation sequence, Migration proposal — design direction, not an approved schema, Phase 1 findings — verified 2026-10-31, Phase 1 verification scope, Phase 2 — Establish a normalized ingestion boundary, Phase 3 — Add central Bot API ingestion (+3 more)

### Community 50 - "test_ai_providers.py"
Cohesion: 0.08
Nodes (14): create_provider(), test_create_provider_anthropic(), test_create_provider_anthropic_missing_key(), test_create_provider_case_insensitive(), test_create_provider_ollama(), test_create_provider_openai(), test_create_provider_openai_missing_key(), test_create_provider_unknown() (+6 more)

### Community 51 - "unit"
Cohesion: 0.11
Nodes (10): test_orphaned_summary_delete_failure(), test_orphaned_summary_deleted_when_all_channels_fail(), test_send_channel_messages_with_tracking(), test_send_channel_messages_with_tracking_default_user_id(), test_send_channel_messages_with_tracking_no_summary(), test_send_channel_messages_with_tracking_unauthorized(), test_send_summary_message_error(), test_send_summary_message_markdown_fallback() (+2 more)

### Community 52 - "test_application_cleanup.py"
Cohesion: 0.07
Nodes (42): _executor(), FakeDeleteBot, test_bad_request_other_than_already_deleted_is_abandoned(), test_concurrent_run_once_calls_do_not_duplicate_cleanup(), test_expired_telegram_deletion_deadline_abandons_without_api_call(), test_false_delete_result_is_abandoned(), test_forbidden_delete_is_abandoned(), test_rate_limit_is_durably_retried_without_sleeping() (+34 more)

### Community 54 - "Config"
Cohesion: 0.07
Nodes (9): Config, build_digest_parts(), join_parts(), _order_groups(), write_last_digest(), build_digest(), generate_and_send_digest(), get_month_names() (+1 more)

### Community 55 - "test_filters.py"
Cohesion: 0.25
Nodes (20): RegexFilter, _channel(), _make_message(), test_keyword_empty_input(), test_keyword_exclude_removes_message(), test_keyword_include_and_exclude(), test_keyword_include_case_insensitive(), test_keyword_include_match() (+12 more)

### Community 56 - "DigestGrouper"
Cohesion: 0.12
Nodes (4): DigestGrouper, _run(), TestExtractAllBullets, TestExtractBulletsFromChannel

### Community 57 - "Contributing to Telebrief"
Cohesion: 0.20
Nodes (10): Code of Conduct, Code Style, Commit Messages, Contributing to Telebrief, Development Setup, Pull Request Process, Questions, Reporting Bugs (+2 more)

### Community 58 - "TelegramMessageSender"
Cohesion: 0.11
Nodes (7): TelegramMessageSender, test_send_channel_messages_default_user_id(), test_send_channel_messages_long_message(), test_send_channel_messages_success(), test_send_channel_messages_unauthorized(), test_send_channel_messages_with_failure(), test_send_message_with_tracking_markdown_fallback()

### Community 59 - "KeywordFilter"
Cohesion: 0.14
Nodes (11): 🔌 Extensibility, Filters, Group binding, Prompts, Storage queries, KeywordFilter, MessageFilter, MinLengthFilter (+3 more)

### Community 60 - "hooks"
Cohesion: 0.18
Nodes (10): exclude, additional_dependencies, args, exclude, files, id, repos, hooks (+2 more)

### Community 62 - "test_application_delivery.py"
Cohesion: 0.21
Nodes (23): _leased_packaging_job(), _packaging_job(), test_attempt_cannot_be_finished_twice_or_with_started_outcome(), test_cleanup_due_list_includes_tasks_past_deadline_before_retry_time(), test_cleanup_task_retry_and_terminal_update_are_compare_and_set(), test_cleanup_task_survives_job_deletion_and_can_be_completed(), test_cleanup_tasks_are_created_only_for_owned_jobs(), test_cleanup_tasks_cover_telegram_and_staging_resources() (+15 more)

### Community 63 - ".summarize_all"
Cohesion: 0.14
Nodes (4): test_summarize_all_empty(), test_summarize_all_partial_failure(), test_summarize_all_success(), test_summarizer_custom_output_language()

### Community 66 - "ADR 0002: Stored Message History Is Not Proof of Collection Completeness"
Cohesion: 0.40
Nodes (4): ADR 0002: Stored Message History Is Not Proof of Collection Completeness, Consequences, Context, Decision

### Community 67 - "Summarizer"
Cohesion: 0.12
Nodes (7): Summarizer, test_enforce_length_limit_minor_overage_truncates_at_sentence_boundary(), test_enforce_length_limit_retry_failure_keeps_original_summary(), test_enforce_length_limit_retry_returns_short_summary(), test_truncate_at_sentence_boundary_hard_truncates_without_punctuation(), test_truncate_at_sentence_boundary_returns_short_text(), test_truncate_at_sentence_boundary_uses_last_sentence()

### Community 68 - "._summarize_channel"
Cohesion: 0.06
Nodes (25): test_channel_with_group_uses_base_group_and_channel_prompt_extra(), test_channel_without_group_uses_base_and_channel_prompt_extra(), test_default_template_path_points_to_existing_file(), test_language_instruction_only_in_system_prompt(), test_summarize_channel_applies_prompt_extra(), test_summarize_channel_detects_output_over_3500_chars(), test_summarize_channel_double_budget_exhaustion_propagates(), test_summarize_channel_error() (+17 more)

### Community 69 - "📊 Example Output"
Cohesion: 0.50
Nodes (4): Channel mode (`digest_mode: "channel"` — default), `dedup_topics` — cross-channel deduplication, 📊 Example Output, Topic mode (`digest_mode: "digest"`)

### Community 70 - "README.md"
Cohesion: 0.12
Nodes (12): Chatbrief — new chat starter, AI-assisted development workflow, 🤖 Bot Commands, 🤝 Contributing, 🙏 Credits, 🛠️ Development & Testing, 🐳 Docker Deployment, ❓ FAQ (+4 more)

### Community 71 - "Personal data export — detailed approved design"
Cohesion: 0.08
Nodes (24): Archive structure, Automatic Telegram delivery retry limits, Cancellation and cleanup, Configurable worker concurrency, Database-backed worker claims and leases, Explicit recovery from ambiguous delivery, Export behavior on account deletion, Export invalidation when included source data is removed — approved (Option A) (+16 more)

### Community 73 - "test_ui_strings.py"
Cohesion: 0.15
Nodes (8): test_all_required_keys_present_for_each_language(), test_digest_group_keys_english_values(), test_digest_group_keys_present_for_each_language(), test_get_ui_strings_english(), test_get_ui_strings_returns_dict(), test_get_ui_strings_russian(), test_get_ui_strings_unknown_language_falls_back_to_english(), test_no_empty_strings_for_any_language()

### Community 74 - "contact_links"
Cohesion: 0.33
Nodes (5): blank_issues_enabled, contact_links, about, name, url

### Community 75 - "ApplicationDatabase"
Cohesion: 0.06
Nodes (11): ApplicationDatabase, Migration, TelegramUpdateCheckpointRepository, export_repositories(), schedule_context(), export_repository(), snapshot_context(), source_management() (+3 more)

### Community 77 - "asyncio"
Cohesion: 0.12
Nodes (12): OpenAIProvider, test_openai_provider_chat_completion(), test_openai_provider_empty_string_content_raises(), test_openai_provider_falls_back_to_max_tokens_without_reasoning_effort(), test_openai_provider_falls_back_when_reasoning_effort_rejected(), test_openai_provider_length_empty_content_raises_with_guidance(), test_openai_provider_length_with_content_returns_truncated(), test_openai_provider_logs_response_metadata() (+4 more)

### Community 78 - "test_application_delivery_handler.py"
Cohesion: 0.27
Nodes (10): FakeBot, _handler(), test_ambiguous_media_delivery_does_not_resend_or_block_primary_export(), test_cancelled_send_is_recorded_unknown_and_staging_is_discarded(), test_interrupted_started_attempt_is_recovered_as_unknown(), test_media_companion_is_sent_after_primary_and_has_separate_expiry(), test_network_error_is_ambiguous_and_never_automatically_resent(), test_retry_after_is_recorded_and_respected_before_retry() (+2 more)

### Community 79 - "Decisions"
Cohesion: 0.12
Nodes (16): 0.1 Optional Telethon account-linking constraints, 0. Chatbrief user identity and registration, 10.1 Message edits, deletions, and overlapping backfill, 10. Telethon scope: explicit historical backfill only, 11. Central bot access loss and restoration, 1. Retain the current libraries and implementation, 2. Separate ingestion from digest generation, 3. Central Bot API is the default (+8 more)

### Community 80 - "Chatbrief-side image limits before provider upload — approved"
Cohesion: 0.12
Nodes (16): Account-deletion confirmation flow — approved, Chatbrief-side image limits before provider upload — approved, Image selection when the per-digest limit is reached — approved, Include retained media in personal exports — approved (Option B), Initial Chatbrief-side image-limit defaults — approved, Initial image formats for AI analysis — approved, Media access authorization at every operation — approved, Media deletion failure and recovery — approved (+8 more)

### Community 81 - "Delivery status and diagnostics command — approved"
Cohesion: 0.13
Nodes (15): AI image-analysis failures and omissions — approved, Delivery status and diagnostics command — approved, Duplicate JSON object keys — approved (Option A), Explicit null values in versioned export documents — approved (Option A), JSON document root shape — approved (Option A), JSON object member-name case sensitivity — approved (Option A), JSON object member-name Unicode handling — approved (Option A), JSON object member-name whitespace handling — approved default (Option A) (+7 more)

### Community 82 - "test_telegram_sender.py"
Cohesion: 0.09
Nodes (15): test_cleanup_old_digests_default_user_id(), test_cleanup_old_digests_no_messages(), test_cleanup_old_digests_unauthorized(), test_send_digest_default_user_id(), test_send_digest_error(), test_send_digest_markdown_fallback(), test_send_digest_success(), test_send_digest_unauthorized() (+7 more)

### Community 83 - "Telegram Hybrid Ingestion and Multi-User Support"
Cohesion: 0.12
Nodes (16): Acceptance criteria, Documentation and decision tracking, Export report and media manifest validation details — recommended defaults, Goal, Implementation update — shared archive schema foundation (2026-11-02), Implementation update — source registration and administrator verification (2026-12-02), Important constraints and risks, Manual pending-digest recovery command — approved (+8 more)

### Community 84 - "test_formatter.py"
Cohesion: 0.16
Nodes (5): english_config(), test_format_group_message_empty_points(), test_format_group_message_no_source(), test_format_group_message_no_truncation(), test_format_group_message_output()

### Community 85 - "test_grouper.py"
Cohesion: 0.16
Nodes (5): config_with_groups(), config_with_other_group(), grouper(), grouper_english(), TestGrouperTemperatureOverride

### Community 86 - "Current status — 2026-11-02 (authoritative update)"
Cohesion: 0.02
Nodes (81): Account-deletion confirmation flow — approved, AI image-analysis failure behavior — approved, Application-state database validation — developer-reported results, Daylight-saving schedule behavior — approved, Delivery recovery and diagnostics decisions — consolidated handover, Deterministic image selection at the per-digest limit — approved, Digest behavior and scheduling requirements, Digest processing modes clarified and approved (+73 more)

### Community 87 - "Latest verified implementation — multi-user scheduled archive exports (2026-12-02)"
Cohesion: 0.50
Nodes (4): Latest implementation — interactive schedule settings wizard (2026-12-02), Latest implementation — source-management command wizards (2026-12-02), Latest verified implementation — multi-user scheduled archive exports (2026-12-02), Telegram schedule settings wizard (2026-12-02)

### Community 88 - "Chatbrief — AI-assisted development workflow"
Cohesion: 0.12
Nodes (16): Bug fixing, Chat workflow conventions, Chatbrief — AI-assisted development workflow, Complete the graph artifacts, Feature work — required developer workflow, Goals, Handover contract, How AI assistants should use GitHub (+8 more)

### Community 89 - "GroupedPoint"
Cohesion: 0.14
Nodes (3): GroupedPoint, _normalize_point(), TestFallbackGroup

### Community 91 - "unittest_mock"
Cohesion: 0.36
Nodes (4): test_create_bot_injects_command_service_and_sets_up_application(), test_create_bot_rejects_unimplemented_bale(), test_create_services_rejects_unimplemented_bale(), test_create_services_uses_telegram_adapters()

### Community 92 - "MigrationError"
Cohesion: 0.17
Nodes (6): Step 1 — database foundation, Step 2 — application lifecycle integration, Application-state database foundation — implementation status, MigrationError, _validate_applied_history(), initialize()

### Community 93 - "Phase 1 export persistence migration proposal — approved for implementation"
Cohesion: 0.18
Nodes (11): Constraints and indexes, Existing constraints, Explicitly out of scope for this migration, `export_cleanup_tasks`, `export_delivery_attempts`, `export_jobs`, Legacy data and compatibility, Migration order and acceptance checks (+3 more)

### Community 94 - "Contributor Covenant Code of Conduct"
Cohesion: 0.17
Nodes (12): 1. Correction, 2. Warning, 3. Temporary Ban, 4. Permanent Ban, Attribution, Contributor Covenant Code of Conduct, Enforcement, Enforcement Guidelines (+4 more)

### Community 96 - "_build_grouped_parts"
Cohesion: 0.22
Nodes (6): _build_channel_parts(), _build_grouped_parts(), _filter_valid_summaries(), _format_group_messages(), _get_channel_urls(), _summarize_channels()

### Community 97 - "Chatbrief — AI development guide"
Cohesion: 0.15
Nodes (13): Chat workflow conventions, Chatbrief — AI development guide, End-of-session handover, Git and change safety, Graph-assisted development (Graphify), Graphify artifact completion and hook verification, Latest implementation update — 2026-12-02: per-user archive schedules, Project facts and stack (+5 more)

### Community 99 - "Extensibility Architecture: Filters, Prompts, Storage Read API, Plugin Loader"
Cohesion: 0.08
Nodes (23): Config schema additions (all optional), Development Approach, Extensibility Architecture: Filters, Prompts, Storage Read API, Plugin Loader, Filter chain insertion point, Implementation Steps, Overview, Phase 1 — Skeleton + ADR + Plugin Loader, Phase 2 — Filter Protocol + Chain (+15 more)

### Community 100 - "Chatbrief — persistent project context"
Cohesion: 0.08
Nodes (25): 2026-12-02 — durable export cleanup executor, 2026-12-02 — primary Telegram delivery handler, Approved target direction: hybrid Telegram ingestion, Chatbrief — persistent project context, Current checkpoint — 2026-12-02, Development workflow contract, Export JSON document shapes — working defaults, Export preference/source field allowlist — working defaults (+17 more)

### Community 101 - "unit"
Cohesion: 0.19
Nodes (5): test_formatter_initialization(), test_formatter_without_emojis(), test_pick_emoji_crypto(), test_pick_emoji_default(), test_pick_emoji_tech()

### Community 102 - "Export schema: shared metadata, references, timestamps, and ordering — recommended defaults"
Cohesion: 0.40
Nodes (5): Deterministic ordering, Export schema: shared metadata, references, timestamps, and ordering — recommended defaults, Export-scoped relationship references, Shared document metadata, Timestamp representation

### Community 103 - "Graphify — local CLI and Git-shared code graph"
Cohesion: 0.25
Nodes (8): Build the initial graph, Git automation, Graphify — local CLI and Git-shared code graph, Install the standalone CLI, Query the local graph, Recommended source-to-GitHub cycle, Update and synchronize, What is shared through Git

### Community 105 - "If the hook produced a new graph diff, review and commit it."
Cohesion: 0.40
Nodes (5): Complete the report and visualization, How ChatGPT uses the graph from GitHub, If the hook produced a new graph diff, review and commit it., Official references, pj graph command reference

### Community 106 - "Chatbrief implementation checklist"
Cohesion: 0.09
Nodes (22): Application-state database foundation — steps 1–2, Chatbrief implementation checklist, Completion and handover, Export persistence — Step 3a: job repository and atomic transitions, Export persistence — Step 3b: delivery attempts and cleanup tasks, Export persistence — Step 3c: worker claims and lease fencing, Export persistence — Step 3d: fair per-user claim scheduling, Export persistence — Step 3e: delivery-attempt lease fencing (+14 more)

### Community 107 - "Export report v1 semantics and media-only message handling — recommended defaults"
Cohesion: 0.40
Nodes (5): Export report v1 semantics and media-only message handling — recommended defaults, Message record v1 content rules, Omission records and result, Report counts, Warnings

### Community 108 - "TelegramMessageSource"
Cohesion: 0.08
Nodes (10): main(), TelegramMessageSource, async_messages(), message_source(), test_fetch_channel_messages_empty_without_media(), test_fetch_channel_messages_media_only(), test_fetch_channel_messages_sorts_messages(), test_fetch_channel_messages_stops_at_lookback() (+2 more)

### Community 109 - "Pull Request"
Cohesion: 0.40
Nodes (4): Checklist, Pull Request, What, Why

### Community 110 - "Security Policy"
Cohesion: 0.40
Nodes (4): Reporting a Vulnerability, Scope Notes, Security Policy, Supported Versions

### Community 114 - "test_application_source_management.py"
Cohesion: 0.13
Nodes (20): test_frozen_manager_can_be_claimed_without_revoking_shares(), test_frozen_manager_cannot_change_private_sharing(), test_frozen_private_source_blocks_new_subscriptions(), test_manager_freeze_is_compare_and_set(), test_private_registration_assigns_manager_grant_and_subscription(), test_private_source_cannot_be_claimed_while_current_manager_active(), test_private_subscription_requires_explicit_grant(), test_public_registration_is_idempotent_and_subscribes_user() (+12 more)

### Community 117 - "🗄️ Persistent Storage"
Cohesion: 0.50
Nodes (4): 🗄️ Persistent Storage, PostgreSQL (optional backend), Schema, SQLite (default backend)

### Community 122 - ".format_group_summary_message"
Cohesion: 0.17
Nodes (4): test_format_group_summary_message(), test_format_group_summary_message_russian(), test_pick_group_emoji_default(), test_pick_group_emoji_known_groups()

### Community 123 - "datetime"
Cohesion: 0.18
Nodes (7): Testing conventions, Task 8: Group binding in config, mock_env_vars(), mock_logger(), sample_config(), sample_messages(), temp_config_file()

### Community 125 - "collector.py"
Cohesion: 0.10
Nodes (11): Tools, read_last_digest(), collect_channel_messages(), _resolve_channel(), validate_hours(), build_server(), get_channel_messages(), get_digest() (+3 more)

### Community 126 - "DigestFormatter"
Cohesion: 0.15
Nodes (8): DigestFormatter, main(), test_create_digest(), test_create_header(), test_create_header_russian_month_name(), test_create_header_uses_output_language(), test_formatter_without_stats(), test_overview_section_label_uses_output_language()

### Community 127 - "._format_date"
Cohesion: 0.18
Nodes (3): test_format_date_english_month_names(), test_format_date_russian_month_names(), test_format_summary_message_uses_output_language()

### Community 128 - "test_application_archive_content.py"
Cohesion: 0.36
Nodes (6): test_coverage_cannot_be_recorded_before_its_interval_is_complete(), test_coverage_merges_only_overlapping_or_adjacent_intervals(), test_coverage_rejects_reversed_or_timezone_naive_intervals(), test_deletion_is_reliable_and_later_edit_does_not_resurrect_message(), test_media_metadata_must_match_has_media(), test_message_upsert_deduplicates_by_source_and_platform_identity()

### Community 129 - ".format_channel_message"
Cohesion: 0.25
Nodes (3): test_format_channel_message_includes_channel_link(), test_format_channel_message_stats_uses_output_language(), test_truncation_message_uses_output_language()

### Community 130 - "Export JSON root shape — approved (Option A)"
Cohesion: 0.29
Nodes (7): Duplicate JSON object keys — approved (Option A), Export JSON root shape — approved (Option A), JSON object member-name case sensitivity — approved (Option A), JSON object member-name Unicode handling — approved (Option A), JSON object member-name whitespace handling — approved default (Option A), Missing `schema_version` — approved (Option A), `schema_version` value validation — approved (Option A)

### Community 134 - "Digest scheduling, incremental windows, and one-time requests"
Cohesion: 0.50
Nodes (4): Digest scheduling, incremental windows, and one-time requests, One-time digest requests, Raw collection mode (no AI summarization), Scheduled digest configuration

### Community 135 - "🔗 MCP Server"
Cohesion: 0.50
Nodes (4): Enabling it, 🔗 MCP Server, Reading a single channel, Security

### Community 136 - "⚙️ Per-Channel Configuration"
Cohesion: 0.67
Nodes (3): `lookback_hours` — per-channel lookback window, ⚙️ Per-Channel Configuration, `prompt_extra` — per-channel AI instructions

### Community 137 - "Export schema: top-level document and section shapes — recommended defaults"
Cohesion: 0.40
Nodes (5): Cross-document validation and empty-section behavior, `export.json`, `export-report.json`, Export schema: top-level document and section shapes — recommended defaults, `media-manifest.json`

### Community 146 - "test_utils.py"
Cohesion: 0.10
Nodes (13): split_message(), test_clear_digest_message_ids_no_file(), test_get_digest_message_ids_invalid_json(), test_get_digest_message_ids_no_file(), test_get_lookback_time(), test_save_and_get_digest_message_ids(), test_save_digest_message_ids_multiple_users(), test_setup_logging_debug_level() (+5 more)

## Knowledge Gaps
- **1 isolated node(s):** `chatbrief`
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 1475 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **31 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Config` connect `Config` to `SQLiteBackend`, `TelegramBot`, `telegram_sender.py`, `load_config`, `.__init__`, `ChannelConfig`, `MessageSource`, `test_digest.py`, `validation.py`, `summarizer.py`, `exports.py`, `Implementation sequence`, `DigestGrouper`, `TelegramMessageSender`, `Summarizer`, `ApplicationDatabase`, `_build_grouped_parts`, `TelegramMessageSource`, `datetime`, `collector.py`, `DigestFormatter`?**
  _High betweenness centrality (0.083) - this node is a cross-community bridge._
- **Are the 68 inferred relationships involving `TelegramBot` (e.g. with `Current implementation status` and `Current refactor status (2026-10-30)`) actually correct?**
  _`TelegramBot` has 68 INFERRED edges - model-reasoned connections that need verification._
- **What connects `chatbrief` to the rest of the system?**
  _1 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `SQLiteBackend` be split into smaller, more focused modules?**
  _Cohesion score 0.08481012658227848 - nodes in this community are weakly interconnected._
- **Why does `TelegramBot` connect `TelegramBot` to `current.md`, `.api_bot`, `TelegramUpdateIngestor`, `test_telegram_source_commands.py`, `test_telegram_bot.py`, `ApplicationDatabase`, `.handle_digest_schedule_callback`, `CommandStatus`, `exports.py`, `Config`, `test_poll_once_ingests_processes_and_checkpoints_in_order`, `MessageSource`?**
  _High betweenness centrality (0.067) - this node is a cross-community bridge._
- **Are the 82 inferred relationships involving `load_config()` (e.g. with `main()` and `.initialize()`) actually correct?**
  _`load_config()` has 82 INFERRED edges - model-reasoned connections that need verification._
- **Should `TelegramBot` be split into smaller, more focused modules?**
  _Cohesion score 0.09433962264150944 - nodes in this community are weakly interconnected._