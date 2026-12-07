"""Tests for telegram_bot platform adapter — commands, language, and rate limiting."""

# pylint: disable=redefined-outer-name,no-member

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from chatbrief.commands.models import CommandResult, CommandStatus
from chatbrief.commands.service import CommandService
from chatbrief.platforms.telegram import telegram_bot
from chatbrief.platforms.telegram.telegram_bot import TelegramBot


@pytest.fixture
def english_config(sample_config):
    """sample_config with output_language set to English."""
    sample_config.settings.output_language = "English"
    return sample_config


def _make_update(user_id: int):
    """Return a minimal mock Update with an authorized user."""
    update = MagicMock()
    update.effective_user.id = user_id
    update.message.reply_text = AsyncMock()
    return update


def _make_command_service() -> MagicMock:
    """Return a mocked command service for Telegram adapter tests."""
    service = MagicMock(spec=CommandService)
    service.check_access.return_value = None
    service.digest = AsyncMock()
    service.cleanup = AsyncMock()
    service.status = MagicMock(
        return_value=CommandResult(
            status=CommandStatus.SUCCESS,
            message=(
                "Telebrief Status\nProvider\nModel\nEnabled\nCommands:\nAutomatic mode:\nFeatures:"
            ),
        )
    )
    service.help = MagicMock(
        return_value=CommandResult(
            status=CommandStatus.SUCCESS,
            message="Commands:\nAutomatic mode:\nFeatures:",
        )
    )
    return service


# ---------------------------------------------------------------------------
# Bot API client exposure
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_api_bot_exposes_application_bot(english_config, mock_logger):
    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    mock_app = MagicMock()
    handler.app = mock_app

    assert handler.api_bot is mock_app.bot


@pytest.mark.unit
def test_api_bot_requires_initialized_application(english_config, mock_logger):
    handler = TelegramBot(english_config, mock_logger, _make_command_service())

    with pytest.raises(RuntimeError, match="not initialized"):
        _ = handler.api_bot


# ---------------------------------------------------------------------------
# setup_bot_menu
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_setup_bot_menu_uses_output_language(english_config, mock_logger):
    """setup_bot_menu command descriptions respect output_language."""
    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    mock_app = MagicMock()
    mock_app.bot.set_my_commands = AsyncMock()
    handler.app = mock_app

    await handler.setup_bot_menu()

    commands = mock_app.bot.set_my_commands.call_args[0][0]
    descriptions = [cmd.description for cmd in commands]
    joined = " ".join(descriptions)

    assert "Start the bot" in descriptions
    assert "Generate digest for 24 hours" in descriptions
    assert "Delete old digests" in descriptions
    # No Russian
    assert "Начать" not in joined
    assert "Сгенерировать" not in joined


# ---------------------------------------------------------------------------
# handle_digest
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_digest_processing_message_uses_output_language(
    english_config,
    mock_logger,
):
    """handle_digest sends an English processing message."""
    service = _make_command_service()
    service.digest.return_value = CommandResult(
        status=CommandStatus.SUCCESS,
        message="Digest generated successfully.",
    )

    handler = TelegramBot(
        english_config,
        mock_logger,
        command_service=service,
    )
    update = _make_update(123456789)

    await handler.handle_digest(update, MagicMock())

    assert (
        update.message.reply_text.await_args_list[0].args[0] == (handler._ui["generating_digest"])
    )

    service.check_access.assert_called_once_with(123456789)
    service.digest.assert_awaited_once_with(
        123456789,
        access_checked=True,
    )


@pytest.mark.asyncio
async def test_handle_digest_success_message_uses_output_language(english_config):
    """Digest handler sends the service success message."""
    service = _make_command_service()
    service.digest.return_value = CommandResult(
        status=CommandStatus.SUCCESS,
        message="Digest generated successfully.",
    )

    handler = TelegramBot(
        english_config,
        MagicMock(),
        command_service=service,
    )

    update = _make_update(123)

    await handler.handle_digest(update, MagicMock())

    assert (
        update.message.reply_text.await_args_list[0].args[0] == (handler._ui["generating_digest"])
    )
    assert update.message.reply_text.await_args_list[1].args[0] == (
        "Digest generated successfully."
    )

    service.check_access.assert_called_once_with(123)
    service.digest.assert_awaited_once_with(
        123,
        access_checked=True,
    )


@pytest.mark.asyncio
async def test_handle_digest_error_message_uses_output_language(english_config):
    """Digest handler sends the service error message."""
    service = _make_command_service()
    service.digest.return_value = CommandResult(
        status=CommandStatus.ERROR,
        message="Failed to generate digest.",
    )

    handler = TelegramBot(
        english_config,
        MagicMock(),
        command_service=service,
    )

    update = _make_update(123)

    await handler.handle_digest(update, MagicMock())

    assert (
        update.message.reply_text.await_args_list[0].args[0] == (handler._ui["generating_digest"])
    )
    assert update.message.reply_text.await_args_list[1].args[0] == ("Failed to generate digest.")

    service.digest.assert_awaited_once_with(
        123,
        access_checked=True,
    )


