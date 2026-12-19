"""Tests for the downloadable diagnostics."""

import json
from typing import Any

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.transit_api.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .common import KEY, NOW, serve, setup_entry


async def test_diagnostics_are_redacted(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: Any
) -> None:
    """Useful for a bug report without giving away the key or where you are."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to(NOW)
    serve(aioclient_mock)
    entry = await setup_entry(hass, routes=["16"])

    result = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(result, default=str)

    for secret in (KEY, "TST:1001", "First / Main"):
        assert secret not in text
    assert result["entry"]["options"] == {"routes": ["16"]}
    assert result["calls_this_month"] == 1
    assert result["last_update_success"] is True
    assert result["update_interval_seconds"] == 300
    assert [d["route_short_name"] for d in result["departures"]] == ["16"] * 3
    assert aioclient_mock.call_count == 1
