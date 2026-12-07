from __future__ import annotations

import pytest
import pytest_asyncio

from chatbrief.application_storage import (
    ApplicationDatabase,
    SourceManagementRepository,
    SourceType,
    SourceVisibility,
    TelegramAccountSettingsRepository,
)


@pytest_asyncio.fixture
async def account_context(tmp_path):
    database = ApplicationDatabase(str(tmp_path / "account.db"))
    await database.initialize()
    settings = TelegramAccountSettingsRepository(database)
    sources = SourceManagementRepository(database)
    return database, settings, sources


@pytest.mark.asyncio
async def test_personal_fallback_consent_and_connection_are_persisted(account_context):
    _database, settings, _sources = account_context

    assert await settings.get(501) is None
    await settings.set_fallback(501, True, now="2026-12-04T10:00:00+00:00")
    await settings.set_connection(501, "connected", "••••1234", now="2026-12-04T10:01:00+00:00")

    saved = await settings.get(501)
    assert saved is not None
    assert saved.personal_fallback_enabled is True
    assert saved.connection_state == "connected"
    assert saved.phone_hint == "••••1234"


@pytest.mark.asyncio
async def test_decline_is_per_source_and_new_source_can_be_asked_again(account_context):
    _database, settings, _sources = account_context

    await settings.record_decision(501, "-100100", "declined", "Private A")
    assert await settings.get_decision(501, "-100100") == "declined"
    assert await settings.get_decision(501, "-100200") is None

    await settings.record_decision(501, "-100200", "use_personal", "Private B")
    decisions = await settings.list_decisions(501)
    assert [(item.source_id, item.source_name, item.decision) for item in decisions] == [
        ("-100100", "Private A", "declined"),
        ("-100200", "Private B", "use_personal"),
    ]


@pytest.mark.asyncio
async def test_personal_private_source_registration_grants_only_owner(account_context):
    database, _settings, sources = account_context
    source = await sources.register_telethon_private_and_subscribe(
        "-100501", "Private channel", SourceType.CHANNEL, 501
    )

    subscriptions = await sources.list_user_subscriptions(501)
    assert len(subscriptions) == 1
    assert subscriptions[0][0].id == source.id

    connection = await database.connect()
    try:
        async with connection.execute(
            """SELECT access_method, owner_telegram_user_id, state
               FROM source_access WHERE source_id = ?""",
            (source.id,),
        ) as cursor:
            access = await cursor.fetchone()
        async with connection.execute(
            """SELECT state FROM source_authorizations
               WHERE source_id = ? AND telegram_user_id = ?""",
            (source.id, 501),
        ) as cursor:
            authorization = await cursor.fetchone()
    finally:
        await connection.close()

    assert access == ("telethon", 501, "available")
    assert authorization == ("active",)


@pytest.mark.asyncio
async def test_public_telethon_source_is_preserved_as_public_and_collected(account_context):
    _database, _settings, sources = account_context
    source = await sources.register_telethon_private_and_subscribe(
        "-100502",
        "Public channel without bot access",
        SourceType.CHANNEL,
        501,
        visibility=SourceVisibility.PUBLIC,
    )

    assert source.visibility is SourceVisibility.PUBLIC
    assert await sources.list_telethon_source_ids(501) == frozenset({"-100502"})
    subscriptions = await sources.list_user_subscriptions(501)
    assert subscriptions[0][0].visibility is SourceVisibility.PUBLIC


@pytest.mark.asyncio
async def test_telethon_registration_corrects_existing_visibility(account_context):
    _database, _settings, sources = account_context
    original = await sources.register_telethon_private_and_subscribe(
        "-100503", "Vahid Online", SourceType.CHANNEL, 501
    )
    assert original.visibility is SourceVisibility.PRIVATE

    corrected = await sources.register_telethon_private_and_subscribe(
        "-100503",
        "Vahid Online",
        SourceType.CHANNEL,
        501,
        visibility=SourceVisibility.PUBLIC,
    )

    assert corrected.id == original.id
    assert corrected.visibility is SourceVisibility.PUBLIC
    assert await sources.list_telethon_source_ids(501) == frozenset({"-100503"})


@pytest.mark.asyncio
async def test_telethon_source_list_excludes_sources_with_restored_bot_access(account_context):
    database, _settings, sources = account_context
    telethon_source = await sources.register_telethon_private_and_subscribe(
        "-100601", "Private fallback", SourceType.CHANNEL, 501
    )
    assert await sources.list_telethon_source_ids(501) == frozenset({"-100601"})

    connection = await database.connect()
    try:
        await connection.execute(
            """INSERT INTO source_access(
                id, source_id, access_method, owner_telegram_user_id, state,
                verified_at, created_at, updated_at
            ) VALUES ('bot-access-1', ?, 'bot_api', NULL, 'available',
                '2026-12-04T10:00:00+00:00', '2026-12-04T10:00:00+00:00',
                '2026-12-04T10:00:00+00:00')""",
            (telethon_source.id,),
        )
        await connection.commit()
    finally:
        await connection.close()

    assert await sources.list_telethon_source_ids(501) == frozenset()


