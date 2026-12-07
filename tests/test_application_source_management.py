"""Tests for transactional Telegram source registration and management."""

# pylint: disable=redefined-outer-name

import pytest
import pytest_asyncio

from chatbrief.application_storage import (
    AccessState,
    ApplicationDatabase,
    AuthorizationState,
    SourceAlreadyManagedError,
    SourceManagementFrozenError,
    SourceManagementRepository,
    SourceNotAuthorizedError,
    SourceType,
    SourceVisibility,
    SubscriptionState,
)


@pytest_asyncio.fixture
async def source_management(tmp_path):
    database = ApplicationDatabase(str(tmp_path / "application.db"))
    await database.initialize()
    return SourceManagementRepository(database)


@pytest.mark.asyncio
async def test_public_registration_is_idempotent_and_subscribes_user(source_management):
    first = await source_management.register_public_and_subscribe(
        "-100101",
        "Public channel",
        SourceType.CHANNEL,
        101,
        verified_at="2026-12-02T10:00:00Z",
    )
    second = await source_management.register_public_and_subscribe(
        "-100101",
        "Public channel renamed",
        SourceType.CHANNEL,
        101,
        verified_at="2026-12-02T11:00:00Z",
    )

    assert second.id == first.id
    assert second.display_name == "Public channel renamed"
    subscriptions = await source_management.list_user_subscriptions(101)
    assert len(subscriptions) == 1
    assert subscriptions[0][0].id == first.id
    assert subscriptions[0][1].state is SubscriptionState.ACTIVE
    source_access = await source_management._database.connect()
    try:
        async with source_access.execute(
            "SELECT state, verified_at FROM source_access "
            "WHERE source_id = ? AND access_method = 'bot_api'",
            (first.id,),
        ) as cursor:
            access = await cursor.fetchone()
        assert access[0] == AccessState.AVAILABLE.value
        assert access[1] == "2026-12-02T11:00:00+00:00"
    finally:
        await source_access.close()


@pytest.mark.asyncio
async def test_private_registration_assigns_manager_grant_and_subscription(source_management):
    source = await source_management.register_private_and_subscribe(
        "-100202",
        "Private group",
        SourceType.SUPERGROUP,
        202,
        verified_at="2026-12-02T10:00:00Z",
    )

    manager = await source_management.get_manager(source.id)
    assert manager is not None
    assert manager.telegram_user_id == 202
    assert manager.state == "active"
    assert await source_management.subscribe(202, source.id)
    assert (await source_management.list_user_subscriptions(202))[0][
        0
    ].visibility is SourceVisibility.PRIVATE


@pytest.mark.asyncio
async def test_private_source_cannot_be_claimed_while_current_manager_active(source_management):
    source = await source_management.register_private_and_subscribe(
        "-100203",
        "Private group",
        SourceType.GROUP,
        203,
    )
    with pytest.raises(SourceAlreadyManagedError):
        await source_management.register_private_and_subscribe(
            "-100203",
            "Private group",
            SourceType.GROUP,
            204,
        )
    with pytest.raises(SourceAlreadyManagedError):
        await source_management.claim_manager(source.id, 204)


@pytest.mark.asyncio
async def test_private_subscription_requires_explicit_grant(source_management):
    source = await source_management.register_private_and_subscribe(
        "-100205",
        "Private channel",
        SourceType.CHANNEL,
        205,
    )
    with pytest.raises(SourceNotAuthorizedError):
        await source_management.subscribe(206, source.id)

    await source_management.set_authorization(source.id, 206, 205, active=True)
    subscription = await source_management.subscribe(206, source.id)
    assert subscription.state is SubscriptionState.ACTIVE


@pytest.mark.asyncio
async def test_revoking_private_authorization_ends_existing_subscription(source_management):
    source = await source_management.register_private_and_subscribe(
        "-100207",
        "Private channel",
        SourceType.CHANNEL,
        207,
    )
    await source_management.set_authorization(source.id, 208, 207, active=True)
    await source_management.subscribe(208, source.id)

    await source_management.set_authorization(source.id, 208, 207, active=False)

    with pytest.raises(SourceNotAuthorizedError):
        await source_management.subscribe(208, source.id)
    assert await source_management.list_user_subscriptions(208) == ()
    authorization = await source_management._database.connect()
    try:
        async with authorization.execute(
            "SELECT state FROM source_authorizations WHERE source_id = ? AND telegram_user_id = ?",
            (source.id, 208),
        ) as cursor:
            row = await cursor.fetchone()
        assert row[0] == AuthorizationState.REVOKED.value
    finally:
        await authorization.close()


