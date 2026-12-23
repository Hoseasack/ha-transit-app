# Changelog

## 0.1.0 - Initial Release - December 23, 2026

- Setup from the interface: API key, location, stop, and optional route and
  headsign filters. Reauthentication and reconfiguration.
- Next departure, Following departure, Real-time data and Monthly API calls
  entities for each stop.
- Polling limited to an active window, with a shared 5-a-minute limit and a
  monthly call budget.
- Optional presence check: poll only while someone is in a chosen zone, or a
  chosen person or tracker is.
- The `transit_api.refresh` action.
- Diagnostics with the key and stop removed.
