# Device protocols

Status legend: ✅ implemented from vendor docs · ⚠️ implemented, verify on hardware ·
🚧 placeholder (spec TBD)

## Featherweight GPS Tracker ground station: ✅

Source: Featherweight's `gs_data_cmds_2020nov15.xlsx` (linked from the GPS Tracker product page).
Code: [protocols/featherweight.py](../src/helios_gs/protocols/featherweight.py).

- USB serial **115200 8N1**, no flow control.
- Space-separated ASCII lines: `@ TYPE LEN YYYY MM DD HH:MM:SS.sss … CRC: XXXX`
- Trailing **CRC-16/BUYPASS** (poly 0x8005, init 0, no reflection) over the text from `@` to the
  last non-space character before the CRC. The spreadsheet is ambiguous about whether the
  `CRC:` label is included, so both variants are accepted. ⚠️ Confirm which one with a real
  capture.
- `CRC_OK` / `CRC_ERR` inside the packet is the **radio link** CRC, reported as `link_crc_ok`.
- Lines beginning with `FWT` are Bluetooth-module traffic and are ignored.

| Packet | Decoded as |
|---|---|
| `GPS_STAT` | `unit` (TRK = tracker, GS = ground station, FND = found), `lora_id`, `alt_ft`/`alt_m`, `lat`, `lon`, `hvel_fps`, `heading_deg`, `vvel_fps`, `fix` (0/2/3), `sats`, satellite triplets. Positions: TRK/FND → `position.<name>`, GS → `position.<name>.gs` |
| `RX_NOMTK`, `RX_FOUND`, `RLY_DIST`, `TX_STAT`, `RX_COORD`, … | generic `Label value` extraction (`pkrx`, `rssi`, `rssi_2`, `snr`, `sf`, …) |
| `+state`, `+save`, `+DT4` | `type: RESPONSE` |

Commands (plugin command → wire): `set_state` → `?state NN` (08 = monitor without acks),
`set_freq` → `set freq <Hz>`, `info` → `?DT4`, `raw` → anything.

## Altus Metrum TeleBT / TeleDongle (TeleMega, TeleMini): ⚠️

Source: <https://altusmetrum.org/AltOS/doc/telemetry.html>.
Code: [protocols/altos.py](../src/helios_gs/protocols/altos.py).

- The receiver prints `TELEM <hex>`, where hex = `[len][32-byte packet][rssi][lqi/status][checksum]`.
  `rssi` is signed, dBm = rssi/2 − 74. Status bit 7 = radio CRC OK.
  checksum = (0x5a + Σ bytes[1:-1]) & 0xff.
- Header: `serial` u16, `tick` u16 (1/100 s), `type` u8, little-endian.
- Decoded types: 0x01–0x03 legacy sensor, 0x04 config, 0x05 GPS location, 0x06 satellites,
  0x07 companion, 0x08/0x12/0x13/0x14 TeleMega IMU, 0x09/0x15 TeleMega Kalman+voltages,
  0x0A/0x0B TeleMetrum v2, 0x11 TeleMini v3. Unknown types are kept as hex.
- Engineering units: `height_m`, `speed_mps` (raw/16), `accel_mps2` (raw/16), `pres_pa` (raw/10),
  `temp_c` (raw/100), lat/lon (raw/1e7), and the flight `state` name.

⚠️ **Verify on hardware:**
1. The receiver setup commands. Defaults are `m 0` (stop), `c F <kHz>` (frequency) and `m 20`
   (monitor 32-byte packets), recalled from AltOS's `AltosLink`. All three are configurable
   (`stop_command`, `freq_command`, `monitor_command`), and the Debug tab can send anything raw.
2. TeleMega battery/pyro voltage scaling: the documented divider formula is used.
3. TeleMega IMU packets (0x08/0x12–0x14): gyro rates are converted assuming an MPU-6000 at
   ±2000 °/s (`gyro_dps`). Accelerometer and magnetometer stay raw. `orient_deg` (tilt from
   vertical) drives the navball as **TILT ONLY**; the packet doesn't carry a full attitude.
4. Wire-format limits: GPS altitude is int16 (±32 km) and climb rate is int16 cm/s (±327 m/s).
   Faster climbs saturate in the packet itself.

The COTS AltOS software (AltosUI) can't share the TeleBT port with us. If you want AltosUI as a
backup, run it on a second laptop or plug the TeleBT into that machine.

## APro ("Arjun protocol"): WINTER, Eos telemetry: 🚧

Code: [protocols/apro.py](../src/helios_gs/protocols/apro.py). This is a generic, robust
placeholder so the pipeline is built and tested now:

```
0xA5 0x5A | type u8 | length u16 LE | payload | CRC-16/CCITT-FALSE u16 LE (over type+length+payload)
```

