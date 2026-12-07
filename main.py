#!/usr/bin/env python3
"""
Chatbrief - Automated Multi-Platform Digest Generator.

Main entry point and composition root for the application.
"""

import asyncio
import logging
import signal
import sys
from contextlib import suppress
from typing import Any, cast

from chatbrief.application_storage import (
    ApplicationDatabase,
    ArchiveContentRepository,
    ArchiveRepository,
    DigestScheduleRepository,
    ExportRuntime,
    MediaAssetRepository,
    MediaRetentionExecutor,
    MessageIngestionService,
    PrivateMediaStorage,
    SourceManagementRepository,
    SubjectDigestRepository,
    SubjectDigestRuntime,
    TelegramAccountSettingsRepository,
    TelegramUpdateCheckpointRepository,
)
from chatbrief.commands.service import CommandService
from chatbrief.config.loader import load_config
from chatbrief.config.models import Config, Platform
from chatbrief.platforms.base import Bot, MessageSender, MessageSource
from chatbrief.platforms.builder import PlatformBuilder
from chatbrief.platforms.telegram.history_ingestion import TelegramHistoryIngestor
from chatbrief.platforms.telegram.ingestion import TelegramUpdateIngestor
from chatbrief.platforms.telegram.telegram_bot import TelegramBot
from chatbrief.platforms.telegram.telegram_sender import TelegramMessageSender
from chatbrief.scheduler import DigestScheduler
from chatbrief.utils import setup_logging


