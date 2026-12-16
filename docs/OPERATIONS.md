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

Cameras are numbered from 0 in the order the OS lists them. To check which index is which,
temporarily set a camera plugin's `device:` to 0, 1, 2… and look at the Video tab.
High-resolution UVC cameras usually need `fourcc: MJPG` to reach 30 fps.

## OBS and YouTube setup (one-time)

1. OBS → *Tools → WebSocket Server Settings*: enable it. Note the port (4455) and password, and
   put them in the `obs` plugin config.
2. *Settings → Stream*: choose YouTube and connect your account, **or** set `stream_key:` in the
   config (custom RTMP to `rtmp://a.rtmp.youtube.com/live2`). Don't commit keys to git.
3. Start the station, open the **Stream** tab and click **Setup scene**. This creates a "Helios"
   scene with a browser source showing the overlay plus the camera tiles listed in `videos:`.
   It's safe to click again: it updates the source instead of duplicating it.
4. Arrange or add sources in OBS as you like. Camera feeds are available to OBS as
   `http://127.0.0.1:8765/video/<camera>.mjpg` (Media Source or Browser Source). **Don't** add
   the cameras directly in OBS: the ground station already holds them open for recording.
5. **Start stream** / **Start record** buttons are in the Stream tab (or use OBS itself).

To preview the overlay in a browser: <http://127.0.0.1:8765/?video=eos_cam1,booster_cam>

## Arranging and customising the window

**Panels.** Every panel (Telemetry, Trackers, Radios, Video, Health / Preflight, Debug, Stream)
is a dock, so you can have as many on screen at once as you like:

- **Rearrange:** drag a panel by its title bar or tab. Drop it on an edge of another panel to
  split the space, or on the middle of a panel to stack them as tabs.
- **Pop out:** double-click the title bar, or click the float button at its top right. The panel
  becomes its own window, so you can move it to a second monitor. Double-click again to dock it.
- **Close / reopen:** use the × button to close a panel. Reopen it from **View**, or with
  **Ctrl+1 … Ctrl+7** (⌘ on macOS). A closed panel keeps processing data in the background.

**Panel options.** Right-click a panel's title bar (or **View → Panel options**) to change it.
Every panel has options, for example:

| Panel | Options (YAML key) |
|---|---|
| Telemetry | show table (`show_table`) / graphs (`show_plots`), default "show last" (`window_s`), `line_width`, smooth lines (`antialias`), `legend`, `grid`, `table_font_pt`, auto-expand (`expand_new`) |
| Trackers | hide trackers (`hidden`), `columns`, az/el font (`angle_pt`), show buttons (`show_controls`) / auto-aim (`show_aim`) / details (`show_details`) |
| Radios | `hidden`, `columns`, `show_buttons`, reply lines (`message_lines`), quality colours (`good_pct`, `warn_pct`) |
| Video | `hidden` cameras, `columns`, display `fps`, `keep_aspect`, `smooth` scaling, `show_titles`, tile size (`min_width`) |
| Stream | `status_pt`, `show_buttons`, `show_urls` |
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
  - **Flight** (big plots)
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
4. **Trackers** tab: Enable → Home → Point to a known landmark. Check the azimuth convention
   (true north) and set `az_offset` if needed. Check that the tracker location isn't "NOT SET".
5. Put the trackers in **AUTO** when the vehicles report GPS. The auto-aim line shows the
   computed az/el/range. Any manual **Point** switches that tracker to MANUAL right away
   (override); click AUTO to resume.
6. **Video** tab: all cameras live. **Stream** tab: OBS connected, then start the stream.
7. Banner shows **GO** → ready.

**After the flight**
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
the E32 diversity link about 5–8 packets/s at 2.4 kbps. The high simulator rate is for
exercising the software.

## Recordings

```
recordings/20261215-093012/
  manifest.json                which plugin/file is which vehicle + settings (secrets masked)
  groundstation.log            everything logged during the session
  telemetry.jsonl              parsed telemetry, positions, tracker states, commands, OBS status
  raw/<source>.hgsraw          lossless raw bytes with timestamps (one per serial source)
  video/<cam>_001.mp4          video; a new segment number after each reconnect
  video/<cam>_001.frames.csv   per-frame monotonic and wall timestamps, to sync with telemetry
```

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
| Camera "not available" | Index wrong; camera open in another app (OBS, Zoom); macOS camera permission |
| Low camera fps | Set `fourcc: MJPG`, lower the resolution, use a USB 3 port / separate controller |
| OBS "not reachable" | OBS running? WebSocket server enabled? Port and password match? |
| UI sluggish | Debug tab with an unfiltered high-rate source. Set `publish_frames: false` on that source, or use the filter. |
| Anything frozen | On macOS/Linux, `kill -USR1 <pid>` prints every thread's stack to the terminal |