@pytest.mark.asyncio
async def test_private_channel_bot_access_failure_prompts_once_for_personal_fallback(
    sample_config, mock_logger
):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from chatbrief.platforms.telegram.telegram_bot import TelegramBot

    settings = MagicMock(spec=TelegramAccountSettingsRepository)
    settings.get = AsyncMock(return_value=None)
    settings.get_decision = AsyncMock(return_value=None)
    client = MagicMock()
    client.is_connected.return_value = False
    history = SimpleNamespace(source=SimpleNamespace(client=client))
    bot = TelegramBot(
        sample_config, mock_logger, MagicMock(), account_settings=settings, history_ingestor=history
    )
    query = SimpleNamespace(edit_message_text=AsyncMock())
    update = SimpleNamespace(
        callback_query=query,
        effective_user=SimpleNamespace(id=sample_config.settings.target_user_id),
    )
    context = SimpleNamespace(user_data={})
    draft = {"chat_id": "-100123", "title": "Private channel", "chat_type": "channel"}

    await bot._offer_personal_channel_access(update, context, draft)

    prompt = query.edit_message_text.await_args.args[0]
    assert "could not verify Bot API access" in prompt
    assert "remembered for this channel" in prompt
    assert context.user_data["pending_private_source"]["chat_id"] == "-100123"


@pytest.mark.asyncio
async def test_approving_private_fallback_saves_consent_and_starts_phone_wizard(
    sample_config, mock_logger, tmp_path
):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from chatbrief.platforms.telegram.telegram_bot import TelegramBot

    settings = MagicMock(spec=TelegramAccountSettingsRepository)
    settings.record_decision = AsyncMock()
    settings.set_fallback = AsyncMock()
    client = MagicMock()
    client.session.filename = str(tmp_path / "sessions" / "user.session")
    client.is_connected.return_value = False
    client.connect = AsyncMock()
    client.is_user_authorized = AsyncMock(return_value=False)
    history = SimpleNamespace(source=SimpleNamespace(client=client))
    bot = TelegramBot(
        sample_config, mock_logger, MagicMock(), account_settings=settings, history_ingestor=history
    )
    query = SimpleNamespace(data="acct:approve", answer=AsyncMock(), edit_message_text=AsyncMock())
    user_id = sample_config.settings.target_user_id
    update = SimpleNamespace(
        callback_query=query, effective_user=SimpleNamespace(id=user_id), message=None
    )
    context = SimpleNamespace(
        user_data={
            "pending_private_source": {
                "chat_id": "-100123",
                "title": "Private channel",
                "chat_type": "channel",
            }
        }
    )

    await bot.handle_account_settings_callback(update, context)

    settings.record_decision.assert_awaited_once_with(
        user_id, "-100123", "use_personal", "Private channel"
    )
    settings.set_fallback.assert_awaited_once_with(user_id, True)
    assert context.user_data["account_setup"]["step"] == "phone"
    assert "Step 1 of 3" in query.edit_message_text.await_args.args[0]


@pytest.mark.asyncio
async def test_telethon_fallback_marks_stale_bot_api_access_inaccessible(account_context):
    database, _settings, sources = account_context
    source = await sources.register_public_and_subscribe(
        "-100704", "Public channel", SourceType.CHANNEL, 501
    )
    assert await sources.list_telethon_source_ids(501) == frozenset()

    await sources.register_telethon_private_and_subscribe(
        "-100704",
        "Public channel",
        SourceType.CHANNEL,
        501,
        visibility=SourceVisibility.PUBLIC,
    )

    assert await sources.list_telethon_source_ids(501) == frozenset({"-100704"})
    connection = await database.connect()
    try:
        async with connection.execute(
            "SELECT state FROM source_access WHERE source_id = ? AND access_method = 'bot_api'",
            (source.id,),
        ) as cursor:
            access = await cursor.fetchone()
    finally:
        await connection.close()
    assert access == ("inaccessible",)


@pytest.mark.asyncio
async def test_declined_source_is_removed_from_live_telethon_fallback(account_context):
    _database, settings, sources = account_context
    await sources.register_telethon_private_and_subscribe(
        "-100701", "Private declined", SourceType.CHANNEL, 501
    )
    assert await sources.list_telethon_source_ids(501) == frozenset({"-100701"})

    await settings.record_decision(501, "-100701", "declined", "Private declined")

    assert await sources.list_telethon_source_ids(501) == frozenset()