# ---------------------------------------------------------------------------
# handle_cleanup
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_handle_cleanup_messages_use_output_language(english_config):
    """Cleanup handler sends processing and service result messages."""
    service = _make_command_service()
    service.cleanup.return_value = CommandResult(
        status=CommandStatus.SUCCESS,
        message="Cleanup completed.",
    )

    handler = TelegramBot(
        english_config,
        MagicMock(),
        command_service=service,
    )

    update = _make_update(123)

    await handler.handle_cleanup(update, MagicMock())

    assert update.message.reply_text.await_args_list[0].args[0] == (handler._ui["cleaning_up"])
    assert update.message.reply_text.await_args_list[1].args[0] == ("Cleanup completed.")

    service.check_access.assert_called_once_with(123)
    service.cleanup.assert_awaited_once_with(
        123,
        access_checked=True,
    )


# ---------------------------------------------------------------------------
# handle_status
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_status_uses_output_language(english_config, mock_logger):
    """handle_status status message respects output_language."""
    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    update = _make_update(123456789)

    await handler.handle_status(update, MagicMock())

    status_text = update.message.reply_text.call_args[0][0]
    assert "Telebrief Status" in status_text
    assert "Provider" in status_text
    assert "Model" in status_text
    assert "Enabled" in status_text or "Disabled" in status_text
    # No Russian
    assert "Статус Telebrief" not in status_text
    assert "Провайдер" not in status_text
    assert "Включена" not in status_text


# ---------------------------------------------------------------------------
# handle_help
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_help_uses_output_language(english_config, mock_logger):
    """handle_help text respects output_language."""
    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    update = _make_update(123456789)

    await handler.handle_help(update, MagicMock())

    help_text = update.message.reply_text.call_args[0][0]
    assert "Commands:" in help_text
    assert "Automatic mode:" in help_text
    assert "Features:" in help_text
    # No Russian structural labels
    assert "Команды:" not in help_text
    assert "Автоматический режим:" not in help_text
    assert "Возможности:" not in help_text


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_handle_digest_rate_limited(english_config):
    """Digest handler replies when the command service rate limits the user."""
    service = _make_command_service()
    service.check_access.return_value = CommandResult(
        status=CommandStatus.RATE_LIMITED,
        message="Please wait before trying again.",
    )

    handler = TelegramBot(
        english_config,
        MagicMock(),
        command_service=service,
    )

    update = _make_update(123)

    await handler.handle_digest(update, MagicMock())

    update.message.reply_text.assert_awaited_once_with("Please wait before trying again.")

    service.digest.assert_not_awaited()


@pytest.mark.asyncio
async def test_handle_cleanup_rate_limited(english_config):
    """Cleanup handler replies when the command service rate limits the user."""
    service = _make_command_service()
    service.check_access.return_value = CommandResult(
        status=CommandStatus.RATE_LIMITED,
        message="Please wait before trying again.",
    )

    handler = TelegramBot(
        english_config,
        MagicMock(),
        command_service=service,
    )

    update = _make_update(123)

    await handler.handle_cleanup(update, MagicMock())

    update.message.reply_text.assert_awaited_once_with("Please wait before trying again.")

    service.cleanup.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_rate_limit_message_uses_configured_language(
    sample_config,
    mock_logger,
):
    """Rate limit message is sent in the configured language."""
    service = _make_command_service()
    service.check_access.return_value = CommandResult(
        status=CommandStatus.RATE_LIMITED,
        message="Пожалуйста, подождите перед повторной попыткой.",
    )

    handler = TelegramBot(
        sample_config,
        mock_logger,
        command_service=service,
    )
    update = _make_update(123456789)

    await handler.handle_digest(update, MagicMock())

    update.message.reply_text.assert_awaited_once_with(
        "Пожалуйста, подождите перед повторной попыткой."
    )

    service.digest.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_status_not_rate_limited(english_config, mock_logger):
    """/status is not rate limited — can be called rapidly."""
    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    update = _make_update(123456789)

    await handler.handle_status(update, MagicMock())
    update.message.reply_text.reset_mock()
    await handler.handle_status(update, MagicMock())

    # Second call should still get the status message, not a rate limit
    texts = [call[0][0] for call in update.message.reply_text.call_args_list]
    assert any("Telebrief Status" in t for t in texts)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_help_not_rate_limited(english_config, mock_logger):
    """/help is not rate limited — can be called rapidly."""
    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    update = _make_update(123456789)

    await handler.handle_help(update, MagicMock())
    update.message.reply_text.reset_mock()
    await handler.handle_help(update, MagicMock())

    # Second call should still get the help message
    texts = [call[0][0] for call in update.message.reply_text.call_args_list]
    assert any("Commands:" in t for t in texts)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_cleanup_rate_limited(
    english_config,
    mock_logger,
):
    """Cleanup handler replies when the command service rate limits the user."""
    service = _make_command_service()
    service.check_access.return_value = CommandResult(
        status=CommandStatus.RATE_LIMITED,
        message="Please wait before trying again.",
    )

    handler = TelegramBot(
        english_config,
        mock_logger,
        command_service=service,
    )
    update = _make_update(123456789)

    await handler.handle_cleanup(update, MagicMock())

    update.message.reply_text.assert_awaited_once_with("Please wait before trying again.")

    service.cleanup.assert_not_awaited()


