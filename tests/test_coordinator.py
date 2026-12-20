"""Tests for when the coordinator calls the API and what it keeps."""

import json
import logging
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.transit_api.const import DOMAIN
from custom_components.transit_api.coordinator import TransitCoordinator, is_active

FIXTURES = Path(__file__).parent / "fixtures"
URL = "https://external.transitapp.com/v4/public/stop_departures"
KEY = "test-key"
# A Friday, and the start of the fixture's departure times.
NOW = datetime(2027, 1, 15, 8, 0, tzinfo=UTC)
BODY = json.loads((FIXTURES / "stop_departures.json").read_text())


@pytest.fixture(autouse=True)
async def clock(hass: HomeAssistant, freezer: Any) -> Any:
    """Freeze time at 08:00 local on a weekday, inside the default window."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to(NOW)
    return freezer


@pytest.fixture
def api(aioclient_mock: AiohttpClientMocker) -> AiohttpClientMocker:
    """Answer departure calls with the fixture."""
    aioclient_mock.get(URL, json=BODY)
    return aioclient_mock


def answer(api: AiohttpClientMocker, **response: Any) -> None:
    """Change what the API answers from now on."""
    calls = list(api.mock_calls)
    api.clear_requests()
    api.mock_calls.extend(calls)
    api.get(URL, **response)


async def setup(
    hass: HomeAssistant, stop_id: str = "TST:1001", **options: Any
) -> tuple[MockConfigEntry, TransitCoordinator]:
    """Set up one entry and keep its coordinator polling."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_API_KEY: KEY, "stop_id": stop_id, "stop_name": "First / Main"},
        options=options,
        unique_id=stop_id,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    # Coordinators only poll while something listens; entities will, later.
    entry.async_on_unload(coordinator.async_add_listener(lambda: None))
    return entry, coordinator


async def pass_time(hass: HomeAssistant, clock: Any, **delta: float) -> None:
    """Move the clock and run whatever became due."""
    clock.tick(timedelta(**delta))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


def budget_issues(hass: HomeAssistant) -> list[ir.IssueEntry]:
    """Return this integration's repair issues."""
    return [i for i in ir.async_get(hass).issues.values() if i.domain == DOMAIN]


def reauth_flows(hass: HomeAssistant) -> list[Any]:
    """Return reauthentication flows waiting for the user."""
    return [
        flow
        for flow in hass.config_entries.flow.async_progress()
        if flow["context"]["source"] == SOURCE_REAUTH
    ]


# 2027-01-15 is a Friday, the 16th a Saturday.
@pytest.mark.parametrize(
    ("day", "clock_time", "start", "end", "expected"),
    [
        (15, "07:00:00", "07:00", "09:30", True),
        (15, "09:30:59", "07:00", "09:30", True),
        (15, "06:59:59", "07:00", "09:30", False),
        (15, "09:31:00", "07:00", "09:30", False),
        (16, "08:00:00", "07:00", "09:30", False),
        (15, "23:59:30", "00:00", "23:59", True),
        # Crossing midnight: the window belongs to the day it starts on.
        (15, "23:00:00", "22:00", "02:00", True),
        (16, "01:00:00", "22:00", "02:00", True),
        (16, "23:00:00", "22:00", "02:00", False),
        (15, "12:00:00", "22:00", "02:00", False),
        (18, "01:00:00", "22:00", "02:00", False),
    ],
)
def test_active_window(
    day: int, clock_time: str, start: str, end: str, expected: bool
) -> None:
    """The window is checked by local weekday and time."""
    now = datetime.combine(date(2027, 1, day), time.fromisoformat(clock_time), UTC)

    assert (
        is_active(
            now,
            frozenset({"mon", "tue", "wed", "thu", "fri"}),
            time.fromisoformat(start),
            time.fromisoformat(end),
        )
        is expected
    )


