"""Tests for what the departure entities show."""

from typing import Any
from unittest.mock import PropertyMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from .common import (
    KEY,
    NOW,
    at,
    entity_id,
    load,
    pass_time,
    serve,
    setup_entry,
    state,
)


@pytest.fixture(autouse=True)
async def clock(hass: HomeAssistant, freezer: Any) -> Any:
    """Freeze time at 08:00 local on a weekday, inside the default window."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to(NOW)
    return freezer


@pytest.fixture
def api(aioclient_mock: AiohttpClientMocker) -> AiohttpClientMocker:
    """Answer departure calls with the fixture."""
    serve(aioclient_mock)
    return aioclient_mock


@pytest.fixture
def all_entities_enabled() -> Any:
    """Create entities that are disabled by default as enabled."""
    with patch(
        "homeassistant.helpers.entity.Entity.entity_registry_enabled_default",
        new_callable=PropertyMock,
        return_value=True,
    ):
        yield


def real_time(hass: HomeAssistant, entry: Any) -> str:
    """Return the real-time sensor's state."""
    return state(hass, entry, "real_time", "binary_sensor").state


async def test_next_and_following(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """The two soonest departures are shown with their details."""
    entry = await setup_entry(hass)

    first = state(hass, entry, "next_departure")
    assert first.state == at(2)
    assert first.name == "First / Main Next departure"
    attributes = first.attributes
    assert attributes["device_class"] == "timestamp"
    assert attributes["attribution"] == "Powered by Transit"
    assert attributes["stop_name"] == "First / Main"
    assert attributes["route_short_name"] == "16"
    assert attributes["route_long_name"] == "Riverside"
    assert attributes["headsign"] == "Downtown"
    assert attributes["is_real_time"] is False
    assert attributes["scheduled_time"] == at(2)
    assert "delay_minutes" not in attributes
    assert "departure_time" not in attributes

    second = state(hass, entry, "following_departure")
    assert second.state == at(7.5)
    assert second.name == "First / Main Following departure"
    assert second.attributes["route_short_name"] == "BLUE"
    assert "route_long_name" not in second.attributes
    assert second.attributes["is_real_time"] is True
    assert second.attributes["delay_minutes"] == 4
    assert real_time(hass, entry) == "off"


async def test_upcoming_attribute(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """The next five are listed on both sensors and kept out of the recorder."""
    entry = await setup_entry(hass)

    for key in ("next_departure", "following_departure"):
        found = state(hass, entry, key)
        upcoming = found.attributes["upcoming"]
        assert [d["departure_time"] for d in upcoming] == [
            at(2),
            at(7.5),
            at(7.5),
            at(16),
            at(22),
        ]
        assert upcoming[1] == {
            "departure_time": at(7.5),
            "scheduled_time": at(4),
            "is_real_time": True,
            "delay_minutes": 4,
            "headsign": "University",
            "route_short_name": "BLUE",
        }
        assert "upcoming" in found.state_info["unrecorded_attributes"]


async def test_departed_bus_drops_off_without_a_call(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """A timer moves the list on between polls."""
    entry = await setup_entry(hass)

    await pass_time(hass, clock, minutes=3)

    assert state(hass, entry, "next_departure").state == at(7.5)
    assert real_time(hass, entry) == "on"
    assert api.call_count == 1


async def test_list_moves_on_with_polling_off(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """The timer runs for manually refreshed entries too."""
    entry = await setup_entry(hass, polling_enabled=False)
    assert state(hass, entry, "next_departure").state == "unknown"
    await entry.runtime_data.async_manual_refresh()
    await hass.async_block_till_done()
    assert state(hass, entry, "next_departure").state == at(2)

    await pass_time(hass, clock, minutes=3)

    assert state(hass, entry, "next_departure").state == at(7.5)
    assert api.call_count == 1


@pytest.mark.parametrize(
    ("options", "first", "second"),
    [
        ({"headsigns": ["University"]}, at(7.5), at(7.5)),
        ({"routes": ["16"]}, at(2), at(22)),
    ],
)
async def test_filtered(
    hass: HomeAssistant,
    api: AiohttpClientMocker,
    options: dict[str, list[str]],
    first: str,
    second: str,
) -> None:
    """Sensors only consider departures that pass the filters."""
    entry = await setup_entry(hass, **options)

    assert state(hass, entry, "next_departure").state == first
    assert state(hass, entry, "following_departure").state == second


async def test_unknown_when_the_list_runs_out(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """With polling paused and nothing left, sensors are unknown, not broken."""
    entry = await setup_entry(hass, window_end="08:01:00")

    await pass_time(hass, clock, minutes=55)

    first = state(hass, entry, "next_departure")
    assert first.state == "unknown"
    assert first.attributes["upcoming"] == []
    assert first.attributes["stop_name"] == "First / Main"
    assert "headsign" not in first.attributes
    assert state(hass, entry, "following_departure").state == "unknown"
    assert real_time(hass, entry) == "unknown"
    assert api.call_count == 1


async def test_unknown_when_the_stop_has_nothing(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """An empty answer is not an error."""
    serve(aioclient_mock, json=load("no_departures"))

    entry = await setup_entry(hass)

    assert state(hass, entry, "next_departure").state == "unknown"


async def test_one_departure_has_no_following(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """The second sensor waits for a second departure."""
    entry = await setup_entry(hass, max_departures=1)

    assert state(hass, entry, "next_departure").state == at(2)
    assert state(hass, entry, "following_departure").state == "unknown"


async def test_failures_show_cached_data_until_it_is_stale(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """A short outage is hidden; a long one makes the sensors unavailable."""
    entry = await setup_entry(hass)
    serve(api, status=500)

    for _ in range(2):
        await pass_time(hass, clock, minutes=5, seconds=1)
        assert state(hass, entry, "next_departure").state != "unavailable"

    await pass_time(hass, clock, minutes=5, seconds=1)
    assert state(hass, entry, "next_departure").state == "unavailable"
    assert real_time(hass, entry) == "unavailable"

    serve(api)
    await pass_time(hass, clock, minutes=5, seconds=1)
    assert state(hass, entry, "next_departure").state == at(22)


async def test_failure_with_nothing_cached(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """There is nothing to show, so say the sensors are unavailable."""
    serve(aioclient_mock, status=500)

    entry = await setup_entry(hass)

    assert state(hass, entry, "next_departure").state == "unavailable"


async def test_one_device_per_stop(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """Each entry's entities hang off its own device."""
    first = await setup_entry(hass)
    second = await setup_entry(hass, "TST:1002", "Second / Main")

    for entry in (first, second):
        (device,) = dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
        assert device.name == entry.title
        assert device.entry_type is dr.DeviceEntryType.SERVICE
        entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        assert len(entities) == 4
        assert {e.device_id for e in entities} == {device.id}


async def test_monthly_calls_is_disabled_by_default(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """The counter is there for those who want it."""
    entry = await setup_entry(hass)

    found = er.async_get(hass).async_get(entity_id(hass, entry, "monthly_api_calls"))

    assert found
    assert found.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert found.entity_category == "diagnostic"


@pytest.mark.usefixtures("all_entities_enabled")
async def test_monthly_calls_counts_the_whole_key(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """Calls by other stops on the key show up too."""
    entry = await setup_entry(hass)
    assert state(hass, entry, "monthly_api_calls").state == "1"

    await setup_entry(hass, "TST:1002", "Second / Main")
    await pass_time(hass, clock, minutes=1)

    assert state(hass, entry, "monthly_api_calls").state == "2"


async def test_unload(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """Unloading stops the timer and makes the entities unavailable."""
    entry = await setup_entry(hass)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await pass_time(hass, clock, hours=1)

    assert state(hass, entry, "next_departure").state == "unavailable"
    assert api.call_count == 1
    assert KEY not in str(hass.states.async_all())