# ---------------------------------------------------------------------------
# Additional branch coverage
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_setup_application(sample_config, mock_logger):
    """setup_application registers all bot command handlers."""
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())

    mock_app = MagicMock()

    with patch.object(telegram_bot.Application, "builder") as mock_builder:
        builder = MagicMock()
        builder.token.return_value = builder
        builder.request.return_value = builder
        builder.get_updates_request.return_value = builder
        builder.build.return_value = mock_app
        mock_builder.return_value = builder

        result = handler.setup_application()

    assert result is mock_app
    assert handler.app is mock_app
    assert mock_app.add_handler.call_count == 33
    assert any(call.kwargs.get("group") == 1 for call in mock_app.add_handler.call_args_list)
    assert any(call.kwargs.get("group") == 2 for call in mock_app.add_handler.call_args_list)
    mock_logger.info.assert_called_once_with("Bot command handlers registered")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_setup_bot_menu_without_application(sample_config, mock_logger):
    """setup_bot_menu warns when the application is not initialized."""
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())

    await handler.setup_bot_menu()

    mock_logger.warning.assert_called_once_with(
        "Application not initialized, cannot set up bot menu"
    )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_setup_bot_menu_exception(sample_config, mock_logger):
    """setup_bot_menu logs an error when Telegram rejects the command menu."""
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())

    mock_app = MagicMock()
    mock_app.bot.set_my_commands = AsyncMock(
        side_effect=telegram_bot.TelegramError("Telegram error")
    )
    handler.app = mock_app

    await handler.setup_bot_menu()

    mock_logger.error.assert_called_once_with("Failed to set up bot menu: Telegram error")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_digest_without_user(sample_config, mock_logger):
    """handle_digest returns when the update has no effective user."""
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())

    update = _make_update(123456789)
    update.effective_user = None

    await handler.handle_digest(update, MagicMock())

    update.message.reply_text.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_digest_without_message(sample_config, mock_logger):
    """handle_digest returns when the update has no message."""
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())

    update = _make_update(123456789)
    update.message = None

    await handler.handle_digest(update, MagicMock())


@pytest.mark.asyncio
async def test_handle_digest_unauthorized(english_config):
    """Digest handler ignores unauthorized users."""
    service = _make_command_service()
    service.check_access.return_value = CommandResult(
        status=CommandStatus.UNAUTHORIZED,
        message="",
    )

    handler = TelegramBot(
        english_config,
        MagicMock(),
        command_service=service,
    )

    update = _make_update(456)

    await handler.handle_digest(update, MagicMock())

    update.message.reply_text.assert_not_awaited()
    service.digest.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_digest_exception(
    sample_config,
    mock_logger,
):
    """handle_digest forwards an error returned by the command service."""
    sample_config.settings.target_user_id = 123

    service = _make_command_service()
    service.digest.return_value = CommandResult(
        status=CommandStatus.ERROR,
        message="An error occurred while generating the digest.",
    )

    handler = TelegramBot(
        sample_config,
        mock_logger,
        command_service=service,
    )
    update = _make_update(123)

    await handler.handle_digest(update, MagicMock())

    assert (
        update.message.reply_text.await_args_list[0].args[0] == (handler._ui["generating_digest"])
    )
    assert update.message.reply_text.await_args_list[1].args[0] == (
        "An error occurred while generating the digest."
    )

    service.digest.assert_awaited_once_with(
        123,
        access_checked=True,
    )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_cleanup_without_user(sample_config, mock_logger):
    """handle_cleanup returns when the update has no effective user."""
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())

    update = _make_update(123456789)
    update.effective_user = None

    await handler.handle_cleanup(update, MagicMock())

    update.message.reply_text.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_cleanup_without_message(sample_config, mock_logger):
    """handle_cleanup returns when the update has no message."""
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())

    update = _make_update(123456789)
    update.message = None

    await handler.handle_cleanup(update, MagicMock())


@pytest.mark.asyncio
async def test_handle_cleanup_unauthorized(english_config):
    """Cleanup handler ignores unauthorized users."""
    service = _make_command_service()
    service.check_access.return_value = CommandResult(
        status=CommandStatus.UNAUTHORIZED,
        message="",
    )

    handler = TelegramBot(
        english_config,
        MagicMock(),
        command_service=service,
    )

    update = _make_update(456)

    await handler.handle_cleanup(update, MagicMock())

    update.message.reply_text.assert_not_awaited()
    service.cleanup.assert_not_awaited()


