"""Tests for per-user subject groups and durable batch windows."""

from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

from chatbrief.application_storage import (
    ApplicationDatabase,
    ArchiveContentRepository,
    ArchiveRepository,
    AuthorizationState,
    SourceType,
    SourceVisibility,
    SubjectDigestRepository,
    SubscriptionState,
)


@pytest_asyncio.fixture
async def subject_context(tmp_path):
    database = ApplicationDatabase(str(tmp_path / "application.db"))
    await database.initialize()
    archive = ArchiveRepository(database)
    await archive.ensure_user(501)
    source = await archive.upsert_source(
        "-100501", "Example technology", SourceType.CHANNEL, SourceVisibility.PUBLIC
    )
    await archive.upsert_subscription(501, source.id, SubscriptionState.ACTIVE)
    return database, archive, source, SubjectDigestRepository(database)


@pytest.mark.asyncio
async def test_group_modes_sources_and_schedule_are_persisted(subject_context):
    _database, _archive, source, repository = subject_context
    group = await repository.create_group(501, "Technology", "regular")
    assert group.delivery_mode == "regular"
    await repository.add_source(501, group.id, source.id)
    await repository.add_source(501, group.id, source.id)  # idempotent
    await repository.configure_schedule(
        501,
        group.id,
        360,
        starts_at=datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc),
    )
    updated = await repository.set_delivery_mode(501, group.id, "ai")
    assert updated.delivery_mode == "ai"
    assert await repository.list_groups(501) == (updated,)


@pytest.mark.asyncio
async def test_due_schedule_claims_one_immutable_window_and_advances(subject_context):
    _database, _archive, _source, repository = subject_context
    group = await repository.create_group(501, "Jobs", "regular")
    await repository.configure_schedule(
        501,
        group.id,
        60,
        starts_at=datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc),
    )
    first = await repository.claim_due(
        worker_id="test-worker", now=datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc)
    )
    second = await repository.claim_due(
        worker_id="test-worker", now=datetime(2026, 12, 2, 9, 1, tzinfo=timezone.utc)
    )
    assert len(first) == 1
    assert second == ()
    assert first[0].run.window_start_at == "2026-12-02T08:00:00+00:00"
    assert first[0].run.window_end_at == "2026-12-02T09:00:00+00:00"
    assert first[0].run.state == "claimed"


@pytest.mark.asyncio
async def test_regular_or_ai_groups_have_independent_schedules(subject_context):
    _database, _archive, _source, repository = subject_context
    ai = await repository.create_group(501, "Technology", "ai")
    regular = await repository.create_group(501, "Jobs", "regular")
    await repository.configure_schedule(
        501,
        ai.id,
        60,
        starts_at=datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc),
    )
    await repository.configure_schedule(
        501,
        regular.id,
        1440,
        starts_at=datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc),
    )
    due = await repository.claim_due(
        worker_id="test-worker", now=datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc)
    )
    assert [item.group.name for item in due] == ["Technology"]


@pytest.mark.asyncio
async def test_private_source_requires_user_authorization(subject_context):
    _database, archive, _source, repository = subject_context
    private = await archive.upsert_source(
        "-100502", "Private source", SourceType.CHANNEL, SourceVisibility.PRIVATE
    )
    await archive.upsert_subscription(501, private.id, SubscriptionState.ACTIVE)
    group = await repository.create_group(501, "Private")
    with pytest.raises(PermissionError, match="authorized"):
        await repository.add_source(501, group.id, private.id)


@pytest.mark.asyncio
async def test_group_ownership_and_mode_validation(subject_context):
    _database, _archive, source, repository = subject_context
    group = await repository.create_group(501, "My group")
    with pytest.raises(ValueError, match="delivery_mode"):
        await repository.create_group(501, "Invalid", "automatic")
    with pytest.raises(LookupError):
        await repository.add_source(999, group.id, source.id)
    with pytest.raises(ValueError, match="interval_minutes"):
        await repository.configure_schedule(501, group.id, 5)


