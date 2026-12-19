"""Call limits shared by every entry that uses the same API key.

The free key allows 5 calls a minute and 1,500 a month, and the API reports no
monthly usage, so both are tracked here. Every call must go through
`KeyLimiter.async_acquire` first.
"""

import asyncio
import hashlib
import math
from collections.abc import Awaitable, Callable
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN

CALLS_PER_WINDOW = 5
# One second more than a minute, so network jitter cannot squeeze six calls into
# one of the server's minutes.
WINDOW_SECONDS = 61.0
# Pauses after a 429 that does not say how long to wait.
BACKOFF_SECONDS = (60.0, 300.0, 900.0)

STORAGE_KEY = f"{DOMAIN}.calls"
STORAGE_VERSION = 1

_sleep = asyncio.sleep


class BudgetExhaustedError(Exception):
    """The month's call budget is used up."""


class CallDeferredError(Exception):
    """No call may be made yet."""

    def __init__(self, retry_in: float) -> None:
        """Keep how many seconds remain."""
        super().__init__(f"Calls are paused for {math.ceil(retry_in)} seconds")
        self.retry_in = retry_in


def key_hash(api_key: str) -> str:
    """Identify a key in storage without keeping the key there."""
    return hashlib.sha256(api_key.strip().encode()).hexdigest()[:16]


def _now() -> float:
    return dt_util.utcnow().timestamp()


def _month() -> str:
    # Transit does not say which time zone its month follows; UTC is assumed.
    return dt_util.utcnow().strftime("%Y-%m")


class KeyLimiter:
    """Rate limit, monthly count and 429 backoff for one API key."""

    def __init__(
        self, record: dict[str, Any], save: Callable[[], Awaitable[None]]
    ) -> None:
        """Take over the saved record, discarding anything unreadable."""
        self._record = record
        self._save = save
        self._blocked_until = 0.0
        self._rate_limited_times = 0
        count = record.get("count")
        if not (isinstance(record.get("month"), str) and type(count) is int):
            record.update(month=_month(), count=0)
        record["count"] = max(record["count"], 0)
        recent = record.get("recent")
        record["recent"] = (
            [t for t in recent if type(t) in (int, float)]
            if isinstance(recent, list)
            else []
        )

    @property
    def calls_this_month(self) -> int:
        """Return how many calls have been made this calendar month."""
        if self._record["month"] != _month():
            return 0
        return self._record["count"]

    async def async_acquire(self, budget: int, max_wait: float = 0.0) -> None:
        """Reserve one call, waiting up to `max_wait` seconds for a slot.

        Calls are counted when reserved, so failed ones count too: the server
        may have counted them even when no answer came back.
        """
        deadline = _now() + max_wait
        while True:
            if self.calls_this_month >= budget:
                raise BudgetExhaustedError("The monthly call budget is used up")
            now = _now()
            if (wait := self._wait(now)) <= 0:
                break
            if now + wait > deadline:
                raise CallDeferredError(wait)
            await _sleep(wait)
        # Nothing awaits between the check above and this, so two callers can
        # never take the same slot.
        self._record.update(
            count=self.calls_this_month + 1,
            month=_month(),
            recent=[*self._record["recent"], now][-CALLS_PER_WINDOW:],
        )
        await self._save()

    def note_rate_limited(self, retry_after: float | None) -> float:
        """Pause all calls after a 429 and return the pause in seconds."""
        if retry_after is None:
            step = min(self._rate_limited_times, len(BACKOFF_SECONDS) - 1)
            pause = BACKOFF_SECONDS[step]
        else:
            pause = max(retry_after, 1.0)
        self._rate_limited_times += 1
        self._blocked_until = _now() + pause
        return pause

    def note_success(self) -> None:
        """Start the backoff over after a call that worked."""
        self._rate_limited_times = 0

    def _wait(self, now: float) -> float:
        """Return seconds until a call is allowed; zero or less means now."""
        # Timestamps in the future mean the clock moved back; ignore them.
        recent = [t for t in self._record["recent"] if 0 <= now - t < WINDOW_SECONDS]
        wait = self._blocked_until - now
        if len(recent) >= CALLS_PER_WINDOW:
            wait = max(wait, recent[-CALLS_PER_WINDOW] + WINDOW_SECONDS - now)
        # Round up to a millisecond so a sleep always makes progress.
        return math.ceil(wait * 1000) / 1000


class _Registry:
    """The limiters of all keys, saved together."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._records: dict[str, dict[str, Any]] | None = None
        self._limiters: dict[str, KeyLimiter] = {}
        self._loading = asyncio.Lock()

    async def async_limiter(self, api_key: str) -> KeyLimiter:
        async with self._loading:
            if self._records is None:
                self._records = _records(await self._store.async_load())
        digest = key_hash(api_key)
        if digest not in self._limiters:
            record = self._records.setdefault(digest, {})
            self._limiters[digest] = KeyLimiter(record, self._async_save)
        return self._limiters[digest]

    async def _async_save(self) -> None:
        await self._store.async_save({"keys": self._records})


def _records(data: Any) -> dict[str, dict[str, Any]]:
    """Read the saved per-key records, dropping anything malformed."""
    keys = data.get("keys") if isinstance(data, dict) else None
    if not isinstance(keys, dict):
        return {}
    return {name: record for name, record in keys.items() if isinstance(record, dict)}


DATA_LIMITERS: HassKey[_Registry] = HassKey(f"{DOMAIN}.limiters")


async def async_get_limiter(hass: HomeAssistant, api_key: str) -> KeyLimiter:
    """Return the limiter shared by everything using this key."""
    if DATA_LIMITERS not in hass.data:
        hass.data[DATA_LIMITERS] = _Registry(hass)
    return await hass.data[DATA_LIMITERS].async_limiter(api_key)
