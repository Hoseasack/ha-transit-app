"""Decide when to call the API and hold the upcoming departures.

The free key is small, so every path to a call is deliberate: scheduled polls only
inside the active window and, if asked, only while someone is in a chosen zone,
never more than the shared limiter allows, and nothing that retries on its own.
"""

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    STATE_HOME,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    WEEKDAYS,
)
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.util import dt as dt_util

from .api import (
    Departure,
    TransitAuthError,
    TransitClient,
    TransitError,
    TransitRateLimitError,
)
from .const import (
    CONF_ACTIVE_DAYS,
    CONF_HEADSIGNS,
    CONF_MAX_DEPARTURES,
    CONF_MONTHLY_BUDGET,
    CONF_POLL_INTERVAL,
    CONF_POLLING_ENABLED,
    CONF_PRESENCE_TRACKERS,
    CONF_PRESENCE_ZONES,
    CONF_ROUTES,
    CONF_STOP_ID,
    CONF_STOP_NAME,
    CONF_WINDOW_END,
    CONF_WINDOW_START,
    DEFAULT_ACTIVE_DAYS,
    DEFAULT_MAX_DEPARTURES,
    DEFAULT_MONTHLY_BUDGET,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_WINDOW_END,
    DEFAULT_WINDOW_START,
    DOMAIN,
    MAX_MAX_DEPARTURES,
)
from .rate_limit import BudgetExhaustedError, CallDeferredError, KeyLimiter

_LOGGER = logging.getLogger(__name__)

# How long a scheduled poll may wait for a slot when other entries share the key.
MAX_WAIT_SECONDS = 65.0
# How often entities re-check which buses have left. Makes no call.
TICK = timedelta(minutes=1)
# After failed updates, how long cached times are still worth showing: this or
# three poll intervals, whichever is longer.
MIN_STALE_AFTER = timedelta(minutes=15)

type TransitConfigEntry = ConfigEntry[TransitCoordinator]


@dataclass(frozen=True, slots=True)
class Settings:
    """An entry's options, with defaults filled in."""

    polling_enabled: bool
    interval: timedelta
    active_days: frozenset[str]
    window_start: time
    window_end: time
    monthly_budget: int
    max_departures: int
    headsigns: frozenset[str]
    routes: frozenset[str]
    presence_zones: frozenset[str]
    presence_trackers: frozenset[str]

    @classmethod
    def from_options(cls, options: Mapping[str, Any]) -> Settings:
        """Read the options of a config entry."""
        minutes = int(options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL))
        departures = int(options.get(CONF_MAX_DEPARTURES, DEFAULT_MAX_DEPARTURES))
        return cls(
            polling_enabled=options.get(CONF_POLLING_ENABLED, True),
            interval=timedelta(minutes=max(minutes, 1)),
            active_days=frozenset(options.get(CONF_ACTIVE_DAYS, DEFAULT_ACTIVE_DAYS)),
            window_start=time.fromisoformat(
                options.get(CONF_WINDOW_START, DEFAULT_WINDOW_START)
            ),
            window_end=time.fromisoformat(
                options.get(CONF_WINDOW_END, DEFAULT_WINDOW_END)
            ),
            monthly_budget=int(
                options.get(CONF_MONTHLY_BUDGET, DEFAULT_MONTHLY_BUDGET)
            ),
            max_departures=min(max(departures, 1), MAX_MAX_DEPARTURES),
            headsigns=frozenset(options.get(CONF_HEADSIGNS, ())),
            routes=frozenset(options.get(CONF_ROUTES, ())),
            presence_zones=frozenset(options.get(CONF_PRESENCE_ZONES, ())),
            presence_trackers=frozenset(options.get(CONF_PRESENCE_TRACKERS, ())),
        )


def is_active(now: datetime, days: frozenset[str], start: time, end: time) -> bool:
    """Say whether a local time falls in the window, both ends included."""
    clock = now.time().replace(second=0, microsecond=0)
    today = WEEKDAYS[now.weekday()] in days
    if start <= end:
        return today and start <= clock <= end
    # The window crosses midnight and belongs to the day it starts on.
    yesterday = WEEKDAYS[(now.weekday() - 1) % 7] in days
    return (today and clock >= start) or (yesterday and clock <= end)


def zone_names(zone: State) -> set[str]:
    """Return the states a tracker takes while it is in this zone."""
    names = {zone.name.casefold()}
    if zone.entity_id == "zone.home":
        names.add(STATE_HOME)
    return names


