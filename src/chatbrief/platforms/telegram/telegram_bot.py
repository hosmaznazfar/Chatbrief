"""
Telegram bot command handlers.
"""

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import available_timezones

from telegram import Bot as TelegramApiBot
from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MessageOriginChannel,
    Update,
)
from telegram.error import BadRequest, Forbidden, TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
from telethon import utils as telethon_utils
from telethon.errors import SessionPasswordNeededError

from chatbrief.application_storage import (
    ActiveExportExistsError,
    DigestScheduleRepository,
    ExportDeliveryRepository,
    ExportJobState,
    ExportRepository,
    SourceAlreadyManagedError,
    SourceManagementFrozenError,
    SourceManagementRepository,
    SourceNotAuthorizedError,
    SourceType,
    SourceVisibility,
    SubjectDigestRepository,
    TelegramAccountSettingsRepository,
    TelegramUpdateCheckpointRepository,
    calculate_retention_start_at,
)
from chatbrief.commands.models import CommandStatus
from chatbrief.commands.protocols import CommandServiceProtocol
from chatbrief.config.models import Config
from chatbrief.platforms.telegram.history_ingestion import TelegramHistoryIngestor
from chatbrief.platforms.telegram.ingestion import TelegramUpdateIngestor
from chatbrief.platforms.telegram.network import telegram_http_request
from chatbrief.ui_strings import get_ui_strings


