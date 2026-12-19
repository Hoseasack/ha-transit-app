"""Tests for the Transit API client. No test reaches the live API."""

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.transit_api.api import (
    TransitApiError,
    TransitAuthError,
    TransitClient,
    TransitConnectionError,
    TransitRateLimitError,
)

FIXTURES = Path(__file__).parent / "fixtures"
NEARBY_URL = "https://external.transitapp.com/v4/public/nearby_stops"
DEPARTURES_URL = "https://external.transitapp.com/v4/public/stop_departures"
KEY = "secret-key-do-not-leak"
NOW = 1800000000


def load(name: str) -> Any:
    """Load a committed fixture."""
    return json.loads((FIXTURES / f"{name}.json").read_text())


def at(minutes: float) -> datetime:
    """Return the fixture time a number of minutes after its start."""
    return datetime.fromtimestamp(NOW + minutes * 60, UTC)


def make_client(hass: HomeAssistant, key: str = KEY) -> TransitClient:
    """Return a client on Home Assistant's shared session."""
    return TransitClient(async_get_clientsession(hass), key)


async def test_departures_are_merged_and_sorted(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Departures from every route come back as one list in time order."""
    aioclient_mock.get(DEPARTURES_URL, json=load("stop_departures"))

    departures = await make_client(hass).async_stop_departures("TST:1001", 10)

    assert [(d.route_short_name, d.departure_time) for d in departures[:4]] == [
        ("16", at(2)),
        ("BLUE", at(7.5)),
        ("75", at(7.5)),
        ("BLUE", at(16)),
    ]
    assert len(departures) == 9
    assert departures == sorted(departures, key=lambda d: d.departure_time)


async def test_departure_fields(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Each departure carries its route, headsign and both times."""
    aioclient_mock.get(DEPARTURES_URL, json=load("stop_departures"))

    departures = await make_client(hass).async_stop_departures("TST:1001", 10)

    late = next(d for d in departures if d.route_short_name == "BLUE")
    assert late.global_route_id == "TST:1"
    assert late.route_long_name is None
    assert late.headsign == "University"
    assert late.is_real_time is True
    assert late.scheduled_time == at(4)
    assert late.departure_time == at(7.5)
    assert late.delay_minutes == 4
    named = next(d for d in departures if d.route_short_name == "75")
    assert named.route_long_name == "Crosstown"
    assert named.delay_minutes == -2


async def test_no_delay_for_timetable_departures(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A departure without real-time data is not reported as on time."""
    aioclient_mock.get(DEPARTURES_URL, json=load("stop_departures"))

    departures = await make_client(hass).async_stop_departures("TST:1001", 10)

    timetabled = [d for d in departures if not d.is_real_time]
    assert timetabled
    assert all(d.delay_minutes is None for d in timetabled)


async def test_empty_response_is_no_departures(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """An unknown or quiet stop returns an empty list, not an error."""
    aioclient_mock.get(DEPARTURES_URL, json=load("no_departures"))

    assert await make_client(hass).async_stop_departures("TST:0", 10) == []


async def test_departure_query_parameters(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Booleans go out as lowercase strings and the key goes in a header."""
    aioclient_mock.get(DEPARTURES_URL, json=load("no_departures"))

    await make_client(hass).async_stop_departures("TST:1001", 7)

    _, url, _, headers = aioclient_mock.mock_calls[0]
    assert dict(url.query) == {
        "global_stop_ids": "TST:1001",
        "max_num_departures": "7",
        "should_update_realtime": "true",
        "remove_cancelled": "true",
        "include_stops_and_shapes": "false",
        "exclude_terminal_arrivals": "true",
    }
    assert headers == {"apiKey": KEY}
    assert KEY not in str(url)


async def test_nearby_stops_are_sorted_by_distance(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The API does not sort stops, so the client does."""
    aioclient_mock.get(NEARBY_URL, json=load("nearby_stops"))

    stops = await make_client(hass).async_nearby_stops(10.0, 20.0, 300)

    assert [(s.global_stop_id, s.name, s.code, s.distance) for s in stops] == [
        ("TST:1001", "First / Main", "1001", 45),
        ("TST:1002", "Second / Main", "1002", 180),
        ("TST:1003", "First / Main", "1003", 210),
    ]
    assert dict(aioclient_mock.mock_calls[0][1].query) == {
        "lat": "10.0",
        "lon": "20.0",
        "max_distance": "300",
    }


def _break_itinerary(body: dict[str, Any]) -> None:
    del body["route_departures"][2]["merged_itineraries"][0]["itineraries"][0][
        "headsign"
    ]


def _break_merged_itinerary(body: dict[str, Any]) -> None:
    body["route_departures"][2]["merged_itineraries"] = ["nonsense"]


def _break_route(body: dict[str, Any]) -> None:
    body["route_departures"][2] = "nonsense"


def _break_times(body: dict[str, Any]) -> None:
    items = body["route_departures"][2]["merged_itineraries"][0]["schedule_items"]
    items[0]["departure_time"] = "soon"
    # Fits in JSON but is far beyond any representable date.
    items[1]["departure_time"] = 10**15
    del items[2]["departure_time"]


@pytest.mark.parametrize(
    "damage",
    [_break_itinerary, _break_merged_itinerary, _break_route, _break_times],
)
async def test_bad_data_is_skipped(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    damage: Any,
) -> None:
    """One malformed part is dropped and logged; the rest still parses."""
    body = load("stop_departures")
    damage(body)
    aioclient_mock.get(DEPARTURES_URL, json=body)
    caplog.set_level(logging.DEBUG, logger="custom_components.transit_api")

    departures = await make_client(hass).async_stop_departures("TST:1001", 10)

    assert {d.route_short_name for d in departures} == {"BLUE", "75"}
    assert len(departures) == 6
    assert "Skipping" in caplog.text


async def test_cancelled_departures_are_dropped(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Cancelled items are removed even if the API returns them."""
    body = load("stop_departures")
    body["route_departures"][2]["merged_itineraries"][0]["schedule_items"][0][
        "is_cancelled"
    ] = True
    aioclient_mock.get(DEPARTURES_URL, json=body)

    departures = await make_client(hass).async_stop_departures("TST:1001", 10)

    assert at(2) not in [d.departure_time for d in departures]
    assert len(departures) == 8


async def test_missing_optional_fields(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Departures still parse without the optional fields."""
    body = {
        "route_departures": [
            {
                "merged_itineraries": [
                    {
                        "itineraries": [
                            {"internal_itinerary_id": "1", "headsign": "North"}
                        ],
                        "schedule_items": [
                            {"internal_itinerary_id": "1", "departure_time": NOW}
                        ],
                    }
                ]
            }
        ]
    }
    aioclient_mock.get(DEPARTURES_URL, json=body)

    (departure,) = await make_client(hass).async_stop_departures("TST:1001", 10)

    assert departure.route_short_name == ""
    assert departure.route_long_name is None
    assert departure.global_route_id is None
    assert departure.is_real_time is False
    assert departure.scheduled_time is None
    assert departure.delay_minutes is None


async def test_bad_stops_are_skipped(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A stop without an ID or name is left out."""
    body = load("nearby_stops")
    del body["stops"][0]["global_stop_id"]
    body["stops"].append("nonsense")
    aioclient_mock.get(NEARBY_URL, json=body)

    stops = await make_client(hass).async_nearby_stops(10.0, 20.0, 300)

    assert [s.global_stop_id for s in stops] == ["TST:1001", "TST:1003"]


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, TransitApiError),
        (401, TransitAuthError),
        (403, TransitAuthError),
        (404, TransitApiError),
        (429, TransitRateLimitError),
        (500, TransitConnectionError),
        (503, TransitConnectionError),
    ],
)
async def test_http_errors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    error: type[Exception],
) -> None:
    """HTTP status codes map to the integration's exceptions."""
    # The body echoes the key to prove it is never copied into the message.
    aioclient_mock.get(DEPARTURES_URL, status=status, json={"message": KEY})

    with pytest.raises(error) as raised:
        await make_client(hass).async_stop_departures("TST:1001", 10)

    assert KEY not in str(raised.value)
    assert KEY not in repr(raised.value)


