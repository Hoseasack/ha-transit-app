"""Setup, reauthentication, reconfiguration and options for Transit.

Every call made here goes through the key's limiter, like any other.
"""

import hashlib
import json
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_API_KEY, CONF_LATITUDE, CONF_LONGITUDE, WEEKDAYS
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
    TimeSelector,
)

from .api import (
    Stop,
    TransitAuthError,
    TransitClient,
    TransitConnectionError,
    TransitError,
    TransitRateLimitError,
)
from .const import (
    CONF_ACTIVE_DAYS,
    CONF_HEADSIGNS,
    CONF_KNOWN_HEADSIGNS,
    CONF_KNOWN_ROUTES,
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
    DEFAULT_MONTHLY_BUDGET,
    DOMAIN,
    MAX_MAX_DEPARTURES,
)
from .coordinator import Settings
from .rate_limit import (
    BudgetExhaustedError,
    CallDeferredError,
    async_get_limiter,
    key_hash,
)

_LOGGER = logging.getLogger(__name__)

API_KEY_URL = "https://transitapp.com/partners/apis"
CONF_RADIUS = "radius"
CONF_SAVED_KEY = "saved_key"
DEFAULT_RADIUS = 300

KEY_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_API_KEY): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        )
    }
)


def _number(minimum: float, maximum: float, **config: Any) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=minimum, max=maximum, mode=NumberSelectorMode.BOX, **config
        )
    )


LOCATION_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_LATITUDE): _number(-90, 90, step="any"),
        vol.Required(CONF_LONGITUDE): _number(-180, 180, step="any"),
        vol.Required(CONF_RADIUS): _number(10, 1500, unit_of_measurement="m"),
    }
)


def entry_unique_id(
    stop_id: str, headsigns: Iterable[str], routes: Iterable[str]
) -> str:
    """Identify a stop together with its filters."""
    filters = json.dumps([sorted(headsigns), sorted(routes)])
    return f"{stop_id}|{hashlib.sha256(filters.encode()).hexdigest()[:12]}"


def entry_title(stop_name: str, headsigns: list[str], routes: list[str]) -> str:
    """Name an entry after its stop and filters."""
    filters = ", ".join([*routes, *headsigns])
    return f"{stop_name} ({filters})" if filters else stop_name


def _filter_selector(values: Iterable[str]) -> SelectSelector:
    # Typed values are accepted: a route that only runs at rush hour is not
    # listed when setting up at night.
    return SelectSelector(
        SelectSelectorConfig(
            options=sorted(set(values) - {""}),
            multiple=True,
            custom_value=True,
            mode=SelectSelectorMode.DROPDOWN,
        )
    )