@pytest.mark.asyncio
async def test_handle_cleanup_failure(english_config):
    """Cleanup handler forwards a cleanup error result."""
    service = _make_command_service()
    service.cleanup.return_value = CommandResult(
        status=CommandStatus.ERROR,
        message="Some digests could not be removed.",
    )

    handler = TelegramBot(
        english_config,
        MagicMock(),
        command_service=service,
    )

    update = _make_update(123)

    await handler.handle_cleanup(update, MagicMock())

    assert update.message.reply_text.await_args_list[0].args[0] == (handler._ui["cleaning_up"])
    assert update.message.reply_text.await_args_list[1].args[0] == (
        "Some digests could not be removed."
    )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_cleanup_exception(
    sample_config,
    mock_logger,
):
    """handle_cleanup forwards an error returned by the command service."""
    sample_config.settings.target_user_id = 123

    service = _make_command_service()
    service.cleanup.return_value = CommandResult(
        status=CommandStatus.ERROR,
        message="An error occurred during cleanup.",
    )

    handler = TelegramBot(
        sample_config,
        mock_logger,
        command_service=service,
    )
    update = _make_update(123)

    await handler.handle_cleanup(update, MagicMock())

    assert update.message.reply_text.await_args_list[0].args[0] == (handler._ui["cleaning_up"])
    assert update.message.reply_text.await_args_list[1].args[0] == (
        "An error occurred during cleanup."
    )

    service.cleanup.assert_awaited_once_with(
        123,
        access_checked=True,
    )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_status_without_user(sample_config, mock_logger):
    """handle_status returns when the update has no effective user."""
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())

    update = _make_update(123456789)
    update.effective_user = None

    await handler.handle_status(update, MagicMock())

    update.message.reply_text.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_status_without_message(sample_config, mock_logger):
    """handle_status returns when the update has no message."""
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())

    update = _make_update(123456789)
    update.message = None

    await handler.handle_status(update, MagicMock())


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_status_unauthorized(
    sample_config,
    mock_logger,
):
    """handle_status silently ignores unauthorized users."""
    sample_config.settings.target_user_id = 123

    service = _make_command_service()
    service.status.return_value = CommandResult(
        status=CommandStatus.UNAUTHORIZED,
        message="",
    )

    handler = TelegramBot(
        sample_config,
        mock_logger,
        command_service=service,
    )
    update = _make_update(456)

    await handler.handle_status(update, MagicMock())

    update.message.reply_text.assert_not_awaited()
    service.status.assert_called_once_with(456)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_status_displays_command_service_result(sample_config, mock_logger):
    """handle_status displays the status prepared by the application service."""
    sample_config.settings.target_user_id = 123
    service = _make_command_service()
    service.status.return_value = CommandResult(
        status=CommandStatus.SUCCESS,
        message="Next digest: 2026-09-07 08:00:00 UTC",
    )

    handler = TelegramBot(sample_config, mock_logger, command_service=service)
    update = _make_update(123)

    await handler.handle_status(update, MagicMock())

    service.status.assert_called_once_with(123)
    status_text = update.message.reply_text.call_args.args[0]
    assert "2026-09-07 08:00:00 UTC" in status_text


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_help_without_user(sample_config, mock_logger):
    """handle_help returns when the update has no effective user."""
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())

    update = _make_update(123456789)
    update.effective_user = None

    await handler.handle_help(update, MagicMock())

    update.message.reply_text.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_help_without_message(sample_config, mock_logger):
    """handle_help returns when the update has no message."""
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())

    update = _make_update(123456789)
    update.message = None

    await handler.handle_help(update, MagicMock())


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_help_unauthorized(sample_config, mock_logger):
    """handle_help silently ignores unauthorized users."""
    sample_config.settings.target_user_id = 123

    service = _make_command_service()
    service.help.return_value = CommandResult(
        status=CommandStatus.UNAUTHORIZED,
        message="",
    )
    handler = TelegramBot(sample_config, mock_logger, service)
    update = _make_update(456)

    await handler.handle_help(update, MagicMock())

    update.message.reply_text.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_run_without_application(sample_config, mock_logger):
    """run initializes the application when needed."""
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())

    mock_app = MagicMock()
    mock_app.initialize = AsyncMock()
    mock_app.start = AsyncMock()
    mock_app.bot.get_updates = AsyncMock(return_value=[])

    def setup_application():
        handler.app = mock_app
        return mock_app

    with patch.object(handler, "setup_application", side_effect=setup_application) as mock_setup:
        with patch.object(handler, "setup_bot_menu", new=AsyncMock()):
            await handler.run()

    mock_setup.assert_called_once()
    mock_app.initialize.assert_awaited_once()
    mock_app.start.assert_awaited_once()
    assert handler._polling_task is not None
    handler._polling_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await handler._polling_task


