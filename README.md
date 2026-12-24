# Transit for Home Assistant

See the next departures from your stop in Home Assistant, using real-time data
where Transit has it and the timetable where it does not. Data comes from the
[Transit](https://transitapp.com/) API, with your own key.

![Powered by Transit](docs/images/powered-by-transit.svg)

<!-- SCREENSHOT: save a screenshot of the dashboard card as
docs/images/dashboard-card.png and replace this comment with:
![Next departures on a Home Assistant dashboard](docs/images/dashboard-card.png)
-->

<!-- ha-marketplace:exclude-start -->
[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=Hoseasack&repository=ha-transit-app&category=integration)
<!-- ha-marketplace:exclude-end -->


## Watch your quota

A free Transit API key allows **1,500 calls a month and 5 a minute**. Every
update of one stop is one call, so polling all day would use the month up in
about a week. The integration therefore only polls on weekday mornings until you
tell it otherwise, and stops at a monthly budget of 1,400 calls.

Calls for **one stop** in a 31-day month:

| Schedule | Every | Calls a day | Calls a month | Within 1,400? |
| --- | --- | --- | --- | --- |
| Weekdays, 07:00 to 09:30 (default) | 5 min | 31 | 713 | Yes |
| Weekdays, 07:00 to 09:30 | 10 min | 16 | 368 | Yes |
| Weekdays, 07:00 to 09:30 | 2 min | 76 | 1,748 | No |
| Weekdays, 07:00 to 09:30 | 1 min | 151 | 3,473 | No |
| Every day, 07:00 to 09:30 | 5 min | 31 | 961 | Yes |
| Weekdays, 06:00 to 22:00 | 20 min | 49 | 1,127 | Yes |
| Weekdays, 00:00 to 23:59 | 5 min | 288 | 6,624 | No |
| Every day, 00:00 to 23:59 | 30 min | 48 | 1,488 | No |

"Weekdays" counts 23 days and "every day" 31, the most a month can hold.

Also count:

- **More stops.** Two stops on one key use twice as much.
- **Setting up a stop:** up to four calls, or three if you reuse a saved key.
- **Restarts and saved changes** inside the active window: one call per stop.
- **The refresh action:** one call per stop, every time.

All stops on one key share the count and the 5-a-minute limit. Calls you make
with the same key outside Home Assistant are not counted here.

## Get an API key

Request a key on [Transit's API page](https://transitapp.com/partners/apis).
**Use your own key.** Do not share one, and do not put it in files you publish.

## Install

You need Home Assistant 2026.10 or newer.

**Home Assistant 2026.11 or newer (Marketplace)**

1. Go to **Settings > Marketplace** and choose **Add from link**.
2. Paste `https://github.com/Hoseasack/ha-transit-app`. Sign in to GitHub if asked.
3. Download **Transit**, then restart Home Assistant.

**Home Assistant 2026.10 (HACS)**

1. In HACS, open the menu and choose **Custom repositories**.
2. Add `https://github.com/Hoseasack/ha-transit-app` with the type **Integration**.
3. Download **Transit**, then restart Home Assistant.

**Manual**

Copy `custom_components/transit_api` from this repository into the
`custom_components` folder of your configuration, then restart Home Assistant.

## Set up a stop

Go to **Settings > Devices & services > Add integration** and pick **Transit**.

1. **API key.** It is checked with one call. If you already added a stop, you can
   reuse its key.
2. **Location.** Your home is filled in. The search radius starts at 300 m and can
   be up to 1,500 m.
3. **Stop.** Pick from the list. Stops often share a name, so check the stop
   number and distance.
4. **Filters (optional).** Choose routes, headsigns (where the bus says it is
   going), or both. With both, a departure has to match both. A route that is not
   running while you set up is not listed, but you can type it.

Each entry is one stop with its filters. Add more entries for more stops, or the
same stop with different filters.

To change the stop or the key later, open the entry's menu and choose
**Reconfigure**.

## Options

Open the integration and choose **Configure** on the entry.

| Option | Default | What it does |
| --- | --- | --- |
| Polling enabled | On | When off, departures update only with the refresh action. |
| Poll interval | 5 minutes | How often to call inside the active window. At least 1 minute. |
| Active days | Monday to Friday | Days on which to poll. |
| Active window start | 07:00 | Polling starts, in your Home Assistant time zone. |
| Active window end | 09:30 | Polling stops. An end earlier than the start crosses midnight. |
| Monthly call budget | 1400 | When reached, polling pauses until next month and a repair notice appears. |
| Departures to request | 10 | How many departures to keep, from 1 to 10. |
| Only poll when someone is in | Empty (off) | Zones such as Home. Polls only while at least one has someone in it. |
| Only these people or trackers | Empty (everyone) | Count only these people or device trackers when checking the zones. |
| Headsigns | From setup | Show only these. Empty means all. |
| Routes | From setup | Show only these. Empty means all. |

### Skip calls when nobody is home

Choose one or more zones under **Only poll when someone is in** and the
integration makes no scheduled calls while they are empty. This saves calls on
holidays and when you are visiting someone. It is off until you choose a zone.

- **Zones only.** A zone counts as occupied when its state, the number of people
  in it, is above zero. This is what the `zone.home` entity shows.
- **Zones and trackers.** Add people or device trackers under **Only these people
  or trackers** to count only them. One of them has to be in one of the chosen
  zones. Use this if guests or a router-tracked device could make the zone look
  occupied.
- **The active days and window still apply.** A poll needs both the window and
  someone in a zone.
- **Arriving.** When someone arrives and the window is open, the integration
  fetches at once instead of waiting for the next interval. If it fetched less
  than one interval ago, it waits for the schedule, so a phone that flips in and
  out of the zone does not spend calls.
- **If a zone or tracker cannot be read** (unavailable, or deleted), and nobody
  else is confirmed in a zone, it polls anyway. A missed bus costs more than one
  extra call.
- **Not affected:** the refresh action, and setting up or reconfiguring a stop.
  Starting Home Assistant with nobody home makes no call, so sensors show
  `unknown` until the first poll.

## Entities

Each stop is one device.

| Entity | Type | State |
| --- | --- | --- |
| Next departure | Timestamp sensor | When the next bus or train leaves. |
| Following departure | Timestamp sensor | When the one after it leaves. |
| Real-time data | Binary sensor | On if the next departure uses real-time data. |
| Monthly API calls | Diagnostic sensor, disabled by default | Calls made with this key this month. |

Departed services drop off within about a minute, without a call. A sensor is
`unknown` when nothing is left to show.

Attributes of **Next departure** and **Following departure**:

| Attribute | Meaning |
| --- | --- |
| `headsign` | Destination or direction. |
| `route_short_name` | Route number or short name. |
| `route_long_name` | Route name, if Transit provides one. |
| `is_real_time` | Whether this time is tracked live. |
| `scheduled_time` | Timetable time, if provided. |
| `delay_minutes` | Minutes late, negative when early. Only for live times. |
| `stop_name` | The stop. |
| `upcoming` | The next five departures, each with `departure_time` and the fields above except `stop_name`. Not kept in history. |

## Refresh action

`transit_api.refresh` fetches now, even outside the active window or with polling
off. Target a Transit device or entity. It still respects the 5-a-minute limit
and your monthly budget, and tells you if it cannot run.

```yaml
action: transit_api.refresh
target:
  entity_id: sensor.first_main_next_departure
```

Entity names come from your stop, so replace `first_main` in these examples.

## Dashboard card

Add a **Manual** card:

```yaml
type: markdown
title: Next departures
content: |
  {% set upcoming = state_attr('sensor.first_main_next_departure', 'upcoming') %}
  {% if upcoming %}
  | Route | To | Leaves | |
  | --- | --- | --- | --- |
  {%- for d in upcoming %}
  | {{ d.route_short_name }} | {{ d.headsign }} | {{ d.departure_time | as_timestamp | timestamp_custom('%H:%M') }} | {{ 'live' if d.is_real_time else 'timetable' }} |
  {%- endfor %}
  {% else %}
  No departures to show.
  {% endif %}

  <img src="https://raw.githubusercontent.com/Hoseasack/ha-transit-app/main/docs/images/powered-by-transit.png" width="112" alt="Powered by Transit">

  Times may be inaccurate.
```

## Automation: refresh before leaving home

Fetch once before your window opens. This costs about 23 calls a month.

```yaml
alias: Refresh departures before leaving home
triggers:
  - trigger: time
    at: "06:45:00"
conditions:
  - condition: time
    weekday:
      - mon
      - tue
      - wed
      - thu
      - fri
actions:
  - action: transit_api.refresh
    target:
      entity_id: sensor.first_main_next_departure
```

## Troubleshooting

**Home Assistant asks for a new API key.** Transit refused the saved one. Enter a
working key; every stop that used the old one is updated. Scheduled updates stop
until you do.

**A repair notice says the call budget is used up.** Polling resumes on the 1st
(at 00:00 UTC). To resume sooner, raise the budget, staying within your key's
limit.

**"No call can be made yet" or "too many calls".** Wait and try again. After
Transit reports too many calls, the integration waits as long as Transit asks, or
1, 5, then 15 minutes.

**No departures, or `unknown`.** Check the active days and window, whether
polling is enabled, whether a presence zone is set and empty, and your route and
headsign filters. There may also be nothing scheduled soon. Departures that end at your stop are not shown. Try the
refresh action.

**Sensors are `unavailable`.** Updates have been failing for a while. The last
times stay on show for 15 minutes, or three poll intervals if longer. Check your
connection and the Home Assistant log.

**Times look wrong.** Check the time zone under **Settings > System > General**;
the active window uses it. When `is_real_time` is off, the time is from the
timetable, not from the vehicle.

For a bug report, open the entry's menu and choose **Download diagnostics**. It
leaves out your key, the stop's name and its ID, but includes routes, headsigns
and times. Read it before you share it.

## Attribution and terms

**Powered by Transit.** Departure data comes from the Transit API and is subject
to the [Transit API terms](https://transitapp.com/reports/API_terms.pdf), which
apply to you as the key holder.

Times may be inaccurate, late or missing. Do not rely on them where it matters;
check with your transit agency.

This project is not made, endorsed or supported by Transit. The MIT license
covers the code, not the data.

**Logo and brand.** The Transit name, the app icon and the "Powered by Transit"
badge are Transit's. Transit gave permission to use them in this project (confirmed
2026-12-21). That permission is for this integration only. The MIT license does
not cover them, and it does not let you use them in other projects. If you fork
this repository, ask Transit first.

## Development

You need Python 3.14.

```bash
python3.14 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
.venv/bin/pytest
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

Tests use invented data in `tests/fixtures/` and never call the live API.
`scripts/capture_fixtures.py` records real responses to check field names; they
go to `tests/fixtures/private/`, which Git ignores. Do not commit them.

To publish a release, see [docs/releasing.md](docs/releasing.md).
