"""Real-time and scheduled transit departures from the Transit API."""

from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import TransitClient
from .const import DOMAIN
from .coordinator import TransitConfigEntry, TransitCoordinator, budget_issue_id
from .rate_limit import async_get_limiter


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
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TransitConfigEntry) -> bool:
    """Unload a stop; its timers are tied to the entry."""
    return True


async def async_remove_entry(hass: HomeAssistant, entry: TransitConfigEntry) -> None:
    """Clear the repair issue of a removed stop."""
    ir.async_delete_issue(hass, DOMAIN, budget_issue_id(entry.entry_id))
