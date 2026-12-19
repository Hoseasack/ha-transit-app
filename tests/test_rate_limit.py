"""Tests for the shared per-key limiter and monthly call counter."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.transit_api import rate_limit
from custom_components.transit_api.rate_limit import (
    BudgetExhaustedError,
    CallDeferredError,
    KeyLimiter,
    async_get_limiter,
)

KEY = "secret-key-do-not-store"
STORAGE_KEY = "transit_api.calls"
BUDGET = 1400


@pytest.fixture(autouse=True)
def clock(freezer: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Freeze time; waiting inside the limiter moves it forward."""
    freezer.move_to(datetime(2027, 1, 15, 8, 0, tzinfo=UTC))

    async def sleep(seconds: float) -> None:
        freezer.tick(timedelta(seconds=seconds))

    monkeypatch.setattr(rate_limit, "_sleep", sleep)
    return freezer


async def use(limiter: KeyLimiter, calls: int, budget: int = BUDGET) -> None:
    """Take a number of call slots."""
    for _ in range(calls):
        await limiter.async_acquire(budget)


def restart(hass: HomeAssistant) -> None:
    """Forget everything held in memory, as a Home Assistant restart would."""
    del hass.data[rate_limit.DATA_LIMITERS]


async def test_one_limiter_per_key(hass: HomeAssistant) -> None:
    """Entries with the same key share a limiter."""
    first = await async_get_limiter(hass, KEY)

    assert await async_get_limiter(hass, f" {KEY} ") is first
    assert await async_get_limiter(hass, "another-key") is not first


async def test_sixth_call_in_a_minute_is_refused(
    hass: HomeAssistant, clock: Any
) -> None:
    """Two entries sharing a key get five calls between them."""
    first = await async_get_limiter(hass, KEY)
    second = await async_get_limiter(hass, KEY)
    await use(first, 3)
    await use(second, 2)

    with pytest.raises(CallDeferredError) as raised:
        await second.async_acquire(BUDGET)

    assert raised.value.retry_in == pytest.approx(61)
    assert first.calls_this_month == 5

    clock.tick(timedelta(seconds=61))
    await use(first, 1)
    assert first.calls_this_month == 6


async def test_call_waits_when_allowed_to(hass: HomeAssistant, clock: Any) -> None:
    """A caller willing to wait is delayed until a slot frees up."""
    limiter = await async_get_limiter(hass, KEY)
    await use(limiter, 5)
    clock.tick(timedelta(seconds=31))
    before = datetime.now(UTC)

    await limiter.async_acquire(BUDGET, max_wait=30)

    assert (datetime.now(UTC) - before).total_seconds() == pytest.approx(30)


async def test_call_does_not_wait_longer_than_allowed(hass: HomeAssistant) -> None:
    """A wait longer than the caller's limit is refused straight away."""
    limiter = await async_get_limiter(hass, KEY)
    await use(limiter, 5)

    with pytest.raises(CallDeferredError):
        await limiter.async_acquire(BUDGET, max_wait=30)


async def test_simultaneous_callers_never_exceed_the_rate(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, clock: Any
) -> None:
    """Many waiting callers are spread over minutes, five at a time."""

    async def sleep(seconds: float) -> None:
        # Let every waiter go to sleep before time moves, as really happens.
        wake = datetime.now(UTC) + timedelta(seconds=seconds)
        await asyncio.sleep(0)
        if datetime.now(UTC) < wake:
            clock.move_to(wake)

    monkeypatch.setattr(rate_limit, "_sleep", sleep)
    limiter = await async_get_limiter(hass, KEY)
    times: list[datetime] = []

    async def call() -> None:
        await limiter.async_acquire(BUDGET, max_wait=600)
        times.append(datetime.now(UTC))

    await asyncio.gather(*(call() for _ in range(12)))

    times.sort()
    assert len(times) == 12
    for earlier, later in zip(times, times[5:], strict=False):
        assert (later - earlier).total_seconds() >= 60