The framer resynchronises on garbage and on split or corrupt frames (tested byte by byte). Type
0x01 is a placeholder telemetry struct `<IfffffB`: `time_ms, height_m, speed_mps, accel_mps2,
lat, lon, state`. Type 0x02 is a placeholder attitude message `<I4f3f>`: `time_ms`, quaternion
`w, x, y, z` (body→ENU, body +Z = nose, see [core/attitude.py](../src/helios_gs/core/attitude.py)),
body rates `x, y, z` in deg/s. It feeds the navball and 3D view. **When the real spec exists**, update `DECODERS` and, if the framing differs,
`AProFramer`.

## Teensy dual-E32 diversity receiver (WINTER link): ✅

Firmware: [firmware/E32_Diversity_Receiver/E32_Diversity_Receiver.ino](../firmware/E32_Diversity_Receiver/E32_Diversity_Receiver.ino).
Parser: [protocols/e32_diversity.py](../src/helios_gs/protocols/e32_diversity.py), plugin
`e32_diversity`. The parser and the simulator (`sim://e32div`) follow the firmware's
`printStatus` / `printConfig` / `handleCommand` exactly. **If you change those functions,
update the parser and its tests too.**

Hardware: a Teensy 3.2 with two Ebyte E32 LoRa modules (A = E32-900T20D on Serial1, B =
E32-915T20D on Serial2). In Teensyduino **Dual Serial** USB mode it appears as **two serial
ports**:

| Port | Content | Plugin |
|---|---|---|
| #1 `Serial` (data) | Over-the-air packets. The selected radio's copy goes out immediately; the other radio's copy goes out when the 40 ms match window closes, if the selected radio missed it. | payload protocol, e.g. `apro` |
| #2 `SerialUSB1` (control) | Status every 500 ms, the config report, command replies | `e32_diversity` |

Control-port output (lines end `\r\n`):

```
ms=12345 mode=AUTO sel=A | A q=98.5% rx=120 miss=2 last=350ms | B(cfg!) q=0.0% rx=0 miss=7 last=-
CFG A OK 915MHz chan=53 sent: 00 00 3A 35 44  read: C0 00 00 3A 35 44
CFG B FAIL 915MHz chan=15 sent: 00 00 3A 0F 44  read: (no reply)
CFG B FAIL: 960 MHz is outside this module's range, not written
OK forced A        OK auto        OK stats cleared        ERR commands: A, B, AUTO, ?, CFG, RESET
```

- `mode` is `AUTO` or `FORCED`.
- `(cfg!)` after a radio's letter means its startup configuration read-back failed. The plugin
  marks this as ERROR (NO-GO), and the radio's stats are still shown.
- `q` is **link quality**, not RSSI (E32 modules can't report RSSI over UART). It's a moving
  average (α = 0.1) of whether that radio caught each packet that either radio heard. It
  **starts at 0 %** after boot or RESET, so expect WAITING ("low link quality") until packets
  flow.
- `last=-` means the radio has never received a packet.
- AUTO switches radios when the other one is more than 10 points better.

| Plugin command | Wire | Reply |
|---|---|---|
| `select_a` / `select_b` | `A` / `B` | `OK forced A` / `OK forced B` |
| `auto` | `AUTO` | `OK auto` |
| `status` | `?` | a status line |
| `reset` | `RESET` | `OK stats cleared` |
| `config` | `CFG` | two `CFG …` lines (also printed at boot, and requested on connect) |

The firmware also accepts `1`/`2`/`0` and `STATUS`, is case-insensitive, and ends a command at
`\r` or `\n`.

**Constraints this link puts on the payload protocol (APro):**
- The E32 sends at most **58 bytes** per over-the-air packet, so keep each APro frame ≤ 58 bytes.
  The placeholder telemetry frame is 32 bytes.
- The firmware ends a packet after **2 ms** of UART silence (`PACKET_GAP_US`), and USB serial
  doesn't preserve packet boundaries. The payload must be **self-framing** (sync + length + CRC,
  as APro is).
- **Packets must be more than 40 ms apart** (`MATCH_WINDOW_MS`). Copies from the two radios
  that arrive within 40 ms are treated as the same packet. If packets are closer together, a
  packet that only the non-selected radio caught can be paired with the wrong packet and
  dropped. At the default 2.4 kbps air rate this happens naturally: a 32-byte frame takes
  roughly 100–150 ms of airtime, which also caps the link at **roughly 5–8 packets/s**. If you
  raise `OTA_AIR_RATE` (e.g. to 19.2k), check that packet spacing stays above 40 ms or reduce
  `MATCH_WINDOW_MS`.
