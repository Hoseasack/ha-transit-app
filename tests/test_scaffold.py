"""The integration is loadable and its metadata is consistent."""

from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from custom_components.transit_api.const import DOMAIN


async def test_integration_loads(hass: HomeAssistant) -> None:
    """Home Assistant finds the integration under its domain."""
    integration = await async_get_integration(hass, DOMAIN)

    assert integration.domain == DOMAIN
    assert integration.name == "Transit"
    assert integration.iot_class == "cloud_polling"
    assert integration.requirements == []
