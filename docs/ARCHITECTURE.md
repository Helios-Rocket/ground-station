# Architecture

## Overview

```mermaid
flowchart LR
  subgraph Devices
    FW[Featherweight GS<br/>USB serial]
    TBT1[TeleBT #1<br/>TeleMini]
    TBT2[TeleBT #2<br/>TeleMega]
    APRO[WINTER / Eos MCU<br/>APro]
    CAMS[UVC cameras /<br/>capture card]
    TRK[Trackers A/B]
  end
  subgraph Station[helios-gs process]
    S1[featherweight] --> BUS((MessageBus))
    S2[altos] --> BUS
    S3[apro] --> BUS
    V[video] --> BUS
    BUS --> RAW[raw_recorder]
    BUS --> JL[jsonl_recorder]
    BUS --> AIM[autoaim] -->|cmd.tracker_x| BUS
    BUS <--> T[tracker x2]
    BUS --> OV[overlay HTTP/WS/MJPEG]
    BUS <--> OBSC[obs]
    BUS <--> UI[UI via StationAPI]
  end
  FW --> S1
  TBT1 --> S2
  TBT2 --> S2
  APRO --> S3
  CAMS --> V
  T <--> TRK
  OV --> OBS[OBS Studio] --> YT[YouTube]
  OBSC <-->|obs-websocket| OBS
```

Everything in the station box is a **plugin**: sources, recorders, the tracker, auto-aim, the
overlay server and OBS control. Plugins never call each other directly. They talk only through
the **message bus**, which is why any piece can be added, removed or replaced from the config
file.

## Message bus ([core/bus.py](../src/helios_gs/core/bus.py))

- **Publish/subscribe with wildcard topics** (`telemetry.*`, `position.fw_*`, `*`).
- **Publishers never block.** Each subscriber has its own bounded queue. If a consumer falls
  behind (for example a frozen UI), the *oldest* messages in *its* queue are dropped and counted.
  A radio reader thread is never slowed down. Drop counts appear in the Health tab, and the
  recorders use very deep queues (1M messages).
- **Zero-copy fan-out.** A message object is shared by every subscriber, so payloads must be
  treated as read-only.
- **Cached routing.** Matching a topic to its subscribers is a dict lookup after the first
  message on that topic.

### Topic conventions

| Topic | Payload | Producer |
|---|---|---|
| `raw.<src>` | `bytes` exactly as read from the device | every serial source |
| `frame.<src>` (`.tx`) | one line/packet as text (sent commands on `.tx`) | serial sources |
| `telemetry.<src>` | parsed packet `dict`, always has `type`, usually `crc_ok` | radio sources |
| `position.<src>` (`.gs`) | normalised fix `{lat, lon, alt_m (MSL), fix, sats, vvel_mps, …}`; `.gs` = ground-station GPS | radio sources |
| `video.<src>` | numpy BGR frame (throttled preview) | video |
| `tracker.<name>` | `{az, el, mode, target, location, device_state, …}` | tracker |
| `autoaim.<name>` | chosen source, target, per-tracker az/el/range solutions | autoaim |
| `stream.<name>` | OBS status | obs |
| `vehicle.<stage>` | fused best estimate per stage: `alt_agl`, `speed`, `vvel`, `accel`, `mach`, `q_pa`, `lat`/`lon`, range/bearing, maxima, `phase`, `attitude`, `events`, `stale` | flight_state |
| `attitude.<src>` | `{q: [w,x,y,z] body→ENU, tilt_deg, heading_deg, roll_deg, pitch_deg, rates_dps?, source: imu/tilt/velocity}` | apro, altos |
| `event.flight` | one detected flight event `{vehicle, event, label, t, t_plus, alt_agl, …}` | flight_state |
| `mission.<name>` | mission clock: `t0`, `mode` (idle/countdown/hold/flight), `t_plus`, `hold_left_s`, `events`, `plan` | flight_state |
| `director.<overlay>` | broadcast director state (program/PiP cameras, theme, layout, auto, last cut), 1 Hz and on change | overlay |
| `event.milestone` | first pass of a famous altitude/speed `{vehicle, kind, value, label, note, t_plus}` | milestones |
| `event.announce` | a line the announcer said `{text, kind, t_wall}` (captions) | announcer |
| `poll.<name>`, `event.poll` | Go/No-Go board; poll calls/answers/result with a `say` line | gonogo |
| `system.<name>`, `event.alert` | laptop disk/battery state; alerts `{text, level: info/warn/crit}` (spoken by the announcer) | system |
| `report.<name>` | `{path, t_wall}` when a flight report was written | report |
| `cmd.<plugin>` | `{"cmd": "...", **args}` addressed to a plugin | UI, autoaim |
| `status.<plugin>`, `status._bus` | health snapshots (1 Hz) | station |
| `event.<name>` | discrete events (e.g. apogee, from the example plugin) | anything |
| `log` | log records for the UI console | logging bridge |

