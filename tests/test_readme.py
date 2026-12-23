"""Keep the README true: its figures, its names and its examples."""

import base64
import json
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.transit_api.coordinator import Settings

from .common import NOW, serve, setup_entry

ROOT = Path(__file__).parents[1]
README = (ROOT / "README.md").read_text()
TRANSLATIONS = json.loads(
    (ROOT / "custom_components/transit_api/translations/en.json").read_text()
)
# The most weekdays, and days, a month can hold.
DAYS = {"Weekdays": 23, "Every day": 31}


@pytest.fixture(autouse=True)
async def clock(hass: HomeAssistant, freezer: Any) -> Any:
    """Freeze time at the start of the fixture's departures."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to(NOW)
    return freezer


def example(containing: str) -> Any:
    """Return the one YAML example that holds a piece of text."""
    blocks = re.findall(r"^```yaml\n(.*?)^```$", README, re.M | re.S)
    (block,) = [b for b in blocks if containing in b]
    return yaml.safe_load(block)


def minutes(clock_time: str) -> int:
    """Return minutes after midnight."""
    hours, mins = clock_time.split(":")[:2]
    return int(hours) * 60 + int(mins)


def quota_rows() -> list[tuple[str, ...]]:
    """Return the rows of the calls-per-month table."""
    return re.findall(
        r"^\| (Weekdays|Every day), (\d\d:\d\d) to (\d\d:\d\d)[^|]*"
        r"\| (\d+) min \| ([\d,]+) \| ([\d,]+)",
        README,
        re.M,
    )


def test_quota_figures_add_up() -> None:
    """Each row is its window divided by its interval, both ends included."""
    rows = quota_rows()
    assert len(rows) >= 6

    for days, start, end, every, daily, monthly in rows:
        calls = (minutes(end) - minutes(start)) // int(every) + 1
        assert int(daily.replace(",", "")) == calls, (days, start, end, every)
        assert int(monthly.replace(",", "")) == calls * DAYS[days]


def test_quota_table_starts_with_the_shipped_defaults() -> None:
    """The first row has to describe a fresh install."""
    settings = Settings.from_options({})
    days, start, end, every, _, _ = quota_rows()[0]

    assert days == "Weekdays"
    assert len(settings.active_days) == 5
    assert minutes(start) == minutes(settings.window_start.isoformat())
    assert minutes(end) == minutes(settings.window_end.isoformat())
    assert timedelta(minutes=int(every)) == settings.interval
    assert f"{settings.monthly_budget:,}" in README


def test_names_match_the_screens() -> None:
    """Options, entities and the action are documented as they are labelled."""
    names = list(TRANSLATIONS["options"]["step"]["init"]["data"].values())
    for platform in TRANSLATIONS["entity"].values():
        names += [entity["name"] for entity in platform.values()]

    for name in names:
        assert f"| {name} |" in README, name
    assert "transit_api.refresh" in README
    assert "Powered by Transit" in README


def test_images_exist() -> None:
    """Every image the README points to is in the repository."""
    text = re.sub(r"<!--.*?-->", "", README, flags=re.S)
    paths = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", text)
    for path in paths:
        if not path.startswith("http"):
            assert (ROOT / path).is_file(), path


async def test_dashboard_card(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The card draws one unbroken table from the upcoming list."""
    serve(aioclient_mock)
    await setup_entry(hass)
    card = example("type: markdown")

    lines = Template(card["content"], hass).async_render().splitlines()

    start = next(i for i, line in enumerate(lines) if line.startswith("| Route"))
    table = lines[start : start + 7]
    assert all(line.startswith("|") for line in table), lines
    assert table[2] == "| 16 | Downtown | 08:02 | timetable |"
    assert table[3] == "| BLUE | University | 08:07 | live |"
    # Transit asks for its logo wherever the departures show.
    (path,) = re.findall(r'<img src="[^"]+/main/([^"]+)"', "\n".join(lines))
    assert (ROOT / path).is_file(), path


async def test_dashboard_card_with_nothing_to_show(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """With no departures the card says so."""
    serve(aioclient_mock, json={"route_departures": []})
    await setup_entry(hass)

    text = Template(example("type: markdown")["content"], hass).async_render()

    assert "No departures to show" in text
    assert "| Route" not in text


async def run_once(
    hass: HomeAssistant, api: AiohttpClientMocker, automation: dict[str, Any]
) -> None:
    """Load an automation, trigger it and expect one call."""
    serve(api)
    await setup_entry(hass, polling_enabled=False)
    assert await async_setup_component(hass, "automation", {"automation": [automation]})
    (entity_id,) = hass.states.async_entity_ids("automation")

    await hass.services.async_call(
        "automation", "trigger", {"entity_id": entity_id}, blocking=True
    )
    await hass.async_block_till_done()

    assert api.call_count == 1
    await hass.services.async_call(
        "automation", "turn_off", {"entity_id": entity_id}, blocking=True
    )


async def test_automation_example(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The automation is valid and fetches when run."""
    await run_once(hass, aioclient_mock, example("triggers:"))


async def test_action_example(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The bare action works as written."""
    blocks = re.findall(r"^```yaml\n(.*?)^```$", README, re.M | re.S)
    (action,) = [b for b in blocks if b.startswith("action: transit_api.refresh")]

    await run_once(
        hass,
        aioclient_mock,
        {"alias": "Try it", "triggers": [], "actions": [yaml.safe_load(action)]},
    )


def test_setup_screen_badge_is_the_published_one() -> None:
    """The badge on the key screen is the same file as docs/images."""
    text = TRANSLATIONS["config"]["step"]["new_key"]["description"]
    (encoded,) = re.findall(r"\(data:image/svg\+xml;base64,([^)]+)\)", text)

    badge = (ROOT / "docs/images/powered-by-transit.svg").read_bytes()
    assert base64.b64decode(encoded) == badge
