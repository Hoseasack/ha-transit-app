"""Capture one live Transit API response per run into tests/fixtures/private/.

Every run costs one call against the key's quota (except bad-key). The key is read
from TRANSIT_API_KEY or .env and is never printed or saved. The captures hold real
API data and stay out of git.
"""

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tests" / "fixtures" / "private"
BASE = "https://external.transitapp.com/v4/public/"
KEPT_HEADERS = ("content-type", "retry-after", "x-ratelimit", "ratelimit")


def read_key() -> str:
    """Return the API key from the environment or .env."""
    if key := os.environ.get("TRANSIT_API_KEY"):
        return key.strip()
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "TRANSIT_API_KEY":
                return value.strip().strip("\"'")
    sys.exit("TRANSIT_API_KEY is not set and .env has no key")


def departures(stop_id: str) -> tuple[str, dict[str, str]]:
    """Return the path and query for a departures call."""
    return "stop_departures", {
        "global_stop_ids": stop_id,
        "max_num_departures": "10",
        "should_update_realtime": "true",
        "remove_cancelled": "true",
        "include_stops_and_shapes": "false",
        "exclude_terminal_arrivals": "true",
    }


def build(args: list[str]) -> tuple[str, str, dict[str, str], str | None]:
    """Return fixture name, path, query and the key to send."""
    match args:
        case ["nearby", lat, lon]:
            query = {"lat": lat, "lon": lon, "max_distance": "300"}
            return "nearby_stops", "nearby_stops", query, read_key()
        case ["departures", stop_id]:
            return ("stop_departures", *departures(stop_id), read_key())
        case ["bad-stop"]:
            return ("error_bad_stop", *departures("0:0"), read_key())
        case ["bad-key", stop_id]:
            return ("error_auth", *departures(stop_id), "not-a-real-key")
        case _:
            sys.exit("usage: nearby LAT LON | departures ID | bad-stop | bad-key ID")


def main() -> None:
    """Make the call and save status, selected headers and body."""
    name, path, query, key = build(sys.argv[1:])
    url = f"{BASE}{path}?{urllib.parse.urlencode(query)}"
    request = urllib.request.Request(url, headers={"apiKey": key})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            status, headers, raw = response.status, response.headers, response.read()
    except urllib.error.HTTPError as err:
        status, headers, raw = err.code, err.headers, err.read()
    text = raw.decode("utf-8", "replace")
    if key and key in text:
        text = text.replace(key, "REDACTED")
    try:
        body = json.loads(text)
    except json.JSONDecodeError:
        body = text
    kept = {
        header.lower(): value
        for header, value in headers.items()
        if header.lower().startswith(KEPT_HEADERS)
    }
    OUT.mkdir(parents=True, exist_ok=True)
    target = OUT / f"{name}.json"
    target.write_text(
        json.dumps({"status": status, "headers": kept, "body": body}, indent=2)
    )
    print(f"{name}: HTTP {status}, {len(raw)} bytes -> {target.relative_to(ROOT)}")
    print(f"headers: {kept}")


if __name__ == "__main__":
    main()
