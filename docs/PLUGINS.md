# Writing plugins

A plugin is a Python class plus an entry in the YAML config. You don't change any core code.
Working templates are in [examples/my_plugins.py](../examples/my_plugins.py), and
[tests/test_system.py](../tests/test_system.py) loads them.

## 1. Choose a base class

| You are adding… | Subclass | Override |
|---|---|---|
| A **serial/USB device that sends text lines** | `SerialSource` ([sources/serial_base.py](../src/helios_gs/sources/serial_base.py)) | `parse_frame(frame: bytes)` |
| A **serial device with binary packets** | `SerialSource` | `make_framer()` (an object with `feed(bytes) -> list[frame]`), `parse_frame`, optionally `frame_for_display` |
| **Processing** (detection, derived values) or an **output** (file format, network uplink) | `Plugin` ([core/plugin.py](../src/helios_gs/core/plugin.py)) | `on_start()`: call `self.subscribe(...)` |
| Something with its **own loop** (polling an API, a socket server) | `Plugin` | `run()`: loop until `self.stopping`; use `self.sleep(s)` |
| A **UI** | none: write `run(api: StationAPI) -> int` | see [ui/api.py](../src/helios_gs/ui/api.py) |

`SerialSource` already handles opening ports (including `sim://`, `replay://`, `socket://` and
`hwgrep://`), reconnecting, chunked reads, raw recording, the debug console, `raw` commands and
health reporting.

## 2. Example: a new line-based radio

```python
# my_team/radios.py
from helios_gs.sources.serial_base import SerialOptions, SerialSource
from helios_gs.core.plugin import register_plugin


class MyRadioOptions(SerialOptions):
    channel: int = 3            # validated; typos in config are rejected at startup


@register_plugin("myradio")    # optional: enables `type: myradio` once imported
class MyRadio(SerialSource):
    """One-line description shown by `helios-gs --list-plugins`."""

    Options = MyRadioOptions

    def on_connect(self):
        self.write_line(f"CH {self.opts.channel}")   # setup commands
        super().on_connect()                         # sends init_commands

    def parse_frame(self, frame: bytes):
        f = frame.decode("ascii", "replace").split(",")
        if f[0] != "$TLM" or len(f) < 5:
            return                                   # not a packet: ignore
        pkt = {"type": "tlm", "height_m": float(f[1]), "speed_mps": float(f[2]),
               "lat": float(f[3]), "lon": float(f[4]), "crc_ok": True}
        pos = {"lat": pkt["lat"], "lon": pkt["lon"], "alt_m": pkt["height_m"] + 1401, "fix": 3}
        self.emit(pkt, pos)    # publishes telemetry.<name> and position.<name>, updates health

    def handle_command(self, cmd):
        if cmd["cmd"] == "set_channel":
            self.write_line(f"CH {int(cmd['channel'])}")
        else:
            super().handle_command(cmd)              # keeps the built-in "raw" command
```

Config:

```yaml
  - name: payload_radio
    type: my_team.radios:MyRadio      # module path works without registering
    port: hwgrep://CP2102
    channel: 5
```

Conventions that make a new source work with everything else automatically:

- Put **`height_m`** (AGL) and **`speed_mps`** (vertical) in telemetry, and they appear in the plots.
- Publish a **position** with `lat`, `lon`, `alt_m` (MSL) and it feeds the auto-aim, the overlay
  and the plots. Set the class attribute `publishes_positions = True`, so auto-aim can check that
  trackers only follow their own stage.
- Give the config entry a **`vehicle:`** (`sustainer`, `booster` or `ground`). Your plugin
  reads it as `self.vehicle`.
- Set **`crc_ok: False`** on corrupted packets. They get counted and excluded from health.

## 3. Example: an output or processing plugin

```python
from pydantic import BaseModel
from helios_gs.core.plugin import Plugin, State


class UdpForwarder(Plugin):
    """Forward positions to another laptop as JSON over UDP."""

    class Options(BaseModel):
        host: str = "192.168.1.50"
        port: int = 9000

    stop_order = 100              # outputs stop after producers, so they get the tail

    def on_start(self):
        import socket
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.subscribe("position.*", handler=self.forward)   # handler runs on its own thread
        self.set_state(State.OK, f"{self.opts.host}:{self.opts.port}")

    def forward(self, msgs):                                 # batch of Message objects
        import json
        for m in msgs:
            self.sock.sendto(json.dumps({"src": m.topic, **m.data}).encode(),
                             (self.opts.host, self.opts.port))
        self.count("sent", len(msgs))
        self.mark_data()

    def on_stop(self):
        self.sock.close()
```

## 4. Plugin API cheat sheet

| Member | Purpose |
|---|---|
| `self.opts` | validated options (your `Options` model) |
| `self.publish(category, data, sub=None)` | publishes on `<category>.<name>[.<sub>]` |
| `self.subscribe(*patterns, handler=fn, idle=fn2, idle_period=s)` | consume batches on a worker thread; `idle` runs periodically (e.g. flush) |
| `self.accept_commands()` | route `cmd.<name>` to `handle_command(dict)` (`SerialSource` does this already) |
| `self.set_state(State.OK/WAITING/ERROR, detail)` | what the Health tab shows |
| `self.mark_data()` | "fresh data arrived", which drives data age and staleness |
| `self.count(key, n=1)` | counters shown in the Health tab |
| `self.spawn(fn, name)` | extra thread, joined on stop |
| `self.stopping`, `self.sleep(s)` | cooperative shutdown |
| `self.ctx.session_dir`, `self.ctx.station`, `self.ctx.app` | where to write files, station config, the app |
| `stop_order` | lower stops first (sources 0, overlay 50, OBS 60, recorders 100). Start order is the reverse. |

## 5. Testing a plugin

Use the `make_station` fixture with a simulated or loopback port:

```python
def test_my_radio(make_station):
    gs = make_station([{"name": "r", "type": "my_team.radios:MyRadio", "port": "loop://"}])
    tel = gs.bus.subscribe("telemetry.r")
    gs.start()
    gs.send_command("r", "raw", text="$TLM,100,5,32.9,-106.9\n")   # loop:// echoes it back
    ...
```

To test against a device's real output, record a session with the hardware once, then replay it
in tests or the UI with `port: replay://recordings/<session>/raw/<name>.hgsraw?speed=0`.

To add a simulator, subclass `_PeriodicSim` in [sim/devices.py](../src/helios_gs/sim/devices.py)
and register it in `SIM_DEVICES`.
