# Operations guide

## Install

Full step-by-step instructions for macOS, Windows and Linux are in **[INSTALL.md](INSTALL.md)**.
In short: install Git and uv, then `git clone`, `uv sync`, and
`uv run helios-gs config/sim.yaml` to verify. On Linux, also join the `dialout` group and
disable ModemManager.

## Finding ports and cameras

```bash
uv run helios-gs --list-ports        # device, description, VID:PID
```

Plug devices in **one at a time** and note which port appears. In the config you can use the
exact path or a **cross-platform pattern**: `port: hwgrep://TeleBT` opens the first port whose
description or hardware ID matches. With two identical devices (two TeleBTs), use exact paths or
match on the serial number in the hwid.

Or do it from the station: the **Devices** panel (View menu) lists every serial input next to a
menu of the ports plugged in, each described by product, manufacturer, serial number, VID:PID and
USB socket (hover for everything the OS reports). Pick one and that input switches over at once.
**(none)** at the top of the menu unassigns the input: it closes the port, frees the device for
another input, and waits until you pick one (`port: none` does the same in the config). Each
device is read by one input only. A `hwgrep://` pattern skips devices another input holds or
names, so a loose pattern such as `hwgrep://CP210` won't take the tracker's port.

- **Save as…** keeps the whole assignment as a preset. Presets match devices by serial number,
  and for a device with two ports (the dual-serial Teensy) by which of its ports it was. So a preset
  still finds the right radio after a replug, a reboot or a new COM number. **Apply at startup**
  applies the chosen preset every time the station starts.
- **Write to config** puts the chosen ports into the YAML file the station was started from.
  Comments are kept.

Changes made here last until the station restarts, unless you save a preset or write them to
the config.

Cameras are numbered from 0 in the order the OS lists them. To check which index is which,
temporarily set a camera plugin's `device:` to 0, 1, 2… and look at the Video tab.
High-resolution UVC cameras usually need `fourcc: MJPG` to reach 30 fps.

## OBS and YouTube setup (one-time)

1. OBS → *Tools → WebSocket Server Settings*: enable it. Note the port (4455) and password, and
   put them in the `obs` plugin config.
2. *Settings → Stream*: choose YouTube and connect your account, **or** set `stream_key:` in the
   config (custom RTMP to `rtmp://a.rtmp.youtube.com/live2`). Don't commit keys to git.
3. Start the station, open the **Stream** tab and click **Setup scene**. This creates a "Helios"
   scene with one full-canvas browser source showing the broadcast page, which contains the
   cameras and all the graphics. It's safe to click again: it updates the source instead of
   duplicating it. Set the OBS canvas to 1920×1080.
4. **Don't** add the cameras directly in OBS: the ground station already holds them open for
   recording. Each one is also available as `http://127.0.0.1:8765/video/<camera>.mjpg`.
5. **Start stream** / **Start record** buttons are in the Stream tab (or use OBS itself).
6. During the flight, cut cameras and change the look from the Stream tab's **Broadcast
   director**, or leave **AUTO** on.

Preview the broadcast in a browser at <http://127.0.0.1:8765/>. Themes, layouts, the
auto-director, lower thirds and branding are covered in **[LIVESTREAM.md](LIVESTREAM.md)**.

## Offline maps

The Map panel and the broadcast mini-map use map files stored on disk, so they work at the
launch site with no internet. The repo's `maps/` folder holds
`far-usgs_imagery.mbtiles`: USGS aerial imagery (public domain) around Friends of Amateur
Rocketry, about 105 MB (the `far` preset):

| Zoom | Radius around the pad | Detail |
|---|---|---|
| 5–9 | 250 km | Region: Mojave, Edwards, Ridgecrest |
| 10–12 | 80 km | Whole recovery area, including worst-case drift from 80,000 ft |
| 13 / 14 / 15 | 60 / 40 / 25 km | About 20 / 10 / 5 m per pixel (dirt roads visible from 14) |
| 16 | 10 km | About 2 m per pixel around the pad and likely landing zones |

Past the most detailed zoom, the map keeps zooming by enlarging the tiles. `far-small` is a
quicker download; `far-xl` adds zoom 17 within 3 km.

Download more, at home, with `helios-maps`:

```bash
uv run helios-maps providers                       # what's available
uv run helios-maps plan --preset far               # how many tiles / MB, without downloading
uv run helios-maps fetch --preset far --provider usgs_imagery_topo   # roads + names, for recovery
uv run helios-maps fetch --preset far-xl           # bigger area
uv run helios-maps fetch --center 35.35,-117.81 --radius-km 2 --out maps/custom.mbtiles
uv run helios-maps info maps/far-usgs_imagery.mbtiles
```