@pytest.mark.asyncio
async def test_run_finalization_is_terminal_and_cannot_be_repeated(subject_context):
    _database, _archive, _source, repository = subject_context
    group = await repository.create_group(501, "Updates")
    await repository.configure_schedule(
        501,
        group.id,
        30,
        starts_at=datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc),
    )
    due = await repository.claim_due(
        worker_id="test-worker", now=datetime(2026, 12, 2, 8, 30, tzinfo=timezone.utc)
    )
    finished = await repository.finish_run(
        due[0].run.id, "empty", now="2026-12-02T08:31:00Z", worker_id=due[0].lease_owner
    )
    assert finished.state == "empty"
    with pytest.raises(LookupError, match="already finalized"):
        await repository.finish_run(due[0].run.id, "delivered", worker_id=due[0].lease_owner)


@pytest.mark.asyncio
async def test_batch_message_query_uses_fixed_exclusive_inclusive_window(subject_context):
    database, _archive, source, repository = subject_context
    content = ArchiveContentRepository(database)
    group = await repository.create_group(501, "Window", "regular")
    await repository.add_source(501, group.id, source.id)
    await repository.configure_schedule(
        501,
        group.id,
        60,
        starts_at=datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc),
    )
    await content.upsert_message(
        source.id,
        "before",
        "Before",
        collected_at="2026-12-02T08:01:00Z",
        source_timestamp="2026-12-02T07:59:59Z",
    )
    await content.upsert_message(
        source.id,
        "start",
        "At start",
        collected_at="2026-12-02T08:01:00Z",
        source_timestamp="2026-12-02T08:00:00Z",
    )
    await content.upsert_message(
        source.id,
        "inside",
        "Inside",
        collected_at="2026-12-02T08:01:00Z",
        source_timestamp="2026-12-02T08:30:00Z",
    )
    await content.upsert_message(
        source.id,
        "end",
        "At end",
        collected_at="2026-12-02T09:00:00Z",
        source_timestamp="2026-12-02T09:00:00Z",
    )
    due = await repository.claim_due(
        worker_id="test-worker", now=datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc)
    )
    batch = await repository.list_messages(501, group.id, due[0].run.id)
    assert [(name, message.platform_message_id) for name, message in batch] == [
        ("Example technology", "inside"),
        ("Example technology", "end"),
    ]


@pytest.mark.asyncio
async def test_private_source_revocation_is_rechecked_when_batch_is_loaded(subject_context):
    database, archive, _source, repository = subject_context
    private = await archive.upsert_source(
        "-100503", "Private source", SourceType.CHANNEL, SourceVisibility.PRIVATE
    )
    await archive.upsert_subscription(501, private.id, SubscriptionState.ACTIVE)
    await archive.set_authorization(private.id, 501, AuthorizationState.ACTIVE)
    group = await repository.create_group(501, "Authorized")
    await repository.add_source(501, group.id, private.id)
    content = ArchiveContentRepository(database)
    await content.upsert_message(
        private.id,
        "1",
        "Sensitive post",
        collected_at="2026-12-02T08:10:00Z",
        source_timestamp="2026-12-02T08:10:00Z",
    )
    await repository.configure_schedule(
        501,
        group.id,
        60,
        starts_at=datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc),
    )
    due = await repository.claim_due(
        worker_id="test-worker", now=datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc)
    )
    await archive.set_authorization(private.id, 501, AuthorizationState.REVOKED)
    assert await repository.list_messages(501, group.id, due[0].run.id) == ()


class _FakeSummarizer:
    def __init__(self):
        self.calls = []

    async def summarize_all_complete(self, messages_by_channel, *, preserve_source_language=False):
        self.calls.append((messages_by_channel, preserve_source_language))
        return {"channel_summaries": {next(iter(messages_by_channel)): "One combined summary"}}


class _FakeSender:
    def __init__(self, result=True):
        self.result = result
        self.calls = []

    async def send_digest(self, digest, user_id=None):
        self.calls.append((digest, user_id))
        return self.result


async def _seed_due_batch(subject_context, mode="ai"):
    database, _archive, source, repository = subject_context
    content = ArchiveContentRepository(database)
    group = await repository.create_group(501, "Technology", mode)
    await repository.add_source(501, group.id, source.id)
    for number in range(10):
        await content.upsert_message(
            source.id,
            str(number),
            f"Post {number}",
            collected_at="2027-12-02T09:00:00Z",
            sender_label=f"Author {number}",
            source_timestamp=f"2027-12-02T08:{number:02d}:01Z",
            link=f"https://t.me/example/{number}",
        )
    await repository.configure_schedule(
        501,
        group.id,
        60,
        starts_at=datetime(2027, 12, 2, 8, 0, tzinfo=timezone.utc),
    )
    due = await repository.claim_due(
        worker_id="test-worker", now=datetime(2027, 12, 2, 9, 0, tzinfo=timezone.utc)
    )
    return repository, due[0]