Because positions are normalised, auto-aim, the overlay and the plots work with any radio,
including ones added later.

## Flight state, displays and the broadcast

```mermaid
flowchart LR
  R[radio sources] -->|telemetry / position / attitude| FS[flight_state]
  FS -->|vehicle.*| UI[Map, Attitude, Gauges, header]
  FS -->|event.flight, mission.*| TL[Timeline, header clock]
  FS --> OV[overlay]
  OV -->|director.*| SP[Stream panel]
  SP -->|cmd.overlay| OV
  OV -->|WebSocket + MJPEG| PAGE[broadcast page in OBS]
  MB[(maps/*.mbtiles)] --> UI
  MB --> OV
```

- **flight_state** ([services/flight.py](../src/helios_gs/services/flight.py)) merges every
  source tagged with a stage into one `vehicle.<stage>` record. Each field comes from the
  highest-priority fresh source, so displays don't care which radio is working. It also detects
  flight events (from reported phases, or kinematics when no phase is available) and runs the
  mission clock. Displays and the livestream subscribe only to these topics.
- **Attitude** ([core/attitude.py](../src/helios_gs/core/attitude.py)) uses quaternions,
  body→ENU, with body +Z along the nose. Angles are tilt from vertical, heading (the compass
  direction the nose leans toward), roll about the nose and pitch = 90° − tilt, which avoid
  gimbal lock at vertical. Tilt-only sources (TeleMega `orient_deg`) are marked and the
  displays say so instead of inventing a heading.
- **Offline maps** ([maps/](../src/helios_gs/maps/)): a thread-safe MBTiles reader (TMS row
  flip, one shared SQLite connection behind a lock) and a resumable, rate-limited downloader. The Qt map
  loads and decodes tiles on a background thread and keeps a bounded cache, so panning never
  blocks the UI.
- **Broadcast overlay** ([sinks/overlay.py](../src/helios_gs/sinks/overlay.py) and
  [sinks/overlay_web/](../src/helios_gs/sinks/overlay_web/)): an aiohttp server for a static page
  plus a WebSocket that pushes one JSON state snapshot at `push_hz`. The snapshot is cached and
  shared by every client. The page eases between pushes at 60 fps. The director (program/PiP,
  theme, layout, element toggles, lower third, auto-director rules) is plugin state changed by
  `cmd.overlay`, so the Stream panel, scripts and other plugins all drive it the same way.
- **Simulated onboard cameras** ([sim/rocketcam.py](../src/helios_gs/sim/rocketcam.py)):
  vectorised numpy ray casting against a spherical earth textured with mosaics stitched once
  from the MBTiles (three nested levels, 2.5 km / 25 km / 160 km), plus sky, sun, plume and
  airframe. They plug in as video devices (`sim:rocket?…`), so the recording, MJPEG and
  broadcast paths are the real ones.
- **Simulated flight clock** ([sim/flight.py](../src/helios_gs/sim/flight.py)): both stages'
  shared profiles read one `SimClock`, so every `sim://` device stays in step. The module
  functions `restart`, `seek`/`seek_flight`, `pause`, `resume`, `set_speed` and `clock_info`
  move that clock. `StationAPI.sim_control` wraps them. After a jump it recycles
  `flight_state`, sets T-0 to the simulated liftoff and resets the `report` plugin. The Sim
  panel uses only that API.

## Threads

| Thread | Count | Notes |
|---|---|---|
| Serial reader | 1 per serial plugin | Blocking reads release the GIL, so readers run in parallel. Reads up to 64 KB per call, so high rates cost few Python calls. |
| Subscription worker | 1 per plugin subscription | Gets messages in **batches** (up to 1024 per call) |
| Video capture + writer | 2 per camera | OpenCV releases the GIL. A slow disk only fills the writer queue (frames are dropped and counted); capture is never blocked. |
| Overlay server | 1 asyncio loop | JPEG encoding happens in a thread pool |
| Status | 1 | Publishes health once per second |
| UI | main thread | **Pull model**: a 20 Hz timer drains subscriptions. No Qt calls ever come from worker threads. |

