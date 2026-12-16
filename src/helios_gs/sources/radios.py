"""Radio receiver sources: Featherweight GS, AltOS TeleBT, and APro (WINTER / Eos)."""

from __future__ import annotations

from typing import Any

from ..core.plugin import register_plugin
from ..protocols import altos, apro
from ..protocols import featherweight as fw
from .serial_base import SerialOptions, SerialSource


# -------------------------------------------------------------------- featherweight
class FeatherweightOptions(SerialOptions):
    #: Optional '?state NN' sent on connect (8 = monitor without acks). None = leave as is.
    flight_state: int | None = None
    #: Optional frequency (Hz) sent on connect.
    frequency_hz: int | None = None


@register_plugin("featherweight")
class FeatherweightSource(SerialSource):
    """Featherweight GPS Tracker ground station over USB serial (115200 8N1).

    Publishes ``telemetry.<name>`` for every packet, ``position.<name>`` for
    tracker/found-rocket fixes and ``position.<name>.gs`` for the ground
    station's own GPS (useful as the tracker antenna location).

    Commands: ``raw`` (text), ``set_state`` (state:int), ``set_freq`` (hz:int), ``info``.
    """

    Options = FeatherweightOptions

    def on_connect(self) -> None:
        if self.opts.frequency_hz:
            self.write(fw.cmd_set_freq(self.opts.frequency_hz))
        if self.opts.flight_state is not None:
            self.write(fw.cmd_set_state(self.opts.flight_state))
        super().on_connect()

    def parse_frame(self, frame: bytes) -> None:
        pkt = fw.parse_line(frame.decode("ascii", "replace"))
        if pkt is None:
            return
        pos = fw.position_from_packet(pkt) if pkt.get("crc_ok") is not False else None
        sub = "gs" if pkt.get("unit") == "GS" else None
        self.emit(pkt, pos, position_sub=sub)

    def handle_command(self, cmd: dict[str, Any]) -> None:
        c = cmd.get("cmd")
        if c == "set_state":
            self.write(fw.cmd_set_state(int(cmd["state"])))
        elif c == "set_freq":
            self.write(fw.cmd_set_freq(int(cmd["hz"])))
        elif c == "info":
            self.write(fw.cmd_info())
        else:
            super().handle_command(cmd)


# -------------------------------------------------------------------------- altos
class AltosOptions(SerialOptions):
    #: Receive frequency in kHz (e.g. 434550). None = keep receiver's setting.
    frequency_khz: int | None = None
    #: Command that starts telemetry monitoring (32-byte packets).
    monitor_command: str = "m 20"
    stop_command: str = "m 0"
    #: Format string for setting frequency; ``{khz}`` is substituted.
    freq_command: str = "c F {khz}"
    #: Only accept packets from these device serial numbers (empty = all).
    serials: list[int] = []


@register_plugin("altos")
class AltosSource(SerialSource):
    """Altus Metrum TeleBT/TeleDongle receiver (TeleMega, TeleMini, TeleMetrum...).

    On connect sends ``stop_command``, optional frequency, then
    ``monitor_command``. Commands: ``raw``, ``set_freq`` (khz:int).
    """

    Options = AltosOptions

    def on_connect(self) -> None:
        o = self.opts
        self.write_line(o.stop_command)
        if o.frequency_khz:
            self.write_line(o.freq_command.format(khz=o.frequency_khz))
        super().on_connect()
        self.write_line(o.monitor_command)

    def parse_frame(self, frame: bytes) -> None:
        try:
            pkt = altos.parse_telem_line(frame.decode("ascii", "replace"))
        except altos.AltosError as e:
            self.count("crc_errors")
            self.log.debug("bad TELEM line: %s", e)
            return
        if pkt is None:
            return
        if self.opts.serials and pkt["serial"] not in self.opts.serials:
            self.count("filtered")
            return
        self.emit(pkt, altos.position_from_packet(pkt))

    def handle_command(self, cmd: dict[str, Any]) -> None:
        if cmd.get("cmd") == "set_freq":
            o = self.opts
            self.write_line(o.stop_command)
            self.write_line(o.freq_command.format(khz=int(cmd["khz"])))
            self.write_line(o.monitor_command)
        else:
            super().handle_command(cmd)

    def on_stop(self) -> None:
        # Best effort: leave the receiver idle. (Port is already closed by now
        # in most cases; that's fine.)
        pass


# --------------------------------------------------------------------------- apro
class _AProFramerAdapter:
    def __init__(self) -> None:
        self.f = apro.AProFramer()

    def feed(self, data: bytes) -> list[tuple[int, bytes]]:
        return self.f.feed(data)


@register_plugin("apro")
class AProSource(SerialSource):
    """APro binary protocol (WINTER diversity receiver, Eos telemetry). Spec TBD.

    Commands: ``raw`` (bytes/str), ``send`` (type:int, payload_hex:str).
    """

    def make_framer(self) -> Any:
        self._framer = _AProFramerAdapter()
        return self._framer

    def frame_for_display(self, frame: Any) -> str:
        ptype, payload = frame
        return f"[0x{ptype:02x}] {payload.hex(' ')}"

    def parse_frame(self, frame: Any) -> None:
        ptype, payload = frame
        pkt = apro.decode(ptype, payload)
        pos = None
        if pkt.get("type") == "telemetry" and (pkt.get("lat") or pkt.get("lon")):
            # Placeholder: APro altitude is AGL; convert to MSL using the station
            # elevation when known so it is comparable with GPS positions.
            loc = getattr(self.ctx.station, "location", None)
            pos = {"lat": pkt["lat"], "lon": pkt["lon"],
                   "alt_m": pkt["height_m"] + (loc.alt_m if loc else 0.0), "fix": 3,
                   "vvel_mps": pkt["speed_mps"]}
        self.emit(pkt, pos)
        self.status.counters["crc_errors"] = self._framer.f.crc_errors

    def handle_command(self, cmd: dict[str, Any]) -> None:
        if cmd.get("cmd") == "send":
            self.write(apro.encode_frame(int(cmd["type"]), bytes.fromhex(cmd.get("payload_hex", ""))))
        else:
            super().handle_command(cmd)
