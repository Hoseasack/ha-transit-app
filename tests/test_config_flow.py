"""Tests for setup, reauthentication, reconfiguration and options."""

import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.transit_api.const import DOMAIN
from custom_components.transit_api.rate_limit import async_get_limiter

FIXTURES = Path(__file__).parent / "fixtures"
BASE = "https://external.transitapp.com/v4/public/"
DEPARTURES_URL = BASE + "stop_departures"
NEARBY_URL = BASE + "nearby_stops"
KEY = "test-key"
# A Saturday, so that entries created by a flow do not poll.
NOW = datetime(2027, 1, 16, 8, 0, tzinfo=UTC)


def load(name: str) -> Any:
    """Load a committed fixture."""
    return json.loads((FIXTURES / f"{name}.json").read_text())


@pytest.fixture(autouse=True)
async def clock(hass: HomeAssistant, freezer: Any) -> Any:
    """Freeze time and give Home Assistant a home location."""
    await hass.config.async_set_time_zone("UTC")
    hass.config.latitude = 10.0
    hass.config.longitude = 20.0
    freezer.move_to(NOW)
    return freezer


def serve(
    api: AiohttpClientMocker,
    departures: dict[str, Any] | None = None,
    nearby: dict[str, Any] | None = None,
) -> None:
    """Set what both endpoints answer, keeping the record of calls."""
    calls = list(api.mock_calls)
    api.clear_requests()
    api.mock_calls.extend(calls)
    api.get(DEPARTURES_URL, **(departures or {"json": load("stop_departures")}))
    api.get(NEARBY_URL, **(nearby or {"json": load("nearby_stops")}))


@pytest.fixture
def api(aioclient_mock: AiohttpClientMocker) -> AiohttpClientMocker:
    """Answer both endpoints with the fixtures."""
    serve(aioclient_mock)
    return aioclient_mock


def make_entry(
    hass: HomeAssistant,
    stop_id: str = "TST:1001",
    key: str = KEY,
    headsigns: list[str] | None = None,
    routes: list[str] | None = None,
    **options: Any,
) -> MockConfigEntry:
    """Add an entry as the flow would have created it."""
    from custom_components.transit_api.config_flow import entry_unique_id

    headsigns = headsigns or []
    routes = routes or []
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=f"Stop {stop_id}",
        data={
            CONF_API_KEY: key,
            "stop_id": stop_id,
            "stop_name": f"Stop {stop_id}",
            "known_headsigns": ["Downtown", "University"],
            "known_routes": ["16", "75", "BLUE"],
        },
        options={"headsigns": headsigns, "routes": routes, **options},
        unique_id=entry_unique_id(stop_id, headsigns, routes),
    )
    entry.add_to_hass(hass)
    return entry


async def configure(
    hass: HomeAssistant, result: Mapping[str, Any], data: dict[str, Any]
) -> Any:
    """Submit the current step of a config flow."""
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)


async def start(hass: HomeAssistant) -> Any:
    """Open the add-integration flow."""
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


def field(result: Mapping[str, Any], name: str) -> tuple[Any, Any]:
    """Return a form field's marker and its selector."""
    for marker, selector in result["data_schema"].schema.items():
        if marker == name:
            return marker, selector
    raise AssertionError(f"no field {name}")


def choices(result: Mapping[str, Any], name: str) -> list[Any]:
    """Return what a dropdown offers."""
    return list(field(result, name)[1].config["options"])


def default(result: Mapping[str, Any], name: str) -> Any:
    """Return a field's starting value."""
    marker = field(result, name)[0]
    if marker.description and "suggested_value" in marker.description:
        return marker.description["suggested_value"]
    return marker.default()


LOCATION = {"latitude": 10.0, "longitude": 20.0, "radius": 300}


async def to_filters(
    hass: HomeAssistant, result: Mapping[str, Any], stop_id: str = "TST:1001"
) -> Any:
    """Go from the location step to the filter step."""
    result = await configure(hass, result, LOCATION)
    return await configure(hass, result, {"stop_id": stop_id})