Fetching is resumable (run it again after an interruption) and rate-limited to be polite to the
server. Any `*.mbtiles` file in `ui_settings.maps_dir` (default `maps/`) appears in the Map
panel's **Map** menu.

The site coordinates (pad 35.35333, −117.80717) come from public FAR descriptions. Check them,
and the ground-station location in your config, on site with a GPS.

## Arranging and customising the window

**Panels.** Every panel (Telemetry, Trackers, Radios, Video, Stream, Health / Preflight,
Debug, Map, Attitude, Gauges, Timeline) is a dock, so you can have as many on screen at once as you like:

- **Rearrange:** drag a panel by its title bar or tab. Drop it on an edge of another panel to
  split the space, or on the middle of a panel to stack them as tabs.
- **Pop out:** double-click the title bar, or click the float button at its top right. The panel
  becomes its own window, so you can move it to a second monitor. Double-click again to dock it.
- **Close / reopen:** use the × button to close a panel. Reopen it from **View**, or with
  **Ctrl+1 … Ctrl+9** (⌘ on macOS) for the first nine. A closed panel keeps processing data in the background.

**Panel options.** Right-click a panel's title bar (or **View → Panel options**) to change it.
Every panel has options, for example:

| Panel | Options (YAML key) |
|---|---|
| Telemetry | show table (`show_table`) / graphs (`show_plots`), default "show last" (`window_s`), `line_width`, smooth lines (`antialias`), `legend`, `grid`, `table_font_pt`, auto-expand (`expand_new`) |
| Trackers | hide trackers (`hidden`), `columns` (0 = as many as fit side by side), readout size (`angle_pt`), show the pointing drawing (`show_graphic`) / buttons (`show_controls`) / rocket row (`show_aim`) / details (`show_details`) |
| Radios | `hidden`, `columns`, `show_buttons`, reply lines (`message_lines`), quality colours (`good_pct`, `warn_pct`) |
| Video | `hidden` cameras, `columns`, display `fps`, `keep_aspect`, `smooth` scaling, `show_titles`, tile size (`min_width`) |
| Stream | `status_pt`, `show_buttons`, broadcast director (`show_director`), element toggles (`show_elements`), `show_urls`, embedded live `preview` |
| Map | map file (`layer`), `follow` (both/sustainer/booster/off), `dim`, range `rings` and `ring_steps`, `trails` and `trail_s`, tracker beams (`trackers`), `landing` estimates, `labels`, `event_markers`, `icon_px`, `fps`, `clear_on_recycle` |
| Attitude | `hidden` stages, `navball`, 3D view (`view3d`), `layout` (side by side/stacked), 3D `camera` (world/chase), `navball_px`, `readouts`, `fps` |
| Gauges | `columns` (0 = fit), `hidden` stages, `peaks`, `min_px`, `fps`; **Edit gauges…** chooses the gauges |
| Timeline | time axis `window` (full/follow), `follow_s`, planned events (`plan`), event `table`, `clock_pt` |
| Health | `refresh_s`, `sort` (vehicle/name/type/state), only problems (`hide_ok`), `hidden_columns`, `banner_pt`, `show_banner`, `show_bus` |
| Debug | lines kept (`max_lines`), `max_lines_per_tick`, `timestamps`, `wrap`, `font_pt`, command bar (`show_send`) |

**Restore Defaults** in the dialog goes back to the defaults. These are the built-in defaults,
plus any overrides in your config (see below). **View → Larger / Smaller text** (Ctrl+= /
Ctrl+-, Ctrl+0 to reset) scales the whole window.

**Graphs** (Telemetry panel toolbar):

- **Reset plots** clears the plotted history and restarts the time axis at 0. Use it just before
  launch after a long wait on the pad. Recordings are not affected.
- **Show last** shows only the most recent 10 s … 30 min of data. **all** shows everything.
- **Graphs** lets you choose what each graph shows. You can put any numeric field from any
  source on any graph, and add, rename or remove graphs. You can also right-click a field in the
  value table → **Plot … on**. A newly added field is plotted from the moment you add it.
- History per field is capped by `ui_settings.plot_points`: 100 000 points is about 17 min at
  100 Hz.