async def test_fetches_on_setup_and_each_interval(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """Inside the window it calls once at setup and then every five minutes."""
    _, coordinator = await setup(hass)

    assert api.call_count == 1
    assert len(coordinator.data) == 9
    assert api.mock_calls[0][1].query["max_num_departures"] == "10"

    await pass_time(hass, clock, minutes=4)
    assert api.call_count == 1
    await pass_time(hass, clock, minutes=1, seconds=1)
    assert api.call_count == 2


@pytest.mark.parametrize(
    ("options", "routes"),
    [
        ({"headsigns": ["University"]}, {"BLUE", "75"}),
        ({"routes": ["75", "16"]}, {"75", "16"}),
        ({"headsigns": ["University"], "routes": ["75", "16"]}, {"75"}),
        ({"headsigns": [], "routes": []}, {"BLUE", "75", "16"}),
    ],
)
async def test_filters(
    hass: HomeAssistant,
    api: AiohttpClientMocker,
    options: dict[str, list[str]],
    routes: set[str],
) -> None:
    """Headsign and route filters narrow the list; empty means everything."""
    _, coordinator = await setup(hass, **options)

    assert {d.route_short_name for d in coordinator.data} == routes


async def test_keeps_only_the_requested_number_of_future_departures(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """Departed buses do not take up places in the list."""
    clock.move_to(NOW + timedelta(minutes=10))

    _, coordinator = await setup(hass, max_departures=3)

    assert [d.departure_time for d in coordinator.data] == [
        NOW + timedelta(minutes=16),
        NOW + timedelta(minutes=22),
        NOW + timedelta(minutes=30),
    ]
    assert api.mock_calls[0][1].query["max_num_departures"] == "3"


async def test_upcoming_drops_departed_buses(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """The upcoming list is worked out from the clock, without a call."""
    _, coordinator = await setup(hass)
    assert coordinator.upcoming[0].route_short_name == "16"

    clock.tick(timedelta(minutes=3))

    assert coordinator.upcoming[0].route_short_name == "BLUE"
    assert api.call_count == 1


async def test_no_calls_outside_the_window(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """On a Saturday nothing is called and nothing fails."""
    clock.move_to(NOW + timedelta(days=1))

    _, coordinator = await setup(hass)
    await pass_time(hass, clock, minutes=5, seconds=1)

    assert api.call_count == 0
    assert coordinator.data == ()
    assert coordinator.last_update_success


async def test_fetches_as_soon_as_the_window_opens(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """A long interval does not delay the first call of the day."""
    clock.move_to(NOW.replace(hour=6, minute=50))
    await setup(hass, poll_interval=30)
    assert api.call_count == 0

    await pass_time(hass, clock, minutes=10)

    assert api.call_count == 1


async def test_window_does_not_open_on_an_inactive_day(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """The start time on a Saturday causes no call."""
    clock.move_to(NOW.replace(day=16, hour=6, minute=59))
    await setup(hass)

    await pass_time(hass, clock, minutes=1)

    assert api.call_count == 0


async def test_polling_disabled(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """With polling off, nothing is ever called on its own."""
    clock.move_to(NOW.replace(hour=6, minute=59))

    _, coordinator = await setup(hass, polling_enabled=False)
    await pass_time(hass, clock, minutes=1)
    await pass_time(hass, clock, minutes=30)

    assert coordinator.update_interval is None
    assert api.call_count == 0


async def test_rate_limited_keeps_cached_data_and_backs_off(
    hass: HomeAssistant,
    api: AiohttpClientMocker,
    clock: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A 429 pauses calls but leaves the departures in place."""
    _, coordinator = await setup(hass)
    answer(api, status=429, headers={"Retry-After": "600"})

    await pass_time(hass, clock, minutes=5, seconds=1)
    assert api.call_count == 2
    assert coordinator.last_update_success
    assert len(coordinator.data) == 9

    await pass_time(hass, clock, minutes=5, seconds=1)
    assert api.call_count == 2, "no call during the server's requested wait"

    await pass_time(hass, clock, minutes=5, seconds=1)
    assert api.call_count == 3
    warnings = [
        r
        for r in caplog.records
        if r.levelno >= logging.WARNING and r.name.startswith("custom_components")
    ]
    assert len(warnings) == 1
    assert KEY not in caplog.text


async def test_rate_limited_with_nothing_cached_is_a_failure(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Without usable data the entities have to show a problem."""
    aioclient_mock.get(URL, status=429)

    entry, coordinator = await setup(hass)

    assert not coordinator.last_update_success
    assert entry.state.recoverable


@pytest.mark.parametrize("status", [401, 403])
async def test_refused_key_starts_reauth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    clock: Any,
    status: int,
) -> None:
    """The user is asked for a new key and polling stops."""
    aioclient_mock.get(URL, status=status)

    await setup(hass)
    await pass_time(hass, clock, minutes=5, seconds=1)

    assert len(reauth_flows(hass)) == 1
    assert aioclient_mock.call_count == 1


@pytest.mark.parametrize(
    "response", [{"status": 500}, {"exc": TimeoutError()}, {"status": 400}]
)
async def test_failed_update_keeps_data(
    hass: HomeAssistant,
    api: AiohttpClientMocker,
    clock: Any,
    response: dict[str, Any],
) -> None:
    """Server and network errors mark the update failed and keep the list."""
    _, coordinator = await setup(hass)
    answer(api, **response)

    await pass_time(hass, clock, minutes=5, seconds=1)

    assert not coordinator.last_update_success
    assert len(coordinator.data) == 9


async def test_failed_first_call_does_not_retry_setup(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, clock: Any
) -> None:
    """Setup retries would spend quota, so the entry loads and waits."""
    aioclient_mock.get(URL, status=500)

    await setup(hass)
    await pass_time(hass, clock, minutes=2)

    assert aioclient_mock.call_count == 1


async def test_budget_stops_polling_and_raises_an_issue(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """At the budget nothing more is called until the next month."""
    entry, coordinator = await setup(hass, monthly_budget=3)

    await pass_time(hass, clock, minutes=5, seconds=1)
    assert not budget_issues(hass)

    await pass_time(hass, clock, minutes=5, seconds=1)
    (issue,) = budget_issues(hass)
    assert issue.issue_id == f"monthly_budget_{entry.entry_id}"

    await pass_time(hass, clock, minutes=5, seconds=1)
    assert api.call_count == 3
    assert coordinator.last_update_success
    assert coordinator.data

    clock.move_to(datetime(2027, 2, 1, 8, 0, tzinfo=UTC))
    await pass_time(hass, clock, seconds=1)
    # Moving a whole month also makes the window trigger due, so allow both.
    assert api.call_count > 3
    assert not budget_issues(hass)


async def test_budget_issue_clears_with_polling_off(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """A new month clears the issue even when nothing is ever polled."""
    _, coordinator = await setup(hass, polling_enabled=False, monthly_budget=1)
    await coordinator.async_manual_refresh()
    await pass_time(hass, clock, minutes=1)
    assert budget_issues(hass)

    clock.move_to(datetime(2027, 2, 1, 8, 0, tzinfo=UTC))
    await pass_time(hass, clock, seconds=1)

    assert not budget_issues(hass)


async def test_removing_the_entry_removes_its_issue(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """A repair issue does not outlive its stop."""
    entry, _ = await setup(hass, monthly_budget=1)
    assert budget_issues(hass)

    await hass.config_entries.async_remove(entry.entry_id)

    assert not budget_issues(hass)


async def test_entries_sharing_a_key_share_the_rate_limit(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """Seven stops on one key still make only five calls in a minute."""
    for number in range(7):
        await setup(hass, stop_id=f"TST:{number}")

    assert api.call_count == 5


async def test_unloaded_entry_stops_calling(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """Unloading cancels both the interval and the window trigger."""
    clock.move_to(NOW.replace(hour=6, minute=59))
    entry, _ = await setup(hass)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await pass_time(hass, clock, minutes=30)

    assert api.call_count == 0


def set_zone(hass: HomeAssistant, people: int, entity_id: str = "zone.home") -> None:
    """Say how many people are in a zone."""
    name = entity_id.removeprefix("zone.").title()
    hass.states.async_set(entity_id, str(people), {"friendly_name": name})


def set_person(hass: HomeAssistant, where: str, entity_id: str = "person.ann") -> None:
    """Say where a person is: home, not_home or the name of a zone."""
    hass.states.async_set(entity_id, where)


async def test_presence_off_by_default(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """Without a zone chosen, an empty house changes nothing."""
    set_zone(hass, 0)

    await setup(hass)

    assert api.call_count == 1


async def test_nobody_in_the_zone_means_no_calls(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """Inside the window, with the zone empty, nothing is called and nothing fails."""
    set_zone(hass, 0)

    _, coordinator = await setup(hass, presence_zones=["zone.home"])
    await pass_time(hass, clock, minutes=11)

    assert api.call_count == 0
    assert coordinator.data == ()
    assert coordinator.last_update_success


async def test_someone_in_the_zone_means_polling(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """With someone in the zone, it polls as usual."""
    set_zone(hass, 1)

    await setup(hass, presence_zones=["zone.home"])
    assert api.call_count == 1
    await pass_time(hass, clock, minutes=5, seconds=1)

    assert api.call_count == 2


async def test_any_chosen_zone_will_do(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """One occupied zone is enough."""
    set_zone(hass, 0)
    set_zone(hass, 2, "zone.work")

    await setup(hass, presence_zones=["zone.home", "zone.work"])

    assert api.call_count == 1


async def test_polling_stops_when_the_last_person_leaves(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """The next poll after everyone has left makes no call."""
    set_zone(hass, 1)
    await setup(hass, presence_zones=["zone.home"])

    set_zone(hass, 0)
    await pass_time(hass, clock, minutes=5, seconds=1)

    assert api.call_count == 1


async def test_arrival_polls_without_waiting_for_the_interval(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """Coming home inside the window fetches at once."""
    set_zone(hass, 0)
    await setup(hass, presence_zones=["zone.home"], poll_interval=30)
    assert api.call_count == 0

    set_zone(hass, 1)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert api.call_count == 1


async def test_arrival_outside_the_window_makes_no_call(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """Coming home on a Saturday does nothing."""
    clock.move_to(NOW + timedelta(days=1))
    set_zone(hass, 0)
    await setup(hass, presence_zones=["zone.home"])

    set_zone(hass, 1)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert api.call_count == 0


async def test_going_back_and_forth_does_not_spend_calls(
    hass: HomeAssistant, api: AiohttpClientMocker, clock: Any
) -> None:
    """A second arrival within one interval of a fetch waits for the schedule."""
    set_zone(hass, 0)
    await setup(hass, presence_zones=["zone.home"], poll_interval=30)

    for _ in range(3):
        set_zone(hass, 1)
        await hass.async_block_till_done(wait_background_tasks=True)
        set_zone(hass, 0)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert api.call_count == 1


async def test_a_zone_that_cannot_be_read_does_not_stop_polling(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """A missing or unavailable zone is not proof that nobody is home."""
    hass.states.async_set("zone.work", "unavailable")

    await setup(hass, presence_zones=["zone.gone", "zone.work"])

    assert api.call_count == 1


@pytest.mark.parametrize(
    ("where", "calls"),
    [("home", 1), ("not_home", 0), ("Work", 0)],
)
async def test_only_chosen_people_count(
    hass: HomeAssistant, api: AiohttpClientMocker, where: str, calls: int
) -> None:
    """Someone else being home does not start polling."""
    set_zone(hass, 1)
    set_person(hass, where)
    set_person(hass, "home", "person.bob")

    await setup(hass, presence_zones=["zone.home"], presence_trackers=["person.ann"])

    assert api.call_count == calls


async def test_trackers_are_matched_to_any_chosen_zone_by_name(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """A device tracker in the work zone counts when that zone is chosen."""
    set_zone(hass, 1, "zone.work")
    hass.states.async_set("device_tracker.car", "Work")

    await setup(
        hass,
        presence_zones=["zone.home", "zone.work"],
        presence_trackers=["device_tracker.car"],
    )

    assert api.call_count == 1


async def test_a_tracker_that_cannot_be_read_does_not_stop_polling(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """A dead phone is not proof that nobody is home."""
    set_zone(hass, 1)
    hass.states.async_set("device_tracker.phone", "unavailable")

    await setup(
        hass,
        presence_zones=["zone.home"],
        presence_trackers=["device_tracker.phone"],
    )

    assert api.call_count == 1


async def test_arrival_of_a_chosen_person_polls(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """The tracker changing to the zone starts a fetch."""
    set_zone(hass, 0)
    set_person(hass, "not_home")
    await setup(
        hass,
        presence_zones=["zone.home"],
        presence_trackers=["person.ann"],
        poll_interval=30,
    )
    assert api.call_count == 0

    set_person(hass, "home")
    await hass.async_block_till_done(wait_background_tasks=True)

    assert api.call_count == 1


async def test_manual_refresh_ignores_presence(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """The refresh action works with nobody home."""
    set_zone(hass, 0)
    _, coordinator = await setup(hass, presence_zones=["zone.home"])

    await coordinator.async_manual_refresh()

    assert api.call_count == 1
    assert coordinator.data


@pytest.mark.parametrize("options", [{}, {"polling_enabled": False}])
async def test_manual_refresh_ignores_the_window(
    hass: HomeAssistant,
    api: AiohttpClientMocker,
    clock: Any,
    options: dict[str, Any],
) -> None:
    """The refresh action works at any time."""
    clock.move_to(NOW - timedelta(hours=3))
    _, coordinator = await setup(hass, **options)

    await coordinator.async_manual_refresh()

    assert api.call_count == 1
    assert coordinator.data


async def test_manual_refresh_respects_the_rate_limit(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """A sixth call within a minute is refused with a reason."""
    _, coordinator = await setup(hass)
    for _ in range(4):
        await coordinator.async_manual_refresh()

    with pytest.raises(HomeAssistantError) as raised:
        await coordinator.async_manual_refresh()

    assert raised.value.translation_key == "rate_limited"
    assert raised.value.translation_placeholders == {"seconds": "61"}
    assert api.call_count == 5


async def test_manual_refresh_respects_the_budget(
    hass: HomeAssistant, api: AiohttpClientMocker
) -> None:
    """The action cannot spend past the monthly budget."""
    _, coordinator = await setup(hass, monthly_budget=1)

    with pytest.raises(HomeAssistantError) as raised:
        await coordinator.async_manual_refresh()

    assert raised.value.translation_key == "budget_exhausted"
    assert api.call_count == 1


@pytest.mark.parametrize(
    ("status", "translation_key"),
    [(401, "invalid_key"), (429, "api_rate_limited"), (500, "refresh_failed")],
)
async def test_manual_refresh_reports_api_errors(
    hass: HomeAssistant,
    api: AiohttpClientMocker,
    status: int,
    translation_key: str,
) -> None:
    """API failures reach the person who pressed refresh."""
    _, coordinator = await setup(hass)
    answer(api, status=status)

    with pytest.raises(HomeAssistantError) as raised:
        await coordinator.async_manual_refresh()
    await hass.async_block_till_done()

    assert raised.value.translation_key == translation_key
    assert len(coordinator.data) == 9
    assert bool(reauth_flows(hass)) == (status == 401)