class _CallError(Exception):
    """A call failed; `code` names the message to show."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


async def _async_call[T](
    hass: HomeAssistant,
    api_key: str,
    budget: int,
    action: Callable[[TransitClient], Awaitable[T]],
) -> T:
    """Make one limited call and turn any failure into a form error."""
    limiter = await async_get_limiter(hass, api_key)
    try:
        await limiter.async_acquire(budget)
        result = await action(TransitClient(async_get_clientsession(hass), api_key))
    except BudgetExhaustedError:
        raise _CallError("budget_exhausted") from None
    except CallDeferredError:
        raise _CallError("rate_limited") from None
    except TransitAuthError:
        raise _CallError("invalid_auth") from None
    except TransitRateLimitError as err:
        limiter.note_rate_limited(err.retry_after)
        raise _CallError("quota_exceeded") from None
    except TransitConnectionError:
        raise _CallError("cannot_connect") from None
    except TransitError:
        raise _CallError("unknown") from None
    except Exception as err:
        # Only the type: the message of an unforeseen error could hold the key.
        _LOGGER.error("Unexpected error talking to Transit: %s", type(err).__name__)
        raise _CallError("unknown") from None
    limiter.note_success()
    return result


class TransitConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a stop, or change how an existing one connects."""

    VERSION = 1

    def __init__(self) -> None:
        """Start with nothing chosen."""
        self._api_key = ""
        self._location: dict[str, Any] | None = None
        self._stops: list[Stop] = []
        self._stop: Stop | None = None
        self._known: tuple[list[str], list[str]] | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> TransitOptionsFlow:
        """Return the options flow."""
        return TransitOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer a saved key if there is one."""
        if not self._saved_keys():
            return await self.async_step_new_key()
        return self.async_show_menu(
            step_id="user", menu_options=["reuse_key", "new_key"]
        )

    async def async_step_new_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a key and check it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            key = user_input[CONF_API_KEY].strip()
            if error := await self._async_check_key(key):
                errors["base"] = error
            else:
                self._api_key = key
                return await self.async_step_location()
        return self._key_form("new_key", errors)

    async def async_step_reuse_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Use a saved key, asking which one only if they differ."""
        saved = self._saved_keys()
        if len(saved) == 1:
            ((self._api_key, _),) = saved.values()
            return await self.async_step_location()
        if user_input is not None:
            self._api_key = saved[user_input[CONF_SAVED_KEY]][0]
            return await self.async_step_location()
        # The options reach the browser, so they carry hashes, never keys.
        options = [
            SelectOptionDict(value=digest, label=f"Key used by {', '.join(titles)}")
            for digest, (_, titles) in saved.items()
        ]
        return self.async_show_form(
            step_id="reuse_key",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SAVED_KEY): SelectSelector(
                        SelectSelectorConfig(options=options)
                    )
                }
            ),
        )

    async def async_step_location(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Search for stops around a point."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._location = user_input
            try:
                self._stops = await self._async_call(
                    lambda client: client.async_nearby_stops(
                        user_input[CONF_LATITUDE],
                        user_input[CONF_LONGITUDE],
                        int(user_input[CONF_RADIUS]),
                    )
                )
            except _CallError as err:
                errors["base"] = err.code
            else:
                if self._stops:
                    return await self.async_step_stop()
                errors["base"] = "no_stops"
        suggested = self._location or {
            CONF_LATITUDE: self.hass.config.latitude,
            CONF_LONGITUDE: self.hass.config.longitude,
            CONF_RADIUS: DEFAULT_RADIUS,
        }
        return self.async_show_form(
            step_id="location",
            data_schema=self.add_suggested_values_to_schema(LOCATION_SCHEMA, suggested),
            errors=errors,
        )

    async def async_step_stop(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick one of the stops found."""
        if user_input is not None:
            self._stop = next(
                s for s in self._stops if s.global_stop_id == user_input[CONF_STOP_ID]
            )
            self._known = None
            return await self.async_step_filters()
        options = [
            SelectOptionDict(value=stop.global_stop_id, label=_stop_label(stop))
            for stop in self._stops
        ]
        return self.async_show_form(
            step_id="stop",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_STOP_ID): SelectSelector(
                        SelectSelectorConfig(
                            options=options, mode=SelectSelectorMode.DROPDOWN
                        )
                    )
                }
            ),
        )

    async def async_step_filters(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer the headsigns and routes currently seen at the stop."""
        assert self._stop is not None
        stop_id = self._stop.global_stop_id
        if self._known is None:
            try:
                departures = await self._async_call(
                    lambda client: client.async_stop_departures(
                        stop_id, MAX_MAX_DEPARTURES
                    )
                )
            except _CallError as err:
                # An empty form: submitting it tries the lookup again.
                return self.async_show_form(
                    step_id="filters",
                    data_schema=vol.Schema({}),
                    errors={"base": err.code},
                )
            self._known = (
                sorted({d.headsign for d in departures} - {""}),
                sorted({d.route_short_name for d in departures} - {""}),
            )
            user_input = None
        if user_input is not None:
            return await self._async_finish(
                sorted(user_input[CONF_HEADSIGNS]), sorted(user_input[CONF_ROUTES])
            )
        current: Mapping[str, Any] = {}
        if self.source == SOURCE_RECONFIGURE:
            current = self._get_reconfigure_entry().options
        headsigns, routes = self._known
        schema = vol.Schema(
            {
                vol.Optional(CONF_HEADSIGNS, default=[]): _filter_selector(
                    [*headsigns, *current.get(CONF_HEADSIGNS, [])]
                ),
                vol.Optional(CONF_ROUTES, default=[]): _filter_selector(
                    [*routes, *current.get(CONF_ROUTES, [])]
                ),
            }
        )
        return self.async_show_form(
            step_id="filters",
            data_schema=self.add_suggested_values_to_schema(schema, current),
            errors={},
        )

    async def _async_finish(
        self, headsigns: list[str], routes: list[str]
    ) -> ConfigFlowResult:
        """Create the entry, or move the one being reconfigured."""
        assert self._stop is not None
        assert self._known is not None
        unique_id = entry_unique_id(self._stop.global_stop_id, headsigns, routes)
        title = entry_title(self._stop.name, headsigns, routes)
        data = {
            CONF_STOP_ID: self._stop.global_stop_id,
            CONF_STOP_NAME: self._stop.name,
            CONF_KNOWN_HEADSIGNS: self._known[0],
            CONF_KNOWN_ROUTES: self._known[1],
        }
        filters = {CONF_HEADSIGNS: headsigns, CONF_ROUTES: routes}
        if self.source == SOURCE_RECONFIGURE:
            entry = self._get_reconfigure_entry()
            if any(
                other.unique_id == unique_id and other.entry_id != entry.entry_id
                for other in self._async_current_entries()
            ):
                return self.async_abort(reason="already_configured")
            return self.async_update_reload_and_abort(
                entry,
                unique_id=unique_id,
                title=title,
                data_updates=data,
                options={**entry.options, **filters},
            )
        await self.async_set_unique_id(unique_id)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=title, data={CONF_API_KEY: self._api_key, **data}, options=filters
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start asking for a key to replace a refused one."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Replace the key on every stop that shared the refused one."""
        errors: dict[str, str] = {}
        if user_input is not None:
            entry = self._get_reauth_entry()
            key = user_input[CONF_API_KEY].strip()
            if error := await self._async_check_key(key):
                errors["base"] = error
            else:
                self._async_replace_key_elsewhere(entry, key)
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_API_KEY: key}
                )
        return self._key_form("reauth_confirm", errors)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose what to change."""
        self._api_key = self._get_reconfigure_entry().data[CONF_API_KEY]
        return self.async_show_menu(
            step_id="reconfigure", menu_options=["reconfigure_key", "location"]
        )

    async def async_step_reconfigure_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Give this stop a different key."""
        errors: dict[str, str] = {}
        if user_input is not None:
            key = user_input[CONF_API_KEY].strip()
            if error := await self._async_check_key(key):
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(
                    self._get_reconfigure_entry(), data_updates={CONF_API_KEY: key}
                )
        return self._key_form("reconfigure_key", errors)

    @callback
    def _async_replace_key_elsewhere(self, entry: ConfigEntry, key: str) -> None:
        """Update the other entries on the old key and close their prompts."""
        others = [
            other
            for other in self._async_current_entries()
            if other.entry_id != entry.entry_id
            and other.data[CONF_API_KEY] == entry.data[CONF_API_KEY]
        ]
        for other in others:
            self.hass.config_entries.async_update_entry(
                other, data={**other.data, CONF_API_KEY: key}
            )
            self.hass.config_entries.async_schedule_reload(other.entry_id)
        updated = {other.entry_id for other in others}
        for flow in self.hass.config_entries.flow.async_progress_by_handler(DOMAIN):
            context = flow["context"]
            if context["source"] == SOURCE_REAUTH and context["entry_id"] in updated:
                self.hass.config_entries.flow.async_abort(flow["flow_id"])

    def _saved_keys(self) -> dict[str, tuple[str, list[str]]]:
        """Return each distinct saved key with the stops that use it."""
        saved: dict[str, tuple[str, list[str]]] = {}
        for entry in self._async_current_entries():
            key = entry.data[CONF_API_KEY]
            saved.setdefault(key_hash(key), (key, []))[1].append(entry.title)
        return saved

    def _key_form(self, step_id: str, errors: dict[str, str]) -> ConfigFlowResult:
        return self.async_show_form(
            step_id=step_id,
            data_schema=KEY_SCHEMA,
            errors=errors,
            description_placeholders={"url": API_KEY_URL},
        )

    async def _async_call[T](
        self, action: Callable[[TransitClient], Awaitable[T]]
    ) -> T:
        """Call with the flow's key, honoring the largest budget set for it."""
        budgets = [
            Settings.from_options(entry.options).monthly_budget
            for entry in self._async_current_entries()
            if entry.data[CONF_API_KEY] == self._api_key
        ]
        budget = max([DEFAULT_MONTHLY_BUDGET, *budgets])
        return await _async_call(self.hass, self._api_key, budget, action)

    async def _async_check_key(self, key: str) -> str | None:
        """Return the error for a key, or None if it works."""
        try:
            await _async_call(
                self.hass,
                key,
                DEFAULT_MONTHLY_BUDGET,
                lambda client: client.async_check_key(),
            )
        except _CallError as err:
            return err.code
        return None


