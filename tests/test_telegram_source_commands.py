"""Tests for Telegram source registration and administrator-gated commands."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from telegram import Chat, MessageOriginChannel
from telegram.error import BadRequest, TelegramError

from chatbrief.application_storage import (
    ArchiveSource,
    SourceManagementFrozenError,
    SourceManagementRepository,
    SourceManager,
    SourceType,
    SourceVisibility,
)
from chatbrief.commands.models import CommandStatus
from chatbrief.platforms.telegram.telegram_bot import TelegramBot


def _source(*, visibility=SourceVisibility.PRIVATE, chat_id="-100123"):
    now = datetime(2026, 12, 2, tzinfo=timezone.utc).isoformat()
    return ArchiveSource(
        id="source-1",
        platform="telegram",
        platform_chat_id=chat_id,
        display_name="Example source",
        source_type=SourceType.SUPERGROUP,
        visibility=visibility,
        created_at=now,
        updated_at=now,
    )


def _handler(sample_config, mock_logger, repository=None):
    sample_config.settings.target_user_id = 123
    repo = repository or MagicMock(spec=SourceManagementRepository)
    handler = TelegramBot(
        sample_config,
        mock_logger,
        MagicMock(),
        source_management=repo,
    )
    handler.app = MagicMock()
    handler.app.bot.get_me = AsyncMock(return_value=SimpleNamespace(id=999))
    handler.app.bot.get_chat_member = AsyncMock(
        side_effect=[
            SimpleNamespace(status="administrator"),
            SimpleNamespace(status="administrator"),
        ]
    )
    return handler, repo


def _update(*, chat_type="private", chat=None, user_id=123, reply_to=None):
    target = chat or SimpleNamespace(
        id=456,
        type=chat_type,
        username=None,
        title="Example private group",
    )
    message = MagicMock()
    message.reply_to_message = reply_to
    message.reply_text = AsyncMock()
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id),
        effective_chat=target,
        message=message,
    )


def _callback(update, data):
    query = SimpleNamespace(
        data=data,
        answer=AsyncMock(),
        edit_message_text=AsyncMock(),
        edit_message_reply_markup=AsyncMock(),
    )
    return SimpleNamespace(
        effective_user=update.effective_user,
        effective_chat=update.effective_chat,
        callback_query=query,
        message=None,
    )


@pytest.mark.asyncio
async def test_register_private_group_verifies_bot_and_user_admin(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    source = _source()
    repository.register_private_and_subscribe = AsyncMock(return_value=source)
    update = _update(chat_type="supergroup")
    context = SimpleNamespace(user_data={})

    await handler.handle_register_source(update, context)
    assert "Register Example private group" in update.message.reply_text.await_args.args[0]
    callback = _callback(update, "srcwiz:register_group")
    await handler.handle_source_wizard_callback(callback, context)

    assert handler.app.bot.get_chat_member.await_count == 2
    repository.register_private_and_subscribe.assert_awaited_once_with(
        "456", "Example private group", SourceType.SUPERGROUP, 123
    )
    assert "verified manager" in callback.callback_query.edit_message_text.await_args.args[0]


@pytest.mark.asyncio
async def test_register_private_group_rejects_non_admin_caller(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    handler.app.bot.get_chat_member.side_effect = [
        SimpleNamespace(status="administrator"),
        SimpleNamespace(status="member"),
    ]
    update = _update(chat_type="supergroup")
    context = SimpleNamespace(user_data={})
    await handler.handle_register_source(update, context)
    callback = _callback(update, "srcwiz:register_group")
    await handler.handle_source_wizard_callback(callback, context)

    repository.register_private_and_subscribe.assert_not_called()
    assert (
        "Only a current Telegram chat administrator"
        in callback.callback_query.edit_message_text.await_args.args[0]
    )


@pytest.mark.asyncio
async def test_register_private_group_requires_bot_admin_visibility(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    handler.app.bot.get_chat_member.side_effect = None
    handler.app.bot.get_chat_member.return_value = SimpleNamespace(status="member")
    update = _update(chat_type="supergroup")
    context = SimpleNamespace(user_data={})
    await handler.handle_register_source(update, context)
    callback = _callback(update, "srcwiz:register_group")
    await handler.handle_source_wizard_callback(callback, context)

    repository.register_private_and_subscribe.assert_not_called()
    assert (
        "Add Chatbrief as a chat administrator"
        in callback.callback_query.edit_message_text.await_args.args[0]
    )


@pytest.mark.asyncio
async def test_register_private_channel_uses_forwarded_post_origin(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    channel = Chat(id=-100321, type="channel", title="Private channel")
    origin = MessageOriginChannel(
        date=datetime(2026, 12, 2, tzinfo=timezone.utc), chat=channel, message_id=12
    )
    update = _update(reply_to=SimpleNamespace(forward_origin=origin))
    repository.register_private_and_subscribe = AsyncMock(return_value=_source(chat_id="-100321"))
    context = SimpleNamespace(user_data={})

    await handler.handle_register_channel(update, context)
    callback = _callback(update, "srcwiz:batch_finish")
    await handler.handle_source_wizard_callback(callback, context)

    repository.register_private_and_subscribe.assert_awaited_once_with(
        "-100321", "Private channel", SourceType.CHANNEL, 123
    )
    assert (
        "Registered: Example source" in callback.callback_query.edit_message_text.await_args.args[0]
    )


@pytest.mark.asyncio
async def test_channel_batch_collects_and_deduplicates_forwarded_posts(sample_config, mock_logger):
    handler, _repository = _handler(sample_config, mock_logger)
    context = SimpleNamespace(user_data={})
    command_update = _update()
    await handler.handle_register_channel(command_update, context)

    first = Chat(id=-100321, type="channel", title="First private channel")
    second = Chat(id=-100654, type="channel", title="Second private channel")
    for chat in (first, second, first):
        message = MagicMock()
        message.forward_origin = MessageOriginChannel(
            date=datetime(2026, 12, 2, tzinfo=timezone.utc), chat=chat, message_id=10
        )
        message.reply_text = AsyncMock()
        forwarded_update = SimpleNamespace(
            message=message,
            effective_user=command_update.effective_user,
            effective_chat=command_update.effective_chat,
        )
        await handler.handle_channel_batch_forward(forwarded_update, context)

    channels = context.user_data["source_wizard"]["channels"]
    assert [item["chat_id"] for item in channels] == ["-100321", "-100654"]


@pytest.mark.asyncio
async def test_channel_batch_accepts_public_username_channel_posts(sample_config, mock_logger):
    handler, _repository = _handler(sample_config, mock_logger)
    context = SimpleNamespace(user_data={})
    await handler.handle_register_channel(_update(), context)
    public = Chat(id=-100777, type="channel", title="Vahid Online", username="VahidOnline")
    message = MagicMock()
    message.forward_origin = MessageOriginChannel(
        date=datetime(2026, 12, 4, tzinfo=timezone.utc), chat=public, message_id=42
    )
    message.reply_text = AsyncMock()
    forwarded = SimpleNamespace(
        message=message,
        effective_user=SimpleNamespace(id=123),
        effective_chat=SimpleNamespace(id=456, type="private"),
    )

    await handler.handle_channel_batch_forward(forwarded, context)

    assert context.user_data["source_wizard"]["channels"] == [
        {
            "chat_id": "-100777",
            "title": "Vahid Online",
            "chat_type": "channel",
            "username": "VahidOnline",
        }
    ]


@pytest.mark.asyncio
async def test_public_channel_with_bot_api_access_registers_as_public(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    source = _source(visibility=SourceVisibility.PUBLIC, chat_id="-100777")
    repository.register_public_and_subscribe = AsyncMock(return_value=source)
    channel = {
        "chat_id": "-100777",
        "title": "Vahid Online",
        "chat_type": "channel",
        "username": "VahidOnline",
    }
    context = SimpleNamespace(
        user_data={"source_wizard": {"step": "collect_channel_batch", "channels": [channel]}}
    )
    update = _update()
    callback = _callback(update, "srcwiz:batch_finish")

    await handler.handle_source_wizard_callback(callback, context)

    repository.register_public_and_subscribe.assert_awaited_once_with(
        "-100777", "Vahid Online", SourceType.CHANNEL, 123
    )
    repository.register_private_and_subscribe.assert_not_called()
    assert (
        "Registered: Example source" in callback.callback_query.edit_message_text.await_args.args[0]
    )


@pytest.mark.asyncio
async def test_batch_private_channels_are_presented_in_one_consent_prompt(
    sample_config, mock_logger
):
    handler, _repository = _handler(sample_config, mock_logger)
    handler.app.bot.get_chat_member.side_effect = BadRequest("Chat not found")
    handler.account_settings = MagicMock()
    handler.account_settings.get_decision = AsyncMock(return_value=None)
    handler.account_settings.get = AsyncMock(return_value=None)
    handler.history_ingestor = MagicMock()
    channels = [
        {"chat_id": "-100321", "title": "Private A", "chat_type": "channel"},
        {
            "chat_id": "-100654",
            "title": "Vahid Online",
            "chat_type": "channel",
            "username": "VahidOnline",
        },
    ]
    context = SimpleNamespace(
        user_data={"source_wizard": {"step": "collect_channel_batch", "channels": channels}}
    )
    update = _update()
    callback = _callback(update, "srcwiz:batch_finish")

    await handler.handle_source_wizard_callback(callback, context)

    prompt = callback.callback_query.edit_message_text.await_args.args[0]
    assert "Private A" in prompt
    assert "Vahid Online" in prompt
    assert "Bot API cannot read posts" in prompt
    assert "approve access for all listed channels" in prompt
    markup = callback.callback_query.edit_message_text.await_args.kwargs["reply_markup"]
    assert markup.inline_keyboard[-1][0].callback_data == "srcwiz:cancel"
    assert len(context.user_data["pending_private_sources"]) == 2


@pytest.mark.asyncio
async def test_batch_decline_saves_each_channel_decision_without_disabling_other_approvals(
    sample_config, mock_logger
):
    handler, _repository = _handler(sample_config, mock_logger)
    handler.account_settings = MagicMock()
    handler.account_settings.record_decision = AsyncMock()
    handler.account_settings.set_fallback = AsyncMock()
    handler.account_settings.get = AsyncMock(
        return_value=SimpleNamespace(personal_fallback_enabled=True)
    )
    channels = [
        {"chat_id": "-100321", "title": "Private A", "chat_type": "channel"},
        {"chat_id": "-100654", "title": "Private B", "chat_type": "channel"},
    ]
    context = SimpleNamespace(user_data={"pending_private_sources": channels})
    update = _update()
    callback = _callback(update, "acct:decline")

    await handler.handle_account_settings_callback(callback, context)

    assert handler.account_settings.record_decision.await_count == 2
    handler.account_settings.set_fallback.assert_not_awaited()
    assert "Private A" in callback.callback_query.edit_message_text.await_args.args[0]
    assert "Private B" in callback.callback_query.edit_message_text.await_args.args[0]
    assert "pending_private_sources" not in context.user_data


@pytest.mark.asyncio
async def test_batch_approval_saves_all_decisions_and_starts_account_wizard(
    sample_config, mock_logger
):
    handler, _repository = _handler(sample_config, mock_logger)
    handler.account_settings = MagicMock()
    handler.account_settings.record_decision = AsyncMock()
    handler.account_settings.set_fallback = AsyncMock()
    handler._start_account_phone_wizard = AsyncMock()
    channels = [
        {"chat_id": "-100321", "title": "Private A", "chat_type": "channel"},
        {"chat_id": "-100654", "title": "Private B", "chat_type": "channel"},
    ]
    context = SimpleNamespace(user_data={"pending_private_sources": channels})
    update = _update()
    callback = _callback(update, "acct:approve")

    await handler.handle_account_settings_callback(callback, context)

    assert handler.account_settings.record_decision.await_count == 2
    handler.account_settings.set_fallback.assert_awaited_once_with(123, True)
    handler._start_account_phone_wizard.assert_awaited_once_with(callback, context, edit=True)
    assert context.user_data["pending_private_sources"] == channels


@pytest.mark.asyncio
async def test_mixed_batch_consent_prompt_lists_only_new_channels(sample_config, mock_logger):
    handler, _repository = _handler(sample_config, mock_logger)
    handler.app.bot.get_chat_member.side_effect = BadRequest("Member list is inaccessible")
    handler.account_settings = MagicMock()
    handler.account_settings.get_decision = AsyncMock(side_effect=["use_personal", None])
    handler.account_settings.get = AsyncMock(
        return_value=SimpleNamespace(personal_fallback_enabled=True)
    )
    handler.history_ingestor = MagicMock()
    channels = [
        {"chat_id": "-100321", "title": "Previously approved", "chat_type": "channel"},
        {"chat_id": "-100654", "title": "New channel", "chat_type": "channel"},
    ]
    context = SimpleNamespace(
        user_data={"source_wizard": {"step": "collect_channel_batch", "channels": channels}}
    )
    update = _update()
    callback = _callback(update, "srcwiz:batch_finish")

    await handler.handle_source_wizard_callback(callback, context)

    prompt = callback.callback_query.edit_message_text.await_args.args[0]
    assert "New channel" in prompt
    assert "Previously approved" not in prompt
    assert context.user_data["pending_private_sources"] == channels
    assert context.user_data["pending_private_consent_sources"] == [channels[1]]


@pytest.mark.asyncio
async def test_declining_new_channel_does_not_revoke_previous_batch_approval(
    sample_config, mock_logger
):
    handler, _repository = _handler(sample_config, mock_logger)
    handler.account_settings = MagicMock()
    handler.account_settings.record_decision = AsyncMock()
    handler.account_settings.get = AsyncMock(
        return_value=SimpleNamespace(personal_fallback_enabled=True)
    )
    handler.history_ingestor = MagicMock()
    handler.history_ingestor.source.client.is_connected.return_value = True
    handler.history_ingestor.source.client.is_user_authorized = AsyncMock(return_value=True)
    handler._start_account_phone_wizard = AsyncMock()
    approved = {"chat_id": "-100321", "title": "Previously approved", "chat_type": "channel"}
    new = {"chat_id": "-100654", "title": "New channel", "chat_type": "channel"}
    context = SimpleNamespace(
        user_data={
            "pending_private_sources": [approved, new],
            "pending_private_consent_sources": [new],
        }
    )
    update = _update()
    callback = _callback(update, "acct:decline")

    await handler.handle_account_settings_callback(callback, context)

    handler.account_settings.record_decision.assert_awaited_once_with(
        123, "-100654", "declined", "New channel"
    )
    handler._start_account_phone_wizard.assert_awaited_once_with(callback, context, edit=True)
    assert context.user_data["pending_private_sources"] == [approved]


@pytest.mark.asyncio
async def test_public_subscribe_discovers_chat_and_requires_bot_admin(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    chat = SimpleNamespace(id=-100654, type="channel", username="public_news", title="Public news")
    handler.app.bot.get_chat = AsyncMock(return_value=chat)
    repository.register_public_and_subscribe = AsyncMock(
        return_value=_source(visibility=SourceVisibility.PUBLIC)
    )
    update = _update()

    await handler.handle_subscribe(update, SimpleNamespace(args=["@public_news"]))

    repository.register_public_and_subscribe.assert_awaited_once_with(
        "-100654", "Public news", SourceType.CHANNEL, 123
    )
    assert "Subscribed" in update.message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_public_subscribe_does_not_register_when_bot_is_not_admin(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    chat = SimpleNamespace(id=-100654, type="channel", username="public_news", title="Public news")
    handler.app.bot.get_chat = AsyncMock(return_value=chat)
    handler.app.bot.get_chat_member.side_effect = None
    handler.app.bot.get_chat_member.return_value = SimpleNamespace(status="member")
    update = _update()

    await handler.handle_subscribe(update, SimpleNamespace(args=["@public_news"]))

    repository.register_public_and_subscribe.assert_not_called()


@pytest.mark.asyncio
async def test_private_share_requires_current_manager_and_admin_status(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    repository.get_source_by_platform_chat_id = AsyncMock(return_value=_source())
    repository.get_manager = AsyncMock(
        return_value=SourceManager("source-1", 123, "active", "now", "now")
    )
    repository.set_authorization = AsyncMock()
    update = _update()

    await handler.handle_share(update, SimpleNamespace(args=["-100123", "456"]))

    repository.set_authorization.assert_awaited_once_with("source-1", 456, 123, active=True)


@pytest.mark.asyncio
async def test_private_share_freezes_manager_who_lost_admin_status(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    repository.get_source_by_platform_chat_id = AsyncMock(return_value=_source())
    repository.get_manager = AsyncMock(
        return_value=SourceManager("source-1", 123, "active", "now", "now")
    )
    repository.freeze_manager = AsyncMock(return_value=True)
    handler.app.bot.get_chat_member.side_effect = [
        SimpleNamespace(status="administrator"),
        SimpleNamespace(status="member"),
    ]
    update = _update()

    await handler.handle_share(update, SimpleNamespace(args=["-100123", "456"]))

    repository.freeze_manager.assert_awaited_once_with("source-1", 123)
    repository.set_authorization.assert_not_called()


@pytest.mark.asyncio
async def test_claim_source_transfers_only_after_old_manager_is_no_longer_admin(
    sample_config, mock_logger
):
    handler, repository = _handler(sample_config, mock_logger)
    source = _source()
    repository.get_source_by_platform_chat_id = AsyncMock(return_value=source)
    repository.get_manager = AsyncMock(
        return_value=SourceManager("source-1", 111, "active", "now", "now")
    )
    repository.freeze_manager = AsyncMock(return_value=True)
    repository.claim_manager = AsyncMock(
        return_value=SourceManager("source-1", 123, "active", "now", "now")
    )
    handler.app.bot.get_chat_member.side_effect = [
        SimpleNamespace(status="administrator"),
        SimpleNamespace(status="administrator"),
        SimpleNamespace(status="left"),
    ]
    update = _update(chat_type="supergroup")

    await handler.handle_claim_source(update, MagicMock())

    repository.freeze_manager.assert_awaited_once_with("source-1", 111)
    repository.claim_manager.assert_awaited_once_with("source-1", 123)
    assert "preserved" in update.message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_claim_source_cannot_replace_a_current_admin(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    repository.get_source_by_platform_chat_id = AsyncMock(return_value=_source())
    repository.get_manager = AsyncMock(
        return_value=SourceManager("source-1", 111, "active", "now", "now")
    )
    handler.app.bot.get_chat_member.side_effect = [
        SimpleNamespace(status="administrator"),
        SimpleNamespace(status="administrator"),
        SimpleNamespace(status="administrator"),
    ]
    update = _update(chat_type="supergroup")

    await handler.handle_claim_source(update, MagicMock())

    repository.freeze_manager.assert_not_called()
    repository.claim_manager.assert_not_called()
    assert "still a Telegram administrator" in update.message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_bot_api_verification_error_fails_closed_without_raw_error(
    sample_config, mock_logger
):
    handler, repository = _handler(sample_config, mock_logger)
    handler.app.bot.get_chat_member.side_effect = TelegramError("private API details")
    update = _update(chat_type="supergroup")
    context = SimpleNamespace(user_data={})
    await handler.handle_register_source(update, context)
    callback = _callback(update, "srcwiz:register_group")
    await handler.handle_source_wizard_callback(callback, context)

    repository.register_private_and_subscribe.assert_not_called()
    reply = callback.callback_query.edit_message_text.await_args.args[0]
    assert "could not verify" in reply
    assert "private API details" not in reply


@pytest.mark.asyncio
async def test_private_subscribe_rechecks_current_manager_admin(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    repository.get_source_by_platform_chat_id = AsyncMock(return_value=_source())
    repository.get_manager = AsyncMock(
        return_value=SourceManager("source-1", 111, "active", "now", "now")
    )
    repository.verify_manager = AsyncMock(return_value=True)
    repository.confirm_bot_access = AsyncMock()
    repository.subscribe = AsyncMock()
    handler.app.bot.get_chat_member.side_effect = [
        SimpleNamespace(status="administrator"),
        SimpleNamespace(status="administrator"),
    ]

    source = await handler._subscribe_registered("-100123", 123)

    assert source.id == "source-1"
    repository.verify_manager.assert_awaited_once_with("source-1", 111)
    repository.subscribe.assert_awaited_once_with(123, "source-1")


@pytest.mark.asyncio
async def test_private_subscribe_freezes_manager_who_lost_admin(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    repository.get_source_by_platform_chat_id = AsyncMock(return_value=_source())
    repository.get_manager = AsyncMock(
        return_value=SourceManager("source-1", 111, "active", "now", "now")
    )
    repository.freeze_manager = AsyncMock(return_value=True)
    handler.app.bot.get_chat_member.side_effect = [
        SimpleNamespace(status="administrator"),
        SimpleNamespace(status="left"),
    ]

    with pytest.raises(SourceManagementFrozenError, match="previous manager"):
        await handler._subscribe_registered("-100123", 123)
    repository.freeze_manager.assert_awaited_once_with("source-1", 111)
    repository.subscribe.assert_not_called()


@pytest.mark.asyncio
async def test_bot_access_loss_does_not_incorrectly_freeze_current_manager(
    sample_config, mock_logger
):
    handler, repository = _handler(sample_config, mock_logger)
    repository.get_source_by_platform_chat_id = AsyncMock(return_value=_source())
    repository.get_manager = AsyncMock(
        return_value=SourceManager("source-1", 123, "active", "now", "now")
    )
    handler.app.bot.get_chat_member.side_effect = [SimpleNamespace(status="member")]
    update = _update()

    await handler.handle_share(update, SimpleNamespace(args=["-100123", "456"]))

    repository.freeze_manager.assert_not_called()
    repository.set_authorization.assert_not_called()
    assert "Add Chatbrief as a chat administrator" in update.message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_start_onboards_new_user_even_when_legacy_digest_access_is_restricted(
    sample_config, mock_logger
):
    handler, repository = _handler(sample_config, mock_logger)
    handler.command_service.help.return_value = SimpleNamespace(
        status=CommandStatus.UNAUTHORIZED,
        message="",
    )
    repository.ensure_user = AsyncMock()
    update = _update()

    await handler.handle_help(update, MagicMock())

    repository.ensure_user.assert_awaited_once_with(123)
    reply = update.message.reply_text.await_args.args[0]
    assert "/register_source" in reply
    assert "/register_channel" in reply
    assert "/share" in reply
    assert "/export" in reply
    assert "/export_status" in reply
    assert "/cancel_export" in reply


@pytest.mark.asyncio
async def test_subscribe_without_arguments_guides_to_registered_source(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    source = _source(visibility=SourceVisibility.PUBLIC)
    repository.get_source_by_platform_chat_id = AsyncMock(return_value=source)
    repository.confirm_bot_access = AsyncMock()
    repository.subscribe = AsyncMock()
    update = _update()
    update.message.text = "-100123"
    context = SimpleNamespace(args=[], user_data={})

    await handler.handle_subscribe(update, context)
    assert context.user_data["source_wizard"]["step"] == "subscribe_kind"
    callback = _callback(update, "srcwiz:subscribe:registered")
    await handler.handle_source_wizard_callback(callback, context)
    assert context.user_data["source_wizard"]["step"] == "subscribe_registered"

    await handler.handle_source_wizard_text(update, context)

    repository.subscribe.assert_awaited_once_with(123, source.id)
    assert "Subscribed to" in update.message.reply_text.await_args_list[-1].args[0]


@pytest.mark.asyncio
async def test_unsubscribe_wizard_only_ends_selected_user_subscription(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    source = _source()
    repository.list_user_subscriptions = AsyncMock(return_value=[(source, SimpleNamespace())])
    repository.unsubscribe = AsyncMock(return_value=True)
    update = _update()
    context = SimpleNamespace(args=[], user_data={})

    await handler.handle_unsubscribe(update, context)
    callback = _callback(update, "srcwiz:unsubscribe:source-1")
    await handler.handle_source_wizard_callback(callback, context)

    repository.unsubscribe.assert_awaited_once_with(123, "source-1")
    assert (
        "Subscription to Example source ended"
        in callback.callback_query.edit_message_text.await_args.args[0]
    )


@pytest.mark.asyncio
async def test_share_wizard_verifies_manager_before_granting_access(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    repository.get_source_by_platform_chat_id = AsyncMock(return_value=_source())
    repository.get_manager = AsyncMock(
        return_value=SourceManager("source-1", 123, "active", "now", "now")
    )
    repository.verify_manager = AsyncMock(return_value=True)
    repository.set_authorization = AsyncMock()
    context = SimpleNamespace(args=[], user_data={})
    update = _update()

    await handler.handle_share(update, context)
    update.message.text = "-100123"
    await handler.handle_source_wizard_text(update, context)
    assert context.user_data["source_wizard"]["step"] == "share_user"
    update.message.text = "456"
    await handler.handle_source_wizard_text(update, context)

    repository.verify_manager.assert_awaited_once_with("source-1", 123)
    repository.set_authorization.assert_awaited_once_with("source-1", 456, 123, active=True)
    assert "authorized Telegram user 456" in update.message.reply_text.await_args_list[-1].args[0]


@pytest.mark.asyncio
async def test_temporary_bot_api_error_is_reported_without_private_consent(
    sample_config, mock_logger
):
    handler, _repository = _handler(sample_config, mock_logger)
    handler.app.bot.get_chat_member.side_effect = TelegramError("temporary network failure")
    channels = [{"chat_id": "-100321", "title": "Private channel", "chat_type": "channel"}]
    context = SimpleNamespace(
        user_data={"source_wizard": {"step": "collect_channel_batch", "channels": channels}}
    )
    update = _update()
    callback = _callback(update, "srcwiz:batch_finish")

    await handler.handle_source_wizard_callback(callback, context)

    reply = callback.callback_query.edit_message_text.await_args.args[0]
    assert "Temporary Telegram errors (retry later): Private channel" in reply
    assert "temporary network failure" not in reply
    assert "pending_private_sources" not in context.user_data


@pytest.mark.asyncio
async def test_channels_command_shows_visibility_and_telethon_reader(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    source = _source(visibility=SourceVisibility.PUBLIC, chat_id="-100777")
    repository.list_user_subscriptions = AsyncMock(
        return_value=[(source, SimpleNamespace(state="active"))]
    )
    repository.list_telethon_source_ids = AsyncMock(return_value=frozenset({"-100777"}))
    handler.history_ingestor = MagicMock()
    update = _update()

    await handler.handle_channels(update, SimpleNamespace())

    reply = update.message.reply_text.await_args
    assert "Example source" in reply.args[0]
    assert "public" in reply.args[0]
    assert "reader: Telethon" in reply.args[0]
    assert reply.kwargs["reply_markup"] is not None


@pytest.mark.asyncio
async def test_sync_channels_is_a_confirmation_wizard(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    repository.list_user_subscriptions = AsyncMock(
        return_value=[
            (_source(visibility=SourceVisibility.PUBLIC), SimpleNamespace(state="active"))
        ]
    )
    update = _update()

    await handler.handle_sync_channels(update, SimpleNamespace())

    reply = update.message.reply_text.await_args
    assert "already-approved Telethon fallback" in reply.args[0]
    assert reply.kwargs["reply_markup"].inline_keyboard[0][0].callback_data == "srcwiz:sync"


@pytest.mark.asyncio
async def test_sync_channels_prefers_bot_api_when_access_is_available(sample_config, mock_logger):
    handler, repository = _handler(sample_config, mock_logger)
    source = _source(visibility=SourceVisibility.PUBLIC)
    repository.list_user_subscriptions = AsyncMock(
        return_value=[(source, SimpleNamespace(state="active"))]
    )
    repository.confirm_bot_access = AsyncMock()
    update = _update()
    callback = _callback(update, "srcwiz:sync")

    await handler._sync_channel_access(callback, SimpleNamespace())

    repository.confirm_bot_access.assert_awaited_once_with(source.id)
    assert "Bot API: Example source" in callback.callback_query.edit_message_text.await_args.args[0]


@pytest.mark.asyncio
async def test_cancel_channel_consent_clears_pending_batch_without_saving_decisions(
    sample_config, mock_logger
):
    handler, _repository = _handler(sample_config, mock_logger)
    handler.account_settings = MagicMock()
    handler.account_settings.record_decision = AsyncMock()
    context = SimpleNamespace(
        user_data={
            "pending_private_sources": [{"chat_id": "-100321", "title": "Test channel"}],
            "pending_private_consent_sources": [{"chat_id": "-100321", "title": "Test channel"}],
        }
    )
    update = _update()
    callback = _callback(update, "srcwiz:cancel")

    await handler.handle_source_wizard_callback(callback, context)

    handler.account_settings.record_decision.assert_not_awaited()
    assert context.user_data == {}
    assert "No changes were made" in callback.callback_query.edit_message_text.await_args.args[0]
