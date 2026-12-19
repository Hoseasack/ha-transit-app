"""Shared helpers for tests that load an entry and its entities."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.transit_api.const import DOMAIN

FIXTURES = Path(__file__).parent / "fixtures"
URL = "https://external.transitapp.com/v4/public/stop_departures"
KEY = "test-key"
# A Friday, and the start of the fixture's departure times.
NOW = datetime(2027, 1, 15, 8, 0, tzinfo=UTC)


def load(name: str) -> Any:
    """Load a committed fixture."""
    return json.loads((FIXTURES / f"{name}.json").read_text())


def at(minutes: float) -> str:
    """Return a time after NOW the way states write it."""
    return (NOW + timedelta(minutes=minutes)).isoformat()


def serve(api: AiohttpClientMocker, **response: Any) -> None:
    """Set what departure calls answer, keeping the record of calls."""
    calls = list(api.mock_calls)
    api.clear_requests()
    api.mock_calls.extend(calls)
    api.get(URL, **(response or {"json": load("stop_departures")}))


async def setup_entry(
    hass: HomeAssistant,
    stop_id: str = "TST:1001",
    name: str = "First / Main",
    key: str = KEY,
    **options: Any,
) -> MockConfigEntry:
    """Add and load one entry."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=name,
        data={CONF_API_KEY: key, "stop_id": stop_id, "stop_name": name},
        options=options,
        unique_id=stop_id,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def pass_time(hass: HomeAssistant, clock: Any, **delta: float) -> None:
    """Move the clock and run whatever became due."""
    clock.tick(timedelta(**delta))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


def entity_id(
    hass: HomeAssistant, entry: MockConfigEntry, key: str, platform: str = "sensor"
) -> str:
    """Find an entity by what it is rather than by its name."""
    found = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{entry.entry_id}_{key}"
    )
    assert found, f"no {platform} {key}"
    return found


def state(
    hass: HomeAssistant, entry: MockConfigEntry, key: str, platform: str = "sensor"
) -> State:
    """Return an entity's state."""
    found = hass.states.get(entity_id(hass, entry, key, platform))
    assert found
    return found
