"""Diagnostics for bug reports, without the key or anything that locates you."""

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_API_KEY, CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.core import HomeAssistant

from .const import CONF_STOP_ID, CONF_STOP_NAME
from .coordinator import TransitConfigEntry

# The stop's name and the entry's title and ID give the place away too.
TO_REDACT = {
    CONF_API_KEY,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_STOP_ID,
    CONF_STOP_NAME,
    "title",
    "unique_id",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: TransitConfigEntry
) -> dict[str, Any]:
    """Return what is known about one stop."""
    coordinator = entry.runtime_data
    interval = coordinator.update_interval
    return async_redact_data(
        {
            "entry": {
                "title": entry.title,
                "unique_id": entry.unique_id,
                "data": dict(entry.data),
                "options": dict(entry.options),
            },
            "calls_this_month": coordinator.limiter.calls_this_month,
            "monthly_budget": coordinator.settings.monthly_budget,
            "update_interval_seconds": (
                int(interval.total_seconds()) if interval else None
            ),
            "last_update_success": coordinator.last_update_success,
            "last_fetch": coordinator.last_fetch,
            "departures": [asdict(departure) for departure in coordinator.data],
        },
        TO_REDACT,
    )