def _stop_label(stop: Stop) -> str:
    """Describe a stop; nearby stops often share a name, so add the number."""
    label = f"{stop.name} (#{stop.code})" if stop.code else stop.name
    return label if stop.distance is None else f"{label}, {stop.distance} m"


class TransitOptionsFlow(OptionsFlowWithReload):
    """Change polling and filters; saving reloads the entry."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show every option."""
        entry = self.config_entry
        errors: dict[str, str] = {}
        if user_input is not None:
            options = {
                **user_input,
                CONF_POLL_INTERVAL: int(user_input[CONF_POLL_INTERVAL]),
                CONF_MONTHLY_BUDGET: int(user_input[CONF_MONTHLY_BUDGET]),
                CONF_MAX_DEPARTURES: int(user_input[CONF_MAX_DEPARTURES]),
            }
            if self._async_apply_filters(options):
                return self.async_create_entry(data=options)
            errors["base"] = "duplicate"

        settings = Settings.from_options(entry.options)
        current = {
            CONF_ACTIVE_DAYS: [d for d in WEEKDAYS if d in settings.active_days],
            CONF_HEADSIGNS: sorted(settings.headsigns),
            CONF_ROUTES: sorted(settings.routes),
            CONF_PRESENCE_ZONES: sorted(settings.presence_zones),
            CONF_PRESENCE_TRACKERS: sorted(settings.presence_trackers),
        }
        headsigns = [*entry.data.get(CONF_KNOWN_HEADSIGNS, []), *settings.headsigns]
        routes = [*entry.data.get(CONF_KNOWN_ROUTES, []), *settings.routes]
        if coordinator := getattr(entry, "runtime_data", None):
            headsigns += coordinator.seen_headsigns
            routes += coordinator.seen_routes
        # Lists start empty, not at their current value, so that clearing one in
        # the form (which omits it) is saved as empty.
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_POLLING_ENABLED, default=settings.polling_enabled
                ): BooleanSelector(),
                vol.Optional(
                    CONF_POLL_INTERVAL,
                    default=int(settings.interval.total_seconds() // 60),
                ): _number(1, 1440, unit_of_measurement="min"),
                vol.Optional(CONF_ACTIVE_DAYS, default=[]): SelectSelector(
                    SelectSelectorConfig(
                        options=list(WEEKDAYS),
                        multiple=True,
                        translation_key="weekday",
                    )
                ),
                vol.Optional(
                    CONF_WINDOW_START, default=settings.window_start.isoformat()
                ): TimeSelector(),
                vol.Optional(
                    CONF_WINDOW_END, default=settings.window_end.isoformat()
                ): TimeSelector(),
                vol.Optional(
                    CONF_MONTHLY_BUDGET, default=settings.monthly_budget
                ): _number(1, 1_000_000),
                vol.Optional(
                    CONF_MAX_DEPARTURES, default=settings.max_departures
                ): _number(1, MAX_MAX_DEPARTURES),
                vol.Optional(CONF_PRESENCE_ZONES, default=[]): EntitySelector(
                    EntitySelectorConfig(domain="zone", multiple=True)
                ),
                vol.Optional(CONF_PRESENCE_TRACKERS, default=[]): EntitySelector(
                    EntitySelectorConfig(
                        domain=["person", "device_tracker"], multiple=True
                    )
                ),
                vol.Optional(CONF_HEADSIGNS, default=[]): _filter_selector(headsigns),
                vol.Optional(CONF_ROUTES, default=[]): _filter_selector(routes),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or current
            ),
            errors=errors,
        )

    @callback
    def _async_apply_filters(self, options: dict[str, Any]) -> bool:
        """Re-identify the entry for new filters; False if another has them."""
        entry = self.config_entry
        stop_id, name = entry.data[CONF_STOP_ID], entry.data[CONF_STOP_NAME]
        headsigns = sorted(options[CONF_HEADSIGNS])
        routes = sorted(options[CONF_ROUTES])
        unique_id = entry_unique_id(stop_id, headsigns, routes)
        if any(
            other.unique_id == unique_id and other.entry_id != entry.entry_id
            for other in self.hass.config_entries.async_entries(DOMAIN)
        ):
            return False
        title = entry.title
        old = Settings.from_options(entry.options)
        # Leave a title the user has renamed.
        if title == entry_title(name, sorted(old.headsigns), sorted(old.routes)):
            title = entry_title(name, headsigns, routes)
        self.hass.config_entries.async_update_entry(
            entry, unique_id=unique_id, title=title
        )
        return True