@pytest.mark.unit
@pytest.mark.asyncio
async def test_run_application_initialization_failure(sample_config, mock_logger):
    """run raises when application construction fails."""
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())

    with patch.object(handler, "setup_application", return_value=None):
        with pytest.raises(RuntimeError, match="Application failed to initialize"):
            await handler.run()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_stop_running_application(sample_config, mock_logger):
    """stop shuts down a running bot application."""
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())

    mock_app = MagicMock()
    mock_app = MagicMock()
    mock_app.running = True
    mock_app.stop = AsyncMock()
    mock_app.shutdown = AsyncMock()
    handler.app = mock_app

    await handler.stop()

    mock_app.stop.assert_awaited_once()
    mock_app.shutdown.assert_awaited_once()
    mock_logger.info.assert_called_once_with("Stopping bot...")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_stop_without_application(sample_config, mock_logger):
    """stop does nothing when no application exists."""
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())

    await handler.stop()

    mock_logger.info.assert_not_called()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_stop_without_updater(sample_config, mock_logger):
    """stop shuts down a constructed application even without an updater."""
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())

    mock_app = MagicMock()
    mock_app.running = False
    mock_app.stop = AsyncMock()
    mock_app.shutdown = AsyncMock()
    handler.app = mock_app

    await handler.stop()

    mock_app.shutdown.assert_awaited_once()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_poll_once_ingests_processes_and_checkpoints_in_order(
    sample_config,
    mock_logger,
):
    events = []
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())
    update = MagicMock()
    update.update_id = 42
    app = MagicMock()
    app.bot.get_updates = AsyncMock(return_value=[update])

    async def ingest(received):
        assert received is update
        events.append("ingest")

    async def process(received):
        assert received is update
        events.append("process")

    async def checkpoint(update_id):
        assert update_id == 42
        events.append("checkpoint")
        return update_id

    handler.app = app
    handler.update_ingestor = MagicMock()
    handler.update_ingestor.handle_update = AsyncMock(side_effect=ingest)
    handler.update_checkpoint = MagicMock()
    handler.update_checkpoint.advance = AsyncMock(side_effect=checkpoint)
    app.process_update = AsyncMock(side_effect=process)

    last_update_id = await handler._poll_once(40, ["message"])

    assert last_update_id == 42
    assert events == ["ingest", "process", "checkpoint"]
    app.bot.get_updates.assert_awaited_once_with(
        offset=41,
        timeout=30,
        read_timeout=35,
        allowed_updates=["message"],
    )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_poll_updates_requests_callback_queries(sample_config, mock_logger):
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())
    handler.app = MagicMock()
    handler._stop_polling = asyncio.Event()

    async def stop_after_one_poll(last_update_id, allowed_updates):
        handler._stop_polling.set()
        return last_update_id

    handler._poll_once = AsyncMock(side_effect=stop_after_one_poll)

    await handler._poll_updates()

    allowed_updates = handler._poll_once.await_args.args[1]
    assert "callback_query" in allowed_updates
    assert {"message", "edited_message", "channel_post", "edited_channel_post"}.issubset(
        allowed_updates
    )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_poll_once_does_not_checkpoint_when_ingestion_fails(
    sample_config,
    mock_logger,
):
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())
    update = MagicMock()
    update.update_id = 43
    app = MagicMock()
    app.bot.get_updates = AsyncMock(return_value=[update])
    app.process_update = AsyncMock()
    handler.app = app
    handler.update_ingestor = MagicMock()
    handler.update_ingestor.handle_update = AsyncMock(side_effect=OSError("database unavailable"))
    handler.update_checkpoint = MagicMock()
    handler.update_checkpoint.advance = AsyncMock()

    with pytest.raises(OSError, match="database unavailable"):
        await handler._poll_once(42, ["message"])

    app.process_update.assert_not_awaited()
    handler.update_checkpoint.advance.assert_not_awaited()


def test_poll_retry_delay_respects_telegram_retry_after(sample_config, mock_logger):
    from telegram.error import RetryAfter

    handler = TelegramBot(sample_config, mock_logger, _make_command_service())
    assert handler._poll_retry_delay(RuntimeError(), 1) == 1.0
    assert handler._poll_retry_delay(RuntimeError(), 5) == 16.0
    assert handler._poll_retry_delay(RetryAfter(45), 2) == 45.0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_partial_batch_failure_retries_from_last_durable_checkpoint(
    sample_config,
    mock_logger,
):
    handler = TelegramBot(sample_config, mock_logger, _make_command_service())
    first, second = MagicMock(), MagicMock()
    first.update_id, second.update_id = 41, 42
    app = MagicMock()
    app.bot.get_updates = AsyncMock(side_effect=[[first, second], [second]])
    app.process_update = AsyncMock()
    handler.app = app
    ingestor = MagicMock()
    ingestor.handle_update = AsyncMock(
        side_effect=[None, OSError("temporary storage failure"), None]
    )
    handler.update_ingestor = ingestor
    checkpoint = MagicMock()
    checkpoint.advance = AsyncMock(side_effect=lambda update_id: update_id)
    handler.update_checkpoint = checkpoint

    with pytest.raises(OSError, match="temporary storage failure"):
        await handler._poll_once(40, ["message"])

    assert handler._last_update_id == 41
    assert checkpoint.advance.await_args_list[0].args == (41,)
    assert (
        app.process_update.await_args_list == [pytest.call(first)]
        if hasattr(pytest, "call")
        else app.process_update.await_count == 1
    )

    await handler._poll_once(handler._last_update_id, ["message"])

    assert handler._last_update_id == 42
    assert app.bot.get_updates.await_args_list[1].kwargs["offset"] == 42
    assert checkpoint.advance.await_args_list[-1].args == (42,)


