"""Real-time and scheduled transit departures from the Transit API."""

from homeassistant.const import CONF_API_KEY, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import TransitClient
from .const import DOMAIN
from .coordinator import TransitConfigEntry, TransitCoordinator, budget_issue_id
from .rate_limit import async_get_limiter
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: TransitConfigEntry) -> bool:
    """Set up one stop."""
    api_key = entry.data[CONF_API_KEY]
    coordinator = TransitCoordinator(
        hass,
        entry,
        TransitClient(async_get_clientsession(hass), api_key),
        await async_get_limiter(hass, api_key),
    )
    # Not async_config_entry_first_refresh: it makes a failed setup retry every
    # few seconds, and each retry would spend quota.
    await coordinator.async_refresh()
    coordinator.async_start()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TransitConfigEntry) -> bool:
    """Unload a stop; its timers are tied to the entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: TransitConfigEntry) -> None:
    """Clear the repair issue of a removed stop."""
    ir.async_delete_issue(hass, DOMAIN, budget_issue_id(entry.entry_id))
