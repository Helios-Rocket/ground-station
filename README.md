Heyyyyyyyy this is our ground station :3

# Helios Ground Station

Desktop ground station software for the Helios rocket. It runs on Linux, macOS and Windows, and it:

- **ingests and records** every telemetry radio and video feed: Featherweight GPS tracker,
  Altus Metrum TeleMega/TeleMini via TeleBT, WINTER/Eos (APro) through the Teensy dual-E32 diversity
  receiver (with link-quality monitoring and radio selection), and UVC cameras and capture cards.
  Raw bytes are recorded losslessly and parsed data goes to JSONL.
- **controls two antenna trackers** with Enable/Disable/Home/Reset/Point. Auto-aim follows the
  rocket's GPS, and an operator can override it manually at any time.
- **feeds the livestream** through OBS: a live telemetry overlay, video re-served from the ground
  station, and stream/record control over obs-websocket.
- **verifies the system before launch** with a Health/Preflight tab showing every link's state,
  data age and error counters, plus a GO/NO-GO banner.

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

| Command | What it does |
|---|---|
| `uv run helios-gs [config.yaml]` | Start the station (default `config/sim.yaml`) |
| `uv run helios-gs config/launch.yaml` | Real hardware (edit the `TODO`s first) |
| `uv run helios-gs config/sim.yaml --sim-rate 250` | Simulation with every flight radio at 250 Hz (default in `sim.yaml`: 100 Hz) |
| `uv run helios-gs --ui headless` | No GUI: status lines on stdout (SSH, soak tests) |
| `uv run helios-gs --list-ports` | Serial ports with descriptions (to fill in `port:`) |
| `uv run helios-gs --list-plugins` | Available plugin types |
| `uv run helios-export recordings/<session> --raw` | Recordings → CSV per topic + raw byte dumps |
| `uv run pytest -m "not stress"` | Fast tests only (skip throughput/soak tests) |

## Documentation

| Doc | For |
|---|---|
| [docs/INSTALL.md](docs/INSTALL.md) | **Step-by-step installation** on macOS, Windows and Linux |
| [docs/OPERATIONS.md](docs/OPERATIONS.md) | Installing on each OS, finding ports and cameras, OBS/YouTube setup, **launch-day checklist**, recordings, troubleshooting |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | How it works: message bus, threads, topics, performance numbers, design decisions |
| [docs/PLUGINS.md](docs/PLUGINS.md) | Adding a data source, output, service or UI |
| [docs/PROTOCOLS.md](docs/PROTOCOLS.md) | Wire formats (Featherweight, AltOS, APro, tracker) and **open questions** |

## Repository layout

```
config/            sim.yaml (everything simulated), launch.yaml (real hardware template)
src/helios_gs/
  core/            bus, plugin base + registry, config, app orchestrator, transports, raw log
  protocols/       pure parsers/encoders (no I/O): featherweight, altos, apro, tracker
  sources/         serial base class, radio sources, video
  services/        tracker device + auto-aim
  sinks/           recorders, overlay/MJPEG server, OBS control
  sim/             simulated devices speaking the real wire formats
  ui/              toolkit-neutral API, Qt UI, headless UI
  tools/           export
examples/          external plugin templates
tests/             unit, edge-case, end-to-end, UI and stress tests
```