@pytest.mark.asyncio
async def test_export_command_queues_for_requesting_user(english_config, mock_logger):
    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    handler.export_jobs = MagicMock()
    handler.export_jobs.create_job = AsyncMock(return_value=MagicMock(export_id="export-123"))
    handler.export_deliveries = MagicMock()
    update = _make_update(7654321)

    await handler.handle_export(update, MagicMock())

    args, kwargs = handler.export_jobs.create_job.await_args
    assert args[0] == 7654321
    assert kwargs["retention_start_at"]
    assert "export-123" in update.message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_export_status_is_owner_scoped(english_config, mock_logger):
    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    handler.export_jobs = MagicMock()
    handler.export_deliveries = MagicMock()
    handler.export_jobs.get_latest_job = AsyncMock(
        return_value=MagicMock(
            id="job-1",
            export_id="export-1",
            state=MagicMock(value="ready"),
            created_at="2026-12-02T10:00:00Z",
            expires_at="2026-12-03T10:00:00Z",
        )
    )
    handler.export_deliveries.list_attempts = AsyncMock(return_value=())
    update = _make_update(7654321)

    await handler.handle_export_status(update, MagicMock())

    handler.export_jobs.get_latest_job.assert_awaited_once_with(7654321)
    handler.export_deliveries.list_attempts.assert_awaited_once_with("job-1", 7654321)
    assert "export-1" in update.message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_cancel_export_only_targets_callers_active_job(english_config, mock_logger):
    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    handler.export_jobs = MagicMock()
    handler.export_deliveries = MagicMock()
    handler.export_jobs.get_active_job = AsyncMock(
        return_value=MagicMock(id="job-1", export_id="export-1")
    )
    handler.export_jobs.cancel_queued_job = AsyncMock(return_value=MagicMock(export_id="export-1"))
    update = _make_update(7654321)

    await handler.handle_cancel_export(update, MagicMock())

    handler.export_jobs.get_active_job.assert_awaited_once_with(7654321)
    handler.export_jobs.cancel_queued_job.assert_awaited_once_with("job-1", 7654321)
    assert "cancelled" in update.message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_export_recovery_never_resends_unknown_delivery(english_config, mock_logger):
    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    handler.export_jobs = MagicMock()
    handler.export_deliveries = MagicMock()
    handler.export_jobs.get_latest_job = AsyncMock(
        return_value=MagicMock(id="job-1", export_id="export-1")
    )
    handler.export_deliveries.list_attempts = AsyncMock(
        return_value=(MagicMock(outcome=MagicMock(value="delivery_unknown")),)
    )
    handler.export_deliveries.reconcile_received_attempt = AsyncMock()
    update = _make_update(7654321)

    await handler.handle_export_recovery(update, MagicMock())

    reply = update.message.reply_text.await_args.args[0]
    assert "reply to the exact export document" in reply
    handler.export_deliveries.list_attempts.assert_awaited_once_with("job-1", 7654321)
    handler.export_deliveries.reconcile_received_attempt.assert_not_awaited()


