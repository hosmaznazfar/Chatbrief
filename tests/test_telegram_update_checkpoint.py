"""Tests for crash-safe Telegram long-polling offsets."""

import pytest

from chatbrief.application_storage import ApplicationDatabase, TelegramUpdateCheckpointRepository


@pytest.mark.asyncio
async def test_checkpoint_starts_empty_and_advances_monotonically(tmp_path):
    database = ApplicationDatabase(str(tmp_path / "application.db"))
    await database.initialize()
    repository = TelegramUpdateCheckpointRepository(database)

    assert await repository.get_last_update_id() is None
    assert await repository.advance(100) == 100
    assert await repository.get_last_update_id() == 100
    assert await repository.advance(98) == 100
    assert await repository.advance(105) == 105
    assert await repository.get_last_update_id() == 105


@pytest.mark.asyncio
async def test_checkpoint_rejects_invalid_update_ids(tmp_path):
    database = ApplicationDatabase(str(tmp_path / "application.db"))
    await database.initialize()
    repository = TelegramUpdateCheckpointRepository(database)

    for invalid in (-1, True, 1.5):
        with pytest.raises(ValueError, match="non-negative integer"):
            await repository.advance(invalid)