- Graphs never freeze the window: if drawing gets slow (long history, many fields), they
  automatically draw less detail and redraw less often, then recover when they can. Lines
  thicker than 1 px and *smooth lines* are 10–100× slower to draw, so leave them off unless you
  need them.

**Setups.** The **Setups** menu saves and loads complete setups: the arrangement (including
popped-out windows), every panel's options, the graphs and the text size.

- *Built-in layouts* only change the arrangement:
  - **Dashboard** (the default)
  - **Flight**: big map, navballs and 3D, gauges, timeline
  - **Mission control**: everything at a glance on one large screen
  - **Preflight** (health, radios, trackers, debug)
  - **Tabs**
- **Save current setup as…** (Ctrl+Shift+S) adds it under *My setups*, stored on this computer.
  Click a setup's name to switch to it.
- **Export current setup to file…** / **Import setup from file…** move setups between computers.
  Any setup file you put in `config/setups/` (the `setups_dir` setting) appears under *Shared*
  for everyone who uses the repo.
- **Reset everything to defaults** returns all options and the arrangement to the defaults.
- Your current arrangement is also saved automatically on exit and restored on the next start.

**Defaults in the config.** Set any panel option under `ui_settings.panels`, keyed by the
panel's title (or class name) and using the YAML keys from the table above. Options you change
in the UI, or load from a setup, take precedence over these.

```yaml
ui_settings:
  panels:
    Video: {columns: 3, fps: 10}
    Health / Preflight: {hide_ok: true, sort: state}
    Debug: {timestamps: false, max_lines: 20000}
    Telemetry: {window_s: 120, legend: false}
    Trackers: {angle_pt: 32}
  default_setup: Launch day   # used on a fresh computer (no saved layout yet)
  setups_dir: config/setups
```

An unknown key or a bad value is logged and ignored, so a typo never stops the station.

## Flight displays

![The Flight layout during the simulated flight](images/station_flight.jpg)

**Header bar** (top of the window): mission name and logo, the mission clock, one chip per stage
(flight phase, altitude, speed; **STALE** if the altitude is old), the GO / NO-GO pill, the
blinking **REC** time, and UTC and local time. Click the clock to show the Timeline, the GO pill
for Health, or a stage chip for Attitude.

**Map**: both stages on one offline map with trails, range rings around the pad, the
ground-station position, tracker pointing beams, landing estimates with an uncertainty circle,
and markers where apogee, main and landing happened. **Follow** keeps both stages (or one) in
view, **Fit all** shows everything, **Pad** returns to the pad. Scroll to zoom and drag to pan.

**Attitude**: a navball per stage (pitch, heading and roll as seen from the vehicle) and a 3D
view of the airframe (drag to orbit the camera; the arrow is the velocity vector). A stage
whose radio only reports tilt (for example TeleMega orientation) is marked **TILT ONLY**: its
navball shows the tilt from vertical, and heading and roll read "—".

**Gauges**: arc gauges with peak markers and warning/danger bands. **Edit gauges…** adds,
removes and edits them. Any field of the fused vehicle state (`alt_agl`, `alt_msl`, `speed`,
`vvel`, `hvel`, `accel`, `mach`, `q_pa`, `range_m`, `downrange_m`, `attitude.tilt_deg`, …) or of a
raw telemetry source can be a gauge. Ranges are stored in SI, so switching units never breaks a
gauge. Gauges can also be set in the config:

```yaml
ui_settings:
  panels:
    Gauges:
      gauges:
        - {vehicle: sustainer, field: alt_agl, label: Altitude, kind: alt, lo: 0, hi: 27500}
        - {vehicle: booster, field: accel, label: Accel, kind: accel_g, lo: -50, hi: 150,
           warn: 120, danger: 140}
```

`kind` sets the unit conversion: `alt`, `speed`, `vspeed`, `dist`, `accel_g`, `mach`, `q_kpa`,
`deg` or `raw`. Gauges pick their own number of columns to be as large as the panel allows
(option `columns: 0`; set a number to force it).

**Timeline and mission clock**: the big T− / T+ clock, **NEXT** (the next planned event and how
long until it), and a lane per stage with the planned events (hollow) and what actually happened
(filled), plus a table of planned vs actual times. The time axis is logarithmic by default, so
the crowded first seconds (liftoff, burnout, separation, ignition) get room; events that still
land on top of each other are grouped ("+2") and labelled by importance, with leader lines.
Option `scale: linear` gives an even axis.

