"""Committed fixtures must keep the shape of real responses.

The real captures hold API data and stay out of git, so the comparison only runs
on a machine that has them.
"""

import json
from pathlib import Path
from typing import Any

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
PRIVATE = FIXTURES / "private"
# These arrays are empty in the invented data, so their contents are not compared.
IGNORED = {"alerts", "fares", "elements"}


def shape(value: Any, path: str = "") -> set[tuple[str, str]]:
    """Return the set of (field path, type) pairs found in a JSON value."""
    if isinstance(value, dict):
        return set().union(
            *(
                shape(child, f"{path}.{key}")
                for key, child in value.items()
                if key not in IGNORED
            )
        )
    if isinstance(value, list):
        return set().union(*(shape(child, f"{path}[]") for child in value))
    kind = "number" if type(value) in (int, float) else type(value).__name__
    return {(path, kind)}


@pytest.mark.parametrize("name", ["nearby_stops", "stop_departures", "error_auth"])
def test_fixture_matches_real_shape(name: str) -> None:
    """Every invented field exists in the real response with the same type."""
    capture = PRIVATE / f"{name}.json"
    if not capture.exists():
        pytest.skip("no private capture on this machine")
    real = shape(json.loads(capture.read_text())["body"])
    invented = shape(json.loads((FIXTURES / f"{name}.json").read_text()))

    assert invented - real == set()
    assert {path for path, _ in real} - {path for path, _ in invented} == set()
