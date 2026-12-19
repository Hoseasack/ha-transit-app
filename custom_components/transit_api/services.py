"""The refresh action."""

from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_extract_config_entry_ids

from .const import DOMAIN

SERVICE_REFRESH = "refresh"


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions once, whether or not any stop is loaded."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_REFRESH,
        _async_refresh,
        schema=cv.make_entity_service_schema({}),
    )


async def _async_refresh(call: ServiceCall) -> None:
    """Fetch every targeted stop, then report the first refusal."""
    targeted = await async_extract_config_entry_ids(call)
    entries = [
        entry
        for entry in call.hass.config_entries.async_loaded_entries(DOMAIN)
        if entry.entry_id in targeted
    ]
    if not entries:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_target"
        )
    failure: HomeAssistantError | None = None
    for entry in entries:
        try:
            await entry.runtime_data.async_manual_refresh()
        except HomeAssistantError as err:
            failure = failure or err
    if failure:
        raise failure
