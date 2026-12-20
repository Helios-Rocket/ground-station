"""Simulated devices reachable as ``sim://<device>?param=value`` ports.

Each emits the *real wire format* of the hardware it stands in for, so the
same plugin code path (framing, parsing, CRC checks, recording) is exercised
as on launch day.

Every flight-data device accepts ``stage=sustainer|booster`` (default sustainer):
both stages fly together until separation, then diverge (see ``sim/flight.py``).
Any periodic device also takes ``drop`` (fraction of packets lost) and ``outage=EVERY:LEN``
(silent LEN seconds out of every EVERY) to rehearse a skippy link.

=====================  ===========================================================
``sim://featherweight`` GPS_STAT (+ RX_NOMTK, GS fix) lines. ``rate`` (Hz, 1),
                        ``id``, ``corrupt`` (fraction of lines with a bit flip).
``sim://telebt``        AltOS TELEM lines. ``model`` = mega|mini, ``serial``,
                        ``rate`` (Hz of sensor packets, 10), ``corrupt``.
``sim://apro``          APro binary frames. ``rate`` (Hz, 50), ``noise`` (bytes of
                        garbage injected between frames, 0).
``sim://tracker``       Antenna tracker (the Antenna_Tracker firmware protocol):
                        slews at ``slew`` deg/s, reports POS at ``rate`` Hz (10),
                        ``link`` s link watchdog (0 = off), ``el_min``/``el_max``
                        (deg, ±180; the stepper tracker is 0..180).
``sim://flood``         Valid Featherweight lines at ``rate`` Hz (stress testing).
``sim://e32div``        Control port of the Teensy dual-E32 diversity receiver.
``sim://lora``          WINTER LoRa receiver (Feather RFM9x): APro frames in PKT lines
                        with RSSI/SNR that fall with range, STAT each second. ``rate``
                        (packets/s, 10), ``fail=1`` reports a missing radio.
=====================  ===========================================================
"""

from __future__ import annotations

import logging
import math
import random
import threading
import time
from collections.abc import Callable
from typing import Any

from ..core.transport import FakeSerial
from ..protocols import altos, apro
from ..protocols import e32_diversity as div
from ..protocols import featherweight as fw
from ..protocols import lora_rx as lora
from ..protocols.tracker import TrackerCodec
from .flight import FlightProfile, shared_profile

M_TO_FT = 1 / 0.3048
log = logging.getLogger(__name__)


#: Global rate override for flight-data simulators (config ``sim.rate_hz`` /
#: CLI ``--sim-rate``). Set by :func:`set_rate_override`.
RATE_OVERRIDE: float | None = None


def set_rate_override(rate_hz: float | None) -> None:
    """Make every flight-data simulator opened from now on run at ``rate_hz``."""
    global RATE_OVERRIDE
    RATE_OVERRIDE = rate_hz


class _PeriodicSim(FakeSerial):
    """Runs ``tick()`` at ``rate`` Hz on a background thread while open."""

    #: True for simulators of flight radios; they obey the global rate override.
    flight_data = False

    def __init__(self, params: dict[str, str], timeout: float, default_rate: float):
        super().__init__(timeout=timeout)
        self.params = params
        if self.flight_data and RATE_OVERRIDE:
            self.rate = RATE_OVERRIDE
        else:
            self.rate = float(params.get("rate", default_rate))
        self.corrupt = float(params.get("corrupt", 0.0))
        self.rng = random.Random(params.get("seed", 1))
        #: Skippy link (flight radios): ``drop`` = fraction of packets lost at random;
        #: ``outage=EVERY:LEN`` = silent for LEN s out of every EVERY s (e.g. ``20:4``).
        self.drop = float(params.get("drop", 0.0))
        every, _, length = str(params.get("outage", "")).partition(":")
        self.outage = (float(every), float(length or 0)) if every else None
        self._t_open = time.monotonic()
        #: Which stage this simulated device rides on: ``?stage=sustainer|booster``.
        self.profile: FlightProfile = shared_profile(params.get("stage", "sustainer"))
        self._thr = threading.Thread(target=self._loop, name=f"sim-{type(self).__name__}",
                                     daemon=True)
        self._thr.start()

    def _loop(self) -> None:
        period = 1.0 / self.rate if self.rate > 0 else 0.1
        nxt = time.monotonic()
        while self.is_open:
            try:
                if not self._dropped():
                    self.tick()
            except Exception:  # noqa: BLE001 - a sim bug must not silently kill the device
                log.exception("simulator %s tick failed", type(self).__name__)
            nxt += period
            delay = nxt - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            elif delay < -1.0:
                nxt = time.monotonic()  # fell far behind; don't try to catch up in a burst

    def _dropped(self) -> bool:
        """True when this packet is lost (``drop`` / ``outage`` on a flight radio)."""
        if self.outage and self.outage[0] > 0:
            if (time.monotonic() - self._t_open) % self.outage[0] < self.outage[1]:
                return True
        return bool(self.drop) and self.rng.random() < self.drop

    def tick(self) -> None:
        raise NotImplementedError

    def feed_line(self, line: str) -> None:
        data = line.encode("ascii") + b"\r\n"
        if self.corrupt and self.rng.random() < self.corrupt:
            b = bytearray(data)
            i = self.rng.randrange(max(1, len(b) - 2))
            b[i] ^= 1 << self.rng.randrange(7)
            data = bytes(b)
        self.feed(data)