async def test_counter_is_saved_without_the_key(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """The monthly count reaches storage, and the key does not."""
    limiter = await async_get_limiter(hass, KEY)

    await use(limiter, 2)

    saved = json.dumps(hass_storage[STORAGE_KEY])
    assert '"count": 2' in saved
    assert '"month": "2027-01"' in saved
    assert KEY not in saved


async def test_counter_and_recent_calls_survive_a_restart(
    hass: HomeAssistant,
) -> None:
    """Restarting neither forgets the month's usage nor allows a burst."""
    await use(await async_get_limiter(hass, KEY), 5)
    restart(hass)

    limiter = await async_get_limiter(hass, KEY)

    assert limiter.calls_this_month == 5
    with pytest.raises(CallDeferredError):
        await limiter.async_acquire(BUDGET)


async def test_budget_stops_calls(hass: HomeAssistant) -> None:
    """At the budget, calls are refused and not counted."""
    limiter = await async_get_limiter(hass, KEY)
    await use(limiter, 3, budget=3)

    with pytest.raises(BudgetExhaustedError):
        await limiter.async_acquire(3, max_wait=600)

    assert limiter.calls_this_month == 3
    # An entry with a higher budget on the same key may still call.
    await limiter.async_acquire(4)


async def test_counter_resets_on_a_new_month(hass: HomeAssistant, clock: Any) -> None:
    """A new calendar month starts from zero."""
    limiter = await async_get_limiter(hass, KEY)
    await use(limiter, 3, budget=3)

    clock.move_to(datetime(2027, 2, 1, 0, 0, tzinfo=UTC))

    assert limiter.calls_this_month == 0
    await limiter.async_acquire(3)
    assert limiter.calls_this_month == 1
    restart(hass)
    assert (await async_get_limiter(hass, KEY)).calls_this_month == 1


@pytest.mark.parametrize(
    "data",
    [
        [],
        {"keys": "nonsense"},
        {"keys": {"HASH": "nonsense"}},
        {"keys": {"HASH": {"month": "2027-01", "count": "many", "recent": "x"}}},
        {"keys": {"HASH": {"month": "2027-01", "count": -4, "recent": [None]}}},
    ],
)
async def test_damaged_storage_starts_fresh(
    hass: HomeAssistant, hass_storage: dict[str, Any], data: Any
) -> None:
    """Unreadable saved data does not stop the integration."""
    digest = rate_limit.key_hash(KEY)
    hass_storage[STORAGE_KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": STORAGE_KEY,
        "data": json.loads(json.dumps(data).replace("HASH", digest)),
    }

    limiter = await async_get_limiter(hass, KEY)

    assert limiter.calls_this_month == 0
    await limiter.async_acquire(BUDGET)


async def test_backoff_grows_then_resets(hass: HomeAssistant, clock: Any) -> None:
    """Without Retry-After the pauses are 1, 5, then 15 minutes."""
    limiter = await async_get_limiter(hass, KEY)

    waits = []
    for _ in range(4):
        waits.append(limiter.note_rate_limited(None))
        clock.tick(timedelta(seconds=waits[-1]))
    limiter.note_success()

    assert waits == [60, 300, 900, 900]
    assert limiter.note_rate_limited(None) == 60


async def test_backoff_blocks_every_entry_on_the_key(
    hass: HomeAssistant, clock: Any
) -> None:
    """A 429 seen by one entry pauses all of them."""
    first = await async_get_limiter(hass, KEY)
    second = await async_get_limiter(hass, KEY)

    assert first.note_rate_limited(120) == 120

    with pytest.raises(CallDeferredError) as raised:
        await second.async_acquire(BUDGET)
    assert raised.value.retry_in == pytest.approx(120)
    assert second.calls_this_month == 0

    clock.tick(timedelta(seconds=120))
    await second.async_acquire(BUDGET)


async def test_zero_retry_after_still_pauses_briefly(hass: HomeAssistant) -> None:
    """A server asking for no wait does not cause an immediate retry loop."""
    limiter = await async_get_limiter(hass, KEY)

    assert limiter.note_rate_limited(0) == 1