@pytest.mark.asyncio
async def test_export_recovery_reconciles_only_matching_bot_document(english_config, mock_logger):
    from datetime import datetime, timezone
    from types import SimpleNamespace

    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    handler.export_jobs = MagicMock()
    handler.export_deliveries = MagicMock()
    handler.export_jobs.get_latest_job = AsyncMock(
        return_value=MagicMock(id="job-1", export_id="export-1")
    )
    attempt = MagicMock(
        id="attempt-1",
        outcome=MagicMock(value="delivery_unknown"),
        document_kind=MagicMock(value="primary"),
    )
    handler.export_deliveries.list_attempts = AsyncMock(return_value=(attempt,))
    handler.export_deliveries.reconcile_received_attempt = AsyncMock(return_value=attempt)
    update = _make_update(7654321)
    update.effective_chat.id = 7654321
    update.message.reply_to_message = SimpleNamespace(
        document=SimpleNamespace(file_name="export.zip", file_id="file-1"),
        from_user=SimpleNamespace(id=9000),
        chat=SimpleNamespace(id=7654321),
        message_id=1234,
        caption="Your ChatBrief export is ready. Export ID: export-1",
        date=datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc),
    )
    context = MagicMock()
    context.bot.id = 9000

    await handler.handle_export_recovery(update, context)

    handler.export_deliveries.reconcile_received_attempt.assert_awaited_once_with(
        "attempt-1",
        7654321,
        telegram_chat_id=7654321,
        telegram_message_id=1234,
        telegram_file_id="file-1",
        delivered_at="2026-12-02T10:00:00+00:00",
    )
    assert "receipt is now recorded" in update.message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_export_recovery_rejects_bot_document_for_another_export(english_config, mock_logger):
    from datetime import datetime, timezone
    from types import SimpleNamespace

    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    handler.export_jobs = MagicMock()
    handler.export_deliveries = MagicMock()
    handler.export_jobs.get_latest_job = AsyncMock(
        return_value=MagicMock(id="job-1", export_id="export-1")
    )
    attempt = MagicMock(
        id="attempt-1",
        outcome=MagicMock(value="delivery_unknown"),
        document_kind=MagicMock(value="primary"),
    )
    handler.export_deliveries.list_attempts = AsyncMock(return_value=(attempt,))
    handler.export_deliveries.reconcile_received_attempt = AsyncMock()
    update = _make_update(7654321)
    update.effective_chat.id = 7654321
    update.message.reply_to_message = SimpleNamespace(
        document=SimpleNamespace(file_name="export.zip", file_id="file-1"),
        from_user=SimpleNamespace(id=9000),
        chat=SimpleNamespace(id=7654321),
        message_id=1234,
        caption="Your ChatBrief export is ready. Export ID: export-another-user-job",
        date=datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc),
    )
    context = MagicMock()
    context.bot.id = 9000

    await handler.handle_export_recovery(update, context)

    handler.export_deliveries.reconcile_received_attempt.assert_not_awaited()
    assert "not the matching export document" in update.message.reply_text.await_args.args[0]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_digest_schedule_starts_interactive_wizard(english_config, mock_logger):
    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    handler.digest_schedules = MagicMock()
    handler.source_management = MagicMock()
    handler.source_management.ensure_user = AsyncMock()
    update = _make_update(777)
    update.effective_chat.type = "private"
    context = MagicMock()
    context.args = []
    context.user_data = {}

    await handler.handle_digest_schedule(update, context)

    handler.source_management.ensure_user.assert_awaited_once_with(777)
    assert context.user_data["digest_schedule_step"] == "cadence"
    assert context.user_data["digest_schedule_draft"] == {}
    kwargs = update.message.reply_text.await_args.kwargs
    assert "How often" in update.message.reply_text.await_args.args[0]
    buttons = kwargs["reply_markup"].inline_keyboard
    assert buttons[0][0].text == "Daily"
    assert buttons[0][1].text == "Weekly"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_schedule_wizard_weekly_to_day_to_hour_to_minute(english_config, mock_logger):
    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    update = MagicMock()
    update.callback_query.answer = AsyncMock()
    update.callback_query.edit_message_text = AsyncMock()
    update.callback_query.edit_message_reply_markup = AsyncMock()
    update.effective_user.id = 778
    update.effective_chat.type = "private"
    context = MagicMock()
    context.user_data = {"digest_schedule_draft": {}, "digest_schedule_step": "cadence"}

    update.callback_query.data = "dsch:cadence:weekly"
    await handler.handle_digest_schedule_callback(update, context)
    assert context.user_data["digest_schedule_draft"]["cadence"] == "weekly"
    assert "Which day" in update.callback_query.edit_message_text.await_args.args[0]

    update.callback_query.data = "dsch:weekday:6"
    await handler.handle_digest_schedule_callback(update, context)
    assert context.user_data["digest_schedule_draft"]["weekday"] == "Sunday"
    assert context.user_data["digest_schedule_step"] == "hour"

    update.callback_query.data = "dsch:hour:08"
    await handler.handle_digest_schedule_callback(update, context)
    assert context.user_data["digest_schedule_draft"]["hour"] == 8
    assert context.user_data["digest_schedule_step"] == "minute"

    update.callback_query.data = "dsch:minute:30"
    await handler.handle_digest_schedule_callback(update, context)
    assert context.user_data["digest_schedule_draft"]["local_time"] == "08:30"
    assert context.user_data["digest_schedule_step"] == "region"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_schedule_wizard_region_city_and_confirm(english_config, mock_logger):
    from chatbrief.application_storage import DigestSchedule

    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    handler.digest_schedules = MagicMock()
    handler.digest_schedules.configure = AsyncMock(
        return_value=DigestSchedule(
            telegram_user_id=779,
            enabled=True,
            cadence="daily",
            local_time="08:30",
            timezone="Europe/Berlin",
            weekday=None,
            next_run_at="2026-12-03T07:30:00+00:00",
            last_run_at=None,
            updated_at="2026-12-02T00:00:00+00:00",
        )
    )
    handler.source_management = MagicMock()
    handler.source_management.ensure_user = AsyncMock()
    update = MagicMock()
    update.callback_query.answer = AsyncMock()
    update.callback_query.edit_message_text = AsyncMock()
    update.effective_user.id = 779
    update.effective_chat.type = "private"
    context = MagicMock()
    context.user_data = {
        "digest_schedule_step": "region",
        "digest_schedule_draft": {"cadence": "daily", "local_time": "08:30"},
    }

    update.callback_query.data = "dsch:region:Europe"
    await handler.handle_digest_schedule_callback(update, context)
    assert context.user_data["digest_schedule_draft"]["region"] == "Europe"
    city_buttons = update.callback_query.edit_message_text.await_args.kwargs[
        "reply_markup"
    ].inline_keyboard
    assert any(button.text == "Berlin" for row in city_buttons for button in row)

    update.callback_query.data = "dsch:zone:Europe/Berlin"
    await handler.handle_digest_schedule_callback(update, context)
    assert context.user_data["digest_schedule_step"] == "confirm"
    assert "Europe/Berlin" in update.callback_query.edit_message_text.await_args.args[0]

    update.callback_query.data = "dsch:confirm"
    await handler.handle_digest_schedule_callback(update, context)
    handler.digest_schedules.configure.assert_awaited_once_with(
        779, "daily", "08:30", "Europe/Berlin", weekday=None
    )
    assert "digest_schedule_draft" not in context.user_data


