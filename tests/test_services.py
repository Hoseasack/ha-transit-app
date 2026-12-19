"""Tests for the refresh action."""

from datetime import timedelta
from typing import Any

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.transit_api.const import DOMAIN
from custom_components.transit_api.rate_limit import async_get_limiter

from .common import NOW, at, entity_id, serve, setup_entry, state


@pytest.fixture(autouse=True)
async def clock(hass: HomeAssistant, freezer: Any) -> Any:
    """Freeze time on a Saturday, so that nothing polls by itself."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to(NOW + timedelta(days=1))
    return freezer


@pytest.fixture
def api(aioclient_mock: AiohttpClientMocker, clock: Any) -> AiohttpClientMocker:
    """Answer departure calls with the fixture, read at its own time."""
    clock.move_to(NOW)
    serve(aioclient_mock)
    return aioclient_mock


@pytest.fixture(autouse=True)
def no_polling() -> dict[str, Any]:
    """Options that leave every call to the action."""
    return {"polling_enabled": False}


async def refresh(hass: HomeAssistant, **data: Any) -> None:
    """Run the action."""
    await hass.services.async_call(DOMAIN, "refresh", data, blocking=True)
    await hass.async_block_till_done()


def device_of(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    """Return an entry's device ID."""
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    return device.id


async def test_refresh_a_device(
    hass: HomeAssistant, api: AiohttpClientMocker, no_polling: dict[str, Any]
) -> None:
    """Only the targeted stop is fetched."""
    first = await setup_entry(hass, **no_polling)
    second = await setup_entry(hass, "TST:1002", "Second / Main", **no_polling)

    await refresh(hass, device_id=device_of(hass, first))

    assert api.call_count == 1
    assert state(hass, first, "next_departure").state == at(2)
    assert state(hass, second, "next_departure").state == "unknown"


async def test_refresh_entities(
    hass: HomeAssistant, api: AiohttpClientMocker, no_polling: dict[str, Any]
) -> None:
    """Targeting entities fetches each of their stops once."""
    first = await setup_entry(hass, **no_polling)
    second = await setup_entry(hass, "TST:1002", "Second / Main", **no_polling)

    await refresh(
        hass,
        entity_id=[
            entity_id(hass, first, "next_departure"),
            entity_id(hass, first, "following_departure"),
            entity_id(hass, second, "next_departure"),
        ],
    )

    assert api.call_count == 2
    assert state(hass, second, "next_departure").state == at(2)


async def test_one_blocked_stop_does_not_block_others(
    hass: HomeAssistant, api: AiohttpClientMocker, no_polling: dict[str, Any]
) -> None:
    """Every target is tried, then the refusal is reported."""
    spent = await setup_entry(hass, monthly_budget=1, **no_polling)
    other = await setup_entry(
        hass, "TST:1002", "Second / Main", key="other-key", **no_polling
    )
    await (await async_get_limiter(hass, "test-key")).async_acquire(1)

    with pytest.raises(HomeAssistantError) as raised:
        await refresh(hass, device_id=[device_of(hass, spent), device_of(hass, other)])
    await hass.async_block_till_done()

    assert raised.value.translation_key == "budget_exhausted"
    assert api.call_count == 1
    assert state(hass, other, "next_departure").state == at(2)


async def test_refresh_without_a_transit_target(
    hass: HomeAssistant, api: AiohttpClientMocker, no_polling: dict[str, Any]
) -> None:
    """A target that is not a loaded stop is an error, not a silent success."""
    entry = await setup_entry(hass, **no_polling)
    device = device_of(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)

    for target in ({"entity_id": "sensor.something_else"}, {"device_id": device}):
        with pytest.raises(ServiceValidationError) as raised:
            await refresh(hass, **target)
        assert raised.value.translation_key == "no_target"

    assert api.call_count == 0


@pytest.mark.parametrize("data", [{}, {"entity_id": "sensor.x", "force": True}])
async def test_refresh_takes_only_a_target(
    hass: HomeAssistant,
    api: AiohttpClientMocker,
    no_polling: dict[str, Any],
    data: dict[str, Any],
) -> None:
    """There are no other fields."""
    await setup_entry(hass, **no_polling)

    with pytest.raises(vol.Invalid):
        await refresh(hass, **data)
