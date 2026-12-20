"""Radio receiver sources: Featherweight GS, AltOS TeleBT, and APro (WINTER / Eos)."""

from __future__ import annotations

from typing import Any

from ..core import attitude
from ..core.plugin import State, register_plugin
from ..protocols import altos, apro
from ..protocols import e32_diversity as div
from ..protocols import featherweight as fw
from ..protocols import lora_rx as lora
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

    publishes_positions = True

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

    publishes_positions = True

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
        if pkt.get("orient_deg") is not None and pkt.get("crc_ok") is not False:
            # TeleMega reports only the tilt from vertical: heading/roll unknown.
            q = attitude.from_tilt(float(pkt["orient_deg"]), 0.0, 0.0)
            self.publish("attitude", attitude.attitude_message(
                q, "tilt", tilt_only=True, rates_dps=list(pkt.get("gyro_dps") or ()) or None))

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

    publishes_positions = True

    def make_framer(self) -> Any:
        self._framer = _AProFramerAdapter()
        return self._framer

    def frame_for_display(self, frame: Any) -> str:
        ptype, payload = frame
        return f"[0x{ptype:02x}] {payload.hex(' ')}"

    def parse_frame(self, frame: Any) -> None:
        self._apro_packet(*frame)
        self.status.counters["crc_errors"] = self._framer.f.crc_errors

    def _apro_packet(self, ptype: int, payload: bytes, extra: dict[str, Any] | None = None) -> None:
        """Decode and publish one APro frame; ``extra`` (e.g. RSSI) is added to telemetry."""
        pkt = apro.decode(ptype, payload)
        if extra:
            pkt.update(extra)
        pos = None
        if pkt.get("type") == "telemetry" and (pkt.get("lat") or pkt.get("lon")):
            # Placeholder: APro altitude is AGL; convert to MSL using the station
            # elevation when known so it is comparable with GPS positions.
            loc = getattr(self.ctx.station, "location", None)
            pos = {"lat": pkt["lat"], "lon": pkt["lon"],
                   "alt_m": pkt["height_m"] + (loc.alt_m if loc else 0.0), "fix": 3,
                   "vvel_mps": pkt["speed_mps"]}
        if pkt.get("type") == "attitude" and "q" in pkt:
            self.publish("attitude", attitude.attitude_message(
                pkt["q"], "imu", rates_dps=[round(r, 2) for r in pkt["rates_dps"]]))
            self.count("packets")
            self.mark_data()
        else:
            self.emit(pkt, pos)

    def handle_command(self, cmd: dict[str, Any]) -> None:
        if cmd.get("cmd") == "send":
            self.write(apro.encode_frame(int(cmd["type"]), bytes.fromhex(cmd.get("payload_hex", ""))))
        else:
            super().handle_command(cmd)


# -------------------------------------------------------------- WINTER LoRa rx
class LoRaRxOptions(SerialOptions):
    #: What the packets carry: "apro" (decoded) or "raw" (published as hex).
    payload: str = "apro"
    #: Radio settings sent on connect (SET key value), e.g. {sf: 7, bw: 250000}. The
    #: receiver starts with WINTER's (protocols/lora_rx.WINTER_RADIO); None = leave them.
    radio: dict[str, int] | None = None
    #: Below this RSSI (dBm) the link shows WAITING ("weak signal").
    min_rssi_dbm: float = -118.0
    stale_after_s: float = 3.0
    publish_frames: bool = False  # a line per packet; keep the debug console usable


@register_plugin("lora_rx")
class LoRaReceiver(AProSource):
    """WINTER LoRa receiver (Feather 32u4 RFM9x): one USB port with every packet and its RSSI/SNR.

    Packets carry APro frames (``payload: apro``), published exactly as the ``apro`` source
    does plus ``rssi_dbm``/``snr_db``. Receiver status and config go out as
    ``telemetry.<name>`` with ``type: status`` / ``config`` (the Radios panel). Commands:
    ``status``, ``config``, ``reset``, ``hello``, ``set`` (key, value), ``raw``.
    """

    Options = LoRaRxOptions

    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self.latest: dict[str, Any] | None = None  # last STAT
        self.config: dict[str, Any] | None = None  # last CFG
        self.last_link: dict[str, Any] | None = None  # rssi/snr of the last packet
        self.messages: list[str] = []
        self._apro_framer = apro.AProFramer()

    def make_framer(self) -> Any:
        return SerialSource.make_framer(self)  # text lines

    def frame_for_display(self, frame: Any) -> str:
        return SerialSource.frame_for_display(self, frame)

    def on_connect(self) -> None:
        super().on_connect()
        for key, value in (self.opts.radio or {}).items():
            self.write(lora.encode_set(key, value))
        self.write(lora.encode_command("hello"))
        self.write(lora.encode_command("config"))

    def parse_frame(self, frame: Any) -> None:
        msg = lora.parse_line(frame.decode("ascii", "replace"))
        if msg is None:
            return
        t = msg["type"]
        if t == "packet":
            self.count("lora_packets")
            link = {"rssi_dbm": msg["rssi_dbm"], "snr_db": msg["snr_db"]}
            self.last_link = link
            if self.opts.payload == "apro":
                for ptype, payload in self._apro_framer.feed(msg["data"]):
                    self._apro_packet(ptype, payload, link)
                self.status.counters["crc_errors"] = self._apro_framer.crc_errors
            else:
                self.emit({"type": "raw", "hex": msg["data"].hex(), **link})
        elif t == "status":
            self.latest = msg
            self.publish("telemetry", msg)
        elif t == "config":
            self.config = msg
            if not msg["radio_ok"]:
                self.count("radio_errors")
                self.log.warning("LoRa receiver: radio not found")
            self.publish("telemetry", msg)
        elif t == "id":
            self.log.info("LoRa receiver: %s %s", msg["model"], msg["firmware"])
        else:  # replies, errors, anything else
            self.messages = (self.messages + [msg["text"]])[-20:]
            if t == "error" or (t == "response" and not msg["ok"]):
                self.log.warning("LoRa receiver: %s", msg["text"])
            self.publish("telemetry", {"type": "message", "text": msg["text"]})

    def _update_health(self) -> None:
        super()._update_health()
        if self.config is not None and not self.config["radio_ok"]:
            self.set_state(State.ERROR, "radio not found (RFM9x)")
            return
        link = self.last_link
        if link is None or self.status.state is not State.OK:
            return
        detail = f"RSSI {link['rssi_dbm']} dBm  SNR {link['snr_db']:.1f} dB"
        if link["rssi_dbm"] < self.opts.min_rssi_dbm:
            self.set_state(State.WAITING, detail + "  (weak signal)")
        else:
            self.set_state(State.OK, detail)

    def handle_command(self, cmd: dict[str, Any]) -> None:
        c = cmd.get("cmd")
        if c in lora.COMMANDS:
            self.write(lora.encode_command(c))
        elif c == "set":
            self.write(lora.encode_set(str(cmd["key"]), int(cmd["value"])))
        else:
            super().handle_command(cmd)