async def test_full_setup(hass: HomeAssistant, api: AiohttpClientMocker) -> None:
    """Key, location, stop and filters lead to one entry."""
    result = await start(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "new_key"

    result = await configure(hass, result, {CONF_API_KEY: f" {KEY} "})
    assert result["step_id"] == "location"
    assert default(result, "latitude") == 10.0
    assert default(result, "longitude") == 20.0
    assert default(result, "radius") == 300
    assert api.mock_calls[0][1].query["global_stop_ids"] == "0:0"

    result = await configure(hass, result, LOCATION)
    assert result["step_id"] == "stop"
    assert choices(result, "stop_id") == [
        {"value": "TST:1001", "label": "First / Main (#1001), 45 m"},
        {"value": "TST:1002", "label": "Second / Main (#1002), 180 m"},
        {"value": "TST:1003", "label": "First / Main (#1003), 210 m"},
    ]

    result = await configure(hass, result, {"stop_id": "TST:1001"})
    assert result["step_id"] == "filters"
    assert choices(result, "headsigns") == ["Downtown", "University"]
    assert choices(result, "routes") == ["16", "75", "BLUE"]

    result = await configure(hass, result, {"headsigns": ["University"], "routes": []})
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "First / Main (University)"
    assert result["data"] == {
        CONF_API_KEY: KEY,
        "stop_id": "TST:1001",
        "stop_name": "First / Main",
        "known_headsigns": ["Downtown", "University"],
        "known_routes": ["16", "75", "BLUE"],
    }
    assert result["options"] == {"headsigns": ["University"], "routes": []}
    assert result["result"].unique_id.startswith("TST:1001|")
    assert api.call_count == 3
    assert (await async_get_limiter(hass, KEY)).calls_this_month == 3


@pytest.mark.parametrize(
    ("response", "error"),
    [
        ({"status": 401}, "invalid_auth"),
        ({"status": 429}, "quota_exceeded"),
        ({"status": 500}, "cannot_connect"),
        ({"exc": TimeoutError()}, "cannot_connect"),
        ({"status": 418}, "unknown"),
        ({"exc": RuntimeError(KEY)}, "unknown"),
    ],
)
async def test_key_errors(
    hass: HomeAssistant,
    api: AiohttpClientMocker,
    clock: Any,
    caplog: pytest.LogCaptureFixture,
    response: dict[str, Any],
    error: str,
) -> None:
    """Each failure is explained, the key stays out of logs, and retry works."""
    serve(api, departures=response)
    result = await start(hass)

    result = await configure(hass, result, {CONF_API_KEY: KEY})

    assert result["step_id"] == "new_key"
    assert result["errors"] == {"base": error}
    assert KEY not in caplog.text
    serve(api)
    clock.tick(timedelta(minutes=2))
    result = await configure(hass, result, {CONF_API_KEY: KEY})
    assert result["step_id"] == "location"


async def test_local_limits_are_explained(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """The flow says why when the limiter or budget blocks its call."""
    limiter = await async_get_limiter(hass, KEY)
    for _ in range(5):
        await limiter.async_acquire(1400)
    result = await start(hass)

    result = await configure(hass, result, {CONF_API_KEY: KEY})
    assert result["errors"] == {"base": "rate_limited"}

    spent = await async_get_limiter(hass, "spent-key")
    spent._record.update(count=1400)
    result = await configure(hass, result, {CONF_API_KEY: "spent-key"})
    assert result["errors"] == {"base": "budget_exhausted"}
    assert api.call_count == 0


async def test_no_stops_lets_the_user_widen_the_search(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """An empty result returns to the location form."""
    serve(api, nearby={"json": {"stops": []}})
    result = await configure(hass, await start(hass), {CONF_API_KEY: KEY})

    result = await configure(hass, result, LOCATION | {"radius": 50})

    assert result["step_id"] == "location"
    assert result["errors"] == {"base": "no_stops"}
    assert default(result, "radius") == 50
    serve(api)
    result = await configure(hass, result, LOCATION)
    assert result["step_id"] == "stop"
    assert api.mock_calls[-1][1].query["max_distance"] == "300"


async def test_stop_search_error(hass: HomeAssistant, api: AiohttpClientMocker) -> None:
    """A failed stop search is shown on the location form."""
    serve(api, nearby={"status": 500})
    result = await configure(hass, await start(hass), {CONF_API_KEY: KEY})

    result = await configure(hass, result, LOCATION)

    assert result["step_id"] == "location"
    assert result["errors"] == {"base": "cannot_connect"}


async def test_filter_lookup_can_be_retried(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """If departures cannot be read, submitting tries again."""
    result = await configure(hass, await start(hass), {CONF_API_KEY: KEY})
    result = await configure(hass, result, LOCATION)
    serve(api, departures={"status": 500})

    result = await configure(hass, result, {"stop_id": "TST:1001"})
    assert result["step_id"] == "filters"
    assert result["errors"] == {"base": "cannot_connect"}
    assert not result["data_schema"].schema

    serve(api)
    result = await configure(hass, result, {})
    assert result["type"] is FlowResultType.FORM
    assert not result["errors"]
    assert choices(result, "routes") == ["16", "75", "BLUE"]


async def test_quiet_stop_accepts_typed_filters(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """With nothing scheduled the user can still name a route."""
    result = await configure(hass, await start(hass), {CONF_API_KEY: KEY})
    result = await configure(hass, result, LOCATION)
    serve(api, departures={"json": load("no_departures")})

    result = await configure(hass, result, {"stop_id": "TST:1001"})
    assert choices(result, "routes") == []
    result = await configure(hass, result, {"routes": ["99"]})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"] == {"headsigns": [], "routes": ["99"]}


async def test_second_entry_can_reuse_the_key(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """With one saved key, reusing it goes straight to the location."""
    make_entry(hass)
    result = await start(hass)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["reuse_key", "new_key"]

    result = await configure(hass, result, {"next_step_id": "reuse_key"})

    assert result["step_id"] == "location"
    assert api.call_count == 0
    result = await to_filters(hass, result, "TST:1002")
    result = await configure(hass, result, {})
    assert result["data"][CONF_API_KEY] == KEY


async def test_choosing_among_saved_keys_never_shows_them(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """Saved keys are offered by the stops that use them."""
    make_entry(hass, "TST:1001")
    make_entry(hass, "TST:1002")
    make_entry(hass, "TST:1003", key="other-key")
    result = await configure(hass, await start(hass), {"next_step_id": "reuse_key"})

    offered = choices(result, "saved_key")

    assert [o["label"] for o in offered] == [
        "Key used by Stop TST:1001, Stop TST:1002",
        "Key used by Stop TST:1003",
    ]
    assert "other-key" not in str(offered)
    assert KEY not in str(offered)
    result = await configure(hass, result, {"saved_key": offered[1]["value"]})
    result = await to_filters(hass, result)
    result = await configure(hass, result, {"routes": ["16"]})
    assert result["data"][CONF_API_KEY] == "other-key"


async def test_second_entry_can_use_a_new_key(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """The user may decline the saved key."""
    make_entry(hass)
    result = await configure(hass, await start(hass), {"next_step_id": "new_key"})
    assert result["step_id"] == "new_key"

    result = await configure(hass, result, {CONF_API_KEY: "second-key"})

    assert result["step_id"] == "location"


@pytest.mark.parametrize(
    ("headsigns", "expected"),
    [
        (["University"], FlowResultType.ABORT),
        (["Downtown"], FlowResultType.CREATE_ENTRY),
        ([], FlowResultType.CREATE_ENTRY),
    ],
)
async def test_duplicates(
    hass: HomeAssistant,
    api: AiohttpClientMocker,
    headsigns: list[str],
    expected: FlowResultType,
) -> None:
    """The same stop can be added twice only with different filters."""
    make_entry(hass, headsigns=["University"])
    result = await configure(hass, await start(hass), {"next_step_id": "reuse_key"})
    result = await to_filters(hass, result)

    result = await configure(hass, result, {"headsigns": headsigns})

    assert result["type"] is expected
    if expected is FlowResultType.ABORT:
        assert result["reason"] == "already_configured"


async def test_reauth_updates_every_entry_on_the_old_key(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """One new key fixes all stops that shared the refused one."""
    first = make_entry(hass, "TST:1001")
    second = make_entry(hass, "TST:1002")
    unrelated = make_entry(hass, "TST:1003", key="other-key")
    second.async_start_reauth(hass)
    await hass.async_block_till_done()
    result = await first.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    serve(api, departures={"status": 401})
    result = await configure(hass, result, {CONF_API_KEY: "wrong"})
    assert result["errors"] == {"base": "invalid_auth"}

    serve(api)
    result = await configure(hass, result, {CONF_API_KEY: "new-key"})
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert first.data[CONF_API_KEY] == "new-key"
    assert second.data[CONF_API_KEY] == "new-key"
    assert unrelated.data[CONF_API_KEY] == "other-key"
    assert not [
        flow
        for flow in hass.config_entries.flow.async_progress()
        if flow["context"]["source"] == SOURCE_REAUTH
    ]


async def test_reconfigure_key(hass: HomeAssistant, api: AiohttpClientMocker) -> None:
    """The key can be replaced without waiting for it to fail."""
    entry = make_entry(hass)
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["reconfigure_key", "location"]

    result = await configure(hass, result, {"next_step_id": "reconfigure_key"})
    result = await configure(hass, result, {CONF_API_KEY: "new-key"})
    await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_API_KEY] == "new-key"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_reconfigure_stop(hass: HomeAssistant, api: AiohttpClientMocker) -> None:
    """The stop and filters can be changed in place."""
    entry = make_entry(hass, headsigns=["University"], poll_interval=12)
    old_unique_id = entry.unique_id
    result = await entry.start_reconfigure_flow(hass)

    result = await configure(hass, result, {"next_step_id": "location"})
    result = await to_filters(hass, result, "TST:1002")
    assert default(result, "headsigns") == ["University"]
    result = await configure(hass, result, {"headsigns": [], "routes": ["75"]})
    await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert entry.data["stop_id"] == "TST:1002"
    assert entry.data["stop_name"] == "Second / Main"
    assert entry.title == "Second / Main (75)"
    assert entry.options == {"headsigns": [], "routes": ["75"], "poll_interval": 12}
    assert entry.unique_id != old_unique_id
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_reconfigure_cannot_duplicate_another_entry(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """Changing one stop into a copy of another is refused."""
    make_entry(hass, "TST:1002")
    entry = make_entry(hass, "TST:1001")
    result = await entry.start_reconfigure_flow(hass)
    result = await configure(hass, result, {"next_step_id": "location"})
    result = await to_filters(hass, result, "TST:1002")

    result = await configure(hass, result, {})

    assert result["reason"] == "already_configured"
    assert entry.data["stop_id"] == "TST:1001"


async def test_options(hass: HomeAssistant, api: AiohttpClientMocker) -> None:
    """Every option is shown with its default and saved."""
    entry = make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["type"] is FlowResultType.FORM
    assert {
        name: default(result, str(name)) for name in result["data_schema"].schema
    } == {
        "polling_enabled": True,
        "poll_interval": 5,
        "active_days": ["mon", "tue", "wed", "thu", "fri"],
        "window_start": "07:00:00",
        "window_end": "09:30:00",
        "monthly_budget": 1400,
        "max_departures": 10,
        "presence_zones": [],
        "presence_trackers": [],
        "headsigns": [],
        "routes": [],
    }
    assert choices(result, "headsigns") == ["Downtown", "University"]

    new = {
        "polling_enabled": True,
        "poll_interval": 2.0,
        "active_days": ["sat"],
        "window_start": "06:00:00",
        "window_end": "10:00:00",
        "monthly_budget": 900.0,
        "max_departures": 5.0,
        "presence_zones": ["zone.home"],
        "presence_trackers": ["person.ann"],
        "headsigns": ["Downtown"],
        "routes": [],
    }
    old_unique_id = entry.unique_id
    result = await hass.config_entries.options.async_configure(result["flow_id"], new)
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == new
    assert type(entry.options["poll_interval"]) is int
    assert entry.unique_id != old_unique_id
    assert entry.runtime_data.update_interval == timedelta(minutes=2)


async def test_options_cannot_duplicate_another_entry(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """Editing filters to match another entry is refused."""
    make_entry(hass, headsigns=["Downtown"])
    entry = make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"headsigns": ["Downtown"]}
    )

    assert result["errors"] == {"base": "duplicate"}
    assert entry.options["headsigns"] == []
