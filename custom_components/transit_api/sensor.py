"""Departure times and the monthly call count."""

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Departure
from .const import CONF_STOP_NAME
from .coordinator import TransitConfigEntry, TransitCoordinator
from .entity import TransitEntity

PARALLEL_UPDATES = 0
# How many departures the `upcoming` attribute lists.
UPCOMING_COUNT = 5


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TransitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of one stop."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            DepartureSensor(coordinator, "next_departure", 0),
            DepartureSensor(coordinator, "following_departure", 1),
            MonthlyCallsSensor(coordinator, "monthly_api_calls"),
        ]
    )


def _describe(departure: Departure) -> dict[str, Any]:
    """Return a departure's details, leaving out what is not known."""
    details: dict[str, Any] = {
        "headsign": departure.headsign,
        "route_short_name": departure.route_short_name,
        "is_real_time": departure.is_real_time,
    }
    if departure.route_long_name:
        details["route_long_name"] = departure.route_long_name
    if departure.scheduled_time:
        details["scheduled_time"] = departure.scheduled_time.isoformat()
    if departure.delay_minutes is not None:
        details["delay_minutes"] = departure.delay_minutes
    return details


class DepartureSensor(TransitEntity, SensorEntity):
    """The departure at one place in the list of those still to come."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    # It changes every few minutes and would bloat the database.
    _unrecorded_attributes = frozenset({"upcoming"})

    def __init__(
        self, coordinator: TransitCoordinator, key: str, position: int
    ) -> None:
        """Remember which departure to show."""
        super().__init__(coordinator, key)
        self._position = position

    @property
    def _departure(self) -> Departure | None:
        upcoming = self.coordinator.upcoming
        return upcoming[self._position] if len(upcoming) > self._position else None

    @property
    def native_value(self) -> datetime | None:
        """Return when it leaves."""
        departure = self._departure
        return departure.departure_time if departure else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Describe this departure and list the next few."""
        departure = self._departure
        return {
            **(_describe(departure) if departure else {}),
            "stop_name": self.coordinator.config_entry.data[CONF_STOP_NAME],
            "upcoming": [
                {"departure_time": d.departure_time.isoformat(), **_describe(d)}
                for d in self.coordinator.upcoming[:UPCOMING_COUNT]
            ],
        }


class MonthlyCallsSensor(TransitEntity, SensorEntity):
    """Calls made with this stop's key since the start of the month."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    @property
    def available(self) -> bool:
        """The count is local, so it is always known."""
        return True

    @property
    def native_value(self) -> int:
        """Return the count."""
        return self.coordinator.limiter.calls_this_month