class TelegramBot:  # pylint: disable=too-many-instance-attributes
    """Telegram implementation of the bot interface."""

    def __init__(
        self,
        config: Config,
        logger: logging.Logger,
        command_service: CommandServiceProtocol,
        *,
        update_ingestor: TelegramUpdateIngestor | None = None,
        update_checkpoint: TelegramUpdateCheckpointRepository | None = None,
        source_management: SourceManagementRepository | None = None,
        export_jobs: ExportRepository | None = None,
        export_deliveries: ExportDeliveryRepository | None = None,
        digest_schedules: DigestScheduleRepository | None = None,
        subject_digests: SubjectDigestRepository | None = None,
        history_ingestor: TelegramHistoryIngestor | None = None,
        account_settings: TelegramAccountSettingsRepository | None = None,
    ) -> None:
        """
        Initialize the Telegram command handler.

        Args:
            config: Application configuration.
            logger: Logger instance.
            command_service: Application command service.
        """
        self.config = config
        self.logger = logger
        self.command_service = command_service
        self.update_ingestor = update_ingestor
        self.update_checkpoint = update_checkpoint
        self.source_management = source_management
        self.export_jobs = export_jobs
        self.export_deliveries = export_deliveries
        self.digest_schedules = digest_schedules
        self.subject_digests = subject_digests
        self.history_ingestor = history_ingestor
        self.account_settings = account_settings
        self.app: Application | None = None
        self._polling_task: asyncio.Task[None] | None = None
        self._last_update_id: int | None = None
        self._stop_polling = asyncio.Event()
        self._ui = get_ui_strings(config.settings.output_language)

    @property
    def api_bot(self) -> TelegramApiBot:
        """Expose the configured application Bot API client to internal services."""
        if self.app is None:
            raise RuntimeError("Telegram application is not initialized")
        return self.app.bot

    def setup_application(self) -> Application:
        """
        Set up Telegram bot application.

        Returns:
            Configured Application instance.
        """
        request = telegram_http_request(self.config.proxy_url)
        updates_request = telegram_http_request(self.config.proxy_url)
        self.app = (
            Application.builder()
            .token(self.config.telegram_bot_token)
            .request(request)
            .get_updates_request(updates_request)
            .build()
        )

        self.app.add_handler(CommandHandler("digest", self.handle_digest))
        self.app.add_handler(CommandHandler("backfill", self.handle_backfill))
        self.app.add_handler(CommandHandler("subjects", self.handle_subjects))
        self.app.add_handler(CommandHandler("settings", self.handle_settings))
        self.app.add_handler(CommandHandler("channels", self.handle_channels))
        self.app.add_handler(CommandHandler("channel_status", self.handle_channels))
        self.app.add_handler(CommandHandler("sync_channels", self.handle_sync_channels))
        self.app.add_handler(
            CallbackQueryHandler(self.handle_account_settings_callback, pattern=r"^acct:")
        )
        self.app.add_handler(CallbackQueryHandler(self.handle_subject_callback, pattern=r"^subj:"))
        self.app.add_handler(
            MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_subject_text), group=2
        )
        self.app.add_handler(
            MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_account_settings_text),
            group=3,
        )
        self.app.add_handler(CommandHandler("digest_schedule", self.handle_digest_schedule))
        self.app.add_handler(
            CallbackQueryHandler(self.handle_digest_schedule_callback, pattern=r"^dsch:")
        )
        self.app.add_handler(
            CallbackQueryHandler(self.handle_source_wizard_callback, pattern=r"^srcwiz:")
        )
        self.app.add_handler(
            MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_digest_schedule_text)
        )
        self.app.add_handler(
            MessageHandler(filters.FORWARDED, self.handle_channel_batch_forward),
            group=0,
        )
        self.app.add_handler(
            MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_source_wizard_text),
            group=1,
        )
        self.app.add_handler(CommandHandler("export", self.handle_export))
        self.app.add_handler(CommandHandler("export_status", self.handle_export_status))
        self.app.add_handler(CommandHandler("cancel_export", self.handle_cancel_export))
        self.app.add_handler(CommandHandler("export_recovery", self.handle_export_recovery))
        self.app.add_handler(CommandHandler("subscribe", self.handle_subscribe))
        self.app.add_handler(CommandHandler("unsubscribe", self.handle_unsubscribe))
        self.app.add_handler(CommandHandler("sources", self.handle_sources))
        self.app.add_handler(CommandHandler("register_source", self.handle_register_source))
        self.app.add_handler(CommandHandler("register_channel", self.handle_register_channel))
        self.app.add_handler(CommandHandler("claim_source", self.handle_claim_source))
        self.app.add_handler(CommandHandler("share", self.handle_share))
        self.app.add_handler(CommandHandler("unshare", self.handle_unshare))
        self.app.add_handler(CommandHandler("cleanup", self.handle_cleanup))
        self.app.add_handler(CommandHandler("status", self.handle_status))
        self.app.add_handler(CommandHandler("help", self.handle_help))
        self.app.add_handler(CommandHandler("start", self.handle_help))

        self.logger.info("Bot command handlers registered")
        return self.app

    async def setup_bot_menu(self) -> None:
        """
        Set up the Telegram bot command menu.
        """
        if not self.app:
            self.logger.warning("Application not initialized, cannot set up bot menu")
            return

        commands = [
            BotCommand("start", self._ui["cmd_start_desc"]),
            BotCommand("digest", self._ui["cmd_digest_desc"]),
            BotCommand("backfill", "Import recent history from your linked Telegram account"),
            BotCommand("digest_schedule", "Set up your personal archive schedule"),
            BotCommand("subjects", "Manage scheduled subject digests"),
            BotCommand("settings", "Guided Telegram access and digest settings"),
            BotCommand("channels", "Guided channel list and access status"),
            BotCommand("channel_status", "Guided channel access status"),
            BotCommand("sync_channels", "Guided channel access recheck"),
            BotCommand("export", "Request an export of your subscribed sources"),
            BotCommand("export_status", "Check your current export status"),
            BotCommand("cancel_export", "Cancel a queued export"),
            BotCommand("export_recovery", "Get help with an uncertain document delivery"),
            BotCommand("subscribe", "Guided source subscription setup"),
            BotCommand("unsubscribe", "Choose a subscription to stop"),
            BotCommand("sources", "List your subscribed sources"),
            BotCommand("register_source", "Guided private-group registration"),
            BotCommand("register_channel", "Guided channel registration"),
            BotCommand("claim_source", "Claim management of a private source"),
            BotCommand("share", "Guided private-source access setup"),
            BotCommand("unshare", "Guided private-source access removal"),
            BotCommand("cleanup", self._ui["cmd_cleanup_desc"]),
            BotCommand("status", self._ui["cmd_status_desc"]),
            BotCommand("help", self._ui["cmd_help_desc"]),
        ]

        try:
            await self.app.bot.set_my_commands(commands)
            self.logger.info("✅ Bot command menu configured successfully")
        except TelegramError as e:
            self.logger.error(f"Failed to set up bot menu: {e}")

    @staticmethod
    def _is_administrator(member: object) -> bool:
        return getattr(member, "status", None) in {"administrator", "creator"}

    def _require_source_management(self) -> SourceManagementRepository:
        if self.source_management is None:
            raise RuntimeError("Telegram source management is not configured")
        return self.source_management

    async def _verify_bot_administrator(self, chat_id: int) -> None:
        """Require bot-admin status before relying on Bot API chat visibility."""
        bot = self.api_bot
        me = await bot.get_me()
        membership = await bot.get_chat_member(chat_id, me.id)
        if not self._is_administrator(membership):
            raise ValueError(
                "Add Chatbrief as a chat administrator so it can reliably receive messages."
            )

    async def _verify_user_administrator(self, chat_id: int, user_id: int) -> None:
        membership = await self.api_bot.get_chat_member(chat_id, user_id)
        if not self._is_administrator(membership):
            raise ValueError("Only a current Telegram chat administrator can perform this action.")

    @staticmethod
    def _source_type(chat_type: str) -> SourceType:
        try:
            return SourceType(chat_type)
        except ValueError as error:
            raise ValueError(
                "Only Telegram channels, groups, and supergroups are supported."
            ) from error

    async def _registration_target(self, update: Update):
        """Resolve an in-group target or a channel post forwarded into the bot DM."""
        chat = update.effective_chat
        if chat is None or update.message is None:
            raise ValueError("This command needs a Telegram message.")
        if chat.type in {"group", "supergroup"}:
            if chat.username:
                raise ValueError(
                    "This group is public. Subscribe with /subscribe @username instead."
                )
            return chat
        if chat.type == "private" and update.message.reply_to_message is not None:
            origin = update.message.reply_to_message.forward_origin
            if isinstance(origin, MessageOriginChannel):
                return origin.chat
        raise ValueError(
            "For a private group, run this command inside that group. For a channel, "
            "forward one of its posts to this bot and reply to that forwarded post "
            "with the command."
        )

    async def _subscribe_public(self, username: str, user_id: int):
        repository = self._require_source_management()
        chat = await self.api_bot.get_chat(username)
        if chat.type not in {"channel", "group", "supergroup"} or not chat.username:
            raise ValueError(
                "Only public Telegram channels, groups, or supergroups can be discovered "
                "by username."
            )
        await self._verify_bot_administrator(chat.id)
        return await repository.register_public_and_subscribe(
            str(chat.id),
            chat.title or chat.username,
            self._source_type(chat.type),
            user_id,
        )

    async def _subscribe_registered(self, value: str, user_id: int):
        repository = self._require_source_management()
        try:
            chat_id = int(value)
        except ValueError as error:
            raise ValueError("Use a public @username or a numeric Telegram chat ID.") from error
        source = await repository.get_source_by_platform_chat_id(str(chat_id))
        if source is None:
            raise ValueError(
                "That chat is not registered. Ask its administrator to register it first."
            )
        await self._verify_bot_administrator(chat_id)
        if source.visibility is SourceVisibility.PRIVATE:
            manager = await repository.get_manager(source.id)
            if manager is None or manager.state != "active":
                raise SourceManagementFrozenError(
                    "Private-source management is frozen until a current chat "
                    "administrator claims it."
                )
            try:
                await self._verify_user_administrator(chat_id, manager.telegram_user_id)
            except ValueError as error:
                await repository.freeze_manager(source.id, manager.telegram_user_id)
                raise SourceManagementFrozenError(
                    "The previous manager is no longer a chat administrator. A current "
                    "administrator must use /claim_source before new subscriptions are allowed."
                ) from error
            await repository.verify_manager(source.id, manager.telegram_user_id)
        await repository.confirm_bot_access(source.id)
        await repository.subscribe(user_id, source.id)
        return source

    async def handle_subscribe(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Subscribe to a public username or a previously authorized private chat ID."""
        if update.effective_user is None or update.message is None:
            return
        if update.effective_chat is None or update.effective_chat.type != "private":
            await update.message.reply_text(
                "Use /subscribe in your private conversation with Chatbrief."
            )
            return
        args = context.args or []
        if not args:
            if context.user_data is None:
                await update.message.reply_text(
                    "Guided source setup is unavailable in this bot session."
                )
                return
            context.user_data.pop("digest_schedule_draft", None)
            context.user_data.pop("digest_schedule_step", None)
            await update.message.reply_text(
                "What kind of source would you like to subscribe to?",
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                "Public source (@username)", callback_data="srcwiz:subscribe:public"
                            ),
                            InlineKeyboardButton(
                                "Registered source (chat ID)",
                                callback_data="srcwiz:subscribe:registered",
                            ),
                        ],
                        [InlineKeyboardButton("Cancel", callback_data="srcwiz:cancel")],
                    ]
                ),
            )
            context.user_data["source_wizard"] = {"step": "subscribe_kind"}
            return
        if len(args) != 1:
            await update.message.reply_text(
                "Choose one source: /subscribe @public_name or /subscribe <chat_id>"
            )
            return
        try:
            source = (
                await self._subscribe_public(args[0], update.effective_user.id)
                if args[0].startswith("@")
                else await self._subscribe_registered(args[0], update.effective_user.id)
            )
            await update.message.reply_text(
                f"Subscribed to {source.display_name}. New messages will be collected from "
                "now on; historical messages are not imported."
            )
        except SourceNotAuthorizedError as error:
            await update.message.reply_text(str(error))
        except TelegramError as error:
            self.logger.warning(
                "Telegram could not verify source subscription: %s", type(error).__name__
            )
            await update.message.reply_text(
                "Telegram could not verify bot access to that chat. Check that Chatbrief is "
                "an administrator and try again."
            )
        except ValueError as error:
            self.logger.info("Source subscription rejected: %s", type(error).__name__)
            await update.message.reply_text(str(error))

    async def handle_unsubscribe(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """End one of the requesting user's source subscriptions."""
        if update.effective_user is None or update.message is None:
            return
        repository = self._require_source_management()
        if update.effective_chat is None or update.effective_chat.type != "private":
            await update.message.reply_text(
                "Use /unsubscribe in your private conversation with Chatbrief."
            )
            return
        args = context.args or []
        if not args:
            if context.user_data is None:
                await update.message.reply_text(
                    "Guided source setup is unavailable in this bot session."
                )
                return
            context.user_data.pop("digest_schedule_draft", None)
            context.user_data.pop("digest_schedule_step", None)
            subscriptions = await repository.list_user_subscriptions(update.effective_user.id)
            if not subscriptions:
                await update.message.reply_text("You have no active subscriptions to remove.")
                return
            rows = [
                [
                    InlineKeyboardButton(
                        source.display_name[:55], callback_data=f"srcwiz:unsubscribe:{source.id}"
                    )
                ]
                for source, _ in subscriptions
            ]
            rows.append([InlineKeyboardButton("Cancel", callback_data="srcwiz:cancel")])
            context.user_data["source_wizard"] = {"step": "unsubscribe"}
            await update.message.reply_text(
                "Which subscription would you like to end?", reply_markup=InlineKeyboardMarkup(rows)
            )
            return
        if len(args) != 1:
            await update.message.reply_text(
                "Choose one subscription or use /unsubscribe without arguments."
            )
            return
        source = await repository.get_source_by_platform_chat_id(args[0])
        if source is None:
            await update.message.reply_text("That source is not registered.")
            return
        ended = await repository.unsubscribe(update.effective_user.id, source.id)
        await update.message.reply_text(
            f"Subscription to {source.display_name} ended."
            if ended
            else "You do not have an active subscription to that source."
        )

    async def handle_source_wizard_text(  # noqa: C901
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Consume text only when the user is in a source-management wizard step."""
        if update.message is None or update.effective_user is None or update.effective_chat is None:
            return
        if update.effective_chat.type != "private" or context.user_data is None:
            return
        draft = context.user_data.get("source_wizard")
        if not isinstance(draft, dict):
            return
        value = (update.message.text or "").strip()
        step = draft.get("step")
        if step in {"subscribe_public", "subscribe_registered"}:
            argument = value if step == "subscribe_public" else value
            if step == "subscribe_public" and not argument.startswith("@"):
                await update.message.reply_text(
                    "Enter a public Telegram username beginning with @."
                )
                return
            if step == "subscribe_registered" and not argument.lstrip("-").isdigit():
                await update.message.reply_text("Enter the numeric Telegram chat ID.")
                return
            context.user_data.pop("source_wizard", None)
            await self._complete_guided_subscribe(update, argument)
            return
        if step in {"share_source", "unshare_source"}:
            if not value.lstrip("-").isdigit():
                await update.message.reply_text("Enter a numeric Telegram chat ID.")
                return
            source = await self._require_source_management().get_source_by_platform_chat_id(value)
            if source is None or source.visibility is not SourceVisibility.PRIVATE:
                await update.message.reply_text(
                    "That private source is not registered. Enter another chat ID or cancel."
                )
                return
            draft["source_id"] = source.id
            draft["chat_id"] = int(value)
            draft["source_name"] = source.display_name
            draft["step"] = "share_user" if step == "share_source" else "unshare_user"
            await update.message.reply_text(
                f"Enter the Telegram user ID to {'authorize' if step == 'share_source' else 'remove access for'} in {source.display_name}."
            )
            return
        if step in {"share_user", "unshare_user"}:
            if not value.isdigit() or int(value) <= 0:
                await update.message.reply_text("Enter a valid positive Telegram user ID.")
                return
            active = step == "share_user"
            source_id = str(draft["source_id"])
            chat_id = int(draft["chat_id"])
            try:
                if not await self._verify_manager(source_id, chat_id, update.effective_user.id):
                    raise ValueError(
                        "Only the currently verified source manager can change sharing. Use /claim_source if management is frozen."
                    )
                await self._require_source_management().set_authorization(
                    source_id, int(value), update.effective_user.id, active=active
                )
            except TelegramError:
                await update.message.reply_text(
                    "Telegram could not verify administrator status. Check bot permissions and try again."
                )
                return
            except ValueError as error:
                await update.message.reply_text(str(error))
                return
            context.user_data.pop("source_wizard", None)
            verb = "authorized" if active else "revoked access for"
            await update.message.reply_text(
                f"You {verb} Telegram user {value} for {draft['source_name']}."
            )

    async def _complete_guided_subscribe(self, update: Update, argument: str) -> None:
        """Apply a guided subscription using the same checks as the legacy command."""
        if update.effective_user is None or update.message is None:
            return
        try:
            source = (
                await self._subscribe_public(argument, update.effective_user.id)
                if argument.startswith("@")
                else await self._subscribe_registered(argument, update.effective_user.id)
            )
            await update.message.reply_text(
                f"Subscribed to {source.display_name}. New messages will be collected from now on; historical messages are not imported."
            )
        except SourceNotAuthorizedError as error:
            await update.message.reply_text(str(error))
        except TelegramError:
            await update.message.reply_text(
                "Telegram could not verify bot access to that chat. Check that Chatbrief is an administrator and try again."
            )
        except ValueError as error:
            await update.message.reply_text(str(error))

    async def handle_source_wizard_callback(  # noqa: C901
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle source selection, registration confirmation, and wizard cancellation."""
        query = update.callback_query
        if query is None or update.effective_user is None or context.user_data is None:
            return
        await query.answer()
        data = str(query.data or "")
        parts = data.split(":")
        draft = context.user_data.get("source_wizard")
        if parts[1] == "sync":
            await self._sync_channel_access(update, context)
            return
        if parts[1] == "channels":
            subscriptions = await self._require_source_management().list_user_subscriptions(
                update.effective_user.id
            )
            telethon_ids = (
                await self._require_source_management().list_telethon_source_ids(
                    update.effective_user.id
                )
                if update.effective_user.id == self.config.settings.target_user_id
                else frozenset()
            )
            if not subscriptions:
                await query.edit_message_text("You have no active channel subscriptions.")
                return
            rows: list[list[InlineKeyboardButton]] = []
            lines = ["Your active channel subscriptions:"]
            for source, _subscription in subscriptions:
                reader = "Telethon" if source.platform_chat_id in telethon_ids else "Bot API"
                lines.append(
                    f"• {source.display_name} — {source.visibility.value}; reader: {reader}"
                )
                rows.append(
                    [
                        InlineKeyboardButton(
                            f"Details · {source.display_name[:32]}",
                            callback_data=f"srcwiz:channel:{source.id}",
                        )
                    ]
                )
            rows.append([InlineKeyboardButton("Refresh", callback_data="srcwiz:channels")])
            await query.edit_message_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(rows))
            return
        if parts[1] == "channel" and len(parts) == 3:
            subscriptions = await self._require_source_management().list_user_subscriptions(
                update.effective_user.id
            )
            selected = next(
                (
                    (source, subscription)
                    for source, subscription in subscriptions
                    if source.id == parts[2]
                ),
                None,
            )
            if selected is None:
                await query.edit_message_text("That channel is no longer subscribed.")
                return
            source, subscription = selected
            telethon_ids = (
                await self._require_source_management().list_telethon_source_ids(
                    update.effective_user.id
                )
                if update.effective_user.id == self.config.settings.target_user_id
                else frozenset()
            )
            reader = (
                "Telethon personal-account fallback"
                if source.platform_chat_id in telethon_ids
                else "Telegram Bot API"
            )
            await query.edit_message_text(
                f"Channel: {source.display_name}\n"
                f"Visibility: {source.visibility.value}\n"
                f"Reader: {reader}\n"
                f"Subscription: {subscription.state}\n"
                f"Chat ID: {source.platform_chat_id}",
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Back to channels", callback_data="srcwiz:channels")]]
                ),
            )
            return
        if parts[1] == "batch_finish":
            if not isinstance(draft, dict) or draft.get("step") != "collect_channel_batch":
                await query.edit_message_text(
                    "This channel batch has expired. Start /register_channel again."
                )
                return
            channels = draft.get("channels", [])
            if not channels:
                await query.edit_message_text("No forwarded channel posts were collected.")
                context.user_data.pop("source_wizard", None)
                return
            await self._verify_and_register_channel_batch(update, context, channels)
            return
        if parts[1] == "cancel":
            context.user_data.pop("source_wizard", None)
            context.user_data.pop("pending_private_source", None)
            context.user_data.pop("pending_private_sources", None)
            context.user_data.pop("pending_private_consent_sources", None)
            await query.edit_message_text("Source setup cancelled. No changes were made.")
            return
        if not isinstance(draft, dict):
            await query.edit_message_text("This setup has expired. Start the command again.")
            return
        if parts[1] == "subscribe" and len(parts) == 3 and parts[2] in {"public", "registered"}:
            draft["step"] = "subscribe_public" if parts[2] == "public" else "subscribe_registered"
            prompt = (
                "Enter the public Telegram username (for example, @example)."
                if parts[2] == "public"
                else "Enter the registered Telegram chat ID shared by its manager."
            )
            await query.edit_message_text(
                prompt,
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Cancel", callback_data="srcwiz:cancel")]]
                ),
            )
            return
        if parts[1] == "unsubscribe" and len(parts) == 3:
            source_id = parts[2]
            subscriptions = await self._require_source_management().list_user_subscriptions(
                update.effective_user.id
            )
            selected = next(
                ((source, sub) for source, sub in subscriptions if source.id == source_id), None
            )
            if selected is None:
                await query.edit_message_text("That subscription is no longer active.")
                context.user_data.pop("source_wizard", None)
                return
            source, _ = selected
            ended = await self._require_source_management().unsubscribe(
                update.effective_user.id, source.id
            )
            context.user_data.pop("source_wizard", None)
            await query.edit_message_text(
                f"Subscription to {source.display_name} ended."
                if ended
                else "That subscription was already inactive."
            )
            return
        if parts[1] in {"register_group", "register_channel"}:
            expected = (
                "confirm_register_group"
                if parts[1] == "register_group"
                else "confirm_register_channel"
            )
            if draft.get("step") != expected:
                return
            chat_id = int(draft["chat_id"])
            chat_type = str(draft["chat_type"])
            try:
                await self._verify_bot_administrator(chat_id)
            except ValueError:
                if parts[1] == "register_channel":
                    await self._offer_personal_channel_access(update, context, draft)
                else:
                    await query.edit_message_text(
                        "Telegram could not verify Bot API access to this private group. "
                        "Add Chatbrief as a chat administrator and try again."
                    )
                return
            except Forbidden, BadRequest:
                if parts[1] == "register_channel":
                    await self._offer_personal_channel_access(update, context, draft)
                else:
                    await query.edit_message_text(
                        "Telegram could not verify Bot API access to this private group. "
                        "Add Chatbrief as a chat administrator and try again."
                    )
                return
            except TelegramError:
                await query.edit_message_text(
                    "Telegram could not verify Bot API access because of a temporary Telegram "
                    "service or network error. No private-access decision was saved; please retry later."
                )
                return
            try:
                await self._verify_user_administrator(chat_id, update.effective_user.id)
            except ValueError:
                await query.edit_message_text(
                    "Only a current Telegram chat administrator can register this private source. "
                    "Bot API access is available, so personal-account fallback is not needed. "
                    "Ask a current administrator to register this source."
                )
                return
            except TelegramError:
                await query.edit_message_text(
                    "Bot API access is available, but Telegram could not verify your administrator "
                    "status because of a temporary error. Retry later; no fallback decision was saved."
                )
                return
            try:
                source = await self._require_source_management().register_private_and_subscribe(
                    str(chat_id),
                    str(draft["title"]),
                    self._source_type(chat_type),
                    update.effective_user.id,
                )
            except SourceAlreadyManagedError as error:
                await query.edit_message_text(str(error))
                context.user_data.pop("source_wizard", None)
                return
            except ValueError as error:
                await query.edit_message_text(str(error))
                return
            context.user_data.pop("source_wizard", None)
            await query.edit_message_text(
                f"Registered {source.display_name} as a private source. You are its verified manager and first subscriber. Share chat ID {source.platform_chat_id} with authorized users; use /share to grant access."
            )

    async def handle_sources(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        """List only the sources to which the requesting user is subscribed."""
        if update.effective_user is None or update.message is None:
            return
        if update.effective_chat is None or update.effective_chat.type != "private":
            await update.message.reply_text(
                "Use /sources in your private conversation with Chatbrief."
            )
            return
        sources = await self._require_source_management().list_user_subscriptions(
            update.effective_user.id
        )
        if not sources:
            await update.message.reply_text(
                "You have no active source subscriptions. Use /subscribe to add one."
            )
            return
        lines = ["Your active sources:"]
        for source, _subscription in sources:
            lines.append(
                f"• {source.display_name} — `{source.platform_chat_id}` ({source.visibility.value})"
            )
        await update.message.reply_text("\n".join(lines))

    async def handle_channels(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        """Show a guided channel list with the configured reader for each source."""
        if update.message is None or update.effective_user is None or update.effective_chat is None:
            return
        if update.effective_chat.type != "private":
            await update.message.reply_text("Use /channels in your private chat with ChatBrief.")
            return
        subscriptions = await self._require_source_management().list_user_subscriptions(
            update.effective_user.id
        )
        if not subscriptions:
            await update.message.reply_text(
                "You have no active channel subscriptions. Use /register_channel to add channels."
            )
            return
        telethon_ids = frozenset()
        if (
            update.effective_user.id == self.config.settings.target_user_id
            and self.history_ingestor is not None
        ):
            telethon_ids = await self._require_source_management().list_telethon_source_ids(
                update.effective_user.id
            )
        rows: list[list[InlineKeyboardButton]] = []
        lines = ["Your active channel subscriptions:"]
        for source, _subscription in subscriptions:
            reader = "Telethon" if source.platform_chat_id in telethon_ids else "Bot API"
            lines.append(f"• {source.display_name} — {source.visibility.value}; reader: {reader}")
            rows.append(
                [
                    InlineKeyboardButton(
                        f"Details · {source.display_name[:32]}",
                        callback_data=f"srcwiz:channel:{source.id}",
                    )
                ]
            )
        rows.append([InlineKeyboardButton("Refresh", callback_data="srcwiz:channels")])
        await update.message.reply_text(
            "\n".join(lines),
            reply_markup=InlineKeyboardMarkup(rows),
        )

    async def handle_sync_channels(
        self, update: Update, _context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Start a guided recheck of all channels subscribed by the requesting user."""
        if update.message is None or update.effective_user is None or update.effective_chat is None:
            return
        if update.effective_chat.type != "private":
            await update.message.reply_text(
                "Use /sync_channels in your private chat with ChatBrief."
            )
            return
        subscriptions = await self._require_source_management().list_user_subscriptions(
            update.effective_user.id
        )
        if not subscriptions:
            await update.message.reply_text("There are no active channels to check.")
            return
        await update.message.reply_text(
            f"I found {len(subscriptions)} active channel subscription(s). "
            "I can recheck Bot API access and use your already-approved Telethon fallback "
            "where needed. This will not approve any new channel or change saved decisions.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("Check channel access", callback_data="srcwiz:sync")],
                    [InlineKeyboardButton("Cancel", callback_data="srcwiz:cancel")],
                ]
            ),
        )

    async def _sync_channel_access(  # noqa: C901
        self, update: Update, _context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Recheck Bot API first, then only previously approved Telethon fallbacks."""
        query = update.callback_query
        user = update.effective_user
        if query is None or user is None:
            return
        repository = self._require_source_management()
        subscriptions = await repository.list_user_subscriptions(user.id)
        bot_api: list[str] = []
        telethon: list[str] = []
        needs_approval: list[str] = []
        fallback_disabled: list[str] = []
        declined: list[str] = []
        unavailable: list[str] = []
        temporary: list[str] = []
        settings = (
            await self._require_account_settings().get(user.id)
            if user.id == self.config.settings.target_user_id and self.account_settings is not None
            else None
        )
        client = (
            self.history_ingestor.source.client
            if user.id == self.config.settings.target_user_id and self.history_ingestor is not None
            else None
        )
        for source, _subscription in subscriptions:
            try:
                await self._verify_bot_administrator(int(source.platform_chat_id))
                await repository.confirm_bot_access(source.id)
                bot_api.append(source.display_name)
                continue
            except ValueError, Forbidden, BadRequest:
                pass
            except TelegramError:
                temporary.append(source.display_name)
                continue

            if client is None or self.account_settings is None:
                unavailable.append(source.display_name)
                continue
            decision = await self.account_settings.get_decision(user.id, source.platform_chat_id)
            if decision == "declined":
                declined.append(source.display_name)
                continue
            if (
                decision != "use_personal"
                or settings is None
                or not settings.personal_fallback_enabled
            ):
                needs_approval.append(source.display_name)
                continue
            try:
                if not client.is_connected():
                    await client.connect()
                if not await client.is_user_authorized():
                    unavailable.append(f"{source.display_name} (personal account disconnected)")
                    continue
                entity = await client.get_entity(int(source.platform_chat_id))
                resolved_id = str(telethon_utils.get_peer_id(entity))
                if resolved_id != source.platform_chat_id:
                    raise ValueError("Resolved Telegram channel identity did not match")
                visibility = (
                    SourceVisibility.PUBLIC
                    if getattr(entity, "username", None)
                    else SourceVisibility.PRIVATE
                )
                await repository.register_telethon_private_and_subscribe(
                    source.platform_chat_id,
                    source.display_name,
                    source.source_type,
                    user.id,
                    visibility=visibility,
                )
                telethon.append(source.display_name)
            except Exception as error:  # noqa: BLE001 - isolate each channel during a sync
                self.logger.info("Channel access recheck failed (%s)", type(error).__name__)
                unavailable.append(source.display_name)

        if (
            user.id == self.config.settings.target_user_id
            and self.history_ingestor is not None
            and settings is not None
            and settings.personal_fallback_enabled
        ):
            try:
                await self.history_ingestor.start_live()
            except Exception as error:  # noqa: BLE001 - Bot API remains available
                self.logger.warning(
                    "Telethon listener refresh after channel sync failed (%s)",
                    type(error).__name__,
                )
        lines = ["Channel access check completed."]
        for label, names in (
            ("Bot API", bot_api),
            ("Telethon", telethon),
            ("Approval required", needs_approval),
            ("Fallback disabled in settings", fallback_disabled),
            ("Previously declined", declined),
            ("Unavailable", unavailable),
            ("Temporary Telegram errors", temporary),
        ):
            if names:
                lines.append(f"{label}: " + ", ".join(names))
        await query.edit_message_text("\n".join(lines))

    async def handle_register_source(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Register a private group only after checking both administrator roles."""
        if update.effective_user is None or update.message is None:
            return
        self._require_source_management()
        if context.user_data is None:
            await update.message.reply_text(
                "Guided registration is unavailable in this bot session."
            )
            return
        context.user_data.pop("digest_schedule_draft", None)
        context.user_data.pop("digest_schedule_step", None)
        try:
            chat = await self._registration_target(update)
            if chat.type not in {"group", "supergroup"}:
                raise ValueError(
                    "Use /register_channel as a reply to a forwarded private-channel post."
                )
            context.user_data["source_wizard"] = {
                "step": "confirm_register_group",
                "chat_id": chat.id,
                "title": chat.title or "Private Telegram group",
                "chat_type": chat.type,
            }
            await update.message.reply_text(
                f"Register {chat.title or 'this private group'} as a private Chatbrief source? "
                "You must be a current group administrator, and Chatbrief must be an administrator too.",
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                "Verify and register", callback_data="srcwiz:register_group"
                            ),
                            InlineKeyboardButton("Cancel", callback_data="srcwiz:cancel"),
                        ]
                    ]
                ),
            )
            return
        except SourceAlreadyManagedError as error:
            await update.message.reply_text(str(error))
        except TelegramError as error:
            self.logger.warning(
                "Telegram could not verify private group registration: %s", type(error).__name__
            )
            await update.message.reply_text(
                "Telegram could not verify the bot or your administrator status. Make "
                "Chatbrief an administrator and try again."
            )
        except ValueError as error:
            self.logger.info("Private group registration rejected: %s", type(error).__name__)
            await update.message.reply_text(str(error))

    async def handle_channel_batch_forward(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Collect forwarded channel posts while batch registration is active."""
        if (
            update.message is None
            or update.effective_user is None
            or update.effective_chat is None
            or update.effective_chat.type != "private"
            or context.user_data is None
        ):
            return
        draft = context.user_data.get("source_wizard")
        if not isinstance(draft, dict) or draft.get("step") != "collect_channel_batch":
            return
        origin = update.message.forward_origin
        if not isinstance(origin, MessageOriginChannel):
            await update.message.reply_text(
                "That forward is not from a Telegram channel. Forward a channel post or tap Finish."
            )
            return
        chat = origin.chat
        if chat.type != "channel":
            await update.message.reply_text(
                "Only Telegram channel posts can be added to this batch."
            )
            return
        channels = draft.setdefault("channels", [])
        if not any(str(item["chat_id"]) == str(chat.id) for item in channels):
            channels.append(
                {
                    "chat_id": str(chat.id),
                    "title": chat.title or "Telegram channel",
                    "chat_type": chat.type,
                    "username": chat.username,
                }
            )
        await update.message.reply_text(
            f"Added {chat.title or 'Telegram channel'}. "
            f"{len(channels)} unique channel(s) in this batch. Forward more, or finish.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            "Finish and verify", callback_data="srcwiz:batch_finish"
                        )
                    ],
                    [InlineKeyboardButton("Cancel", callback_data="srcwiz:cancel")],
                ]
            ),
        )

    async def handle_register_channel(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Start a batch registration from forwarded Telegram channel posts."""
        if update.effective_user is None or update.message is None:
            return
        self._require_source_management()
        if context.user_data is None:
            await update.message.reply_text(
                "Guided registration is unavailable in this bot session."
            )
            return
        context.user_data.pop("digest_schedule_draft", None)
        context.user_data.pop("digest_schedule_step", None)
        if update.effective_chat is None or update.effective_chat.type != "private":
            await update.message.reply_text(
                "Use /register_channel in your private conversation with Chatbrief."
            )
            return
        channels: list[dict[str, Any]] = []
        reply = update.message.reply_to_message
        if reply is not None and isinstance(reply.forward_origin, MessageOriginChannel):
            chat = reply.forward_origin.chat
            if chat.type == "channel":
                channels.append(
                    {
                        "chat_id": str(chat.id),
                        "title": chat.title or "Telegram channel",
                        "chat_type": chat.type,
                        "username": chat.username,
                    }
                )
        context.user_data["source_wizard"] = {
            "step": "collect_channel_batch",
            "channels": channels,
        }
        if channels:
            message = (
                f"Added {channels[0]['title']}. Forward posts from any other channels "
                "you want to register, then tap Finish and verify."
            )
        else:
            message = (
                "Forward one or more posts from Telegram channels to this chat. "
                "I'll collect the unique channels, check Bot API access for each, and ask "
                "for personal-account approval once for channels the bot cannot read."
            )
        await update.message.reply_text(
            message,
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            "Finish and verify", callback_data="srcwiz:batch_finish"
                        )
                    ],
                    [InlineKeyboardButton("Cancel", callback_data="srcwiz:cancel")],
                ]
            ),
        )

    async def _verify_and_register_channel_batch(  # noqa: C901
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, channels: list[dict[str, Any]]
    ) -> None:
        """Register Bot-API-accessible channels and collect inaccessible ones for one consent."""
        if (
            update.effective_user is None
            or update.callback_query is None
            or context.user_data is None
        ):
            return
        query = update.callback_query
        user_id = update.effective_user.id
        accessible: list[str] = []
        inaccessible: list[dict[str, Any]] = []
        rejected: list[str] = []
        temporary: list[str] = []

        for item in channels:
            chat_id = int(item["chat_id"])
            title = str(item["title"])
            try:
                await self._verify_bot_administrator(chat_id)
            except ValueError, Forbidden, BadRequest:
                inaccessible.append(item)
                continue
            except TelegramError:
                temporary.append(title)
                continue

            try:
                repository = self._require_source_management()
                if item.get("username"):
                    source = await repository.register_public_and_subscribe(
                        str(chat_id), title, self._source_type(str(item["chat_type"])), user_id
                    )
                else:
                    await self._verify_user_administrator(chat_id, user_id)
                    source = await repository.register_private_and_subscribe(
                        str(chat_id), title, self._source_type(str(item["chat_type"])), user_id
                    )
            except SourceAlreadyManagedError:
                rejected.append(f"{title} (already managed)")
            except ValueError:
                rejected.append(f"{title} (you are not a current channel administrator)")
            except TelegramError:
                temporary.append(title)
            else:
                accessible.append(source.display_name)

        pending: list[dict[str, Any]] = []
        needs_consent: list[dict[str, Any]] = []
        declined: list[str] = []
        account_settings = self.account_settings
        if inaccessible and (account_settings is None or self.history_ingestor is None):
            rejected.extend(
                f"{item['title']} (personal-account fallback is not configured)"
                for item in inaccessible
            )
            inaccessible = []
        if user_id != self.config.settings.target_user_id and inaccessible:
            rejected.extend(
                f"{item['title']} (personal-account fallback is owner-only)"
                for item in inaccessible
            )
            inaccessible = []
        decisions: dict[str, str | None] = {}
        for item in inaccessible:
            assert account_settings is not None
            decision = await account_settings.get_decision(user_id, str(item["chat_id"]))
            decisions[str(item["chat_id"])] = decision
            if decision == "declined":
                declined.append(str(item["title"]))
            else:
                pending.append(item)

        context.user_data.pop("source_wizard", None)
        if pending:
            assert account_settings is not None
            context.user_data["pending_private_sources"] = pending
            settings = await account_settings.get(user_id)
            fallback_enabled = bool(settings and settings.personal_fallback_enabled)
            needs_consent = [
                item
                for item in pending
                if decisions.get(str(item["chat_id"])) != "use_personal" or not fallback_enabled
            ]
            if needs_consent:
                context.user_data["pending_private_consent_sources"] = needs_consent
                names = "\n".join(f"• {item['title']}" for item in needs_consent)
                summary = (
                    "The Bot API cannot read posts from these channels:\n"
                    f"{names}\n\n"
                    "To include them in digests without making ChatBrief a channel administrator, "
                    "ChatBrief can use your connected personal Telegram account. Do you approve "
                    "access for all listed channels? Your decision will be saved separately "
                    "for each channel."
                )
                await query.edit_message_text(
                    summary,
                    reply_markup=InlineKeyboardMarkup(
                        [
                            [
                                InlineKeyboardButton(
                                    "Approve all and connect", callback_data="acct:approve"
                                )
                            ],
                            [InlineKeyboardButton("Decline all", callback_data="acct:decline")],
                            [InlineKeyboardButton("Cancel setup", callback_data="srcwiz:cancel")],
                        ]
                    ),
                )
                return
            context.user_data.pop("pending_private_consent_sources", None)
            await self._start_account_phone_wizard(update, context, edit=True)
            return

        context.user_data.pop("pending_private_sources", None)
        context.user_data.pop("pending_private_consent_sources", None)
        summary_parts = []
        if accessible:
            summary_parts.append("Registered: " + ", ".join(accessible))
        if declined:
            summary_parts.append("Previously declined: " + ", ".join(declined))
        if rejected:
            summary_parts.append("Not registered: " + ", ".join(rejected))
        if temporary:
            summary_parts.append("Temporary Telegram errors (retry later): " + ", ".join(temporary))
        await query.edit_message_text(
            "\n".join(summary_parts) if summary_parts else "No channels were added."
        )

    async def _verify_manager(self, source_id: str, chat_id: int, user_id: int) -> bool:
        repository = self._require_source_management()
        manager = await repository.get_manager(source_id)
        if manager is None or manager.state != "active" or manager.telegram_user_id != user_id:
            return False
        await self._verify_bot_administrator(chat_id)
        try:
            await self._verify_user_administrator(chat_id, user_id)
        except ValueError:
            await repository.freeze_manager(source_id, user_id)
            return False
        await repository.verify_manager(source_id, user_id)
        return True

    async def handle_claim_source(
        self, update: Update, _context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Allow a current chat administrator to take over after verifying the old manager."""
        if update.effective_user is None or update.message is None:
            return
        repository = self._require_source_management()
        try:
            chat = await self._registration_target(update)
            await self._verify_bot_administrator(chat.id)
            await self._verify_user_administrator(chat.id, update.effective_user.id)
            source = await repository.get_source_by_platform_chat_id(str(chat.id))
            if source is None or source.visibility is not SourceVisibility.PRIVATE:
                raise ValueError("This private source has not been registered yet.")
            await repository.confirm_bot_access(source.id)
            manager = await repository.get_manager(source.id)
            if manager is not None and manager.state == "active":
                if manager.telegram_user_id == update.effective_user.id:
                    await repository.verify_manager(source.id, update.effective_user.id)
                    await update.message.reply_text("You are already the verified source manager.")
                    return
                try:
                    await self._verify_user_administrator(chat.id, manager.telegram_user_id)
                except ValueError:
                    await repository.freeze_manager(source.id, manager.telegram_user_id)
                else:
                    raise SourceAlreadyManagedError(
                        "The current manager is still a Telegram administrator."
                    )
            new_manager = await repository.claim_manager(source.id, update.effective_user.id)
            await update.message.reply_text(
                f"Management of {source.display_name} transferred to you. Existing sharing "
                "authorizations and subscriptions were preserved."
            )
            self.logger.info(
                "Private source manager changed for source %s to %s",
                source.id,
                new_manager.telegram_user_id,
            )
        except SourceAlreadyManagedError as error:
            await update.message.reply_text(str(error))
        except TelegramError as error:
            self.logger.warning(
                "Telegram could not verify source manager claim: %s", type(error).__name__
            )
            await update.message.reply_text(
                "Telegram could not verify administrator status. Check bot permissions "
                "and try again."
            )
        except ValueError as error:
            self.logger.info("Source manager claim rejected: %s", type(error).__name__)
            await update.message.reply_text(str(error))

    async def _handle_share_change(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, *, active: bool
    ) -> None:
        if update.effective_user is None or update.message is None:
            return
        repository = self._require_source_management()
        if update.effective_chat is None or update.effective_chat.type != "private":
            await update.message.reply_text(
                "Use this command in your private conversation with Chatbrief."
            )
            return
        args = context.args or []
        if not args:
            if context.user_data is None:
                await update.message.reply_text(
                    "Guided source setup is unavailable in this bot session."
                )
                return
            context.user_data.pop("digest_schedule_draft", None)
            context.user_data.pop("digest_schedule_step", None)
            action = "share" if active else "unshare"
            context.user_data["source_wizard"] = {"step": f"{action}_source", "active": active}
            await update.message.reply_text(
                "Enter the private source chat ID. I will verify that you are its current manager before changing access. "
                "Use Cancel to stop.",
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Cancel", callback_data="srcwiz:cancel")]]
                ),
            )
            return
        if len(args) != 2:
            command = "/share" if active else "/unshare"
            await update.message.reply_text(
                f"Use {command} without arguments for the guided setup, or provide both IDs."
            )
            return
        try:
            chat_id, target_user_id = int(args[0]), int(args[1])
            source = await repository.get_source_by_platform_chat_id(str(chat_id))
            if source is None or source.visibility is not SourceVisibility.PRIVATE:
                raise ValueError("That private source is not registered.")
            if not await self._verify_manager(source.id, chat_id, update.effective_user.id):
                raise ValueError(
                    "Only the currently verified source manager can change sharing. If the "
                    "manager left or lost admin status, use /claim_source inside the chat first."
                )
            await repository.set_authorization(
                source.id, target_user_id, update.effective_user.id, active=active
            )
            verb = "authorized" if active else "revoked access for"
            await update.message.reply_text(
                f"You {verb} Telegram user {target_user_id} for {source.display_name}."
            )
        except TelegramError as error:
            self.logger.warning(
                "Telegram could not verify source manager status: %s", type(error).__name__
            )
            await update.message.reply_text(
                "Telegram could not verify administrator status. Check bot permissions "
                "and try again."
            )
        except ValueError as error:
            self.logger.info("Source sharing change rejected: %s", type(error).__name__)
            await update.message.reply_text(str(error))

    async def handle_share(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Grant explicit private-source access to another Chatbrief user."""
        await self._handle_share_change(update, context, active=True)

    async def handle_unshare(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Revoke private-source access and end the user's active subscription."""
        await self._handle_share_change(update, context, active=False)

    def _require_export_repositories(self) -> tuple[ExportRepository, ExportDeliveryRepository]:
        if self.export_jobs is None or self.export_deliveries is None:
            raise RuntimeError("Export services are not configured")
        return self.export_jobs, self.export_deliveries

    async def handle_export(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        """Queue an export for the requesting Telegram user only."""
        if update.effective_user is None or update.message is None:
            return
        try:
            jobs, _deliveries = self._require_export_repositories()
            user_id = update.effective_user.id
            if self.source_management is not None:
                await self.source_management.ensure_user(user_id)
                subscriptions = await self.source_management.list_user_subscriptions(user_id)
                if not subscriptions:
                    await update.message.reply_text(
                        "You have no exportable source subscriptions. Use /subscribe or "
                        "register and subscribe to a source before requesting an export."
                    )
                    return
            cutoff = datetime.now(timezone.utc)
            cutoff_text = cutoff.isoformat()
            retention_start = calculate_retention_start_at(
                cutoff_text, self.config.application_storage.message_retention_days
            )
            job = await jobs.create_job(user_id, cutoff_text, retention_start_at=retention_start)
        except ActiveExportExistsError:
            await update.message.reply_text(
                "You already have an export in progress or awaiting expiry. "
                "Use /export_status to check it."
            )
            return
        except RuntimeError, ValueError:
            self.logger.exception(
                "Could not queue export for Telegram user %s", update.effective_user.id
            )
            await update.message.reply_text(
                "I could not queue your export. Please try again later."
            )
            return
        await update.message.reply_text(
            f"Your export has been queued.\nExport ID: `{job.export_id}`\n"
            "Use /export_status to follow progress.",
            parse_mode="Markdown",
        )

    async def handle_export_status(
        self, update: Update, _context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Show only the requesting user's current export and delivery outcome."""
        if update.effective_user is None or update.message is None:
            return
        try:
            jobs, deliveries = self._require_export_repositories()
            job = await jobs.get_latest_job(update.effective_user.id)
            if job is None:
                await update.message.reply_text(
                    "You have no active or ready export. Use /export to request one."
                )
                return
            attempts = await deliveries.list_attempts(job.id, update.effective_user.id)
            unknown = attempts is not None and any(
                attempt.outcome.value == "delivery_unknown" for attempt in attempts
            )
            message = (
                f"Export: `{job.export_id}`\nStatus: `{job.state.value}`\nCreated: {job.created_at}"
            )
            if job.state is ExportJobState.READY and job.expires_at:
                message += f"\nAvailable until: {job.expires_at}"
            if job.media_outcome is not None:
                media_status = {
                    "sent": "companion ZIP delivered",
                    "omitted": "no media companion was created (no eligible files or size limit)",
                    "failed": "companion ZIP delivery failed",
                    "delivery_unknown": "companion ZIP delivery is uncertain; no resend will occur",
                }.get(job.media_outcome.value, "companion ZIP status unavailable")
                message += f"\nMedia: {media_status}"
            if unknown:
                message += (
                    "\n\nTelegram delivery is uncertain. Chatbrief will not resend automatically. "
                    "Use /export_recovery for safe next steps."
                )
            await update.message.reply_text(message, parse_mode="Markdown")
        except Exception:  # pylint: disable=broad-exception-caught
            self.logger.exception("Export status unavailable")
            await update.message.reply_text("Export status is temporarily unavailable.")

    async def handle_cancel_export(
        self, update: Update, _context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Cancel only the caller's queued, not-yet-claimed export."""
        if update.effective_user is None or update.message is None:
            return
        try:
            jobs, _deliveries = self._require_export_repositories()
            job = await jobs.get_active_job(update.effective_user.id)
            if job is None:
                await update.message.reply_text("You have no active export to cancel.")
                return
            cancelled = await jobs.cancel_queued_job(job.id, update.effective_user.id)
            if cancelled is None:
                await update.message.reply_text(
                    "This export has already started or changed state, so it cannot be safely "
                    "cancelled with this command. Use /export_status to check it."
                )
                return
            await update.message.reply_text(
                f"Export `{cancelled.export_id}` was cancelled.", parse_mode="Markdown"
            )
        except Exception:  # pylint: disable=broad-exception-caught
            self.logger.exception("Export cancellation unavailable")
            await update.message.reply_text("Export cancellation is temporarily unavailable.")

    async def handle_export_recovery(  # noqa: C901
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Reconcile an ambiguous send only when the owner replies to its exact bot document."""
        if update.effective_user is None or update.message is None:
            return
        try:
            jobs, deliveries = self._require_export_repositories()
            job = await jobs.get_latest_job(update.effective_user.id)
            if job is None:
                await update.message.reply_text("No export exists for delivery recovery.")
                return
            attempts = await deliveries.list_attempts(job.id, update.effective_user.id)
            unknown = attempts is not None and any(
                attempt.outcome.value == "delivery_unknown" for attempt in attempts
            )
            if not unknown:
                await update.message.reply_text(
                    "This export has no recorded uncertain delivery attempt."
                )
                return

            replied = update.message.reply_to_message
            document = getattr(replied, "document", None)
            sender = getattr(replied, "from_user", None)
            chat = getattr(replied, "chat", None)
            effective_chat = update.effective_chat
            if (
                replied is None
                or document is None
                or sender is None
                or context.bot is None
                or sender.id != context.bot.id
                or effective_chat is None
                or chat is None
                or chat.id != effective_chat.id
                or effective_chat.id != update.effective_user.id
            ):
                await update.message.reply_text(
                    "To reconcile delivery, reply to the exact export document sent by this bot "
                    "with /export_recovery. Do not send this command as a new message."
                )
                return

            expected = (
                "export.zip"
                if any(
                    attempt.document_kind.value == "primary"
                    and attempt.outcome.value == "delivery_unknown"
                    for attempt in attempts or ()
                )
                else "chatbrief-media.zip"
            )
            caption = getattr(replied, "caption", None) or ""
            if (
                getattr(document, "file_name", None) != expected
                or f"Export ID: {job.export_id}" not in caption
                or getattr(replied, "date", None) is None
            ):
                await update.message.reply_text(
                    "That is not the matching export document. Reply to the document whose "
                    "caption contains this export's exact ID; no delivery state was changed."
                )
                return

            matching = next(
                (
                    attempt
                    for attempt in reversed(attempts or ())
                    if attempt.outcome.value == "delivery_unknown"
                    and attempt.document_kind.value
                    == ("primary" if expected == "export.zip" else "media")
                ),
                None,
            )
            if matching is None:
                await update.message.reply_text(
                    "No matching uncertain delivery attempt remains to reconcile."
                )
                return
            receipt = await deliveries.reconcile_received_attempt(
                matching.id,
                update.effective_user.id,
                telegram_chat_id=chat.id,
                telegram_message_id=replied.message_id,
                telegram_file_id=document.file_id,
                delivered_at=replied.date.isoformat(),
            )
            if receipt is None:
                await update.message.reply_text(
                    "The delivery changed before reconciliation could be recorded. "
                    "Check /export_status; no resend was attempted."
                )
                return
            deletion_deadline = replied.date + timedelta(hours=48)
            if datetime.now(timezone.utc) >= deletion_deadline:
                deletion_note = (
                    "Telegram's 48-hour deletion window has expired; delete the document manually."
                )
            elif datetime.now(timezone.utc) >= replied.date + timedelta(hours=24):
                deletion_note = (
                    "The original 24-hour availability period has elapsed; cleanup will attempt "
                    "deletion now."
                )
            else:
                deletion_note = (
                    "Automatic deletion is scheduled 24 hours after the original message time."
                )
            await update.message.reply_text(
                "The exact bot-sent document has been matched to this export. Its Telegram "
                f"receipt is now recorded. {deletion_note} No resend was performed."
            )
        except Exception:  # pylint: disable=broad-exception-caught
            self.logger.exception("Export recovery status unavailable")
            await update.message.reply_text(
                "Delivery recovery information is temporarily unavailable."
            )

    @staticmethod
    def _schedule_keyboard(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
        """Build a consistent inline keyboard for the schedule wizard."""
        rows.append([InlineKeyboardButton("Cancel", callback_data="dsch:cancel")])
        return InlineKeyboardMarkup(rows)

    @classmethod
    def _schedule_cadence_keyboard(cls) -> InlineKeyboardMarkup:
        return cls._schedule_keyboard(
            [
                [
                    InlineKeyboardButton("Daily", callback_data="dsch:cadence:daily"),
                    InlineKeyboardButton("Weekly", callback_data="dsch:cadence:weekly"),
                ]
            ]
        )

    @classmethod
    def _schedule_weekday_keyboard(cls) -> InlineKeyboardMarkup:
        days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        rows = [
            [InlineKeyboardButton(day, callback_data=f"dsch:weekday:{index}")]
            for index, day in enumerate(days)
        ]
        return cls._schedule_keyboard(rows)

    @classmethod
    def _schedule_hour_keyboard(cls) -> InlineKeyboardMarkup:
        rows = []
        for start in range(0, 24, 4):
            rows.append(
                [
                    InlineKeyboardButton(f"{hour:02d}:00", callback_data=f"dsch:hour:{hour:02d}")
                    for hour in range(start, start + 4)
                ]
            )
        rows.append([InlineKeyboardButton("Enter exact time…", callback_data="dsch:custom")])
        return cls._schedule_keyboard(rows)

    @classmethod
    def _schedule_minute_keyboard(cls, hour: int) -> InlineKeyboardMarkup:
        rows = []
        for start in range(0, 60, 4):
            rows.append(
                [
                    InlineKeyboardButton(
                        f"{hour:02d}:{minute:02d}",
                        callback_data=f"dsch:minute:{minute:02d}",
                    )
                    for minute in range(start, start + 4)
                ]
            )
        rows.append([InlineKeyboardButton("Enter exact time…", callback_data="dsch:custom")])
        return cls._schedule_keyboard(rows)

    @classmethod
    def _schedule_region_keyboard(cls) -> InlineKeyboardMarkup:
        regions = sorted(
            {
                zone.split("/", maxsplit=1)[0]
                for zone in available_timezones()
                if "/" in zone and not zone.startswith("Etc/")
            }
        )
        rows = [
            [InlineKeyboardButton(region, callback_data=f"dsch:region:{region}")]
            for region in regions
        ]
        return cls._schedule_keyboard(rows)

    @classmethod
    def _schedule_city_keyboard(cls, region: str, page: int = 0) -> InlineKeyboardMarkup:
        """List IANA zones in a selected region, eight cities per page."""
        zones = sorted(zone for zone in available_timezones() if zone.startswith(f"{region}/"))
        page_size = 8
        page_count = max(1, (len(zones) + page_size - 1) // page_size)
        page = max(0, min(page, page_count - 1))
        selected = zones[page * page_size : (page + 1) * page_size]
        rows = [
            [
                InlineKeyboardButton(
                    zone.split("/", maxsplit=1)[1].replace("_", " "),
                    callback_data=f"dsch:zone:{zone}",
                )
            ]
            for zone in selected
        ]
        navigation = []
        if page > 0:
            navigation.append(
                InlineKeyboardButton("‹ Previous", callback_data=f"dsch:page:{region}:{page - 1}")
            )
        if page + 1 < page_count:
            navigation.append(
                InlineKeyboardButton("Next ›", callback_data=f"dsch:page:{region}:{page + 1}")
            )
        if navigation:
            rows.append(navigation)
        rows.append([InlineKeyboardButton("Choose another region", callback_data="dsch:regions")])
        return cls._schedule_keyboard(rows)

    @classmethod
    def _schedule_confirmation_keyboard(cls) -> InlineKeyboardMarkup:
        return cls._schedule_keyboard(
            [
                [
                    InlineKeyboardButton("Confirm schedule", callback_data="dsch:confirm"),
                    InlineKeyboardButton("Start over", callback_data="dsch:restart"),
                ]
            ]
        )

    async def _ask_schedule_time(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Show a clock-like hour selector for the schedule wizard."""

        user_data: dict[str, Any] | None = context.user_data
        if user_data is None:
            return
        query = update.callback_query
        if query is None:
            return
        user_data["digest_schedule_step"] = "hour"
        await query.edit_message_text(
            "What time should ChatBrief create your archive? Choose an hour (24-hour clock).",
            reply_markup=self._schedule_hour_keyboard(),
        )

    async def _ask_schedule_region(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:

        user_data: dict[str, Any] | None = context.user_data
        if user_data is None:
            return
        query = update.callback_query
        if query is None:
            return
        user_data["digest_schedule_step"] = "region"
        await query.edit_message_text(
            "Choose a timezone region first. You will choose a city in the next step.",
            reply_markup=self._schedule_region_keyboard(),
        )

    async def _show_schedule_confirmation(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:

        user_data: dict[str, Any] | None = context.user_data
        if user_data is None:
            return
        query = update.callback_query
        if query is None:
            return
        draft = user_data.get("digest_schedule_draft", {})
        cadence = draft.get("cadence")
        local_time = draft.get("local_time")
        timezone_name = draft.get("timezone")
        weekday = draft.get("weekday")
        if cadence not in {"daily", "weekly"} or not local_time or not timezone_name:
            await query.edit_message_text(
                "Some schedule settings are missing. Please start again with /digest_schedule."
            )
            user_data.pop("digest_schedule_draft", None)
            user_data.pop("digest_schedule_step", None)
            return
        weekday_text = f" every {weekday}" if cadence == "weekly" else ""
        user_data["digest_schedule_step"] = "confirm"
        await query.edit_message_text(
            "Please review your personal archive schedule:\n"
            f"• Frequency: {cadence.title()}{weekday_text}\n"
            f"• Time: {local_time} (24-hour clock)\n"
            f"• Timezone: {timezone_name}\n\n"
            "Confirm to save these settings.",
            reply_markup=self._schedule_confirmation_keyboard(),
        )

    async def handle_digest_schedule_callback(  # noqa: C901
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Advance the per-user interactive schedule settings wizard."""

        user_data: dict[str, Any] | None = context.user_data
        if user_data is None:
            return
        query = update.callback_query
        if query is None or update.effective_user is None:
            return
        await query.answer()
        if update.effective_chat is None or update.effective_chat.type != "private":
            await query.edit_message_text("Schedule settings are only available in a private chat.")
            return
        data = str(query.data or "")
        parts = data.split(":")
        if len(parts) < 2 or parts[0] != "dsch":
            return
        action = parts[1]
        if action == "cancel":
            user_data.pop("digest_schedule_draft", None)
            user_data.pop("digest_schedule_step", None)
            await query.edit_message_text(
                "Schedule setup cancelled. Your saved schedule was not changed."
            )
            return
        if action == "restart":
            user_data.pop("source_wizard", None)
            user_data["digest_schedule_draft"] = {}
            user_data["digest_schedule_step"] = "cadence"
            await query.edit_message_text(
                "Let's configure your personal archive schedule. How often should it run?",
                reply_markup=self._schedule_cadence_keyboard(),
            )
            return
        draft = user_data.setdefault("digest_schedule_draft", {})
        if action == "cadence" and len(parts) == 3 and parts[2] in {"daily", "weekly"}:
            draft.clear()
            draft["cadence"] = parts[2]
            if parts[2] == "weekly":
                user_data["digest_schedule_step"] = "weekday"
                await query.edit_message_text(
                    "Which day of the week should it run?",
                    reply_markup=self._schedule_weekday_keyboard(),
                )
            else:
                await self._ask_schedule_time(update, context)
            return
        if action == "weekday" and len(parts) == 3 and parts[2].isdigit():
            weekday = int(parts[2])
            if not 0 <= weekday <= 6 or draft.get("cadence") != "weekly":
                return
            draft["weekday"] = [
                "Monday",
                "Tuesday",
                "Wednesday",
                "Thursday",
                "Friday",
                "Saturday",
                "Sunday",
            ][weekday]
            await self._ask_schedule_time(update, context)
            return
        if action == "hour" and len(parts) == 3 and parts[2].isdigit():
            hour = int(parts[2])
            if not 0 <= hour <= 23 or user_data.get("digest_schedule_step") != "hour":
                return
            draft["hour"] = hour
            user_data["digest_schedule_step"] = "minute"
            await query.edit_message_text(
                f"Choose the minutes for {hour:02d}:…",
                reply_markup=self._schedule_minute_keyboard(hour),
            )
            return
        if action == "minute" and len(parts) == 3 and parts[2].isdigit():
            minute = int(parts[2])
            hour = draft.get("hour")
            if not isinstance(hour, int) or not 0 <= minute <= 59:
                return
            draft["local_time"] = f"{hour:02d}:{minute:02d}"
            draft.pop("hour", None)
            await self._ask_schedule_region(update, context)
            return
        if action == "custom":
            draft.pop("hour", None)
            user_data["digest_schedule_step"] = "custom_time"
            await query.edit_message_text(
                "Send the exact time in 24-hour HH:MM format (for example, 08:35). "
                "Your current saved schedule will not change until you confirm."
            )
            return
        if action == "regions":
            await self._ask_schedule_region(update, context)
            return
        if action == "region" and len(parts) == 3:
            region = parts[2]
            if not any(zone.startswith(f"{region}/") for zone in available_timezones()):
                return
            draft["region"] = region
            user_data["digest_schedule_step"] = "city"
            await query.edit_message_text(
                f"Choose a city or timezone in {region}:",
                reply_markup=self._schedule_city_keyboard(region),
            )
            return
        if action == "page" and len(parts) == 4 and parts[3].isdigit():
            region, page = parts[2], int(parts[3])
            if draft.get("region") != region:
                return
            await query.edit_message_reply_markup(
                reply_markup=self._schedule_city_keyboard(region, page)
            )
            return
        if action == "zone" and len(parts) >= 3:
            zone = ":".join(parts[2:])
            if zone not in available_timezones() or draft.get("region") != zone.split("/", 1)[0]:
                return
            draft["timezone"] = zone
            draft.pop("region", None)
            await self._show_schedule_confirmation(update, context)
            return
        if action == "confirm":
            if user_data.get("digest_schedule_step") != "confirm":
                return
            if self.digest_schedules is None or self.source_management is None:
                await query.edit_message_text("Personal schedule settings are not available.")
                return
            weekday_names = {
                "Monday": 0,
                "Tuesday": 1,
                "Wednesday": 2,
                "Thursday": 3,
                "Friday": 4,
                "Saturday": 5,
                "Sunday": 6,
            }
            try:
                user_id = update.effective_user.id
                await self.source_management.ensure_user(user_id)
                schedule = await self.digest_schedules.configure(
                    user_id,
                    draft["cadence"],
                    draft["local_time"],
                    draft["timezone"],
                    weekday=weekday_names.get(draft.get("weekday")),
                )
            except KeyError, ValueError:
                await query.edit_message_text(
                    "The schedule settings are incomplete or invalid. Start again with /digest_schedule."
                )
                return
            except Exception:  # pylint: disable=broad-exception-caught
                self.logger.exception("Personal digest schedule confirmation failed")
                await query.edit_message_text(
                    "Your schedule could not be saved. Please try again later."
                )
                return
            user_data.pop("digest_schedule_draft", None)
            user_data.pop("digest_schedule_step", None)
            await query.edit_message_text(
                f"Your personal {schedule.cadence} archive export is scheduled for "
                f"{schedule.local_time} ({schedule.timezone}).\n"
                f"Next run (UTC): {schedule.next_run_at}\n"
                "ChatBrief will queue an export of your currently active subscriptions. "
                "Use /digest_schedule to review or change settings, or /digest_schedule off to disable."
            )

    async def handle_digest_schedule_text(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Accept a custom HH:MM value only while the user is in that wizard step."""

        user_data: dict[str, Any] | None = context.user_data
        if user_data is None:
            return
        if update.effective_user is None or update.message is None:
            return
        if user_data.get("digest_schedule_step") != "custom_time":
            return
        value = (update.message.text or "").strip()
        try:
            parsed = datetime.strptime(value, "%H:%M")
            if parsed.strftime("%H:%M") != value:
                raise ValueError
        except ValueError:
            await update.message.reply_text("Please send a valid 24-hour time such as 08:35.")
            return
        draft = user_data.setdefault("digest_schedule_draft", {})
        draft["local_time"] = value
        await update.message.reply_text(
            "Choose a timezone region:", reply_markup=self._schedule_region_keyboard()
        )
        user_data["digest_schedule_step"] = "region"

    async def _reply_digest_schedule_status(self, update: Update, user_id: int) -> None:
        """Reply with only the requesting user's persisted schedule."""
        if update.message is None or self.digest_schedules is None:
            return
        schedule = await self.digest_schedules.get(user_id)
        if schedule is None:
            await update.message.reply_text(
                "No personal schedule is configured. Use /digest_schedule to set one up."
            )
            return
        if not schedule.enabled:
            await update.message.reply_text("Your personal digest schedule is off.")
            return
        await update.message.reply_text(
            f"Your schedule: {schedule.cadence} at {schedule.local_time} "
            f"({schedule.timezone})\nNext run (UTC): {schedule.next_run_at}\n"
            "Use /digest_schedule to change it, or /digest_schedule off to disable it."
        )

    async def handle_digest_schedule(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Start the interactive personal archive schedule settings wizard."""

        user_data: dict[str, Any] | None = context.user_data
        if user_data is None:
            return
        if update.effective_user is None or update.message is None:
            return
        if update.effective_chat is None or update.effective_chat.type != "private":
            await update.message.reply_text(
                "Use /digest_schedule in your private conversation with ChatBrief."
            )
            return
        if self.digest_schedules is None or self.source_management is None:
            await update.message.reply_text("Personal schedule settings are not available.")
            return
        args = [str(arg).lower() for arg in (context.args or [])]
        user_id = update.effective_user.id
        try:
            await self.source_management.ensure_user(user_id)
            if args and args[0] == "status":
                await self._reply_digest_schedule_status(update, user_id)
                return
            if args and args[0] == "off":
                disabled = await self.digest_schedules.disable(user_id)
                await update.message.reply_text(
                    "Your personal digest schedule is disabled."
                    if disabled
                    else "You do not have an active personal digest schedule."
                )
                return
            user_data["digest_schedule_draft"] = {}
            user_data["digest_schedule_step"] = "cadence"
            await update.message.reply_text(
                "Let's configure your personal archive schedule. How often should it run?",
                reply_markup=self._schedule_cadence_keyboard(),
            )
        except Exception:  # pylint: disable=broad-exception-caught
            self.logger.exception("Personal digest schedule wizard could not start")
            await update.message.reply_text("Schedule settings are temporarily unavailable.")

    async def _offer_personal_channel_access(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, draft: dict[str, Any]
    ) -> None:
        """Offer personal-account fallback only after Bot API verification failed."""
        query = update.callback_query
        user = update.effective_user
        if query is None or user is None or context.user_data is None:
            return
        if user.id != self.config.settings.target_user_id:
            await query.edit_message_text(
                "Only the configured ChatBrief owner can connect its local personal Telegram account."
            )
            return
        if self.account_settings is None or self.history_ingestor is None:
            await query.edit_message_text(
                "ChatBrief cannot access this channel through the bot, and personal-account fallback is not configured."
            )
            return
        chat_id = str(draft["chat_id"])
        title = str(draft["title"])
        context.user_data.pop("source_wizard", None)
        context.user_data["pending_private_source"] = {
            "chat_id": chat_id,
            "title": title,
            "chat_type": str(draft["chat_type"]),
        }
        settings = await self.account_settings.get(user.id)
        decision = await self.account_settings.get_decision(user.id, chat_id)
        if decision == "declined":
            await query.edit_message_text(
                f"You previously declined personal-account access for {title}. "
                "You can change that channel's decision in /settings."
            )
            return
        client = self.history_ingestor.source.client
        approved = decision == "use_personal" and bool(
            settings and settings.personal_fallback_enabled
        )
        if approved:
            if client.is_connected() and await client.is_user_authorized():
                await self._finish_pending_private_source(update, context)
            else:
                await self._start_account_phone_wizard(update, context, edit=True)
            return
        await query.edit_message_text(
            f"I could not verify Bot API access to '{title}'. "
            "To create digests, I can use your personal Telegram account as a fallback. "
            "Do you approve using it to read this channel? Your decision will be remembered "
            "for this channel only. If you decline, I will ask again for a different channel.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            "Approve and connect account", callback_data="acct:approve"
                        )
                    ],
                    [InlineKeyboardButton("Not now", callback_data="acct:decline")],
                ]
            ),
        )

    def _require_account_settings(self) -> TelegramAccountSettingsRepository:
        if self.account_settings is None:
            raise RuntimeError("Telegram account settings are not configured")
        return self.account_settings

    async def handle_settings(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Show the unified settings hub and remembered private-source decisions."""
        if update.message is None or update.effective_user is None or update.effective_chat is None:
            return
        if update.effective_chat.type != "private":
            await update.message.reply_text("Use /settings in your private chat with ChatBrief.")
            return
        if update.effective_user.id != self.config.settings.target_user_id:
            await update.message.reply_text(
                "The linked personal Telegram account is managed only by the configured ChatBrief owner. "
                "You can still manage your own subject groups with /subjects."
            )
            return
        if context.user_data is not None:
            context.user_data.pop("account_setup", None)
            context.user_data.pop("pending_private_source", None)
            context.user_data.pop("pending_private_sources", None)
            context.user_data.pop("pending_private_consent_sources", None)
        await self._show_account_settings(update, update.effective_user.id)

    async def _show_account_settings(
        self, update: Update, user_id: int, *, edit: bool = False, page: int = 0
    ) -> None:
        repository = self._require_account_settings()
        settings = await repository.get(user_id)
        decisions = await repository.list_decisions(user_id)
        page_size = 8
        page_count = max(1, (len(decisions) + page_size - 1) // page_size)
        page = max(0, min(page, page_count - 1))
        visible_decisions = decisions[page * page_size : (page + 1) * page_size]
        fallback = bool(settings and settings.personal_fallback_enabled)
        connected = bool(settings and settings.connection_state == "connected")
        connection_label = (
            "Connected"
            if connected
            else "Login pending"
            if settings and settings.connection_state == "pending"
            else "Not connected"
        )
        phone_hint = f" ({settings.phone_hint})" if settings and settings.phone_hint else ""
        text = (
            "ChatBrief settings\n\n"
            f"Personal Telegram account: {connection_label}{phone_hint}\n"
            f"Use as channel fallback: {'Enabled' if fallback else 'Ask before using'}\n"
            "\nBot API remains the primary reader. Your personal account is used only "
            "when Bot API access is unavailable and you have approved that specific channel.\n"
            "Personal archive ZIP schedule: use /digest_schedule.\n\n"
            f"Channel access decisions · Page {page + 1}/{page_count}:"
        )
        rows: list[list[InlineKeyboardButton]] = []
        for item in visible_decisions:
            decision_label = (
                "Use personal account" if item.decision == "use_personal" else "Declined"
            )
            text += f"\n• {item.source_name}: {decision_label}"
            rows.append(
                [
                    InlineKeyboardButton(
                        f"Allow · {item.source_name[:32]}",
                        callback_data=f"acct:decision:{item.source_id}:use_personal",
                    ),
                    InlineKeyboardButton(
                        f"Decline · {item.source_name[:32]}",
                        callback_data=f"acct:decision:{item.source_id}:declined",
                    ),
                ]
            )
        if not decisions:
            text += "\nNo per-channel decisions saved yet."
        if page_count > 1:
            navigation: list[InlineKeyboardButton] = []
            if page > 0:
                navigation.append(
                    InlineKeyboardButton("‹ Previous", callback_data=f"acct:page:{page - 1}")
                )
            if page + 1 < page_count:
                navigation.append(
                    InlineKeyboardButton("Next ›", callback_data=f"acct:page:{page + 1}")
                )
            rows.append(navigation)
        rows.insert(
            0,
            [
                InlineKeyboardButton(
                    "Connect / verify phone account"
                    if not connected
                    else "Reconnect phone account",
                    callback_data="acct:connect",
                )
            ],
        )
        rows.insert(
            1,
            [
                InlineKeyboardButton(
                    "Disable fallback" if fallback else "Enable fallback",
                    callback_data="acct:disable" if fallback else "acct:enable",
                )
            ],
        )
        rows.extend(
            [
                [
                    InlineKeyboardButton(
                        "Manage subject groups and channels", callback_data="acct:subjects"
                    )
                ],
                [InlineKeyboardButton("Refresh", callback_data="acct:refresh")],
            ]
        )
        markup = InlineKeyboardMarkup(rows)
        if edit and update.callback_query is not None:
            await update.callback_query.edit_message_text(text, reply_markup=markup)
        elif update.message is not None:
            await update.message.reply_text(text, reply_markup=markup)

    async def _start_account_phone_wizard(  # noqa: C901
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, *, edit: bool = False
    ) -> None:
        if self.history_ingestor is None:
            message = "Personal Telegram integration is unavailable in this bot configuration."
            if edit and update.callback_query is not None:
                await update.callback_query.edit_message_text(message)
            elif update.message is not None:
                await update.message.reply_text(message)
            return
        client = self.history_ingestor.source.client
        session_file = Path("sessions/user.session")
        session_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(session_file.parent, 0o700)
        if not client.is_connected():
            await client.connect()
        if session_file.exists():
            os.chmod(session_file, 0o600)
        if await client.is_user_authorized():
            if update.effective_user is not None:
                await self._require_account_settings().set_connection(
                    update.effective_user.id, "connected"
                )
            has_pending_source = bool(
                context.user_data is not None
                and (
                    isinstance(context.user_data.get("pending_private_source"), dict)
                    or isinstance(context.user_data.get("pending_private_sources"), list)
                )
            )
            if context.user_data is not None:
                context.user_data.pop("account_setup", None)
            if has_pending_source:
                await self._finish_pending_private_source(update, context)
            else:
                try:
                    await self.history_ingestor.start_live()
                except Exception as error:  # noqa: BLE001 - Bot API remains available
                    self.logger.warning(
                        "Telethon fallback listener could not start (%s)", type(error).__name__
                    )
            if not has_pending_source and update.callback_query is not None:
                await update.callback_query.edit_message_text(
                    "Your personal Telegram account is already connected. Use /settings to review its access policy."
                )
            return
        if context.user_data is not None:
            context.user_data["account_setup"] = {"step": "phone"}
        prompt = (
            "Personal Telegram connection · Step 1 of 3\n"
            "Send your phone number in international format (for example, +98912...). "
            "Telegram will send a login code. The number and code are used only for this login."
        )
        cancel_markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton("Cancel setup", callback_data="acct:cancel")]]
        )
        if edit and update.callback_query is not None:
            await update.callback_query.edit_message_text(prompt, reply_markup=cancel_markup)
        elif update.message is not None:
            await update.message.reply_text(prompt, reply_markup=cancel_markup)

    async def handle_account_settings_callback(  # noqa: C901
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        query = update.callback_query
        if query is None or update.effective_user is None or context.user_data is None:
            return
        if update.effective_user.id != self.config.settings.target_user_id:
            await query.answer(
                "Only the configured owner can manage the linked Telegram account.", show_alert=True
            )
            return
        await query.answer()
        data = str(query.data or "")
        parts = data.split(":")
        repository = self._require_account_settings()
        user_id = update.effective_user.id
        if data in {"acct:approve", "acct:decline"}:
            pending_batch = context.user_data.get("pending_private_sources")
            pending_single = context.user_data.get("pending_private_source")
            pending_items = (
                pending_batch
                if isinstance(pending_batch, list)
                else [pending_single]
                if isinstance(pending_single, dict)
                else []
            )
            if not pending_items:
                await query.edit_message_text(
                    "This channel access setup expired. Start /register_channel again."
                )
                return
            consent_items = context.user_data.get("pending_private_consent_sources")
            if not isinstance(consent_items, list):
                consent_items = pending_items
            decision = "use_personal" if data == "acct:approve" else "declined"
            for item in consent_items:
                await repository.record_decision(
                    user_id, str(item["chat_id"]), decision, str(item["title"])
                )
            if decision == "declined":
                consent_ids = {str(item["chat_id"]) for item in consent_items}
                previously_approved = [
                    item for item in pending_items if str(item["chat_id"]) not in consent_ids
                ]
                context.user_data.pop("pending_private_consent_sources", None)
                context.user_data.pop("pending_private_source", None)
                if previously_approved:
                    context.user_data["pending_private_sources"] = previously_approved
                    await self._start_account_phone_wizard(update, context, edit=True)
                    return
                context.user_data.pop("pending_private_sources", None)
                current = await repository.get(user_id)
                if self.history_ingestor is not None:
                    try:
                        if current is not None and current.personal_fallback_enabled:
                            await self.history_ingestor.start_live()
                        else:
                            await self.history_ingestor.stop_live()
                    except Exception as error:  # noqa: BLE001 - consent decisions remain durable
                        self.logger.warning(
                            "Telethon listener refresh after consent decline failed (%s)",
                            type(error).__name__,
                        )
                names = ", ".join(str(item["title"]) for item in consent_items)
                await query.edit_message_text(
                    f"Personal-account access was declined for: {names}. "
                    "Each decision is saved separately. No personal-account access will be "
                    "used for those channels; review or change decisions in /settings."
                )
            else:
                await repository.set_fallback(user_id, True)
                context.user_data["pending_private_sources"] = pending_items
                context.user_data.pop("pending_private_consent_sources", None)
                context.user_data.pop("pending_private_source", None)
                await self._start_account_phone_wizard(update, context, edit=True)
            return
        if len(parts) == 3 and parts[1] == "page" and parts[2].isdigit():
            await self._show_account_settings(update, user_id, edit=True, page=int(parts[2]))
            return
        if data == "acct:cancel":
            context.user_data.pop("account_setup", None)
            context.user_data.pop("pending_private_source", None)
            context.user_data.pop("pending_private_sources", None)
            context.user_data.pop("pending_private_consent_sources", None)
            if self.history_ingestor is not None:
                client = self.history_ingestor.source.client
                if client.is_connected() and not await client.is_user_authorized():
                    await self.history_ingestor.source.disconnect()
            await query.edit_message_text(
                "Personal Telegram setup cancelled. No new account session was saved. Use /settings to restart."
            )
            return
        if data == "acct:refresh":
            await self._show_account_settings(update, user_id, edit=True)
            return
        if data == "acct:subjects":
            await self._show_subject_list(update, user_id, edit=True)
            return
        if data == "acct:connect":
            await self._start_account_phone_wizard(update, context, edit=True)
            return
        if data in {"acct:enable", "acct:disable"}:
            enabled = data == "acct:enable"
            await repository.set_fallback(user_id, enabled)
            if enabled:
                await self._start_account_phone_wizard(update, context, edit=True)
            else:
                if self.history_ingestor is not None:
                    await self.history_ingestor.stop_live()
                await query.edit_message_text(
                    "Personal-account fallback is disabled. Bot API remains the primary reader. "
                    "New channels will ask for consent again. Use /settings to review."
                )
            return
        if len(parts) == 4 and parts[1] == "decision" and parts[3] in {"use_personal", "declined"}:
            source_key, decision = parts[2], parts[3]
            decisions = await repository.list_decisions(user_id)
            selected = next((item for item in decisions if item.source_id == source_key), None)
            if selected is None:
                await query.edit_message_text(
                    "That saved decision no longer exists. Use /settings."
                )
                return
            await repository.record_decision(user_id, source_key, decision, selected.source_name)
            if decision == "use_personal":
                await repository.set_fallback(user_id, True)
                registered = (
                    await self.source_management.get_source_by_platform_chat_id(source_key)
                    if self.source_management is not None
                    else None
                )
                if registered is None:
                    await query.edit_message_text(
                        f"Personal-account access is now approved for {selected.source_name}. "
                        "To add it, forward a post from that channel and run /register_channel; "
                        "the saved approval will be used without asking again."
                    )
                else:
                    await self._start_account_phone_wizard(update, context, edit=True)
            else:
                if self.history_ingestor is not None:
                    current_settings = await repository.get(user_id)
                    if current_settings is not None and current_settings.personal_fallback_enabled:
                        await self.history_ingestor.start_live()
                    else:
                        await self.history_ingestor.stop_live()
                await self._show_account_settings(update, user_id, edit=True)
            return
        await query.edit_message_text("This settings action is not available.")

    @staticmethod
    async def _delete_private_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if update.message is None or update.effective_chat is None:
            return
        try:
            await context.bot.delete_message(
                chat_id=update.effective_chat.id, message_id=update.message.message_id
            )
        except TelegramError:
            pass

    async def handle_account_settings_text(  # noqa: C901
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Consume phone, login-code, and optional 2FA password without retaining chat messages."""
        if (
            update.message is None
            or update.effective_user is None
            or update.effective_chat is None
            or update.effective_chat.type != "private"
            or context.user_data is None
            or update.effective_user.id != self.config.settings.target_user_id
        ):
            return
        draft = context.user_data.get("account_setup")
        if not isinstance(draft, dict):
            return
        value = (update.message.text or "").strip()
        step = draft.get("step")
        if not value or value.startswith("/"):
            return
        await self._delete_private_input(update, context)
        if self.history_ingestor is None:
            context.user_data.pop("account_setup", None)
            await update.message.reply_text("Personal Telegram integration is unavailable.")
            return
        client = self.history_ingestor.source.client
        try:
            if step == "phone":
                phone = value.replace(" ", "").replace("-", "")
                if not phone.startswith("+") or not phone[1:].isdigit() or len(phone) < 8:
                    await update.message.reply_text(
                        "Enter a valid international phone number, including + and country code."
                    )
                    return
                session_file = Path("sessions/user.session")
                session_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                os.chmod(session_file.parent, 0o700)
                if not client.is_connected():
                    await client.connect()
                if session_file.exists():
                    os.chmod(session_file, 0o600)
                if await client.is_user_authorized():
                    await self._require_account_settings().set_connection(
                        update.effective_user.id, "connected", f"••••{phone[-4:]}"
                    )
                    context.user_data.pop("account_setup", None)
                    if isinstance(
                        context.user_data.get("pending_private_source"), dict
                    ) or isinstance(context.user_data.get("pending_private_sources"), list):
                        await self._finish_pending_private_source(update, context)
                    else:
                        await self.history_ingestor.start_live()
                    return
                sent = await client.send_code_request(phone)
                draft.update(
                    {"step": "code", "phone": phone, "phone_code_hash": sent.phone_code_hash}
                )
                await self._require_account_settings().set_connection(
                    update.effective_user.id, "pending", f"••••{phone[-4:]}"
                )
                await update.message.reply_text(
                    "Personal Telegram connection · Step 2 of 3\nEnter the login code Telegram sent you. "
                    "This message will be deleted after processing.",
                    reply_markup=InlineKeyboardMarkup(
                        [[InlineKeyboardButton("Cancel setup", callback_data="acct:cancel")]]
                    ),
                )
                return
            if step == "code":
                try:
                    await client.sign_in(
                        phone=str(draft["phone"]),
                        code=value,
                        phone_code_hash=str(draft["phone_code_hash"]),
                    )
                except SessionPasswordNeededError:
                    draft["step"] = "password"
                    await update.message.reply_text(
                        "Personal Telegram connection · Step 3 of 3\nTwo-step verification is enabled. "
                        "Send your Telegram 2FA password; the message will be deleted after processing.",
                        reply_markup=InlineKeyboardMarkup(
                            [[InlineKeyboardButton("Cancel setup", callback_data="acct:cancel")]]
                        ),
                    )
                    return
                await self._complete_account_connection(update, context, str(draft["phone"]))
                return
            if step == "password":
                await client.sign_in(password=value)
                session_file = Path("sessions/user.session")
                if session_file.exists():
                    os.chmod(session_file, 0o600)
                await self._complete_account_connection(update, context, str(draft["phone"]))
                return
        except Exception as error:  # noqa: BLE001 - Telegram auth errors vary by account state
            self.logger.warning("Telegram personal-account setup failed (%s)", type(error).__name__)
            await update.message.reply_text(
                "Telegram could not complete that login step. Check the value and try again, "
                "or send /settings and restart the connection wizard."
            )

    async def _complete_account_connection(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, phone: str
    ) -> None:
        if update.effective_user is None or context.user_data is None:
            return
        await self._require_account_settings().set_connection(
            update.effective_user.id, "connected", f"••••{phone[-4:]}"
        )
        await self._require_account_settings().set_fallback(update.effective_user.id, True)
        context.user_data.pop("account_setup", None)
        if update.message is not None:
            await update.message.reply_text(
                "Personal Telegram account connected. Your approval is saved; Bot API remains primary."
            )
        if isinstance(context.user_data.get("pending_private_source"), dict) or isinstance(
            context.user_data.get("pending_private_sources"), list
        ):
            await self._finish_pending_private_source(update, context)
        elif self.history_ingestor is not None:
            await self.history_ingestor.start_live()

    async def _finish_pending_private_source(  # noqa: C901
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Register every approved channel through the connected personal account."""
        if context.user_data is None or update.effective_user is None:
            return
        pending_batch = context.user_data.get("pending_private_sources")
        pending_single = context.user_data.get("pending_private_source")
        pending_items = (
            pending_batch
            if isinstance(pending_batch, list)
            else [pending_single]
            if isinstance(pending_single, dict)
            else []
        )
        if not pending_items or self.history_ingestor is None or self.source_management is None:
            return

        client = self.history_ingestor.source.client
        added: list[tuple[Any, dict[str, Any]]] = []
        failed: list[str] = []
        for pending in pending_items:
            try:
                raw_chat_id = int(pending["chat_id"])
                entity = await client.get_entity(raw_chat_id)
                visibility = (
                    SourceVisibility.PUBLIC
                    if getattr(entity, "username", None)
                    else SourceVisibility.PRIVATE
                )
                resolved_id = str(telethon_utils.get_peer_id(entity))
                if resolved_id != str(raw_chat_id):
                    raise ValueError("Resolved Telegram channel identity did not match.")
                source = await self.source_management.register_telethon_private_and_subscribe(
                    str(raw_chat_id),
                    str(pending["title"]),
                    self._source_type(str(pending["chat_type"])),
                    update.effective_user.id,
                    visibility=visibility,
                )
                await self._require_account_settings().record_decision(
                    update.effective_user.id,
                    str(pending["chat_id"]),
                    "use_personal",
                    str(pending["title"]),
                )
                added.append((source, pending))
            except Exception as error:  # noqa: BLE001 - continue processing the rest of the batch
                self.logger.info(
                    "Personal Telegram source access failed (%s)", type(error).__name__
                )
                failed.append(str(pending["title"]))

        context.user_data.pop("pending_private_source", None)
        context.user_data.pop("pending_private_sources", None)
        context.user_data.pop("pending_private_consent_sources", None)
        live_ready = False
        if added:
            try:
                await self.history_ingestor.start_live()
                for source, _pending in added:
                    await self.history_ingestor.collect_source_history(
                        source, hours=24, max_messages=1000
                    )
                live_ready = True
            except Exception as error:  # noqa: BLE001 - registration remains durable for recovery
                self.logger.warning(
                    "Telethon fallback listener or batch history import failed (%s)",
                    type(error).__name__,
                )

        lines = []
        if added:
            names = ", ".join(source.display_name for source, _pending in added)
            lines.append(
                f"Added using your personal Telegram account: {names}. "
                "Bot API remains the primary reader."
            )
            lines.append(
                "Telethon live fallback is active and the last 24 hours were imported."
                if live_ready
                else "Access is saved, but live ingestion or history import could not fully start; check /settings or restart ChatBrief."
            )
        if failed:
            lines.append(
                "Could not access these channels with your personal account: "
                + ", ".join(failed)
                + ". Join them with your personal account and retry /register_channel."
            )
        message = "\n\n".join(lines) if lines else "No channels were added."
        if update.message is not None:
            await update.message.reply_text(message)
        elif update.callback_query is not None:
            await update.callback_query.edit_message_text(message)

    @staticmethod
    def _subject_keyboard(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
        rows.append([InlineKeyboardButton("‹ Back to subjects", callback_data="subj:list")])
        rows.append([InlineKeyboardButton("Cancel", callback_data="subj:cancel")])
        return InlineKeyboardMarkup(rows)

    async def _show_subject_list(self, update: Update, user_id: int, *, edit: bool = False) -> None:
        if self.subject_digests is None:
            return
        groups = await self.subject_digests.list_groups(user_id)
        rows = [
            [
                InlineKeyboardButton(
                    f"{group.name} · {group.delivery_mode.upper()}",
                    callback_data=f"subj:group:{group.id}",
                )
            ]
            for group in groups
        ]
        rows.append([InlineKeyboardButton("＋ Create subject group", callback_data="subj:create")])
        markup = InlineKeyboardMarkup(rows)
        message = update.callback_query
        if edit and message is not None:
            await message.edit_message_text(
                "Your scheduled subject digests\nChoose a group to manage, or create one.",
                reply_markup=markup,
            )
        elif update.message is not None:
            await update.message.reply_text(
                "Your scheduled subject digests\nChoose a group to manage, or create one.",
                reply_markup=markup,
            )

    async def _show_subject_group(self, update: Update, user_id: int, group_id: str) -> None:
        if self.subject_digests is None or update.callback_query is None:
            return
        groups = await self.subject_digests.list_groups(user_id)
        group = next((item for item in groups if item.id == group_id), None)
        if group is None:
            await update.callback_query.edit_message_text("That subject group was not found.")
            return
        sources = await self.subject_digests.list_group_sources(user_id, group_id)
        schedule = await self.subject_digests.get_schedule(user_id, group_id)
        runs = await self.subject_digests.list_recent_runs(user_id, group_id, limit=3)
        if schedule is None:
            schedule_text = "Not scheduled"
        elif not schedule["enabled"]:
            schedule_text = f"Disabled · every {schedule['interval_minutes']} minutes"
        else:
            schedule_text = f"Every {schedule['interval_minutes']} minutes · next UTC run {schedule['next_run_at']}"
        source_text = (
            "\n".join(f"• {name}" for _source_id, name in sources) or "No sources selected"
        )
        run_text = (
            "\n".join(
                f"• {run.state} · {run.window_end_at} · attempt {run.attempt_count}" for run in runs
            )
            or "No runs yet"
        )
        text = (
            f"Subject: {group.name}\nMode: {group.delivery_mode.upper()}\n"
            f"Schedule: {schedule_text}\n\nSources ({len(sources)}):\n{source_text}"
            f"\n\nRecent runs:\n{run_text}\n\nChoose an action:"
        )
        rows = [
            [
                InlineKeyboardButton(
                    "＋ Add subscribed sources", callback_data=f"subj:add:{group_id}:0"
                )
            ],
            [
                InlineKeyboardButton(
                    "− Remove group sources", callback_data=f"subj:remove:{group_id}:0"
                )
            ],
            [
                InlineKeyboardButton("AI digest", callback_data=f"subj:mode:{group_id}:ai"),
                InlineKeyboardButton(
                    "Regular posts", callback_data=f"subj:mode:{group_id}:regular"
                ),
            ],
            [InlineKeyboardButton("Set interval", callback_data=f"subj:interval:{group_id}")],
            [InlineKeyboardButton("Disable schedule", callback_data=f"subj:disable:{group_id}")],
            [InlineKeyboardButton("Delete group", callback_data=f"subj:delete:{group_id}")],
            [InlineKeyboardButton("Refresh status", callback_data=f"subj:group:{group_id}")],
        ]
        await update.callback_query.edit_message_text(
            text, reply_markup=self._subject_keyboard(rows)
        )

    async def _show_subject_sources(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
        user_id: int,
        group_id: str,
        *,
        remove: bool,
        page: int = 0,
    ) -> None:
        if (
            self.subject_digests is None
            or self.source_management is None
            or update.callback_query is None
        ):
            return
        subscriptions = await self.source_management.list_user_subscriptions(user_id)
        group_sources = await self.subject_digests.list_group_sources(user_id, group_id)
        selected = {source_id for source_id, _name in group_sources}
        eligible = [
            (source.id, source.display_name)
            for source, _subscription in subscriptions
            if (source.id in selected) == remove
        ]
        page_size = 8
        page_count = max(1, (len(eligible) + page_size - 1) // page_size)
        page = max(0, min(page, page_count - 1))
        current = eligible[page * page_size : (page + 1) * page_size]
        if context.user_data is not None:
            context.user_data["subject_digest_source_actions"] = {
                str(index): (group_id, source_id, "remove" if remove else "add")
                for index, (source_id, _name) in enumerate(current)
            }
        rows = [
            [
                InlineKeyboardButton(
                    ("Remove · " if remove else "Add · ") + name[:48],
                    callback_data=f"subj:pick:{index}:{'remove' if remove else 'add'}",
                )
            ]
            for index, (_source_id, name) in enumerate(current)
        ]
        navigation = []
        if page:
            navigation.append(
                InlineKeyboardButton(
                    "‹", callback_data=f"subj:{'remove' if remove else 'add'}:{group_id}:{page - 1}"
                )
            )
        if page + 1 < page_count:
            navigation.append(
                InlineKeyboardButton(
                    "›", callback_data=f"subj:{'remove' if remove else 'add'}:{group_id}:{page + 1}"
                )
            )
        if navigation:
            rows.append(navigation)
        rows.append([InlineKeyboardButton("Done", callback_data=f"subj:group:{group_id}")])
        title = "Remove sources from" if remove else "Add your subscribed sources to"
        await update.callback_query.edit_message_text(
            f"{title} this subject group.\n"
            "Only active subscriptions with current private-source authorization are listed.\n"
            f"Page {page + 1}/{page_count} · {len(eligible)} available",
            reply_markup=InlineKeyboardMarkup(rows),
        )

    async def handle_subjects(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """List and create independently scheduled subject digest groups."""
        if update.effective_user is None or update.message is None or update.effective_chat is None:
            return
        if update.effective_chat.type != "private":
            await update.message.reply_text("Use /subjects in your private chat with ChatBrief.")
            return
        if self.subject_digests is None:
            await update.message.reply_text("Subject digest management is not configured.")
            return
        if context.args and context.args[0].lower() == "new":
            if context.user_data is not None:
                context.user_data["subject_digest_step"] = "create"
            await update.message.reply_text(
                "Send a name for the new subject group (1–80 characters)."
            )
            return
        if context.args and context.args[0].lower() == "status":
            groups = await self.subject_digests.list_groups(update.effective_user.id)
            if not groups:
                await update.message.reply_text(
                    "No subject groups yet. Use /subjects to create one."
                )
                return
            lines = []
            for group in groups:
                schedule = await self.subject_digests.get_schedule(
                    update.effective_user.id, group.id
                )
                next_run = (
                    schedule["next_run_at"] if schedule and schedule["enabled"] else "not scheduled"
                )
                lines.append(f"• {group.name}: {group.delivery_mode}, {next_run}")
            await update.message.reply_text("Subject digest status (UTC):\n" + "\n".join(lines))
            return
        if context.user_data is not None:
            context.user_data.pop("subject_digest_step", None)
        await self._show_subject_list(update, update.effective_user.id)

    async def handle_subject_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Consume text only for subject creation and custom interval steps."""
        if update.message is None or update.effective_user is None or update.effective_chat is None:
            return
        if update.effective_chat.type != "private" or context.user_data is None:
            return
        step = context.user_data.get("subject_digest_step")
        value = (update.message.text or "").strip()
        if step == "create":
            if self.subject_digests is None:
                return
            try:
                group = await self.subject_digests.create_group(update.effective_user.id, value)
            except Exception as exc:
                await update.message.reply_text(f"Could not create that group: {exc}")
                return
            context.user_data.pop("subject_digest_step", None)
            await update.message.reply_text(
                f"Created '{group.name}' in AI mode. Open /subjects to add sources and set its schedule."
            )
        elif step == "interval":
            if self.subject_digests is None:
                return
            group_id = context.user_data.get("subject_digest_group_id")
            try:
                minutes = int(value)
                await self.subject_digests.configure_schedule(
                    update.effective_user.id,
                    str(group_id),
                    minutes,
                    starts_at=datetime.now(timezone.utc),
                )
            except (ValueError, LookupError) as exc:
                await update.message.reply_text(f"Send an integer of at least 15 minutes. {exc}")
                return
            context.user_data.pop("subject_digest_step", None)
            context.user_data.pop("subject_digest_group_id", None)
            await update.message.reply_text(f"Schedule saved: every {minutes} minutes (UTC).")

    async def handle_subject_callback(  # noqa: C901
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle subject group, source, mode, and interval controls."""
        query = update.callback_query
        if query is None or update.effective_user is None or update.effective_chat is None:
            return
        await query.answer()
        if update.effective_chat.type != "private" or self.subject_digests is None:
            await query.edit_message_text("Subject settings are only available in a private chat.")
            return
        parts = str(query.data or "").split(":")
        if len(parts) < 2 or parts[0] != "subj":
            return
        action = parts[1]
        user_id = update.effective_user.id
        if action == "cancel":
            if context.user_data is not None:
                context.user_data.pop("subject_digest_step", None)
                context.user_data.pop("subject_digest_group_id", None)
            await self._show_subject_list(update, user_id, edit=True)
        elif action == "list":
            await self._show_subject_list(update, user_id, edit=True)
        elif action == "create":
            if context.user_data is not None:
                context.user_data["subject_digest_step"] = "create"
            await query.edit_message_text(
                "Send a name for the new subject group (1–80 characters)."
            )
        elif action == "group" and len(parts) == 3:
            await self._show_subject_group(update, user_id, parts[2])
        elif action in {"add", "remove"} and len(parts) == 4 and parts[3].isdigit():
            await self._show_subject_sources(
                update, context, user_id, parts[2], remove=action == "remove", page=int(parts[3])
            )
        elif action == "pick" and len(parts) == 4 and parts[2].isdigit():
            source_actions = (
                context.user_data.get("subject_digest_source_actions", {})
                if context.user_data is not None
                else {}
            )
            selected = source_actions.get(parts[2]) if isinstance(source_actions, dict) else None
            if not isinstance(selected, tuple) or len(selected) != 3:
                await query.edit_message_text("That selection expired. Reopen the source list.")
                return
            group_id, source_id, operation = selected
            if operation != parts[3]:
                return
            try:
                if operation == "add":
                    await self.subject_digests.add_source(user_id, group_id, source_id)
                elif operation == "remove":
                    await self.subject_digests.remove_source(user_id, group_id, source_id)
                else:
                    return
            except (LookupError, PermissionError) as exc:
                await query.edit_message_text(f"Could not update that source: {exc}")
                return
            await self._show_subject_sources(
                update, context, user_id, group_id, remove=operation == "remove", page=0
            )
        elif action == "mode" and len(parts) == 4:
            try:
                await self.subject_digests.set_delivery_mode(user_id, parts[2], parts[3])
            except (ValueError, LookupError) as exc:
                await query.edit_message_text(f"Could not change the digest mode: {exc}")
                return
            await self._show_subject_group(update, user_id, parts[2])
        elif action == "interval" and len(parts) == 3:
            group_id = parts[2]
            rows = [
                [
                    InlineKeyboardButton(
                        f"Every {label}", callback_data=f"subj:setinterval:{group_id}:{minutes}"
                    )
                ]
                for label, minutes in (
                    ("1 hour", 60),
                    ("3 hours", 180),
                    ("6 hours", 360),
                    ("12 hours", 720),
                    ("24 hours", 1440),
                )
            ]
            rows.append(
                [
                    InlineKeyboardButton(
                        "Custom minutes…", callback_data=f"subj:custominterval:{group_id}"
                    )
                ]
            )
            await query.edit_message_text(
                "Choose how often this subject digest should run. The first window starts now.",
                reply_markup=self._subject_keyboard(rows),
            )
        elif action == "setinterval" and len(parts) == 4 and parts[3].isdigit():
            minutes = int(parts[3])
            try:
                await self.subject_digests.configure_schedule(
                    user_id, parts[2], minutes, starts_at=datetime.now(timezone.utc)
                )
            except (ValueError, LookupError) as exc:
                await query.edit_message_text(f"Could not save that interval: {exc}")
                return
            await self._show_subject_group(update, user_id, parts[2])
        elif action == "custominterval" and len(parts) == 3:
            if context.user_data is not None:
                context.user_data["subject_digest_step"] = "interval"
                context.user_data["subject_digest_group_id"] = parts[2]
            await query.edit_message_text("Send the interval in minutes (minimum 15).")
        elif action == "disable" and len(parts) == 3:
            await self.subject_digests.disable_schedule(user_id, parts[2])
            await self._show_subject_group(update, user_id, parts[2])
        elif action == "delete" and len(parts) == 3:
            try:
                deleted = await self.subject_digests.delete_group(user_id, parts[2])
            except RuntimeError as exc:
                await query.edit_message_text(f"Could not delete the group: {exc}")
                return
            await query.edit_message_text(
                "Subject group and its schedule were deleted."
                if deleted
                else "That group was not found.",
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Back to subjects", callback_data="subj:list")]]
                ),
            )

    async def handle_backfill(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Run an explicit, owner-only Telethon history backfill."""
        if update.effective_user is None or update.message is None:
            return
        if update.effective_chat is None or update.effective_chat.type != "private":
            await update.message.reply_text("Use /backfill in your private chat with Chatbrief.")
            return
        if update.effective_user.id != self.config.settings.target_user_id:
            await update.message.reply_text(
                "Only the configured account can request history backfill."
            )
            return
        if self.history_ingestor is None:
            await update.message.reply_text("Linked Telegram history is not configured.")
            return
        args = context.args or []
        if len(args) > 1:
            await update.message.reply_text("Usage: /backfill [hours] (1–720).")
            return
        try:
            hours = int(args[0]) if args else self.config.settings.lookback_hours
        except ValueError:
            await update.message.reply_text("Hours must be an integer between 1 and 720.")
            return
        if not 1 <= hours <= 720:
            await update.message.reply_text("Hours must be between 1 and 720.")
            return
        await update.message.reply_text(f"Importing up to {hours} hours of accessible history…")
        try:
            count = await self.history_ingestor.backfill(
                hours, self.config.settings.max_messages_per_channel
            )
        except Exception as error:  # noqa: BLE001 - command reports failure without stopping polling
            self.logger.warning(
                "Requested Telegram history backfill failed (%s)", type(error).__name__
            )
            await update.message.reply_text(
                "History import failed. Check the application log for details."
            )
            return
        await update.message.reply_text(
            f"History import complete: {count} messages added or updated."
        )

    async def handle_digest(
        self,
        update: Update,
        _context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """
        Handle /digest command.
        """
        if update.effective_user is None or update.message is None:
            return

        user_id = update.effective_user.id

        access_result = self.command_service.check_access(user_id)
        if access_result is not None:
            if access_result.status is CommandStatus.RATE_LIMITED:
                await update.message.reply_text(access_result.message)
            return

        await update.message.reply_text(self._ui["generating_digest"])

        result = await self.command_service.digest(
            user_id,
            access_checked=True,
        )

        await update.message.reply_text(result.message)

    async def handle_cleanup(
        self,
        update: Update,
        _context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """
        Handle /cleanup command.
        """
        if update.effective_user is None or update.message is None:
            return

        user_id = update.effective_user.id

        access_result = self.command_service.check_access(user_id)
        if access_result is not None:
            if access_result.status is CommandStatus.RATE_LIMITED:
                await update.message.reply_text(access_result.message)
            return

        await update.message.reply_text(self._ui["cleaning_up"])

        result = await self.command_service.cleanup(
            user_id,
            access_checked=True,
        )

        await update.message.reply_text(result.message)

    async def handle_status(
        self,
        update: Update,
        _context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """
        Handle /status command.
        """
        if update.effective_user is None or update.message is None:
            return

        result = self.command_service.status(update.effective_user.id)

        if result.status is CommandStatus.UNAUTHORIZED:
            return

        await update.message.reply_text(
            result.message,
            parse_mode="Markdown",
        )

    async def handle_help(
        self,
        update: Update,
        _context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """
        Handle /help and /start commands.
        """
        if update.effective_user is None or update.message is None:
            return

        if self.source_management is not None:
            await self.source_management.ensure_user(update.effective_user.id)
        result = self.command_service.help(update.effective_user.id)
        if self.source_management is not None:
            onboarding = (
                "Chatbrief source setup\n\n"
                "Public sources: add Chatbrief as a chat administrator, then use /subscribe "
                "in this private chat and choose Public source.\n\n"
                "Private group: add Chatbrief as an administrator and run /register_source "
                "inside the group, then confirm the registration prompt.\n\n"
                "Channels: run /register_channel in this private chat, forward one or more "
                "channel posts, then tap Finish and verify. Bot API-accessible channels are "
                "registered normally; channels the bot cannot read are grouped into one "
                "personal-account consent prompt. This fallback applies to public and private channels; "
                "your personal account must be able to access the channel. Forwarding must be allowed by the channel.\n\n"
                "After a private source is registered, its manager can use /share or /unshare "
                "in this private chat; the wizard asks for the source chat ID and target user ID. "
                "Authorized users use /subscribe and choose Registered source. Use /sources "
                "to list subscriptions and /unsubscribe to choose one to end.\n\n"
                "If the current private-source manager leaves or loses administrator status, "
                "another current chat administrator can use /claim_source inside the group "
                "or reply to a forwarded private-channel post with /claim_source.\n\n"
                "Collection starts when Chatbrief receives new updates. Historical messages "
                "are imported only when you explicitly request /backfill [hours] from your "
                "linked Telegram account. Use /export to request your own archive, "
                "/export_status to inspect it, and /cancel_export to cancel before processing starts. "
                "Set a personal archive schedule with the interactive /digest_schedule wizard; "
                "use /digest_schedule status to inspect it or /digest_schedule off to disable it. "
                "Manage independent AI or regular scheduled subject digests with /subjects. "
                "Use /channels or /channel_status to inspect channel visibility and reader, "
                "/sync_channels to recheck access, and /settings to edit remembered per-channel "
                "decisions or connect your personal account. Use /subjects status for digest "
                "schedules and recent run states. "
                "The legacy /digest command remains restricted to its "
                "configured account."
            )
            if result.status is CommandStatus.SUCCESS:
                onboarding = (
                    f"{onboarding}\n\nLegacy commands for the configured account:\n{result.message}"
                )
            await update.message.reply_text(onboarding)
            return
        if result.status is CommandStatus.UNAUTHORIZED:
            return
        await update.message.reply_text(result.message, parse_mode="Markdown")

    async def run(self) -> None:
        """Initialize the Bot API and start durable, sequential long polling."""
        if not self.app:
            self.setup_application()

        if self.app is None:
            raise RuntimeError("Application failed to initialize")
        if self._polling_task is not None and not self._polling_task.done():
            raise RuntimeError("Telegram polling is already running")

        self.logger.info("Initializing Telegram Bot API polling...")
        await self.app.initialize()
        await self.app.start()
        await self.setup_bot_menu()
        self._last_update_id = (
            await self.update_checkpoint.get_last_update_id()
            if self.update_checkpoint is not None
            else None
        )
        self._stop_polling.clear()
        self._polling_task = asyncio.create_task(
            self._poll_updates(),
            name="chatbrief-telegram-update-poller",
        )
        self.logger.info("Telegram Bot API initialized; durable update polling started")

    async def _poll_updates(self) -> None:
        """Process updates before advancing Telegram's durable polling offset."""
        if self.app is None:
            raise RuntimeError("Telegram application is not initialized")

        failures = 0
        allowed_updates = [
            "message",
            "edited_message",
            "channel_post",
            "edited_channel_post",
            "my_chat_member",
            "callback_query",
        ]
        while not self._stop_polling.is_set():
            try:
                await self._poll_once(self._last_update_id, allowed_updates)
                failures = 0
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001  # polling must survive transient failures
                failures += 1
                delay = self._poll_retry_delay(error, failures)
                self.logger.warning(
                    "Telegram update polling/processing failed; retrying in %.1f seconds (%s)",
                    delay,
                    type(error).__name__,
                )
                try:
                    await asyncio.wait_for(self._stop_polling.wait(), timeout=delay)
                except TimeoutError:
                    continue

    async def _poll_once(
        self, last_update_id: int | None, allowed_updates: list[str]
    ) -> int | None:
        """Fetch one batch, persist each message, then checkpoint each update."""
        if self.app is None:
            raise RuntimeError("Telegram application is not initialized")
        self._last_update_id = last_update_id
        updates = await self.app.bot.get_updates(
            offset=last_update_id + 1 if last_update_id is not None else None,
            timeout=30,
            read_timeout=35,
            allowed_updates=allowed_updates,
        )
        for update in updates:
            if self.update_ingestor is not None:
                await self.update_ingestor.handle_update(update)
            await self.app.process_update(update)
            if self.update_checkpoint is not None:
                last_update_id = await self.update_checkpoint.advance(update.update_id)
            else:
                last_update_id = update.update_id
            self._last_update_id = last_update_id
        return last_update_id

    @staticmethod
    def _poll_retry_delay(error: Exception, failures: int) -> float:
        """Apply bounded exponential retry while respecting Telegram retry_after."""
        delay = min(30.0, float(2 ** min(failures - 1, 5)))
        retry_after = getattr(error, "retry_after", None)
        if isinstance(retry_after, timedelta):
            retry_seconds = retry_after.total_seconds()
        elif isinstance(retry_after, (int, float)):
            retry_seconds = float(retry_after)
        else:
            retry_seconds = 0.0
        return max(delay, retry_seconds)

    async def stop(self) -> None:
        """Stop polling and gracefully shut down the Telegram application."""
        if self.app is None:
            return

        self.logger.info("Stopping bot...")
        self._stop_polling.set()
        if self._polling_task is not None and not self._polling_task.done():
            self._polling_task.cancel()
            try:
                await self._polling_task
            except asyncio.CancelledError:
                pass
        self._polling_task = None
        if self.app.running:
            await self.app.stop()
        await self.app.shutdown()
