"""Client for the Transit API v4.

Raw JSON stays in this file: everything else works with the dataclasses below.
Field names are recorded in docs/api-notes.md.

Error messages are written here from scratch and never include response bodies or
the text of underlying errors, either of which could carry the API key.
"""

import logging
import math
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from http import HTTPStatus
from typing import Any

import aiohttp
from homeassistant.util import dt as dt_util

from .const import BASE_URL

_LOGGER = logging.getLogger(__name__)

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=15)


class TransitError(Exception):
    """Base class for Transit API errors."""


class TransitAuthError(TransitError):
    """The API key was refused."""


class TransitRateLimitError(TransitError):
    """Too many calls."""

    def __init__(self, retry_after: float | None = None) -> None:
        """Keep the server's requested wait in seconds, if it gave one."""
        super().__init__("Transit API rate limit reached")
        self.retry_after = retry_after


class TransitConnectionError(TransitError):
    """The API could not be reached or had a server error."""


class TransitApiError(TransitError):
    """The API answered with something unexpected."""


@dataclass(frozen=True, slots=True)
class Stop:
    """A stop near a location."""

    global_stop_id: str
    name: str
    code: str | None
    distance: int | None


@dataclass(frozen=True, slots=True)
class Departure:
    """One upcoming departure from a stop. Times are aware UTC."""

    departure_time: datetime
    scheduled_time: datetime | None
    is_real_time: bool
    headsign: str
    route_short_name: str
    route_long_name: str | None
    global_route_id: str | None

    @property
    def delay_minutes(self) -> int | None:
        """Return minutes late (negative when early), if it is actually known."""
        # Timetable-only departures report equal times, which is not "on time".
        if not self.is_real_time or self.scheduled_time is None:
            return None
        return round((self.departure_time - self.scheduled_time).total_seconds() / 60)


class TransitClient:
    """Make calls to the Transit API with one key."""

    def __init__(self, session: aiohttp.ClientSession, api_key: str) -> None:
        """Use a shared session."""
        self._session = session
        self._api_key = api_key.strip()

    async def async_check_key(self) -> None:
        """Make one call that only tests whether the key works."""
        # An unknown stop returns an empty list and says nothing about the user.
        await self.async_stop_departures("0:0", 1)

    async def async_nearby_stops(
        self, latitude: float, longitude: float, max_distance: int
    ) -> list[Stop]:
        """Return stops around a location, nearest first."""
        data = await self._async_get(
            "nearby_stops",
            {"lat": latitude, "lon": longitude, "max_distance": max_distance},
        )
        stops = [
            stop
            for raw in _require_list(data, "stops")
            if (stop := _parse_stop(raw)) is not None
        ]
        return sorted(
            stops,
            key=lambda s: math.inf if s.distance is None else s.distance,
        )

    async def async_stop_departures(
        self, global_stop_id: str, max_departures: int
    ) -> list[Departure]:
        """Return departures from a stop, soonest first."""
        data = await self._async_get(
            "stop_departures",
            {
                "global_stop_ids": global_stop_id,
                "max_num_departures": max_departures,
                "should_update_realtime": True,
                "remove_cancelled": True,
                "include_stops_and_shapes": False,
                "exclude_terminal_arrivals": True,
            },
        )
        departures = [
            departure
            for route in _require_list(data, "route_departures")
            for departure in _parse_route(route)
        ]
        return sorted(departures, key=lambda d: d.departure_time)

    async def _async_get(self, path: str, params: dict[str, Any]) -> Any:
        """Return the decoded JSON from one GET request."""
        if not (
            self._api_key and self._api_key.isascii() and self._api_key.isprintable()
        ):
            raise TransitAuthError("The API key is empty or has invalid characters")
        try:
            response = await self._session.get(
                BASE_URL + path,
                params=_query(params),
                headers={"apiKey": self._api_key},
                timeout=REQUEST_TIMEOUT,
            )
            try:
                _raise_for_status(response)
                return await response.json(content_type=None)
            finally:
                response.release()
        except TimeoutError:
            raise TransitConnectionError("Timed out calling the Transit API") from None
        except aiohttp.ClientError as err:
            raise TransitConnectionError(
                f"Could not reach the Transit API ({type(err).__name__})"
            ) from None
        except ValueError:
            raise TransitApiError("The Transit API did not return JSON") from None


def _query(params: dict[str, Any]) -> dict[str, str]:
    """Format query values; the API wants booleans as `true` and `false`."""
    return {
        name: str(value).lower() if isinstance(value, bool) else str(value)
        for name, value in params.items()
    }