- Both radios and the transmitter must match: the same actual frequency (the sketch derives
  each module's channel from `FREQ_BASE_MHZ`; verify against the datasheets), address, air data
  rate and FEC setting.

## Antenna tracker: ✅

Firmware: [firmware/Antenna_Tracker/Antenna_Tracker.ino](../firmware/Antenna_Tracker/Antenna_Tracker.ino)
(Alfredo NoU2 / ESP32). Codec: [protocols/tracker.py](../src/helios_gs/protocols/tracker.py).
Simulator: `sim://tracker` speaks the same protocol.

USB serial at 115200 baud. Lines of ASCII ending in `\n`, case-insensitive. Angles are in
degrees: azimuth clockwise from **true** north, elevation above the horizon.

| GS → tracker | | Tracker → GS | |
|---|---|---|---|
| `HELLO` | sent on connect | `ID HELIOS-TRACKER <fw> <proto> <name>` | reply, also sent at boot |
| `ENABLE` / `DISABLE` | motors on/off; ENABLE clears a fault | `POS <az> <el> <state> <taz> <tel>` | position, state and target (10 Hz) |
| `POINT <az> <el>` | 2 dp; no ACK, `POS` confirms it | `ACK <cmd>` | accepted |
| `AXES <pan> <tilt>` | the axes themselves (testing); no ACK | `ERR <text>` | rejected, or a fault |
| `STOP` | stop where it is | | |
| `JOG <daz> <del>` | move by that much | `CFG <key> <value>` | a setting |
| `HOME` | find home switches, go to park | `# <text>` | comment / help |
| `ZERO <az> <el>` | "it points at az/el right now" | | |
| `STATUS` | `POS` now; the station's heartbeat | | |
| `SET k v` / `GET k` / `CONFIG` | settings | | |
| `SAVE` / `DEFAULTS` / `RESET` | to flash / factory / reboot | | |

States: `disabled`, `idle` (on target), `moving`, `homing`, `nolink`, `limit` (the target was
out of reach, so it went to the nearest reachable point) and `fault`.

**Safety.**
- The tracker boots disabled.
- **Link watchdog:** if nothing arrives from the station for `link_timeout` seconds (default
  3 s), the tracker holds still in state `nolink`.
- The station plugin sends `STATUS` whenever it hasn't sent anything for `heartbeat_s`
  (default 1 s).
- Every target is clamped to the axis limits.

**Axes.** Each axis is configured with `SET` and kept with `SAVE`. The `kind` setting picks
the drive:
- `servo`: a hobby servo on servo port 1–4. This is the default (az = port 1, el = port 2).
- `enc`: a DC motor on motor port 1–6 with a quadrature encoder, closed loop with PID and an
  optional home switch.
- `pot`: a DC motor with a potentiometer on an ADC pin.

Motion is speed- and acceleration-limited.

Default mount: two servos that each turn −180…+180°. `servo_lo`/`servo_hi` are the axis angles
at `us_min`/`us_max` (default 540/2300 µs; set these to your servos' pulse range). The soft
limits `min`/`max` are separate and can be narrower:
- Pan: −180…180, so every azimuth is reachable.
- Tilt: 0…180, from the horizon through the zenith (90) to the far horizon. The servo's centre
  is the horizon.

**Flip.** Turning the pan 180° and tipping the tilt over the zenith points the antenna the same
way, but the tilt swings over the top to get there. So with a flip, a change of azimuth alone
moves the elevation axis. The `flip` setting:
- `0`: never flip.
- `1` (default): flip only for a direction that can't be reached any other way. A pan with only
  180° of travel needs this. With a full-turn pan it never happens, so changing azimuth never
  moves the tilt. Crossing the pan's end stop means the pan unwinds the long way round.
- `2`: also flip to save that long pan swing at the end stop.

Run `CONFIG` on the tracker for every setting.

**Setting one up** (Serial Monitor at 115200, or the send box in the Debug tab):
1. `CONFIG` to see the settings. Then set the axis kind, ports, limits and pulse range for your
   mount, for example `SET el.us_max 2400`, and send `SAVE`.
2. `ENABLE`, then `POINT` at something you know the direction of (or `JOG` onto it).
3. Send `ZERO <its az> <its el>`, then `SAVE`. This stores `north` and the trims.
   Encoder axes lose their position at power-off: use `HOME`, or `ZERO` again.

The station side: `heartbeat_s` (TrackerOptions), and the commands `stop`, `jog`
(daz, del), `zero` (az, el) and `setting` (key[, value]). Replies show up as `device_id`,
`device_target` and `settings` in `tracker.<name>`. For a different tracker, subclass
`TrackerCodec` and set `codec: my_module:MyCodec`.

`az_offset` corrects misalignment for auto-aim on the station side, and `el_min`/`el_max` clamp
every command before it is sent. The firmware's `north`, set by `ZERO`, does the same job in
the tracker. Use one of them, not both.

## Open questions for the hardware teams

1. Tracker mechanics: servo or DC motor + encoder/pot per axis, gear ratios, travel, home switches.
2. APro framing and message set (WINTER and Eos), plus the Eos OTA telemetry/control protocol.
   Diversity receiver: confirm the `FREQ_BASE_MHZ` channel bases (862 / 900 MHz) against the E32 datasheets.
3. Which USB-serial chip each device uses (for stable `hwgrep://` names), and which TeleBT
   listens to which vehicle.
4. Radio frequencies per vehicle (TeleMini, TeleMega, Featherweight).
5. Whether the Featherweight GS should be put in monitor mode (`?state 08`) on connect.
6. Tracker site coordinates: surveyed, or taken from the Featherweight GS's own GPS
   (`location_topic: position.<fw>.gs`).