class FeatherweightSim(_PeriodicSim):
    flight_data = True

    def __init__(self, params: dict[str, str], timeout: float):
        self.id = params.get("id", "simTrk")
        self.n = 0
        super().__init__(params, timeout, default_rate=1.0)

    def _stamp(self) -> str:
        t = time.gmtime()
        frac = f"{time.time() % 1:.3f}"[1:]
        return f"{t.tm_year} {t.tm_mon} {t.tm_mday} {t.tm_hour:02d}:{t.tm_min:02d}:{t.tm_sec:02d}{frac}"

    def gps_line(self, unit: str, lora_id: str, lat: float, lon: float, alt_m: float,
                 vvel: float = 0.0, hvel: float = 0.0) -> str:
        body = (f"@ GPS_STAT 203 {self._stamp()} CRC_OK {unit} {lora_id} Alt {alt_m * M_TO_FT:.0f} "
                f"lt {lat:.5f} ln {lon:.5f} Vel {hvel * M_TO_FT:.0f} 90 {vvel * M_TO_FT:.0f} "
                f"Fix 3 # 14 12 6 2 045_60_41 120_30_35 300_15_28")
        return fw.make_line(body)

    def tick(self) -> None:
        s = self.profile.now()
        self.n += 1
        self.feed_line(self.gps_line("TRK", self.id, s.lat, s.lon, s.alt_msl, s.vvel, s.hvel))
        rssi = -60 - int(s.alt_agl / 100)
        self.feed_line(fw.make_line(
            f"@ RX_NOMTK 202 {self._stamp()} CRC_OK Rx NomTrk {self.id} PkRx {self.n} PkTx "
            f"{self.n} RSSI {rssi} SNR 8 AckRx 0 AckTx 0 RSSI -50 SNR +0 SF 7 frq 915000000 "
            f"trk_B_V 4100 25 C"))
        if self.n % 5 == 1:
            p = self.profile
            self.feed_line(self.gps_line("GS", "simGS", p.lat0 - 0.003, p.lon0 - 0.003, p.alt0))

    def on_write(self, data: bytes) -> None:
        for line in data.decode(errors="replace").splitlines():
            if line.startswith("?state"):
                self.feed_line("+state")
            elif line.startswith("?DT4"):
                self.feed_line("+DT4 Nov 7 2020 18:09:15 freq: 915000000 SF: 7 lora_ID: simGS")


