"""Constants for the Transit integration."""

from typing import Final

DOMAIN: Final = "transit_api"
BASE_URL: Final = "https://external.transitapp.com/v4/public/"
# The API terms require crediting Transit wherever its data is shown.
ATTRIBUTION: Final = "Powered by Transit"

CONF_STOP_ID: Final = "stop_id"
CONF_STOP_NAME: Final = "stop_name"
# Seen during setup, so the options can offer them without another call.
CONF_KNOWN_HEADSIGNS: Final = "known_headsigns"
CONF_KNOWN_ROUTES: Final = "known_routes"

CONF_POLLING_ENABLED: Final = "polling_enabled"
CONF_POLL_INTERVAL: Final = "poll_interval"
CONF_ACTIVE_DAYS: Final = "active_days"
CONF_WINDOW_START: Final = "window_start"
CONF_WINDOW_END: Final = "window_end"
CONF_MONTHLY_BUDGET: Final = "monthly_budget"
CONF_MAX_DEPARTURES: Final = "max_departures"
CONF_HEADSIGNS: Final = "headsigns"
CONF_ROUTES: Final = "routes"
CONF_PRESENCE_ZONES: Final = "presence_zones"
CONF_PRESENCE_TRACKERS: Final = "presence_trackers"

DEFAULT_POLL_INTERVAL: Final = 5
DEFAULT_ACTIVE_DAYS: Final = ("mon", "tue", "wed", "thu", "fri")
# A commute window: polling all day would spend the month's budget in a week.
DEFAULT_WINDOW_START: Final = "07:00:00"
DEFAULT_WINDOW_END: Final = "09:30:00"
DEFAULT_MONTHLY_BUDGET: Final = 1400
DEFAULT_MAX_DEPARTURES: Final = 10
# The most the API returns for one route direction.
MAX_MAX_DEPARTURES: Final = 10