- **T-0 is automatic**: the first detected liftoff sets it, unless someone set it by hand first
  (`flight_state` option `t0_mode: manual` disables the automatic one).
- **Countdown** starts a T− count of the chosen length. **Hold** / **Resume** pause it.
  **T-0 now** marks liftoff by hand. **Recycle** clears events and T-0 after a scrub.
- The planned events come from the `flight_state` plugin's `plan`, for example copied from your
  OpenRocket simulation:

```yaml
- name: flight
  type: flight_state
  plan:
    - {event: liftoff, t: 0}
    - {event: separation, t: 4.5}
    - {event: ignition, t: 6.5, vehicle: sustainer}
    - {event: apogee, t: 71.6, vehicle: sustainer}
```

Events are detected from the flight computers' reported phases when available, and otherwise
from the kinematics. The thresholds (`liftoff_accel_mps2`, `apogee_drop_m`, `main_rate_mps`, …)
are `flight_state` options.

**Sky** (Sky View): the sky as seen from the station, as a polar plot: straight up in the
middle, the horizon at the rim, north up. Each stage is a dot with its track across the sky;
each tracker is a crosshair where it points, with a dashed line to where auto-aim wants it, so a
lagging or lost tracker is obvious. The sun is drawn with a keep-out ring (option `keepout`,
default 15°): a red warning appears when a tracker points near the sun (don't cook a camera or
a feed) or a stage is about to vanish into the glare (warn the spotters). Option `east_left`
flips to star-chart orientation, as if lying on your back looking up.

