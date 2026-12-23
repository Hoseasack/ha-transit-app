# Testing on a real Home Assistant

The automated tests run against Home Assistant 2026.10.4 with invented data.
This checks what they cannot: the screens, real departures, and whether it works
on the version you run.

**Calls:** expect about 20 to 40 from your key. The integration's own counter
starts at zero and does not know about calls made before.

**When:** live polling only happens on weekdays from 07:00 to 09:30. You can do
everything else at any time, using the refresh action for departures.

## Before you start

1. Note your version under **Settings > About**. It must be 2026.10 or newer.
2. Make a backup under **Settings > System > Backups**.

## Install

To test code that is not released yet, copy the folder by hand.

1. On your Mac, from the project folder, make a zip:

   ```bash
   git archive --format=zip -o ~/Downloads/transit_api.zip HEAD:custom_components transit_api
   ```

2. Open your Home Assistant configuration folder, the one holding
   `configuration.yaml`.
   - **Home Assistant OS:** install the **Samba share** app
     (**Settings > Apps > Install app**), set a username and password, and start
     it. In Finder press Cmd+K, connect to `smb://homeassistant.local` (or its IP
     address) and open `config`.
   - **Container:** open the folder you mounted as `/config`.
3. Create a `custom_components` folder there if there is none, and unzip into it.
   You should end up with `config/custom_components/transit_api/manifest.json`.
4. Restart Home Assistant (**Settings > System**, power button).

## Checklist

### Set up

To paste your key without showing it, run this on your Mac, then paste into the
key field:

```bash
sed -n 's/^TRANSIT_API_KEY=//p' .env | tr -d '\n' | pbcopy
```

- [ ] **Settings > Devices & services > Add integration** lists **Transit** with
      its bus icon.
- [ ] The key screen has a working link and a note about accuracy.
- [ ] A made-up key is refused with "Transit refused this API key."
- [ ] Your real key is accepted and your home location is filled in.
- [ ] The stop list shows names, numbers and distances, and includes your stop.
- [ ] The filter screen lists routes and headsigns you recognise.
- [ ] You get one device with **Next departure**, **Following departure** and
      **Real-time data**.

Clear the clipboard afterwards:

```bash
pbcopy < /dev/null
```

### Departures

Outside the active window the sensors show **Unknown** at first. That is
expected. To fetch, go to **Settings > Tools > Actions**, choose **Transit:
Refresh departures**, target your stop's device, and select **Perform action**.

- [ ] The times match the Transit app or your agency to within a few minutes.
- [ ] Route, headsign and scheduled time are right in the sensor's attributes.
- [ ] A live departure has **Real-time data** on and a believable delay.
- [ ] A few minutes after a departure leaves, **Next departure** has moved on.

### Quota

Open the device, enable **Monthly API calls** and wait half a minute for it to
appear.

- [ ] Outside the window, with no refresh, the count does not move for 15 minutes.
- [ ] On a weekday inside the window, it rises by one every 5 minutes.
- [ ] In **Configure**, turn **Polling enabled** off. The count stops rising.
      Turn it on again.
- [ ] Run the refresh action six times quickly. It ends with "No call can be made
      yet. Try again in ... seconds." Wait a minute before going on.
- [ ] Set **Monthly call budget** to 1. A repair appears under
      **Settings > System > Repairs**, and refresh says the budget is used up.
      Set it back to 1400. The repair goes away.

### More entries and changes

- [ ] Add the integration again. It offers **Use a saved key**.
- [ ] The same stop with the same filters is refused as already set up.
- [ ] The same stop with one route selected is accepted.
- [ ] On an entry's menu, **Reconfigure > Change the API key** with a made-up key
      is refused, and the old key keeps working.
- [ ] **Reconfigure > Change the stop** renames the device and shows the new
      stop's departures.
- [ ] After a restart, both entries return and the call count is kept.

### Display and cleanup

- [ ] The dashboard card from the [README](../README.md#dashboard-card) shows a
      table. Use your own entity name in it.
- [ ] The automation from the README runs when you choose **Run**.
- [ ] **Download diagnostics** from an entry. Search the file for your stop's name
      and the first characters of your key. Neither should be there.
- [ ] **Settings > System > Logs** has no Transit errors, and no key.
- [ ] Delete the second entry. Its device goes and the first still works.

A refused key that was once good ("reauthentication") is not on this list: you
cannot cause it without cancelling your key. Automated tests cover it.

## If something fails

Send the Home Assistant version, the line you were on, what you saw, and the
matching log lines. Do not send your key, and read a diagnostics file before you
share it.

## Before a release

1. Done: Transit was given notice on 2026-12-19 and answered on 2026-12-21. See
   [design.md](design.md#publishing). Do not publish before the notice period
   ends unless Transit says you may.
2. Done: the "Powered by Transit" badge is in `docs/images/` and the README.
3. Add a screenshot of your dashboard card to the README (the spot is marked in
   it). Use your own stop, and check it shows nothing you do not want public.
4. Make the repository public. HACS needs at least one topic, such as
   `home-assistant`.
5. Check that HACS validation and hassfest both pass.
6. Follow [releasing.md](releasing.md). It ends with you publishing the draft.