Python's cycle garbage collector runs only on the UI thread while the window is open
([ui/qt/gc_guard.py](../src/helios_gs/ui/qt/gc_guard.py)). Automatic collection is off; a
timer runs young collections every 250 ms and a full one every minute. Startup objects are
frozen so full collections skip them. The reason: when a worker thread collected a Qt object,
PySide passed the C++ delete to the UI thread, and deleting pyqtgraph's menus that way could
deadlock and freeze the window for good. With the full 100 Hz sim, each collection takes under
2 ms.

Startup and shutdown order matters, and the stress tests found bugs in both:

- Sinks start **before** sources, so the first bytes are recorded.
- Producers stop **before** sinks, and sinks drain their queues fully before closing files, so
  the tail of a flight is never lost.
- A second Ctrl+C or a SIGTERM during shutdown is ignored, so the final flush can't be aborted.

## Resilience

- **Unplugged or missing devices:** the source shows as WAITING and retries every
  `reconnect_s`, so hot-plugging works. A plugin that fails to start is marked ERROR, and every
  other plugin keeps running.
- **Bad data:** parsers never raise on garbage. CRC failures are counted (`crc_errors`) and still
  published with `crc_ok: false` so you can inspect them, but they never update positions or
  health. Line framing is bounded (`max_line`), so a device sending binary noise can't exhaust
  memory.
- **Crashes:** an exception in a plugin's run loop marks that plugin ERROR, and nothing else is
  affected. An exception in one UI panel shows in the status bar and doesn't freeze the window.
- **Recording safety:** raw logs are append-only, self-delimiting records, so a file cut off by
  power loss stays readable up to its last full record. Recorders flush every `flush_s`
  (default 1 s), and `fsync: true` is available.

## Performance (MacBook, Apple Silicon, measured by the stress tests)

| Test | Result |
|---|---|
| Bus, 8 publishers × 4 subscribers | > 50k msg/s floor asserted; typically several hundred k/s |
| One Featherweight source flooded at 20,000 lines/s, parsed + raw-recorded + JSONL-recorded | 20k lines/s sustained, **0 lost** |
| Full station soak: 7 radio sources at 50–5000 Hz + 2 cameras + tracker + auto-aim + both recorders + a UI-like consumer | ~17k msg/s, **0 dropped**, every plugin OK |

Display and broadcast costs (same machine, simulated two-stage flight):

| Item | Cost |
|---|---|
| Whole UI tick (all panels, Flight layout) | 1–2 ms (budget asserted in tests: < 30 ms) |
| Navball / 3D view repaint | about 2 ms each |
| Map repaint with imagery, trails and labels | a few ms (asserted in tests) |
| Overlay state snapshot (≈10 KB JSON) | 0.16 ms, shared by every client |
| Simulated rocket camera frame (640×360) | 4–7 ms |
| Whole simulated station (`config/sim.yaml`, two sim cameras) | about one CPU core, mostly the two simulated cameras |

Real hardware is far slower (Featherweight about 1 Hz, AltOS about 10–20 Hz), which leaves a
large margin.

## Design decisions

- **Threads, not asyncio, for devices.** pyserial and OpenCV are blocking APIs that release the
  GIL, so a thread per device is the simplest model that performs well. asyncio is used only
  where it fits naturally (the HTTP/WebSocket server).
- **The ground station owns the cameras.** Most operating systems allow only one application to
  open a camera. The station records each camera and re-serves it as MJPEG to OBS and the UI, so
  recording and streaming come from one capture.
- **OBS for the livestream.** Compositing, encoding and the YouTube connection are done by
  proven software. The station supplies an overlay page and remote control.
- **A toolkit-neutral UI API** ([ui/api.py](../src/helios_gs/ui/api.py)). The Qt UI uses only
  `StationAPI`. A web or Dear PyGui frontend would implement `run(api)`, register itself in
  `UI_BACKENDS`, and be selected with `--ui`.
- **Declarative panel options** ([ui/qt/options.py](../src/helios_gs/ui/qt/options.py)). A
  panel lists its settings as `Opt(key, label, default, …)` in `options()` and applies
  `self.opts` in `apply_options()`. The options dialog, config defaults
  (`ui_settings.panels`), saved setups ([ui/qt/setups.py](../src/helios_gs/ui/qt/setups.py))
  and validation all come from that one list. Panel-specific extras, such as the chosen graphs,
  go in `save_state()`/`restore_state()`.
- **Simulators use the real wire formats.** Tests and demos go through exactly the code paths
  used on launch day, including CRCs and framing.
