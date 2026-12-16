# Operations guide

## Install

1. Install **uv**: `brew install uv` (macOS), `winget install astral-sh.uv` (Windows), or
   `curl -LsSf https://astral.sh/uv/install.sh | sh` (Linux).
2. Clone the repo, then run `uv run helios-gs config/sim.yaml`. The first run installs Python
   3.12 and all dependencies into `.venv/`.
3. Install **OBS Studio** ≥ 28 for the livestream (obs-websocket is built in).

**Do this before launch day:** the first run downloads about 300 MB (Qt, OpenCV). Run
`uv sync` while you still have internet. After that, everything works offline.

### OS-specific setup

| | |
|---|---|
| **Linux** | Serial permissions: `sudo usermod -aG dialout $USER` then log out and back in. Prefer `/dev/serial/by-id/...` paths, which stay the same across reboots. Cameras: `v4l2-ctl --list-devices`. Qt may need `sudo apt install libxcb-cursor0`. |
| **macOS** | Use `/dev/cu.*` ports, not `/dev/tty.*`. The first camera access triggers a permission prompt for the terminal app; allow it under *System Settings → Privacy & Security → Camera*. |
| **Windows** | Ports are `COMn` (Device Manager). Most devices need no driver; CP210x/FTDI drivers come from Windows Update. Camera backend `msmf` (default) or `dshow` if a capture card misbehaves. |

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

## Recordings

```
recordings/20261215-093012/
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