@pytest.mark.asyncio
async def test_frozen_manager_can_be_claimed_without_revoking_shares(source_management):
    source = await source_management.register_private_and_subscribe(
        "-100209",
        "Private group",
        SourceType.SUPERGROUP,
        209,
    )
    await source_management.set_authorization(source.id, 210, 209, active=True)
    await source_management.subscribe(210, source.id)

    assert await source_management.freeze_manager(source.id, 209)
    manager = await source_management.claim_manager(source.id, 211)

    assert manager.telegram_user_id == 211
    assert manager.state == "active"
    assert (await source_management.list_user_subscriptions(209))[0][0].id == source.id
    assert (await source_management.list_user_subscriptions(210))[0][0].id == source.id
    assert await source_management.get_manager(source.id) == manager


@pytest.mark.asyncio
async def test_unsubscribe_ends_only_the_callers_subscription(source_management):
    source = await source_management.register_public_and_subscribe(
        "-100212",
        "Public group",
        SourceType.GROUP,
        212,
    )
    await source_management.subscribe(213, source.id)

    assert await source_management.unsubscribe(212, source.id)
    assert not await source_management.unsubscribe(212, source.id)
    assert len(await source_management.list_user_subscriptions(213)) == 1
    assert len(await source_management.list_user_subscriptions(212)) == 0


@pytest.mark.asyncio
async def test_subscription_requires_current_bot_access(source_management):
    source = await source_management.register_public_and_subscribe(
        "-100214",
        "Public group",
        SourceType.GROUP,
        214,
    )
    connection = await source_management._database.connect()
    try:
        await connection.execute(
            "UPDATE source_access SET state = 'inaccessible' WHERE source_id = ?",
            (source.id,),
        )
        await connection.commit()
    finally:
        await connection.close()

    with pytest.raises(SourceNotAuthorizedError, match="does not currently have verified access"):
        await source_management.subscribe(214, source.id)

    await source_management.confirm_bot_access(source.id)
    assert (await source_management.subscribe(214, source.id)).state is SubscriptionState.ACTIVE


@pytest.mark.asyncio
async def test_manager_freeze_is_compare_and_set(source_management):
    source = await source_management.register_private_and_subscribe(
        "-100215",
        "Private group",
        SourceType.GROUP,
        215,
    )
    assert await source_management.freeze_manager(source.id, 215)
    assert not await source_management.freeze_manager(source.id, 215)
    with pytest.raises(SourceNotAuthorizedError):
        await source_management.claim_manager("missing-source", 216)


@pytest.mark.asyncio
async def test_frozen_private_source_blocks_new_subscriptions(source_management):
    source = await source_management.register_private_and_subscribe(
        "-100217",
        "Private group",
        SourceType.GROUP,
        217,
    )
    await source_management.set_authorization(source.id, 218, 217, active=True)
    await source_management.freeze_manager(source.id, 217)

    with pytest.raises(SourceManagementFrozenError, match="management is frozen"):
        await source_management.subscribe(218, source.id)


@pytest.mark.asyncio
async def test_same_manager_can_reverify_and_restore_frozen_management(source_management):
    source = await source_management.register_private_and_subscribe(
        "-100219",
        "Private group",
        SourceType.GROUP,
        219,
    )
    await source_management.freeze_manager(source.id, 219)

    restored = await source_management.register_private_and_subscribe(
        "-100219",
        "Private group",
        SourceType.GROUP,
        219,
    )

    assert restored.id == source.id
    manager = await source_management.get_manager(source.id)
    assert manager is not None and manager.state == "active"


@pytest.mark.asyncio
async def test_frozen_manager_cannot_change_private_sharing(source_management):
    source = await source_management.register_private_and_subscribe(
        "-100220",
        "Private group",
        SourceType.GROUP,
        220,
    )
    await source_management.freeze_manager(source.id, 220)

    with pytest.raises(SourceManagementFrozenError, match="active source manager"):
        await source_management.set_authorization(source.id, 221, 220, active=True)