class TeleBTSim(_PeriodicSim):
    flight_data = True

    def __init__(self, params: dict[str, str], timeout: float):
        self.model = params.get("model", "mega")
        self.serial = int(params.get("serial", 4242 if self.model == "mega" else 2121))
        self.n = 0
        self.monitoring = False
        super().__init__(params, timeout, default_rate=10.0)

    def tick(self) -> None:
        if not self.monitoring:
            return
        s = self.profile.now()
        tick = int(s.t * 100)
        state = {"pad": "pad", "boost": "boost", "coast": "coast", "drogue": "drogue",
                 "main": "main", "landed": "landed"}[s.phase]
        if self.model == "mega":
            pkt = altos.build_mega_kalman(self.serial, tick, state, s.alt_agl, s.vvel, s.accel)
        else:
            pkt = altos.build_mini3(self.serial, tick, state, s.alt_agl, s.vvel, s.accel)
        rssi = -55 - s.alt_agl / 150
        self.feed_line(altos.make_telem_line(pkt, rssi_dbm=rssi))
        self.n += 1
        if self.model == "mega" and self.n % 2 == 0:  # IMU packet: tilt + gyro
            spin = self.profile.spin_dps if s.phase == "boost" else 0.0
            imu = altos.build_mega_imu(self.serial, tick, s.tilt, accel_g=(0, 0, s.accel / 9.80665 + 1),
                                       gyro_dps=(0.0, 0.0, spin))
            self.feed_line(altos.make_telem_line(imu, rssi_dbm=rssi))
        if self.model == "mega" and self.n % int(max(1, self.rate)) == 0:
            loc = altos.build_location(self.serial, tick, s.lat, s.lon, s.alt_msl, nsats=10,
                                       climb_mps=s.vvel, speed_mps=s.hvel)
            self.feed_line(altos.make_telem_line(loc, rssi_dbm=rssi))

    def on_write(self, data: bytes) -> None:
        for line in data.decode(errors="replace").splitlines():
            parts = line.split()
            if parts[:1] == ["m"] and len(parts) == 2:
                self.monitoring = parts[1] != "0"


class AProSim(_PeriodicSim):
    flight_data = True

    def __init__(self, params: dict[str, str], timeout: float):
        self.noise = int(params.get("noise", 0))
        super().__init__(params, timeout, default_rate=50.0)

    def tick(self) -> None:
        s = self.profile.now()
        phase_idx = ["pad", "boost", "coast", "drogue", "main", "landed"].index(s.phase)
        t_ms = int(s.t * 1000) & 0xFFFFFFFF
        frame = apro.encode_telemetry(t_ms, s.alt_agl, s.vvel, s.accel, s.lat, s.lon, phase_idx)
        frame += apro.encode_attitude(t_ms, s.q, (0.0, 0.0, 0.0))
        if self.noise:
            frame = bytes(self.rng.randrange(256) for _ in range(self.noise)) + frame
        self.feed(frame)


class LoRaRxSim(_PeriodicSim):
    """The WINTER LoRa receiver (``firmware/WINTER_LoRa_Receiver``) hearing the sustainer."""

    flight_data = True

    def __init__(self, params: dict[str, str], timeout: float):
        self.radio = dict(lora.WINTER_RADIO)
        self.radio_ok = params.get("fail", "0") in ("0", "")
        self._boot = time.monotonic()
        self._rx_buf = b""
        self.rx = 0
        self.last_pkt: float | None = None
        self.last_rssi: int | None = None
        self.last_snr: float | None = None
        self._next_stat = self._boot + 1.0
        self._n = 0
        self._lock = threading.Lock()
        super().__init__(params, timeout, default_rate=10.0)
        self.feed_line("ID HELIOS-LORA-RX 1.0")
        self.feed_line(lora.format_config(self.radio, self.radio_ok))

    def _ms(self, t: float) -> int:
        return int((t - self._boot) * 1000)

    def _dropped(self) -> bool:
        return False  # STAT keeps coming in an outage; tick() drops packets itself

    def _link(self, alt_m: float) -> tuple[int, float]:
        rng_m = max(alt_m, 0.0) + 300.0  # the pad is a few hundred metres off
        rssi = -45.0 - 20.0 * math.log10(rng_m / 100.0) + self.rng.gauss(0, 1.5)
        rssi = max(-130.0, rssi)
        snr = max(-18.0, min(12.0, (rssi + 118.0) / 2.5 + self.rng.gauss(0, 0.5)))
        return round(rssi), snr

    def tick(self) -> None:
        now = time.monotonic()
        lines = []
        if self.radio_ok and not super()._dropped():
            s = self.profile.now()
            phase_idx = ["pad", "boost", "coast", "drogue", "main", "landed"].index(s.phase)
            t_ms = int(s.t * 1000) & 0xFFFFFFFF
            frame = apro.encode_telemetry(t_ms, s.alt_agl, s.vvel, s.accel, s.lat, s.lon, phase_idx)
            if self._n % 2:
                frame = apro.encode_attitude(t_ms, s.q, (0.0, 0.0, 0.0))
            self._n += 1
            rssi, snr = self._link(s.alt_agl)
            with self._lock:
                self.rx += 1
                self.last_pkt, self.last_rssi, self.last_snr = now, rssi, snr
            lines.append(lora.format_packet(rssi, snr, frame))
        if now >= self._next_stat:
            self._next_stat = now + 1.0
            lines.append(self._stat(now))
        for line in lines:
            self.feed_line(line)

    def _stat(self, now: float) -> str:
        with self._lock:
            last = None if self.last_pkt is None else int((now - self.last_pkt) * 1000)
            return lora.format_status(self._ms(now), self.rx, last, self.last_rssi,
                                      self.last_snr, -112 + self.rng.randrange(-3, 4))

    def on_write(self, data: bytes) -> None:
        self._rx_buf += data
        *lines, self._rx_buf = self._rx_buf.split(b"\n")
        for raw in lines:
            toks = raw.decode(errors="replace").split()
            if not toks:
                continue
            cmd = toks[0].upper()
            if cmd == "HELLO":
                self.feed_line("ID HELIOS-LORA-RX 1.0")
            elif cmd == "CFG":
                self.feed_line(lora.format_config(self.radio, self.radio_ok))
            elif cmd in ("?", "STATUS"):
                self.feed_line(self._stat(time.monotonic()))
            elif cmd == "RESET":
                with self._lock:
                    self.rx, self.last_pkt, self.last_rssi, self.last_snr = 0, None, None, None
                self.feed_line("OK stats cleared")
            elif cmd == "SET" and len(toks) == 3 and toks[1] in self.radio:
                try:
                    self.radio[toks[1]] = int(toks[2], 0)
                except ValueError:
                    self.feed_line(f"ERR bad value {toks[2]}")
                    continue
                self.feed_line(f"OK set {toks[1]}")
                self.feed_line(lora.format_config(self.radio, self.radio_ok))
            else:
                self.feed_line(f"ERR unknown command {raw.decode(errors='replace').strip()}")


