"""Whether the next departure is tracked live."""

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import TransitConfigEntry
from .entity import TransitEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TransitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the binary sensor of one stop."""
    async_add_entities([RealTimeSensor(entry.runtime_data, "real_time")])


class RealTimeSensor(TransitEntity, BinarySensorEntity):
    """On while the next departure uses real-time data."""

    @property
    def is_on(self) -> bool | None:
        """Return None when there is no next departure to speak of."""
        upcoming = self.coordinator.upcoming
        return upcoming[0].is_real_time if upcoming else None