class ChatbriefApp:
    """Main application controller and composition root."""

    def __init__(self) -> None:
        """Initialize the application."""
        self.config: Config | None = None
        self.logger: logging.Logger | None = None

        self.source: MessageSource | None = None
        self.sender: MessageSender | None = None
        self.bot: Bot | None = None

        self.scheduler: DigestScheduler | None = None
        self.command_service: CommandService | None = None
        self.application_database: ApplicationDatabase | None = None
        self.export_runtime: ExportRuntime | None = None
        self.export_runtime_task: asyncio.Task[None] | None = None
        self.subject_digest_runtime: SubjectDigestRuntime | None = None
        self.subject_digest_runtime_task: asyncio.Task[None] | None = None
        self.history_ingestor: TelegramHistoryIngestor | None = None
        self.telegram_account_settings: TelegramAccountSettingsRepository | None = None

        # MCPServer's type is not imported here because Pyright cannot
        # resolve the external mcp.server module in the current environment.
        self.mcp: Any = None
        self.mcp_task: asyncio.Task[None] | None = None

        self.shutdown_event = asyncio.Event()

    def _require_initialized(
        self,
    ) -> tuple[
        Config,
        logging.Logger,
        MessageSource,
        MessageSender,
        Bot,
        DigestScheduler,
    ]:
        """Return initialized application components."""
        config = self.config
        logger = self.logger
        source = self.source
        sender = self.sender
        bot = self.bot
        scheduler = self.scheduler

        if (
            config is None
            or logger is None
            or source is None
            or sender is None
            or bot is None
            or scheduler is None
        ):
            raise RuntimeError("Application has not been initialized")

        return (
            config,
            logger,
            source,
            sender,
            bot,
            scheduler,
        )

    async def initialize(self) -> bool:
        """Load configuration and set up all application components."""
        try:
            # Load configuration.
            print("Loading configuration...")
            config = load_config()
            self.config = config

            # Set up logging.
            logger = setup_logging(config.log_level)
            self.logger = logger

            logger.info("=" * 70)
            logger.info("🚀 CHATBRIEF STARTING")
            logger.info("=" * 70)

            # ---------------------------------------------------------
            # Required application-state persistence
            # ---------------------------------------------------------
            #
            # This database is independent of the optional message-history
            # store. Initialize it before constructing services so startup
            # fails closed if required application state is unavailable.
            application_database = ApplicationDatabase(config.application_storage.path)
            await application_database.initialize()
            self.application_database = application_database

            logger.info("Application-state database initialized")

            # Display configuration.
            logger.info("Platform: %s", config.platform.value)
            logger.info(
                "Configured channels: %d",
                len(config.channels),
            )

            for channel in config.channels:
                logger.info(
                    "  • %s (%s)",
                    channel.name,
                    channel.id,
                )

            logger.info(
                "Schedule: Daily at %s %s",
                config.settings.schedule_time,
                config.settings.timezone,
            )
            logger.info(
                "Target user: %s",
                config.settings.target_user_id,
            )
            logger.info(
                "AI provider: %s, model: %s",
                config.settings.ai_provider,
                config.settings.ai_model,
            )

            # ---------------------------------------------------------
            # Platform layer
            # ---------------------------------------------------------
            #
            # The composition root is the only place that decides
            # which concrete platform implementation to use.
            #
            # Everything below this point works with the platform-neutral
            # MessageSource / MessageSender / Bot interfaces.
            logger.info(
                "Initializing %s platform...",
                config.platform.value,
            )

            platform_builder = PlatformBuilder(
                config=config,
                logger=logger,
            )

            source, sender = platform_builder.create_services()

            self.source = source
            self.sender = sender

            # ---------------------------------------------------------
            # Application services
            # ---------------------------------------------------------

            logger.info("Initializing scheduler...")

            scheduler = DigestScheduler(
                config=config,
                logger=logger,
                source=source,
                sender=sender,
            )

            self.scheduler = scheduler

            logger.info("Initializing command service...")

            command_service = CommandService(
                config=config,
                logger=logger,
                source=source,
                sender=sender,
                scheduler=scheduler,
            )

            self.command_service = command_service

            # ---------------------------------------------------------
            # Platform bot
            # ---------------------------------------------------------
            #
            # The bot receives the already-created application service.
            # The Telegram adapter translates Telegram commands into
            # calls to CommandService.
            logger.info("Initializing bot...")

            archive_repository = ArchiveRepository(application_database)
            archive_content_repository = ArchiveContentRepository(application_database)
            ingestion_service = MessageIngestionService(
                archive_repository,
                archive_content_repository,
            )
            media_repository = MediaAssetRepository(application_database)
            media_storage = PrivateMediaStorage(config.application_storage.media_storage_path)
            update_ingestor = TelegramUpdateIngestor(
                ingestion_service,
                archive_repository,
                media_assets=media_repository,
                media_storage=media_storage,
                max_media_file_bytes=config.application_storage.max_media_file_bytes,
                max_media_storage_bytes=config.application_storage.max_media_storage_bytes,
                logger=logger,
            )
            update_checkpoint = TelegramUpdateCheckpointRepository(application_database)
            source_management = SourceManagementRepository(application_database)
            if config.platform is Platform.TELEGRAM:
                from chatbrief.platforms.telegram.telegram_source import TelegramMessageSource

                self.history_ingestor = TelegramHistoryIngestor(
                    cast(TelegramMessageSource, source),
                    ingestion_service,
                    source_management,
                    config.settings.target_user_id,
                    logger,
                )
            self.telegram_account_settings = TelegramAccountSettingsRepository(application_database)
            bot = platform_builder.create_bot(
                command_service=command_service,
                update_ingestor=update_ingestor,
                update_checkpoint=update_checkpoint,
                source_management=source_management,
                digest_schedules=DigestScheduleRepository(application_database),
                subject_digests=SubjectDigestRepository(application_database),
                history_ingestor=self.history_ingestor,
                account_settings=self.telegram_account_settings,
            )

            self.bot = bot

            # ---------------------------------------------------------
            # Durable export background runtime
            # ---------------------------------------------------------
            if config.platform is Platform.TELEGRAM:
                telegram_bot = cast(TelegramBot, bot)
                self.export_runtime = ExportRuntime(
                    application_database,
                    config.application_storage.export_staging_path,
                    telegram_bot.api_bot,
                    logger,
                    media_retention=MediaRetentionExecutor(media_repository, media_storage),
                    media_retention_days=config.application_storage.message_retention_days,
                    media_storage=media_storage,
                    max_media_archive_bytes=config.application_storage.max_media_archive_bytes,
                )
                telegram_bot.export_jobs = self.export_runtime.jobs
                telegram_bot.export_deliveries = self.export_runtime.deliveries
                self.subject_digest_runtime = SubjectDigestRuntime.for_telegram(
                    application_database,
                    telegram_bot.api_bot,
                    config,
                    logger,
                )
                logger.info("Export and subject-digest background runtimes composed")

            # ---------------------------------------------------------
            # Optional MCP server
            # ---------------------------------------------------------

            if config.mcp.enabled:
                logger.info("Initializing MCP server...")
                from chatbrief.mcp_server import build_server

                self.mcp = build_server(
                    config,
                    logger,
                    source,
                )

            logger.info("✅ Initialization complete")
            return True

        except FileNotFoundError as e:
            print(f"❌ Configuration error: {e}")
            print("\nPlease ensure:")
            print("1. config.yaml exists and is properly configured")
            print("2. .env file exists with required API credentials")
            print("\nSee .env.example and SPECIFICATION.md for details.")
            return False

        except ValueError as e:
            print(f"❌ Configuration error: {e}")
            return False

        except Exception as e:
            print(f"❌ Initialization failed: {e}")

            import traceback

            traceback.print_exc()
            return False

    async def run(self) -> None:
        """Run the application."""
        (
            config,
            logger,
            _source,
            _sender,
            bot,
            scheduler,
        ) = self._require_initialized()

        # Start scheduler.
        logger.info("Starting scheduler...")
        scheduler.start()

        # Start platform bot.
        logger.info(
            "Starting %s bot...",
            config.platform.value,
        )
        await bot.run()

        # Only start the personal-account reader when the owner explicitly enabled
        # fallback and the local Telethon session is still authorized.
        if self.history_ingestor is not None and self.telegram_account_settings is not None:
            account_settings = await self.telegram_account_settings.get(
                config.settings.target_user_id
            )
            if (
                account_settings is not None
                and account_settings.personal_fallback_enabled
                and account_settings.connection_state == "connected"
            ):
                try:
                    await self.history_ingestor.start_live()
                except Exception as error:  # noqa: BLE001 - bot ingestion remains available
                    logger.warning(
                        "Personal Telegram fallback could not start (%s); Bot API ingestion remains active",
                        type(error).__name__,
                    )

        # The Telegram Application has initialized its Bot API client by this
        # point, so export delivery and cleanup can safely use that same client.
        if self.export_runtime is not None and not self.shutdown_event.is_set():
            logger.info("Starting export worker and cleanup maintenance...")
            self.export_runtime_task = asyncio.create_task(
                self.export_runtime.run(),
                name="chatbrief-export-runtime",
            )
            self.export_runtime_task.add_done_callback(self._observe_export_runtime)

        if self.subject_digest_runtime is not None and not self.shutdown_event.is_set():
            logger.info("Starting scheduled subject-digest runtime...")
            self.subject_digest_runtime_task = asyncio.create_task(
                self.subject_digest_runtime.run(),
                name="chatbrief-subject-digest-runtime",
            )
            self.subject_digest_runtime_task.add_done_callback(self._observe_subject_digest_runtime)

        # Start MCP server if enabled.
        if self.mcp is not None:
            mcp_cfg = config.mcp

            logger.info(
                "Starting MCP server on http://%s:%d%s",
                mcp_cfg.host,
                mcp_cfg.port,
                mcp_cfg.path,
            )

            self.mcp_task = asyncio.create_task(
                self.mcp.run_streamable_http_async(
                    host=mcp_cfg.host,
                    port=mcp_cfg.port,
                    streamable_http_path=mcp_cfg.path,
                )
            )

        logger.info("=" * 70)
        logger.info("✅ CHATBRIEF IS RUNNING")
        logger.info("=" * 70)
        logger.info(
            "Platform: %s",
            config.platform.value,
        )
        logger.info("Scheduler: Active")
        logger.info(
            "Next digest: %s",
            scheduler.get_next_run_time(),
        )
        logger.info("Bot: Active")

        if self.mcp_task is not None:
            mcp_cfg = config.mcp

            logger.info(
                "MCP server: http://%s:%d%s",
                mcp_cfg.host,
                mcp_cfg.port,
                mcp_cfg.path,
            )

        logger.info("")
        logger.info("Available commands:")
        logger.info("  /digest - Generate digest instantly")
        logger.info("  /status - Show status")
        logger.info("  /help - Show help")
        logger.info("")
        logger.info("Press Ctrl+C to stop")
        logger.info("=" * 70)

        await self.shutdown_event.wait()

    def _observe_export_runtime(self, task: asyncio.Task[None]) -> None:
        """Retrieve and log unexpected background-runtime termination."""
        if task.cancelled():
            return
        error = task.exception()
        if error is not None and self.logger is not None:
            self.logger.error(
                "Export background runtime stopped unexpectedly; requesting application shutdown",
                exc_info=(type(error), error, error.__traceback__),
            )
            self.shutdown_event.set()

    def _observe_subject_digest_runtime(self, task: asyncio.Task[None]) -> None:
        """Retrieve and log unexpected subject-digest runtime termination."""
        if task.cancelled():
            return
        error = task.exception()
        if error is not None and self.logger is not None:
            self.logger.error(
                "Subject-digest runtime stopped unexpectedly; requesting application shutdown",
                exc_info=(type(error), error, error.__traceback__),
            )
            self.shutdown_event.set()

    async def shutdown(self) -> None:
        """Gracefully shut down the application."""
        if self.config is None or self.logger is None or self.scheduler is None or self.bot is None:
            return

        logger = self.logger

        logger.info("=" * 70)
        logger.info("🛑 SHUTTING DOWN CHATBRIEF")
        logger.info("=" * 70)

        # Stop scheduled work, then drain export handlers while the Telegram
        # Bot API client is still available for an in-flight delivery/cleanup.
        logger.info("Stopping scheduler...")
        self.scheduler.stop()

        if self.export_runtime is not None:
            logger.info("Stopping export worker and cleanup maintenance...")
            self.export_runtime.stop()
        if self.export_runtime_task is not None and not self.export_runtime_task.done():
            with suppress(Exception):
                await self.export_runtime_task

        if self.subject_digest_runtime is not None:
            logger.info("Stopping scheduled subject-digest runtime...")
            self.subject_digest_runtime.stop()
        if (
            self.subject_digest_runtime_task is not None
            and not self.subject_digest_runtime_task.done()
        ):
            with suppress(Exception):
                await self.subject_digest_runtime_task

        # Stop bot only after background delivery handlers have drained.
        logger.info("Stopping bot...")
        await self.bot.stop()

        if isinstance(self.sender, TelegramMessageSender):
            await self.sender.close()

        # Disconnect message source.
        if self.source is not None:
            logger.info("Disconnecting message source...")
            await self.source.disconnect()

        # Stop MCP server.
        #
        # Cancelling the task may cause uvicorn to emit a cosmetic
        # CancelledError traceback during shutdown.
        if self.mcp_task is not None:
            logger.info("Stopping MCP server...")
            self.mcp_task.cancel()

            with suppress(asyncio.CancelledError):
                await self.mcp_task

        logger.info("✅ Shutdown complete")
        logger.info("=" * 70)

        self.shutdown_event.set()