# ------------------------------------------------------------- E32 diversity rx
class DiversityOptions(SerialOptions):
    #: Line ending the Teensy expects after a command.
    eol: str = "\n"
    #: Optional selection mode sent on connect: "auto", "select_a", "select_b".
    start_mode: str | None = None
    #: Ask for the configuration report (CFG) on connect.
    request_config: bool = True
    #: Below this link quality (%) on the selected radio, health shows WAITING.
    min_quality_pct: float = 50.0
    stale_after_s: float = 3.0


@register_plugin("e32_diversity")
class E32DiversityControl(SerialSource):
    """Teensy dual-E32 diversity receiver, control port: link quality + radio selection.

    Connect this to USB serial port #2 of the Teensy. Port #1 carries the
    received packets: configure it as a separate source for the payload
    protocol (e.g. ``type: apro``).

    Publishes ``telemetry.<name>`` (``type: status`` with ``radio_a``/``radio_b``,
    or ``type: message``). Commands: ``select_a``, ``select_b``, ``auto``,
    ``status``, ``reset``, ``config``, ``raw``.
    """

    Options = DiversityOptions

    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self.latest: dict[str, Any] | None = None
        self.messages: list[str] = []  # recent non-status lines (CFG report, replies)
        #: Latest CFG report per radio ("A"/"B"), see protocols/e32_diversity.py.
        self.config: dict[str, dict[str, Any]] = {}

    def on_connect(self) -> None:
        super().on_connect()
        if self.opts.start_mode:
            self.write(div.encode_command(self.opts.start_mode, self.opts.eol))
        if self.opts.request_config:
            self.write(div.encode_command("config", self.opts.eol))

    def parse_frame(self, frame: bytes) -> None:
        pkt = div.parse_line(frame.decode("ascii", "replace"))
        if pkt is None:
            return
        if pkt["type"] != "status":  # config report, command reply, other text
            self.messages = (self.messages + [pkt["text"]])[-20:]
            if pkt["type"] == "config":
                self.config[pkt["radio"]] = pkt
            if pkt["cfg_error"]:
                self.count("cfg_errors")
                self.log.warning("diversity receiver: %s", pkt["text"])
            elif pkt["type"] == "response" and not pkt["ok"]:
                self.log.warning("diversity receiver rejected command: %s", pkt["text"])
            self.publish("telemetry", pkt)
            return
        self.latest = pkt
        self.emit(pkt)

    def _update_health(self) -> None:
        super()._update_health()
        p = self.latest
        if p is None or self.status.state is not State.OK:
            return
        sel = p.get(f"radio_{p['selected'].lower()}", {})
        q = sel.get("quality_pct")
        qa = p.get("radio_a", {}).get("quality_pct")
        qb = p.get("radio_b", {}).get("quality_pct")
        detail = f"{p['mode']} sel={p['selected']}  A {qa}%  B {qb}%"
        cfg_bad = [r for r in ("a", "b") if p.get(f"radio_{r}", {}).get("cfg_error")]
        if cfg_bad:
            self.set_state(State.ERROR, detail + f"  CONFIG FAILED: {','.join(cfg_bad).upper()}")
        elif q is not None and q < self.opts.min_quality_pct:
            self.set_state(State.WAITING, detail + "  (low link quality)")
        else:
            self.set_state(State.OK, detail)

    def handle_command(self, cmd: dict[str, Any]) -> None:
        c = cmd.get("cmd")
        if c in div.COMMANDS:
            self.write(div.encode_command(c, self.opts.eol))
        else:
            super().handle_command(cmd)