@pytest.mark.parametrize(
    "failure",
    [TimeoutError(), aiohttp.ClientConnectionError(f"refused for {KEY}")],
)
async def test_network_errors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    failure: Exception,
) -> None:
    """Timeouts and connection failures carry no detail that could leak."""
    aioclient_mock.get(DEPARTURES_URL, exc=failure)

    with pytest.raises(TransitConnectionError) as raised:
        await make_client(hass).async_stop_departures("TST:1001", 10)

    assert KEY not in str(raised.value)
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__ is True


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"Retry-After": "90"}, 90.0),
        ({}, None),
        ({"Retry-After": "later"}, None),
        ({"Retry-After": "-5"}, 0.0),
    ],
)
async def test_retry_after(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    headers: dict[str, str],
    expected: float | None,
) -> None:
    """A 429 reports how long to wait when the server says."""
    aioclient_mock.get(DEPARTURES_URL, status=429, headers=headers)

    with pytest.raises(TransitRateLimitError) as raised:
        await make_client(hass).async_stop_departures("TST:1001", 10)

    assert raised.value.retry_after == expected


async def test_retry_after_as_date(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: Any,
) -> None:
    """Retry-After may be an HTTP date."""
    freezer.move_to(datetime(2027, 1, 15, 8, 0, tzinfo=UTC))
    aioclient_mock.get(
        DEPARTURES_URL,
        status=429,
        headers={"Retry-After": "Fri, 15 Jan 2027 08:02:00 GMT"},
    )

    with pytest.raises(TransitRateLimitError) as raised:
        await make_client(hass).async_stop_departures("TST:1001", 10)

    assert raised.value.retry_after == 120.0


@pytest.mark.parametrize(
    "response",
    [
        {"text": "<html>oops</html>"},
        {"json": []},
        {"json": {"message": "no list here"}},
    ],
)
async def test_unexpected_body(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    response: dict[str, Any],
) -> None:
    """A 200 that is not the expected JSON is an API error."""
    aioclient_mock.get(DEPARTURES_URL, **response)
    aioclient_mock.get(NEARBY_URL, **response)
    client = make_client(hass)

    with pytest.raises(TransitApiError):
        await client.async_stop_departures("TST:1001", 10)
    with pytest.raises(TransitApiError):
        await client.async_nearby_stops(10.0, 20.0, 300)


@pytest.mark.parametrize("key", ["bad\nkey", "clé-secrète", ""])
async def test_unsendable_key(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, key: str
) -> None:
    """A key that cannot go in a header is refused without a request."""
    with pytest.raises(TransitAuthError) as raised:
        await make_client(hass, key).async_stop_departures("TST:1001", 10)

    assert aioclient_mock.call_count == 0
    if key:
        assert key not in str(raised.value)


async def test_key_is_trimmed(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Stray spaces from pasting a key do not reach the header."""
    aioclient_mock.get(DEPARTURES_URL, json=load("no_departures"))

    await make_client(hass, f"  {KEY}\n").async_stop_departures("TST:1001", 10)

    assert aioclient_mock.mock_calls[0][3] == {"apiKey": KEY}