def budget_issue_id(entry_id: str) -> str:
    """Return the repair issue ID for an entry's used-up budget."""
    return f"monthly_budget_{entry_id}"


class TransitCoordinator(DataUpdateCoordinator[tuple[Departure, ...]]):
    """Fetch and hold the departures of one stop."""

    config_entry: TransitConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: TransitConfigEntry,
        client: TransitClient,
        limiter: KeyLimiter,
    ) -> None:
        """Read the options once; changing them reloads the entry."""
        self.settings = Settings.from_options(entry.options)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=(
                self.settings.interval if self.settings.polling_enabled else None
            ),
        )
        self.client = client
        self.limiter = limiter
        self.data = ()
        # Setup must not stall waiting for a slot; scheduled polls may.
        self._max_wait = 0.0
        self._warned_rate_limit = False
        self._key_refused = False
        self.last_fetch: datetime | None = None
        self._was_present = True
        # Everything seen before filtering, to offer in the options.
        self.seen_headsigns: set[str] = set()
        self.seen_routes: set[str] = set()

    @property
    def upcoming(self) -> list[Departure]:
        """Return the cached departures that have not left yet."""
        now = dt_util.utcnow()
        return [d for d in self.data if d.departure_time > now]

    @property
    def has_usable_data(self) -> bool:
        """Say whether there is something current enough to show."""
        if self.last_update_success:
            return True
        if self.last_fetch is None or not self.upcoming:
            return False
        stale_after = max(MIN_STALE_AFTER, self.settings.interval * 3)
        return dt_util.utcnow() - self.last_fetch < stale_after

    @callback
    def async_start(self) -> None:
        """Finish setup and watch for the daily window to open."""
        self._max_wait = MAX_WAIT_SECONDS
        self.config_entry.async_on_unload(
            async_track_time_interval(self.hass, self._async_tick, TICK)
        )
        if not self.settings.polling_enabled:
            return
        watched = self.settings.presence_zones | self.settings.presence_trackers
        if self.settings.presence_zones:
            self._was_present = self._someone_present()
            self.config_entry.async_on_unload(
                async_track_state_change_event(
                    self.hass, sorted(watched), self._async_presence_changed
                )
            )
        start = self.settings.window_start
        self.config_entry.async_on_unload(
            async_track_time_change(
                self.hass,
                self._async_window_opened,
                hour=start.hour,
                minute=start.minute,
                second=0,
            )
        )

    async def async_manual_refresh(self) -> None:
        """Fetch now, ignoring the window, and say why if that is not possible."""
        try:
            departures = await self._async_fetch(max_wait=0.0)
        except BudgetExhaustedError:
            raise _error("budget_exhausted") from None
        except CallDeferredError as err:
            raise _error("rate_limited", seconds=err.retry_in) from None
        except TransitRateLimitError as err:
            raise _error("api_rate_limited", seconds=err.retry_after) from None
        except TransitAuthError:
            self.config_entry.async_start_reauth(self.hass)
            raise _error("invalid_key") from None
        except TransitError:
            raise _error("refresh_failed") from None
        finally:
            self._async_sync_budget_issue()
        self.async_set_updated_data(departures)

    async def _async_update_data(self) -> tuple[Departure, ...]:
        """Run a scheduled poll, or keep what is cached if it may not call."""
        self._async_sync_budget_issue()
        # A refused key stays refused until reauth reloads the entry. Without
        # this, a new listener would restart polling and spend calls on it.
        if self._key_refused:
            raise ConfigEntryAuthFailed("The Transit API refused the key")
        if not self._should_poll():
            return self.data
        try:
            return await self._async_fetch(self._max_wait)
        except BudgetExhaustedError, CallDeferredError:
            return self.data
        except TransitRateLimitError as err:
            if not self._warned_rate_limit:
                _LOGGER.warning(
                    "Transit API rate limit reached; pausing for %d seconds",
                    err.retry_after,
                )
                self._warned_rate_limit = True
            if self.upcoming:
                return self.data
            raise UpdateFailed(str(err)) from None
        except TransitAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from None
        except TransitError as err:
            raise UpdateFailed(str(err)) from None
        finally:
            self._async_sync_budget_issue()

    async def _async_fetch(self, max_wait: float) -> tuple[Departure, ...]:
        """Make one call through the limiter and keep what the user asked for."""
        await self.limiter.async_acquire(self.settings.monthly_budget, max_wait)
        try:
            departures = await self.client.async_stop_departures(
                self.config_entry.data[CONF_STOP_ID], self.settings.max_departures
            )
        except TransitRateLimitError as err:
            err.retry_after = self.limiter.note_rate_limited(err.retry_after)
            raise
        except TransitAuthError:
            self._key_refused = True
            raise
        self._key_refused = False
        self.last_fetch = dt_util.utcnow()
        self.limiter.note_success()
        self._warned_rate_limit = False
        return self._select(departures)

    def _select(self, departures: list[Departure]) -> tuple[Departure, ...]:
        """Apply the filters, then keep the soonest that have not left."""
        now = dt_util.utcnow()
        headsigns, routes = self.settings.headsigns, self.settings.routes
        self.seen_headsigns.update(d.headsign for d in departures)
        self.seen_routes.update(d.route_short_name for d in departures)
        matching = [
            d
            for d in departures
            if d.departure_time > now
            and (not headsigns or d.headsign in headsigns)
            and (not routes or d.route_short_name in routes)
        ]
        return tuple(matching[: self.settings.max_departures])

    def _should_poll(self) -> bool:
        """Say whether a scheduled call is wanted right now."""
        settings = self.settings
        return (
            settings.polling_enabled
            and is_active(
                dt_util.now(),
                settings.active_days,
                settings.window_start,
                settings.window_end,
            )
            and self._someone_present()
        )

    def _someone_present(self) -> bool:
        """Say whether the chosen zones hold anyone, or true if none are chosen.

        With no trackers chosen, a zone holds someone when its state, the number
        of people in it, is above zero. With trackers chosen, one of them has to
        be in one of the zones. If nothing can say yes and something cannot be
        read, the answer is yes: a missed bus costs more than one extra call.
        """
        settings = self.settings
        if not settings.presence_zones:
            return True
        states = self.hass.states
        zones = [states.get(zone_id) for zone_id in sorted(settings.presence_zones)]
        if not settings.presence_trackers:
            counts = [_count(zone) for zone in zones]
            return any(count is None or count > 0 for count in counts)
        names: set[str] = set()
        for zone in zones:
            if zone is None or zone.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
                # A zone that cannot be read cannot rule anyone out.
                return True
            names |= zone_names(zone)
        for tracker_id in sorted(settings.presence_trackers):
            tracker = states.get(tracker_id)
            if tracker is None or tracker.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
                return True
            if tracker.state.casefold() in names:
                return True
        return False

    @callback
    def _async_presence_changed(self, event: Event[EventStateChangedData]) -> None:
        """Poll when someone arrives, instead of up to an interval later."""
        was_present = self._was_present
        self._was_present = self._someone_present()
        if was_present or not self._should_poll():
            return
        # Someone going back and forth at the edge of a zone must not spend calls.
        if (
            self.last_fetch is not None
            and dt_util.utcnow() - self.last_fetch < self.settings.interval
        ):
            return
        self.config_entry.async_create_background_task(
            self.hass, self.async_refresh(), f"{DOMAIN}_someone_arrived"
        )

    @callback
    def _async_tick(self, now: datetime) -> None:
        """Let entities drop departed buses and follow the call count."""
        self._async_sync_budget_issue()
        self.async_update_listeners()

    @callback
    def _async_window_opened(self, now: datetime) -> None:
        """Poll at the start of the window instead of an interval later."""
        if self._should_poll():
            self.config_entry.async_create_background_task(
                self.hass, self.async_refresh(), f"{DOMAIN}_window_opened"
            )

    @callback
    def _async_sync_budget_issue(self) -> None:
        """Show a repair issue exactly while the budget is used up."""
        issue_id = budget_issue_id(self.config_entry.entry_id)
        if self.limiter.calls_this_month < self.settings.monthly_budget:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        if ir.async_get(self.hass).async_get_issue(DOMAIN, issue_id) is None:
            _LOGGER.warning("Monthly call budget used up; polling is paused")
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="monthly_budget",
            translation_placeholders={"stop": self.config_entry.data[CONF_STOP_NAME]},
        )


def _count(zone: State | None) -> int | None:
    """Return the number of people in a zone, or None if it cannot be read."""
    if zone is None:
        return None
    try:
        return int(zone.state)
    except ValueError:
        return None


def _error(key: str, seconds: float | None = None) -> HomeAssistantError:
    """Build a translated error for the refresh action."""
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=(
            None if seconds is None else {"seconds": str(math.ceil(seconds))}
        ),
    )