**Recovery**: one card per stage with an arrow, distance and bearing from you (the ground
station's own GPS if a radio reports one, else `station.location`), the coordinates, and how old
the last GPS fix is. While a stage descends it also shows the predicted landing spot from the
current drift; when the link drops before touchdown (common behind terrain), that prediction
becomes the target and the card says **SIGNAL LOST · PREDICTED LANDING**. **Copy** puts the
coordinates on the clipboard to paste into a chat. Option `coords` picks the format: decimal
(`35.34712, -117.80921`), degrees + decimal minutes (`N35° 20.827' W117° 48.553'`, what most
handheld GPS units want) or DMS. **Save GPX + KML** writes `recovery.gpx` and `recovery.kml` to
the session folder (Google Earth, Gaia, OnX, a handheld GPS). They are also written
automatically when a stage lands or loses signal.

**System watch** (with a `system` plugin, shown as a row in Health): free disk space where the
session records, the current write rate and so the recording time left ("disk 182 GB free
(~3 h 10 min at 410 Mb/s)"), and the laptop battery. Low disk (< 20 GB or < 1 h left) or a
battery under 40% on battery power turns the row WAITING, and the header shows NO-GO; under
5 GB / 15 min / 15% it is an ERROR. Each new problem is also published as an alert, which the
announcer speaks ("Warning. Disk almost full…"). Unplugging the charger is announced but is not
a NO-GO. Thresholds: `disk_warn_gb`, `disk_crit_gb`, `record_warn_min`, `record_crit_min`,
`battery_warn_pct`, `battery_crit_pct`, `warn_on_battery`.

**Go/No-Go**: the launch poll (with a `gonogo` plugin). **Start poll** calls each station in
turn (Range safety, Booster avionics, Sustainer avionics, Tracking, Recovery, Stream by
default); click the answer each station gives: **GO**, **NO-GO** or **HOLD**. With an announcer
the calls are spoken ("Tracking?" … "All stations go. We are go for launch."), and the stream
shows the poll board as it fills in (element `poll`). Any NO-GO or HOLD stops the poll. A ⚠ by a
station means a plugin it `requires` isn't healthy (hover to see which); the operator's answer
still decides. Configure the stations in the config:

```yaml
- name: gonogo
  type: gonogo
  vehicle: ground
  stations:
    - {name: range, label: Range safety}
    - {name: tracking, label: Tracking, requires: [tracker_sustainer, tracker_booster]}
```

**Themes and units.** **View → Theme** switches between **dark**, **light** and **sunlight**
(high contrast, for a laptop outdoors in the desert). **View → Units** switches imperial and
metric for the whole window. Both are remembered. Config defaults are `ui_settings.theme` and
`ui_settings.units`. The livestream has its own units setting (see LIVESTREAM.md).
Recordings are always SI.

![Header in the dark, light and sunlight themes](images/header_themes.jpg)

**Branding.** `station.mission_name`, `station.logo`, `ui_settings.sustainer_color` and
`ui_settings.booster_color` apply to the window and the livestream alike.

## Launch-day checklist

**Before leaving**
- [ ] `git pull && uv sync && uv run pytest -m "not stress"` all pass
- [ ] Config filled in (no `TODO`/`COM_TBD` left for devices you're bringing)
- [ ] Laptop power settings: no sleep, no screen lock, no OS updates
- [ ] Enough free disk space: about 4 GB/hour per 720p camera (mp4v)

**At the site**
1. Plug in all receivers, trackers and cameras, then run `uv run helios-gs config/launch.yaml`.
2. **Health / Preflight** tab: every row should be **OK**. WAITING with "cannot open" means a
   wrong port or a missing device. WAITING with "no data" means the port is fine but the
   radio/vehicle isn't transmitting yet.
3. **Debug** tab: watch the raw lines from each radio. Rising `crc_errors` in Health means a
   radio link problem.
4. **Trackers** tab: **Enable**, then aim each tracker at the rocket on the pad. Turn the mount
   by hand with the tracker at 0, 0, or use the sliders, which move from the tracker's zero and
   not from north. Then press **Zero on pad**. The station works out the pad's direction from
   the tracker's location and `station.pad`, and tells the tracker, so its compass bearings
   are right from then on. The panel then shows **ZEROED on the pad** in green. The station keeps
   the zero, so it survives a tracker reset or reconnect, until the station restarts. Check that
   the tracker location isn't "NOT SET". If a servo turns the wrong way, tick **Invert az** or
   **Invert el**. The setting is saved in the config file as `invert_az`/`invert_el`.
5. Put the trackers in **AUTO** when the vehicles report GPS. Each tracker shows a big state
   badge (READY, MOVING, AT LIMIT, MOTORS OFF, LINK LOST, OFFLINE). Below it are where it is
   **POINTING**, where it was **COMMANDED**, where the **ROCKET** is, and the servo angles.
   The drawing shows the same at a glance. On the compass (north up), the white needle is where
   it points, the dashed amber line where it was told to point, the coloured ring the rocket,
   the grey triangle the pad, and the red notch the pan servo's end stop. The side view shows
   elevation. Any manual **Point** switches that tracker to MANUAL right away (override); click
   AUTO to resume.
   **OFFSET pad (one per tracker):** if a tracker lags or points a little off during the flight,
   drag the dot. Right adds azimuth and up adds elevation, up to ±20° (`nudge_max_deg`). It
   applies to auto-aim at once, stays where you leave it, and doesn't touch the other tracker.
   Double-click it, press **Center**, or press Home to go back to aiming straight at the rocket.
   Click it, then use the arrow keys for 0.5° steps (2° with Shift).
6. **Video** tab: all cameras live. **Stream** tab: OBS connected, then start the stream.
7. Announcer (if configured): type "radio check" in the Stream panel's VOICE box and listen.
8. **Go/No-Go** tab: run the poll before the count.
9. **Sky** tab: check where the sun will be relative to the flight path and the trackers.
10. Banner shows **GO** → ready.

**After the flight**
- **Recovery** tab: read the coordinates to the recovery team, or send them `recovery.gpx`.
- `report.html` appears in the session folder when both stages have landed (with a `report`
  plugin). Email it to the team.
- Close the window (or press Ctrl+C) and wait for "stopped cleanly". Recorders flush on exit.
- Copy `recordings/<session>/` somewhere safe.

## Two stages, display and simulation settings

Every plugin in the config has `vehicle: sustainer | booster | ground`, and names are prefixed
the same way (`sustainer_fw`, `booster_telemega`, …). The vehicle is shown in every tab (blue
for sustainer, orange for booster, dashed booster plot lines), in the overlay and the Health
table, and in `manifest.json` in each recording. There is **one tracker per stage**
(`tracker_sustainer`, `tracker_booster`), each driven by its own auto-aim (`aim_sustainer`,
`aim_booster`) that listens only to that stage's positions. If you point an auto-aim at the
other stage's radio, the log and the Health tab warn you.

Top-level config blocks:

```yaml
ui_settings:          # rendering only: never affects receiving or recording
  tick_hz: 30         # how often the UI refreshes
  plot_hz: 30         # plot redraw rate
  plot_points: 100000 # history per plot series (~17 min at 100 Hz)

sim:                  # only affects sim:// ports
  rate_hz: 100        # every simulated flight radio; or `--sim-rate HZ` on the command line
```

The real links are much slower than 100 Hz: Featherweight about 1 Hz, AltOS about 10 Hz, and
WINTER's LoRa link as fast as WINTER sends (a 32-byte packet takes about 40 ms of airtime at
SF7, 250 kHz). The high simulator rate is for exercising the software.

### Driving the simulated flight (Sim panel)

The **Sim** panel (a tab next to Telemetry in the default layout) controls every `sim://`
device at once. With real radios it is greyed out and does nothing.

- **⏮ Restart** goes back to the start of the pad countdown.
- **⏸ Pause / ▶ Play** freezes the flight. The radios keep sending, but the values stay put.
- **Speed** sets 0.25× to 20×. Packet rates stay the same; only flight time moves faster.
- **The bar** shows one whole loop: pad (grey), burns (red), coast (blue), drogue (purple),
  main (green) and landed (brown), with a mark for each event. Click or drag anywhere to jump
  there. While you drag, a blue label shows the T-time you'll land on.
- **Event buttons** (Liftoff, Burnout, Separation, Stage 2, Apogee, Main, Landing, Booster
  lands) jump 5 s before that event. Change the lead time in the panel's options.
- **Go to T** jumps to an exact time after liftoff. Use a negative number for the pad.

Each jump also clears the detected flight events, milestones and flight report. It then sets
the mission clock's T-0 to the simulated liftoff, so the timeline, livestream and announcer
replay the flight from that point. Events you jump past are detected when the jump happens.

## Recordings

```
recordings/20261215-093012/
  manifest.json                which plugin/file is which vehicle + settings (secrets masked)
  groundstation.log            everything logged during the session
  telemetry.jsonl              parsed telemetry, positions, tracker states, commands, OBS status
  raw/<source>.hgsraw          lossless raw bytes with timestamps (one per serial source)
  video/<cam>_001.mp4          video; a new segment number after each reconnect
  video/<cam>_001.frames.csv   per-frame monotonic and wall timestamps, to sync with telemetry
  report.html                  flight report (with a `report` plugin)
  recovery.gpx, recovery.kml   landing waypoints (written by the Recovery panel)
```

**Flight report.** With the `report` plugin, the station writes a self-contained `report.html`
when every stage that lifted off has landed (or when the station stops after a liftoff, or on
the plugin's `generate` command). It has per-stage apogee, top speed, Mach, acceleration, time
to apogee, flight time, where each stage came down (and how far from the pad), the event
timeline against the plan, milestones passed, radio link quality per source, and altitude and
speed charts. It needs no internet, opens in any browser and prints cleanly.

- **Export to CSV:** `uv run helios-export recordings/<session> --raw` creates
  `export/<topic>.csv` and `export/raw/<source>.bin`.
- **Replay a session** through the full UI: copy `config/launch.yaml`, then point each source at
  its log: `port: replay://recordings/<session>/raw/fw_nose.hgsraw?speed=1` (`speed=0` is as fast
  as possible, `&loop=1` repeats). The replay is reparsed with the current code, so parser fixes
  apply to old flights.

## Troubleshooting

| Symptom | Check |
|---|---|
| Source stuck in WAITING "cannot open" | Port name; another program (AltosUI, a serial monitor) holding it; Linux `dialout` group |
| Connected but "no data yet" | Baud rate; radio frequency/channel; for AltOS, the Debug tab should show `TELEM` lines after `m 20` is sent |
| `crc_errors` climbing | RF link margin, antenna, or frequency mismatch. Corrupted packets are recorded but never used for positions. |
| OBS scene is black/empty after Setup scene | Open `http://127.0.0.1:8765/` in Chrome. If the page works there, OBS's own browser isn't loading pages (on macOS, `ps aux \| grep "OBS Helper"` shows no `--type=renderer` process). **Quit and reopen OBS**, then press Setup scene. The station checks this for you: the Stream panel and Health show "OBS shows a blank overlay", and Refresh overlay reloads the page. Keep OBS's WebSocket port (4455) different from the overlay port (8765). |
| Camera "not available" | Index wrong; camera open in another app (OBS, Zoom); macOS camera permission |
| Low camera fps | Set `fourcc: MJPG`, lower the resolution, use a USB 3 port / separate controller |
| OBS "not reachable" | OBS running? WebSocket server enabled? Port and password match? |
| UI sluggish | Debug tab with an unfiltered high-rate source. Set `publish_frames: false` on that source, or use the filter. |
| Anything frozen | On macOS/Linux, `kill -USR1 <pid>` prints every thread's stack to the terminal |
