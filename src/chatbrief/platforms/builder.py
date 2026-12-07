"""Build platform-specific application components."""

import logging

from chatbrief.application_storage import (
    DigestScheduleRepository,
    SourceManagementRepository,
    SubjectDigestRepository,
    TelegramAccountSettingsRepository,
    TelegramUpdateCheckpointRepository,
)
from chatbrief.commands.protocols import CommandServiceProtocol
from chatbrief.config.models import Config, Platform
from chatbrief.platforms.base import Bot, MessageSender, MessageSource
from chatbrief.platforms.telegram.history_ingestion import TelegramHistoryIngestor
from chatbrief.platforms.telegram.ingestion import TelegramUpdateIngestor
from chatbrief.platforms.telegram.telegram_bot import TelegramBot
from chatbrief.platforms.telegram.telegram_sender import TelegramMessageSender
from chatbrief.platforms.telegram.telegram_source import TelegramMessageSource


class PlatformBuilder:
    """Build the concrete messaging-platform components."""

    def __init__(
        self,
        config: Config,
        logger: logging.Logger,
    ) -> None:
        """Initialize the platform builder."""
        self.config = config
        self.logger = logger

    def create_services(self) -> tuple[MessageSource, MessageSender]:
        """Create the message source and sender for the configured platform."""
        if self.config.platform is Platform.TELEGRAM:
            return (
                TelegramMessageSource(self.config, self.logger),
                TelegramMessageSender(self.config, self.logger),
            )

        if self.config.platform is Platform.BALE:
            raise NotImplementedError("Bale platform is configured but not implemented yet.")

        raise ValueError(f"Unsupported platform: {self.config.platform}")

    def create_bot(
        self,
        command_service: CommandServiceProtocol,
        *,
        update_ingestor: TelegramUpdateIngestor | None = None,
        update_checkpoint: TelegramUpdateCheckpointRepository | None = None,
        source_management: SourceManagementRepository | None = None,
        digest_schedules: DigestScheduleRepository | None = None,
        subject_digests: SubjectDigestRepository | None = None,
        history_ingestor: TelegramHistoryIngestor | None = None,
        account_settings: TelegramAccountSettingsRepository | None = None,
    ) -> Bot:
        """Create the bot for the configured platform."""
        if self.config.platform is Platform.TELEGRAM:
            bot = TelegramBot(
                config=self.config,
                logger=self.logger,
                command_service=command_service,
                update_ingestor=update_ingestor,
                update_checkpoint=update_checkpoint,
                source_management=source_management,
                digest_schedules=digest_schedules,
                subject_digests=subject_digests,
                history_ingestor=history_ingestor,
                account_settings=account_settings,
            )
            bot.setup_application()
            return bot

        if self.config.platform is Platform.BALE:
            raise NotImplementedError("Bale platform is configured but not implemented yet.")

        raise ValueError(f"Unsupported platform: {self.config.platform}")