def _raise_for_status(response: aiohttp.ClientResponse) -> None:
    """Turn an HTTP error status into the matching exception."""
    status = response.status
    if status == HTTPStatus.OK:
        return
    if status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
        raise TransitAuthError(f"The Transit API refused the key (HTTP {status})")
    if status == HTTPStatus.TOO_MANY_REQUESTS:
        raise TransitRateLimitError(_retry_after(response.headers.get("Retry-After")))
    if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        raise TransitConnectionError(f"Transit API server error (HTTP {status})")
    raise TransitApiError(f"Transit API returned HTTP {status}")


def _retry_after(value: str | None) -> float | None:
    """Read a Retry-After header, given as seconds or as an HTTP date."""
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
            seconds = (when - dt_util.utcnow()).total_seconds()
        except TypeError, ValueError:
            return None
    return max(seconds, 0.0) if math.isfinite(seconds) else None


def _require_list(data: Any, key: str) -> list[Any]:
    """Return the list a successful response must contain."""
    if isinstance(data, dict) and isinstance(value := data.get(key), list):
        return value
    raise TransitApiError(f"Transit API response has no {key} list")


def _dicts(value: Any, what: str) -> list[dict[str, Any]]:
    """Return the objects in a list, logging anything else that is there."""
    if not isinstance(value, list):
        _LOGGER.debug("Skipping %s: not a list", what)
        return []
    objects = [item for item in value if isinstance(item, dict)]
    if len(objects) != len(value):
        _LOGGER.debug("Skipping %s entries that are not objects", what)
    return objects


def _text(value: Any) -> str | None:
    """Return a non-empty string, or None."""
    return value if isinstance(value, str) and value else None


def _time(value: Any) -> datetime | None:
    """Convert Unix seconds to an aware UTC time, or None if it is not one."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        return dt_util.utc_from_timestamp(value)
    except OverflowError, OSError, ValueError:
        return None


def _parse_stop(raw: Any) -> Stop | None:
    """Parse one stop; it needs an ID and a name to be usable."""
    if isinstance(raw, dict):
        stop_id = _text(raw.get("global_stop_id"))
        name = _text(raw.get("stop_name"))
        if stop_id and name:
            distance = raw.get("distance")
            return Stop(
                global_stop_id=stop_id,
                name=name,
                code=_text(raw.get("stop_code")),
                distance=distance if isinstance(distance, int) else None,
            )
    _LOGGER.debug("Skipping a stop without an ID or name")
    return None


def _parse_route(route: Any) -> list[Departure]:
    """Parse every departure of one route."""
    if not isinstance(route, dict):
        _LOGGER.debug("Skipping a route that is not an object")
        return []
    departures: list[Departure] = []
    for merged in _dicts(route.get("merged_itineraries"), "merged itinerary"):
        # Headsigns live on itineraries; times live on schedule items.
        headsigns = _headsigns(merged)
        for item in _dicts(merged.get("schedule_items"), "schedule item"):
            departure = _parse_departure(route, headsigns, item)
            if departure is not None:
                departures.append(departure)
    return departures


def _headsigns(merged: dict[str, Any]) -> dict[str, str]:
    """Map internal itinerary ID to headsign within one merged itinerary."""
    headsigns: dict[str, str] = {}
    for itinerary in _dicts(merged.get("itineraries"), "itinerary"):
        key = itinerary.get("internal_itinerary_id")
        headsign = itinerary.get("headsign")
        if isinstance(key, str) and isinstance(headsign, str):
            headsigns[key] = headsign
        else:
            _LOGGER.debug("Skipping an itinerary without an ID or headsign")
    return headsigns


def _parse_departure(
    route: dict[str, Any], headsigns: dict[str, str], item: dict[str, Any]
) -> Departure | None:
    """Parse one schedule item."""
    if item.get("is_cancelled") is True:
        return None
    when = _time(item.get("departure_time"))
    key = item.get("internal_itinerary_id")
    if when is None or not isinstance(key, str) or key not in headsigns:
        _LOGGER.debug("Skipping a departure without a usable time or itinerary")
        return None
    return Departure(
        departure_time=when,
        scheduled_time=_time(item.get("scheduled_departure_time")),
        is_real_time=item.get("is_real_time") is True,
        headsign=headsigns[key],
        route_short_name=_text(route.get("route_short_name")) or "",
        route_long_name=_text(route.get("route_long_name")),
        global_route_id=_text(route.get("global_route_id")),
    )
