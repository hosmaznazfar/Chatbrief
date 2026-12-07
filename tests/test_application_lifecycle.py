"""Application startup and shutdown lifecycle tests."""

# pylint: disable=unused-argument

import asyncio
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import pytest

from chatbrief.application_storage import ExportRuntime, MigrationError
from main import ChatbriefApp


@pytest.mark.asyncio
async def test_initialize_sets_up_application_database_before_platform(
    sample_config,
    monkeypatch,
    tmp_path,
):
    events = []

    class FakeApplicationDatabase:
        def __init__(self, path):
            events.append(("database_constructed", path))

        async def initialize(self):
            events.append("database_initialized")

    class FakePlatformBuilder:
        def __init__(self, config, logger):
            events.append("platform_builder_constructed")

        def create_services(self):
            events.append("platform_services_created")
            return MagicMock(), MagicMock()

        def create_bot(self, command_service, **kwargs):
            events.append("bot_created")
            return MagicMock()

    class FakeScheduler:
        def __init__(self, **kwargs):
            events.append("scheduler_created")

    class FakeCommandService:
        def __init__(self, **kwargs):
            events.append("command_service_created")

    monkeypatch.setattr("main.load_config", lambda: sample_config)
    monkeypatch.setattr("main.setup_logging", lambda _level: MagicMock())
    monkeypatch.setattr("main.ApplicationDatabase", FakeApplicationDatabase)
    monkeypatch.setattr("main.PlatformBuilder", FakePlatformBuilder)
    monkeypatch.setattr("main.DigestScheduler", FakeScheduler)
    monkeypatch.setattr("main.CommandService", FakeCommandService)

    sample_config.application_storage.export_staging_path = str(tmp_path / "export-staging")
    app = ChatbriefApp()

    assert await app.initialize() is True
    assert events[0] == ("database_constructed", sample_config.application_storage.path)
    assert events.index("database_initialized") < events.index("platform_builder_constructed")
    assert events.index("database_initialized") < events.index("platform_services_created")
    assert app.application_database is not None
    assert app.export_runtime is not None


@pytest.mark.asyncio
async def test_initialize_fails_closed_when_application_database_fails(
    sample_config,
    monkeypatch,
):
    class FailingApplicationDatabase:
        def __init__(self, path):
            self.path = path

        async def initialize(self):
            raise MigrationError("migration failed")

    class UnexpectedPlatformBuilder:
        def __init__(self, config, logger):
            pytest.fail("Platform services must not be created after database failure")

    monkeypatch.setattr("main.load_config", lambda: sample_config)
    monkeypatch.setattr("main.setup_logging", lambda _level: MagicMock())
    monkeypatch.setattr("main.ApplicationDatabase", FailingApplicationDatabase)
    monkeypatch.setattr("main.PlatformBuilder", UnexpectedPlatformBuilder)

    app = ChatbriefApp()

    assert await app.initialize() is False
    assert app.application_database is None
    assert app.source is None
    assert app.bot is None


@pytest.mark.asyncio
async def test_export_runtime_starts_after_bot_and_drains_before_bot_shutdown(
    sample_config,
    mock_logger,
):
    events = []
    runtime_started = asyncio.Event()
    runtime_stop = asyncio.Event()

    class FakeRuntime:
        async def run(self):
            events.append("runtime_started")
            runtime_started.set()
            await runtime_stop.wait()

        def stop(self):
            events.append("runtime_stop_requested")
            runtime_stop.set()

    bot = MagicMock()

    async def bot_run():
        events.append("bot_started")

    async def bot_stop():
        events.append("bot_stopped")

    bot.run = AsyncMock(side_effect=bot_run)
    bot.stop = AsyncMock(side_effect=bot_stop)
    source = MagicMock()
    source.disconnect = AsyncMock()
    scheduler = MagicMock()
    scheduler.get_next_run_time.return_value = None

    app = ChatbriefApp()
    app.config = sample_config
    app.logger = mock_logger
    app.source = source
    app.sender = MagicMock()
    app.bot = bot
    app.scheduler = scheduler
    app.export_runtime = cast(ExportRuntime, FakeRuntime())

    running = asyncio.create_task(app.run())
    await asyncio.wait_for(runtime_started.wait(), timeout=2)
    await app.shutdown()
    await asyncio.wait_for(running, timeout=2)

    assert events.index("bot_started") < events.index("runtime_started")
    assert events.index("runtime_started") < events.index("runtime_stop_requested")
    assert events.index("runtime_stop_requested") < events.index("bot_stopped")
    source.disconnect.assert_awaited_once()