async def main() -> None:
    """Main entry point."""
    app = ChatbriefApp()

    # Initialize application.
    if not await app.initialize():
        sys.exit(1)

    assert app.logger is not None
    logger = app.logger

    # Set up signal handlers for graceful shutdown.
    loop = asyncio.get_running_loop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(
            sig,
            lambda: asyncio.create_task(app.shutdown()),
        )

    try:
        await app.run()

    except KeyboardInterrupt:
        pass

    except Exception as e:
        logger.error(
            "Fatal error: %s",
            e,
            exc_info=True,
        )
        sys.exit(1)

    finally:
        if not app.shutdown_event.is_set():
            await app.shutdown()


if __name__ == "__main__":
    print(
        """
╔══════════════════════════════════════════════════════════╗
║                                                          ║
║    ██████╗██╗  ██╗ █████╗ ████████╗██████╗ ██████╗       ║
║   ██╔════╝██║  ██║██╔══██╗╚══██╔══╝██╔══██╗██╔══██╗      ║
║   ██║     ███████║███████║   ██║   ██████╔╝██████╔╝      ║
║   ██║     ██╔══██║██╔══██║   ██║   ██╔══██╗██╔══██╗      ║
║   ╚██████╗██║  ██║██║  ██║   ██║   ██║  ██║██║  ██║      ║
║    ╚═════╝╚═╝  ╚═╝╚═╝  ╚═╝   ╚═╝   ╚═╝  ╚═╝╚═╝  ╚═╝      ║
║                                                          ║
║              Intelligent Chat Automation                 ║
║                     Powered by AI                        ║
║                                                          ║
╚══════════════════════════════════════════════════════════╝
    """
    )

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\nGoodbye! 👋")
