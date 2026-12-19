# Transit API v4 notes

Source of truth for the parser. Checked against live responses on 2026-12-19
(downtown Winnipeg). Example values here are invented. Anything marked
**unverified** was not observed.

## Requests

- Base URL: `https://external.transitapp.com/v4/public/`
- Auth: header `apiKey`.
- Booleans are sent as the strings `true` and `false`.

| Endpoint | Parameters we send |
|---|---|
| `nearby_stops` | `lat`, `lon`, `max_distance` (metres, at most 1500) |
| `stop_departures` | `global_stop_ids`, `max_num_departures` (1 to 10), `should_update_realtime=true`, `remove_cancelled=true`, `include_stops_and_shapes=false`, `exclude_terminal_arrivals=true` |

`max_num_departures` applies to each route direction, not to the whole response.

## Responses and errors

| Case | Status | Body |
|---|---|---|
| Success | 200 | JSON object |
| Bad key | 401 | `{"message": "Invalid authentication credentials"}` |
| Unknown stop ID | **200** | `{"route_departures": []}` |
| Too many calls | 429 | **unverified** |
| Monthly quota used up | **unverified** | **unverified** |

- The docs say an invalid stop ID returns 400. It returned 200 and an empty list,
  so a wrong stop and a quiet stop look the same.
- 403 was not observed. Treat it like 401.
- The published OpenAPI document does not describe 401, 403 or 429.

### Rate limit headers

Successful calls (including the empty one) carry:

| Header | Meaning |
|---|---|
| `x-ratelimit-limit-minute`, `ratelimit-limit` | 5 |
| `x-ratelimit-remaining-minute`, `ratelimit-remaining` | calls left in this minute |
| `ratelimit-reset` | seconds until the minute window resets |

No monthly usage header appears, so the integration has to count calls itself.
The 401 carried none of these. `Retry-After` on a 429 is **unverified**; the
header names suggest the Kong gateway, which usually sends it.

## `nearby_stops`

`{"stops": [Stop, ...]}`

| Field | Type | Notes |
|---|---|---|
| `global_stop_id` | string | Prefix and number, such as `TST:1001`. Treat as opaque. The docs show `1:94380`. |
| `stop_name` | string | **Not unique.** Two stops nearby can share a name. |
| `stop_code` | string | Number printed at the stop. Use it to tell same-named stops apart. |
| `distance` | int | Metres. **The list is not sorted by distance.** |
| `stop_lat`, `stop_lon` | float | |
| `route_type` | int | GTFS route type, 3 is bus. |
| `location_type`, `wheelchair_boarding` | int | |
| `raw_stop_id`, `rt_stop_id`, `city_name` | string | `city_name` can be empty. |
| `parent_station` | object or null | |

## `stop_departures`

```
route_departures[]
  route fields
  merged_itineraries[]          one per direction
    direction_id
    closest_stop                Stop, without distance
    itineraries[]               headsign lives here
    schedule_items[]            departure times live here
```

Itineraries and schedule items are linked by `internal_itinerary_id` (string),
within the same merged itinerary. One merged itinerary can hold several
itineraries, sometimes with the same headsign.

### Route fields used

| Field | Type | Notes |
|---|---|---|
| `global_route_id` | string | |
| `route_short_name` | string | Can be a word (`BLUE`), not only a number. |
| `route_long_name` | string | **Can be empty.** |
| `route_timezone` | string | IANA name. |
| `mode_name` | string | |

Also present and unused: `alerts`, `fares`, `vehicle`, colours, display and
text-to-speech names, network fields.

### Itinerary

| Field | Type |
|---|---|
| `internal_itinerary_id` | string |
| `headsign` | string |
| `direction_headsign`, `merged_headsign`, `branch_code` | string |
| `direction_id` | int |
| `is_active`, `canonical_itinerary` | bool |

### Schedule item

| Field | Type | Notes |
|---|---|---|
| `departure_time` | int (Unix seconds) | Real-time value when available, otherwise the scheduled one. |
| `scheduled_departure_time` | int | Timetable value. |
| `is_real_time` | bool | |
| `is_cancelled` | bool | Already removed by `remove_cancelled=true`; still check. |
| `is_last` | bool | Last departure of the service day. |
| `rt_updated_at` | int | Present on real-time items; may be absent otherwise. |
| `internal_itinerary_id` | string | |
| `arrival_time`, `scheduled_arrival_time`, `rt_trip_id`, `trip_search_key`, `wheelchair_accessible` | | Unused. |

Items are sorted by time within a merged itinerary. Across routes the parser has
to combine and sort them.

### Delay

`delay_minutes` = (`departure_time` - `scheduled_departure_time`) / 60, only when
`is_real_time` is true and both are present. It can be negative (early). When
`is_real_time` is false the two times are equal, which does not mean "on time".
