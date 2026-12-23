# Design decisions (approved 2026-12-19)

The build spec is followed except where listed here.

## Changes from the spec

| Spec | Decision | Why |
|---|---|---|
| Domain `transit_app` | `transit_api` | `conallob/homeassistant-transit` already uses `transit_app`, and two repositories cannot install the same domain. |
| Active window 00:00 to 23:59 | 07:00 to 09:30 | All day at 5 minutes on weekdays is up to 6,624 calls a month, over the 1,400 budget. The new default is at most 713 (31 calls a day, both ends of the window included, over 23 weekdays). |
| Real responses committed as fixtures | Real captures in `tests/fixtures/private/` (gitignored); committed fixtures use invented values | Transit API terms limit keeping and sharing API data. |
| `strings.json` and `translations/en.json` | `translations/en.json` only | Custom integrations no longer use `strings.json`. |
| HACS only | Home Assistant Marketplace (2026.11+), HACS for older versions | HACS became part of Home Assistant. |

Added: `brand/icon.png` and `icon@2x.png`, `scripts/capture_fixtures.py`. The icon is
Transit's green app icon from their media kit (see below).

## Smaller calls

- Departure calls send `exclude_terminal_arrivals=true`, so a bus ending its
  route at the stop is not shown as one you can board.
- The `upcoming` attribute is kept out of recorder history.
- Entries sharing a key share one monthly counter. Each entry stops when that
  total reaches its own budget.
- Editing filters in options updates the entry's unique ID.
- Every attempted call counts against the month, including failed ones.
- The monthly counter resets on the 1st in UTC. Transit does not say which time
  zone it uses.
- When both a headsign and a route filter are set, a departure must match both.
- The window includes its start and end minutes. A window that crosses midnight
  belongs to the day it starts on.
- A poll also runs when the window opens, so a long interval does not delay the
  first departures of the day.
- The filter lists accept typed values, because a route that is not running
  during setup is not listed.
- Setting up a stop costs three calls (key check, stop search, filter lookup).
  Reusing a saved key skips the check.
- Reauthentication applies the new key to every stop that used the refused one.
  Changing the key in reconfigure affects only that stop.
- After failed updates, cached departures stay on show for 15 minutes or three
  poll intervals, whichever is longer. After that the sensors are unavailable.
- Both departure sensors carry the `upcoming` list, which starts with the next
  departure.
- Entities credit "Powered by Transit" in their attribution attribute. This does
  not replace the logo the API terms ask for.
- Diagnostics redact the stop's name and the entry's title and ID as well as the
  key and stop ID. Headsigns, routes and departure times remain.
- Presence check (optional, off by default): scheduled polls also need someone in
  a chosen zone. Zone state (the head count) is used unless trackers are chosen,
  then a tracker's state must match a chosen zone's name (`home` for `zone.home`).
  An unreadable zone or tracker counts as present. Arrival triggers one fetch,
  unless one ran within the last interval. Manual refresh ignores it.

## Publishing

The [Transit API terms](https://transitapp.com/reports/API_terms.pdf) ask for
notice at least 10 business days before others get the integration (section 3.1),
and written permission for public mentions of Transit (section 3.3). Nothing is
made public until both are met.

Notice was sent on 2026-12-19. Ten business days end on about 2027-01-06,
counting Canadian holidays.

Transit answered on 2026-12-21:

- Use on the free tier, with each user holding their own key, is fine.
- The logo may be shown in the README, the setup screen text and the example
  dashboard card.
- The repository and documentation may mention Transit, and the integration may
  be called "Transit".
- Nothing else is needed.

The "Powered by Transit" badge is in `docs/images/` (SVG and PNG), and the
integration icon in `brand/` is Transit's green app icon, resized from the
540 px PNG in their media kit without other changes (their guidelines ask for no
stretching, borders or shadows, and for the symbol to keep the app icon shape).
Both are Transit's artwork, used with permission, and are not covered by the MIT
license.
Making the repository public is still the owner's decision.
