Heyyyyyyyy this is our ground station :3

# Helios Ground Station

Desktop ground station software for the Helios rocket. It runs on Linux, macOS and Windows, and it:

- **ingests and records** every telemetry radio and video feed: Featherweight GPS tracker,
  Altus Metrum TeleMega/TeleMini via TeleBT, WINTER/Eos (APro) through the Feather RFM9x LoRa
  receiver (with RSSI/SNR per packet; a Teensy dual-E32 diversity receiver is kept as an option),
  and UVC cameras and capture cards.
  Raw bytes are recorded losslessly and parsed data goes to JSONL.
- **controls two antenna trackers** with Enable/Disable/Home/Reset/Point. Auto-aim follows the
  rocket's GPS, and an operator can override it manually at any time.
- **shows the flight**: both stages on an offline satellite map of Friends of Amateur Rocketry,
  navballs and 3D attitude views, configurable gauges, a mission clock with a planned-vs-actual
  event timeline, and a header with phase, altitude, GO/NO-GO and recording status. Dark, light
  and sunlight themes; imperial or metric.
- **gets the rockets back**: a Sky View of the stages, the trackers and the sun (with a
  keep-out warning), a Recovery panel with bearing, distance and coordinates to each stage
  (and the predicted landing spot when the link drops), GPX/KML waypoints for phones, and an
  automatic flight report when both stages are down.
- **produces a broadcast-style livestream**: the cameras fill the screen with live graphics on
  top, in fifteen themes (from a clean launch webcast to a fighter HUD, an Apollo split-flap
  board, F1 timing, a blueprint and a stadium LED board) and three layouts (full,
  picture-in-picture, split).
  A director console and an auto-director cut between onboard and ground tracking cameras on
  flight events, with instant slow-motion replays, a 3D trajectory scene, "higher than Everest"
  milestones, and an optional announcer voice with captions. It feeds OBS as one browser
  source, with stream/record control over obs-websocket.
- **verifies the system before launch** with a Health/Preflight tab showing every link's state,
  data age and error counters, plus a GO/NO-GO banner.

| Ground station | Livestream |
|---|---|
| ![Flight layout](docs/images/station_flight.jpg) | ![Broadcast, orbit theme](docs/images/overlay_orbit_pip.jpg) |

Everything is a plugin. To add a data source or output, you write one class and add one line of
config ([docs/PLUGINS.md](docs/PLUGINS.md)).

## Quick start

```bash
# 1. Install Git + uv (once): see docs/INSTALL.md for your OS
# 2. Run the fully simulated station (no hardware needed):
uv run helios-gs config/sim.yaml
# 3. Run the tests:
uv run pytest
```

`uv run` creates the virtual environment and installs the pinned dependencies (`uv.lock`) on
first use.

In the simulated station, the **Sim** panel restarts, pauses, speeds up or scrubs the flight.
Drag the timeline, or jump straight to liftoff, apogee or landing (see
[docs/OPERATIONS.md](docs/OPERATIONS.md#driving-the-simulated-flight-sim-panel)).

| Command | What it does |
|---|---|
| `uv run helios-gs [config.yaml]` | Start the station (default `config/sim.yaml`) |
| `uv run helios-gs config/launch.yaml` | Real hardware (edit the `TODO`s first) |
| `uv run helios-gs config/sim.yaml --sim-rate 250` | Simulation with every flight radio at 250 Hz (default in `sim.yaml`: 100 Hz) |
| `uv run helios-gs --ui headless` | No GUI: status lines on stdout (SSH, soak tests) |
| `uv run helios-gs --list-ports` | Serial ports with descriptions (to fill in `port:`) |
| `uv run helios-gs --list-plugins` | Available plugin types |
| `uv run helios-export recordings/<session> --raw` | Recordings → CSV per topic + raw byte dumps |
| `uv run helios-maps fetch --preset far` | Download offline map tiles (already in `maps/`) |
| <http://127.0.0.1:8765/> | The livestream page, while the station runs |
| `uv run pytest -m "not stress"` | Fast tests only (skip throughput/soak tests) |

## Documentation

| Doc | For |
|---|---|
| [docs/INSTALL.md](docs/INSTALL.md) | **Step-by-step installation** on macOS, Windows and Linux |
| [docs/OPERATIONS.md](docs/OPERATIONS.md) | Finding ports and cameras, OBS/YouTube setup, **offline maps**, panels and flight displays, **launch-day checklist**, recordings, troubleshooting |
| [docs/LIVESTREAM.md](docs/LIVESTREAM.md) | **The broadcast**: themes, layouts, director console, auto-director, tracking camera, replays, scenes, milestones, announcer, branding, OBS |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | How it works: message bus, threads, topics, performance numbers, design decisions |
| [docs/PLUGINS.md](docs/PLUGINS.md) | Adding a data source, output, service or UI |
| [docs/PROTOCOLS.md](docs/PROTOCOLS.md) | Wire formats (Featherweight, AltOS, APro, tracker) and **open questions** |

## Repository layout

```
maps/              offline map tiles for the FAR launch site (MBTiles)
config/            sim.yaml (everything simulated), launch.yaml (real hardware template)
src/helios_gs/
  core/            bus, plugin base + registry, config, app orchestrator, transports, raw log
  protocols/       pure parsers/encoders (no I/O): featherweight, altos, apro, tracker
  sources/         serial base class, radio sources, video
  services/        tracker device + auto-aim, flight_state (fusion, events, mission clock),
                   milestones, announcer (voice + captions), flight report
  maps/            offline MBTiles reader + tile downloader
  sinks/           recorders, broadcast overlay + director (overlay_web/ = the page), OBS control
  sim/             simulated devices speaking the real wire formats, simulated rocket cameras
  ui/              toolkit-neutral API, Qt UI, headless UI
  tools/           export
examples/          external plugin templates
tests/             unit, edge-case, end-to-end, UI and stress tests
```