@pytest.mark.asyncio
async def test_ai_processor_summarizes_all_sources_as_one_batch(subject_context):
    import logging

    from chatbrief.application_storage import SubjectDigestProcessor

    repository, due = await _seed_due_batch(subject_context, "ai")
    summarizer, sender = _FakeSummarizer(), _FakeSender()
    processor = SubjectDigestProcessor(
        repository, sender, logging.getLogger("test"), summarizer=summarizer
    )
    assert await processor.process(due) == "delivered"
    assert len(summarizer.calls) == 1
    assert len(summarizer.calls[0][0]["Technology"]) == 10
    assert summarizer.calls[0][1] is True
    assert len(sender.calls) == 1
    assert sender.calls[0][1] == 501
    assert "One combined summary" in sender.calls[0][0]
    assert (await repository.get_run(due.run.id)).state == "delivered"


@pytest.mark.asyncio
async def test_regular_processor_sends_original_posts_without_ai(subject_context):
    import logging

    from chatbrief.application_storage import SubjectDigestProcessor

    repository, due = await _seed_due_batch(subject_context, "regular")
    summarizer, sender = _FakeSummarizer(), _FakeSender()
    processor = SubjectDigestProcessor(
        repository, sender, logging.getLogger("test"), summarizer=summarizer
    )
    assert await processor.process(due) == "delivered"
    assert summarizer.calls == []
    digest = sender.calls[0][0]
    assert "Post 0" in digest and "Post 9" in digest
    assert "https://t.me/example/0" in digest
    assert "Posts: 10" in digest


@pytest.mark.asyncio
async def test_empty_batch_skips_ai_and_delivery(subject_context):
    import logging

    from chatbrief.application_storage import SubjectDigestProcessor

    _database, _archive, _source, repository = subject_context
    group = await repository.create_group(501, "Empty", "ai")
    await repository.configure_schedule(
        501,
        group.id,
        60,
        starts_at=datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc),
    )
    due = (
        await repository.claim_due(
            worker_id="test-worker", now=datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc)
        )
    )[0]
    summarizer, sender = _FakeSummarizer(), _FakeSender()
    processor = SubjectDigestProcessor(
        repository, sender, logging.getLogger("test"), summarizer=summarizer
    )
    assert await processor.process(due) == "empty"
    assert summarizer.calls == [] and sender.calls == []


@pytest.mark.asyncio
async def test_ambiguous_sender_result_is_not_marked_delivered(subject_context):
    import logging

    from chatbrief.application_storage import SubjectDigestProcessor

    repository, due = await _seed_due_batch(subject_context, "regular")
    sender = _FakeSender(result=False)
    processor = SubjectDigestProcessor(repository, sender, logging.getLogger("test"))
    assert await processor.process(due) == "delivery_unknown"
    assert (await repository.get_run(due.run.id)).state == "delivery_unknown"


@pytest.mark.asyncio
async def test_expired_pre_delivery_lease_is_reclaimed_with_same_window(subject_context):
    _database, _archive, _source, repository = subject_context
    group = await repository.create_group(501, "Lease recovery")
    base = datetime.now(timezone.utc)
    await repository.configure_schedule(501, group.id, 60, starts_at=base)
    first = (await repository.claim_due(worker_id="worker-a", now=base + timedelta(hours=1)))[0]
    reclaimed = await repository.claim_due(
        worker_id="worker-b", now=base + timedelta(hours=1, seconds=121)
    )
    assert len(reclaimed) == 1
    assert reclaimed[0].run.id == first.run.id
    assert reclaimed[0].run.window_start_at == first.run.window_start_at
    assert reclaimed[0].run.window_end_at == first.run.window_end_at
    assert reclaimed[0].run.attempt_count == 2
    assert reclaimed[0].lease_owner == "worker-b"


@pytest.mark.asyncio
async def test_expired_lease_after_delivery_started_becomes_unknown_not_retried(subject_context):
    _database, _archive, _source, repository = subject_context
    group = await repository.create_group(501, "Ambiguous recovery")
    base = datetime.now(timezone.utc)
    await repository.configure_schedule(501, group.id, 60, starts_at=base)
    due = (await repository.claim_due(worker_id="worker-a", now=base + timedelta(hours=1)))[0]
    assert await repository.mark_delivery_started(due.run.id, due.lease_owner)
    assert (
        await repository.claim_due(worker_id="worker-b", now=base + timedelta(hours=1, seconds=121))
        == ()
    )
    recovered = await repository.get_run(due.run.id)
    assert recovered.state == "delivery_unknown"
    assert recovered.lease_owner is None