class TrackerSim(_PeriodicSim):
    """Simulated pan/tilt tracker speaking the ``firmware/Antenna_Tracker`` protocol.

    Params: ``slew`` deg/s, ``az``/``el`` start, ``link`` link timeout s (0 off,
    the default), ``rate`` POS Hz, ``el_min``/``el_max`` elevation limits (deg).
    """

    STATES = ("disabled", "idle", "moving", "homing", "nolink", "limit", "fault")

    def __init__(self, params: dict[str, str], timeout: float):
        self.codec = TrackerCodec()
        self.slew = float(params.get("slew", 60.0))
        self.az = float(params.get("az", 0.0))
        self.el = float(params.get("el", 0.0))
        self.link = float(params.get("link", 0.0))
        self.target = (self.az, self.el)
        self.north = 0.0  # azimuth of pan 0 (ZERO moves it, as in the firmware)
        self.enabled = False
        self.homing = False
        self.limited = False
        self.settings: dict[str, str] = {
            "name": "sim", "north": "0", "rate": params.get("rate", "10"),
            "link_timeout": str(self.link), "el.min": params.get("el_min", "-180"),
            "el.max": params.get("el_max", "180")}
        self._last = self._last_rx = time.monotonic()
        self._lock = threading.Lock()
        self._rx = b""
        super().__init__(params, timeout, default_rate=10.0)
        self.feed_line("ID HELIOS-TRACKER sim 1 sim")

    def _state(self, now: float) -> str:
        if not self.enabled:
            return "disabled"
        if self.homing:
            return "homing"
        if self.link > 0 and now - self._last_rx > self.link:
            return "nolink"
        d_az = (self.target[0] - self.az + 540) % 360 - 180
        if abs(d_az) > 0.01 or abs(self.target[1] - self.el) > 0.01:
            return "moving"
        return "limit" if self.limited else "idle"

    def _pos(self, now: float) -> str:
        return (f"POS {self.az:.2f} {self.el:.2f} {self._state(now)} "
                f"{self.target[0]:.2f} {self.target[1]:.2f}")

    def tick(self) -> None:
        now = time.monotonic()
        dt, self._last = now - self._last, now
        with self._lock:
            if self._state(now) in ("moving", "homing"):
                step = self.slew * dt
                d_az = (self.target[0] - self.az + 540) % 360 - 180  # shortest way round
                d_el = self.target[1] - self.el
                self.az = (self.az + max(-step, min(step, d_az))) % 360
                self.el += max(-step, min(step, d_el))
                if self.homing and abs(d_az) <= step and abs(d_el) <= step:
                    self.homing = False
            line = self._pos(now)
        self.feed_line(line)

    def _two(self, toks: list[str]) -> tuple[float, float] | None:
        try:
            return float(toks[1]), float(toks[2])
        except (IndexError, ValueError):
            return None

    def on_write(self, data: bytes) -> None:
        self._rx += data
        *lines, self._rx = self._rx.split(b"\n")
        for raw in lines:
            text = raw.decode(errors="replace").strip()
            toks = text.split()
            if not toks:
                continue
            cmd = toks[0].upper()
            now = time.monotonic()
            with self._lock:
                self._last_rx = now
                out = self._command(cmd, toks, now)
            for line in out:
                self.feed_line(line)

    def _command(self, cmd: str, toks: list[str], now: float) -> list[str]:
        if cmd == "HELLO":
            return [f"ID HELIOS-TRACKER sim 1 {self.settings['name']}"]
        if cmd == "STATUS":
            return [self._pos(now)]
        if cmd == "ENABLE":
            self.enabled, self.target = True, (self.az, self.el)
        elif cmd == "DISABLE":
            self.enabled, self.homing = False, False
        elif cmd in ("HOME", "POINT", "JOG", "AXES"):
            if not self.enabled:
                return ["ERR disabled"]
            if cmd == "HOME":
                self.target, self.homing = (0.0, 0.0), True
            else:
                v = self._two(toks)
                if v is None:
                    return [f"ERR {cmd} needs two numbers"]
                if cmd == "JOG":
                    v = (self.target[0] + v[0], self.target[1] + v[1])
                lo, hi = float(self.settings["el.min"]), float(self.settings["el.max"])
                el = max(lo, min(hi, v[1]))
                self.limited = el != v[1]
                az = v[0] + self.north if cmd == "AXES" else v[0]  # AXES: pan from the zero
                self.target = (az % 360, el)
                if cmd in ("POINT", "AXES"):
                    return []
        elif cmd == "STOP":
            self.target, self.homing = (self.az, self.el), False
        elif cmd == "ZERO":
            v = self._two(toks)
            if v is None:
                return ["ERR ZERO needs az el"]
            self.north = (self.north + v[0] - self.az) % 360
            self.az, self.el = v[0] % 360, v[1]
            self.target = (self.az, self.el)
        elif cmd == "RESET":
            self.enabled, self.homing, self.target = False, False, (self.az, self.el)
            return [f"ACK {cmd}", "ID HELIOS-TRACKER sim 1 sim"]
        elif cmd in ("SET", "GET"):
            key = toks[1].lower() if len(toks) > 1 else ""
            if key not in self.settings:
                return ["ERR unknown key"]
            if cmd == "SET":
                if len(toks) < 3:
                    return ["ERR bad value"]
                self.settings[key] = " ".join(toks[2:])
                if key == "link_timeout":
                    self.link = float(self.settings[key])
            return [f"CFG {key} {self.settings[key]}"]
        elif cmd == "CONFIG":
            return [f"CFG {k} {v}" for k, v in self.settings.items()]
        elif cmd in ("SAVE", "DEFAULTS"):
            pass
        else:
            return ["ERR unknown command"]
        return [f"ACK {cmd}"]