@pytest.mark.unit
@pytest.mark.asyncio
async def test_schedule_wizard_custom_time_validation(english_config, mock_logger):
    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    update = MagicMock()
    update.message.reply_text = AsyncMock()
    update.message.text = "25:90"
    update.effective_user.id = 780
    context = MagicMock()
    context.user_data = {"digest_schedule_step": "custom_time", "digest_schedule_draft": {}}

    await handler.handle_digest_schedule_text(update, context)
    assert "valid 24-hour time" in update.message.reply_text.await_args.args[0]
    assert "local_time" not in context.user_data["digest_schedule_draft"]

    update.message.text = "08:35"
    await handler.handle_digest_schedule_text(update, context)
    assert context.user_data["digest_schedule_draft"]["local_time"] == "08:35"
    assert context.user_data["digest_schedule_step"] == "region"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_schedule_wizard_cancel_discards_draft_without_changing_saved_schedule(
    english_config, mock_logger
):
    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    handler.digest_schedules = MagicMock()
    handler.digest_schedules.configure = AsyncMock()
    update = MagicMock()
    update.callback_query.answer = AsyncMock()
    update.callback_query.edit_message_text = AsyncMock()
    update.effective_user.id = 782
    update.effective_chat.type = "private"
    context = MagicMock()
    context.user_data = {
        "digest_schedule_step": "confirm",
        "digest_schedule_draft": {
            "cadence": "weekly",
            "weekday": "Sunday",
            "local_time": "08:30",
            "timezone": "Europe/Berlin",
        },
    }

    update.callback_query.data = "dsch:cancel"
    await handler.handle_digest_schedule_callback(update, context)

    handler.digest_schedules.configure.assert_not_awaited()
    assert "digest_schedule_draft" not in context.user_data
    assert "digest_schedule_step" not in context.user_data
    assert (
        "saved schedule was not changed"
        in update.callback_query.edit_message_text.await_args.args[0]
    )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_digest_schedule_disables_user_schedule(english_config, mock_logger):
    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    handler.digest_schedules = MagicMock()
    handler.digest_schedules.disable = AsyncMock(return_value=True)
    handler.source_management = MagicMock()
    handler.source_management.ensure_user = AsyncMock()
    update = _make_update(778)
    update.effective_chat.type = "private"
    context = MagicMock()
    context.args = ["off"]

    await handler.handle_digest_schedule(update, context)

    handler.digest_schedules.disable.assert_awaited_once_with(778)
    assert "schedule is disabled" in update.message.reply_text.await_args.args[0]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_handle_digest_schedule_ignores_legacy_argument_configuration(
    english_config, mock_logger
):
    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    handler.digest_schedules = MagicMock()
    handler.digest_schedules.configure = AsyncMock()
    handler.source_management = MagicMock()
    handler.source_management.ensure_user = AsyncMock()
    update = _make_update(781)
    update.effective_chat.type = "private"
    context = MagicMock()
    context.args = ["daily", "08:30", "Europe/Berlin"]
    context.user_data = {}

    await handler.handle_digest_schedule(update, context)

    handler.digest_schedules.configure.assert_not_awaited()
    assert context.user_data["digest_schedule_step"] == "cadence"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_subjects_new_starts_group_creation_wizard(english_config, mock_logger):
    """The /subjects new shortcut asks for a group name without touching archive schedules."""
    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    handler.subject_digests = MagicMock()
    update = _make_update(501)
    update.effective_chat.type = "private"
    context = MagicMock()
    context.args = ["new"]
    context.user_data = {}

    await handler.handle_subjects(update, context)

    assert context.user_data["subject_digest_step"] == "create"
    update.message.reply_text.assert_awaited_once()
    assert "name for the new subject group" in update.message.reply_text.await_args.args[0]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_subject_text_creates_group_with_ai_default(english_config, mock_logger):
    """A submitted name creates an AI-mode group and clears the wizard state."""
    from types import SimpleNamespace

    handler = TelegramBot(english_config, mock_logger, _make_command_service())
    handler.subject_digests = MagicMock()
    handler.subject_digests.create_group = AsyncMock(
        return_value=SimpleNamespace(name="Technology", delivery_mode="ai")
    )
    update = _make_update(501)
    update.effective_chat.type = "private"
    update.message.text = "Technology"
    context = MagicMock()
    context.user_data = {"subject_digest_step": "create"}

    await handler.handle_subject_text(update, context)

    handler.subject_digests.create_group.assert_awaited_once_with(501, "Technology")
    assert "subject_digest_step" not in context.user_data
    assert "AI mode" in update.message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_backfill_runs_only_for_configured_owner_in_private_chat(english_config, mock_logger):
    ingestor = MagicMock()
    ingestor.backfill = AsyncMock(return_value=7)
    handler = TelegramBot(
        english_config, mock_logger, _make_command_service(), history_ingestor=ingestor
    )
    update = _make_update(english_config.settings.target_user_id)
    update.effective_chat.type = "private"
    context = MagicMock()
    context.args = ["12"]

    await handler.handle_backfill(update, context)

    ingestor.backfill.assert_awaited_once_with(12, english_config.settings.max_messages_per_channel)
    assert "7 messages" in update.message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_backfill_rejects_non_owner(english_config, mock_logger):
    ingestor = MagicMock()
    ingestor.backfill = AsyncMock()
    handler = TelegramBot(
        english_config, mock_logger, _make_command_service(), history_ingestor=ingestor
    )
    update = _make_update(english_config.settings.target_user_id + 1)
    update.effective_chat.type = "private"

    await handler.handle_backfill(update, MagicMock(args=[]))

    ingestor.backfill.assert_not_awaited()
    assert "Only the configured account" in update.message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_backfill_rejects_invalid_hours(english_config, mock_logger):
    ingestor = MagicMock()
    ingestor.backfill = AsyncMock()
    handler = TelegramBot(
        english_config, mock_logger, _make_command_service(), history_ingestor=ingestor
    )
    update = _make_update(english_config.settings.target_user_id)
    update.effective_chat.type = "private"

    await handler.handle_backfill(update, MagicMock(args=["721"]))

    ingestor.backfill.assert_not_awaited()
    assert "between 1 and 720" in update.message.reply_text.await_args.args[0]