@pytest.mark.asyncio
async def test_failed_pre_delivery_run_retries_after_backoff(subject_context):
    _database, _archive, _source, repository = subject_context
    group = await repository.create_group(501, "Retry")
    base = datetime.now(timezone.utc)
    await repository.configure_schedule(501, group.id, 60, starts_at=base)
    due = (await repository.claim_due(worker_id="worker-a", now=base + timedelta(hours=1)))[0]
    await repository.finish_run(
        due.run.id,
        "failed",
        worker_id=due.lease_owner,
        now=base.isoformat(),
        error_code="ai_provider_timeout",
    )
    assert await repository.claim_due(worker_id="worker-b", now=base + timedelta(seconds=29)) == ()
    retry = await repository.claim_due(worker_id="worker-b", now=base + timedelta(seconds=31))
    assert len(retry) == 1
    assert retry[0].run.id == due.run.id
    assert retry[0].run.attempt_count == 2


@pytest.mark.asyncio
async def test_delivery_unknown_is_never_retried(subject_context):
    _database, _archive, _source, repository = subject_context
    group = await repository.create_group(501, "No replay")
    base = datetime.now(timezone.utc)
    await repository.configure_schedule(501, group.id, 60, starts_at=base)
    due = (await repository.claim_due(worker_id="worker-a", now=base + timedelta(hours=1)))[0]
    await repository.mark_delivery_started(due.run.id, due.lease_owner)
    await repository.finish_run(
        due.run.id,
        "delivery_unknown",
        worker_id=due.lease_owner,
        now=base.isoformat(),
        error_code="network_timeout",
    )
    await repository.disable_schedule(501, group.id)
    assert await repository.claim_due(worker_id="worker-b", now=base + timedelta(days=1)) == ()


@pytest.mark.asyncio
async def test_subject_runtime_processes_claimed_work_and_stops(subject_context):
    import logging

    from chatbrief.application_storage import SubjectDigestRuntime

    _database, _archive, _source, repository = subject_context
    group = await repository.create_group(501, "Runtime")
    now = datetime.now(timezone.utc)
    await repository.configure_schedule(501, group.id, 60, starts_at=now - timedelta(hours=1))

    class _StoppingProcessor:
        runtime = None
        processed = []

        async def process(self, due):
            self.processed.append(due.run.id)
            self.runtime.stop()
            return "empty"

    processor = _StoppingProcessor()
    runtime = SubjectDigestRuntime(
        repository, processor, logging.getLogger("runtime-test"), worker_id="runtime-worker"
    )
    processor.runtime = runtime
    await runtime.run()
    assert len(processor.processed) == 1
    assert runtime.is_running is False
    assert (await repository.get_run(processor.processed[0])).state == "claimed"


@pytest.mark.asyncio
async def test_group_source_schedule_and_recent_run_queries_are_user_scoped(subject_context):
    _database, _archive, source, repository = subject_context
    group = await repository.create_group(501, "Inspectable")
    await repository.add_source(501, group.id, source.id)
    await repository.configure_schedule(
        501, group.id, 180, starts_at=datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc)
    )
    assert await repository.list_group_sources(501, group.id) == ((source.id, source.display_name),)
    schedule = await repository.get_schedule(501, group.id)
    assert schedule is not None and schedule["interval_minutes"] == 180
    assert await repository.get_schedule(502, group.id) is None
    assert await repository.list_recent_runs(501, group.id) == ()
    assert await repository.list_group_sources(502, group.id) == ()


@pytest.mark.asyncio
async def test_group_delete_is_owner_scoped_and_cascades(subject_context):
    _database, _archive, source, repository = subject_context
    group = await repository.create_group(501, "Delete me")
    await repository.add_source(501, group.id, source.id)
    await repository.configure_schedule(501, group.id, 60, starts_at=datetime.now(timezone.utc))
    assert await repository.delete_group(502, group.id) is False
    assert await repository.delete_group(501, group.id) is True
    assert await repository.list_groups(501) == ()
    assert await repository.get_schedule(501, group.id) is None