class FloodSim(_PeriodicSim):
    """Emits batches of valid Featherweight lines to reach very high line rates."""

    def __init__(self, params: dict[str, str], timeout: float):
        self.target_rate = float(params.get("rate", 10_000))
        self.sent = 0
        self._line = (fw.make_line(
            "@ GPS_STAT 203 2026 12 15 12:00:00.000 CRC_OK TRK flood Alt 5000 lt 32.99000 "
            "ln -106.97000 Vel 0 0 0 Fix 3 # 10 8 6 2") + "\r\n").encode()
        params = {**params, "rate": "100"}  # tick at 100 Hz, emit rate/100 lines per tick
        super().__init__(params, timeout, default_rate=100.0)
        self.max_buffer = 256 << 20

    def tick(self) -> None:
        n = max(1, int(self.target_rate / 100))
        self.feed(self._line * n)
        self.sent += n


class E32DiversitySim(_PeriodicSim):
    """Control port of the Teensy dual-E32 diversity receiver, mimicking
    ``firmware/E32_Diversity_Receiver`` (status format, replies, CFG report,
    link-quality EMA starting at 0, AUTO switching with 10-point hysteresis).

    Params: ``rate`` (status lines/s, 2 like the firmware), ``loss_a`` / ``loss_b``
    (packet loss fraction per radio, 0.02 / 0.08), ``pkt_rate`` (packets/s heard,
    10), ``cfgfail`` (``a`` or ``b``: that radio's config read-back fails).
    """

    def __init__(self, params: dict[str, str], timeout: float):
        self.loss = {"A": float(params.get("loss_a", 0.02)), "B": float(params.get("loss_b", 0.08))}
        self.pkt_rate = float(params.get("pkt_rate", 10))
        self.cfgfail = params.get("cfgfail", "").upper()
        self.auto, self.sel = True, "A"
        self.t0 = time.monotonic()
        self._lock = threading.Lock()
        self._rx = b""
        self._reset()
        super().__init__(params, timeout, default_rate=2.0)
        self._print_config()  # the firmware prints its config report at boot

    def _reset(self) -> None:
        # resetStats(): quality back to 0, counters cleared, never received.
        self.stats = {r: {"rx": 0, "miss": 0, "q": 0.0, "last": None} for r in "AB"}

    def _now_ms(self) -> int:
        return int((time.monotonic() - self.t0) * 1000)

    def _status(self) -> str:
        now_ms = self._now_ms()
        radios = {r: {"q": st["q"] * 100, "rx": st["rx"], "miss": st["miss"],
                      "last_ms": None if st["last"] is None else now_ms - st["last"],
                      "cfg_error": r == self.cfgfail} for r, st in self.stats.items()}
        return div.format_status(now_ms, "AUTO" if self.auto else "FORCED", self.sel, radios)

    def _print_config(self) -> None:
        for r, base in (("A", 862), ("B", 900)):
            chan = 915 - base
            sent = bytes([0x00, 0x00, 0x3A, chan, 0x44])
            ok = r != self.cfgfail
            self.feed_line(div.format_config(r, ok, 915, chan, sent,
                                             b"\xc0" + sent if ok else None))

    def _auto_select(self) -> None:
        other = "B" if self.sel == "A" else "A"
        if self.auto and self.stats[other]["q"] > self.stats[self.sel]["q"] + 0.10:
            self.sel = other

    def tick(self) -> None:
        now_ms = self._now_ms()
        with self._lock:
            for _ in range(max(1, int(self.pkt_rate / self.rate))):
                for r, st in self.stats.items():
                    got = self.rng.random() >= self.loss[r]
                    st["rx" if got else "miss"] += 1
                    st["q"] += 0.10 * ((1.0 if got else 0.0) - st["q"])
                    if got:
                        st["last"] = now_ms
                self._auto_select()
            line = self._status()
        self.feed_line(line)

    def on_write(self, data: bytes) -> None:
        self._rx += data.replace(b"\r", b"\n")
        *lines, self._rx = self._rx.split(b"\n")
        for raw in lines:
            cmd = raw.decode(errors="replace").strip().upper()
            with self._lock:
                if cmd in ("A", "1", "B", "2"):
                    self.auto, self.sel = False, "A" if cmd in ("A", "1") else "B"
                    reply = f"OK forced {self.sel}"
                elif cmd in ("AUTO", "0"):
                    self.auto = True
                    self._auto_select()
                    reply = "OK auto"
                elif cmd in ("?", "STATUS"):
                    reply = self._status()
                elif cmd == "CFG":
                    reply = None
                elif cmd == "RESET":
                    self._reset()
                    reply = "OK stats cleared"
                elif cmd:
                    reply = "ERR commands: A, B, AUTO, ?, CFG, RESET"
                else:
                    continue
            if cmd == "CFG":
                self._print_config()
            else:
                self.feed_line(reply)


SIM_DEVICES: dict[str, Callable[[dict[str, str], float], FakeSerial]] = {
    "featherweight": FeatherweightSim,
    "telebt": TeleBTSim,
    "apro": AProSim,
    "tracker": TrackerSim,
    "flood": FloodSim,
    "e32div": E32DiversitySim,
    "lora": LoRaRxSim,
}


def create_sim_device(name: str, params: dict[str, Any], timeout: float = 0.1) -> FakeSerial:
    try:
        cls = SIM_DEVICES[name]
    except KeyError:
        raise ValueError(f"unknown sim device {name!r}; known: {sorted(SIM_DEVICES)}") from None
    return cls(params, timeout)
