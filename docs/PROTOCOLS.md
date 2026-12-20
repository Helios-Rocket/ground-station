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

## WINTER LoRa receiver (Feather 32u4 RFM9x): ✅

Firmware: [firmware/WINTER_LoRa_Receiver](../firmware/WINTER_LoRa_Receiver/src/main.cpp)
(PlatformIO). Parser: [protocols/lora_rx.py](../src/helios_gs/protocols/lora_rx.py), plugin
`lora_rx`. The parser and the simulator (`sim://lora`) follow the firmware's print functions.
**If you change those functions, update the parser and its tests too.**

Hardware: an Adafruit Feather 32u4 RFM9x (900 MHz), with the RFM95 on CS 8, RST 4, IRQ 7. It
shows up as **one** USB serial port. It boots with **WINTER's radio settings** (from its
working C driver): 915 MHz, SF7, 250 kHz bandwidth, CR 4/5, preamble 12, explicit header,
CRC off. The one unknown is WINTER's **sync word**. The receiver uses 0x12, the SX127x and
LoRa-library default. If nothing arrives, try 0x34 with `SET sync 0x34`, or set it in the
config (`radio: {sync: 0x34}`). The SX1276 is the same chip on both ends, so no E32 imitation
is needed.

Output (lines end `\r\n`):

```
ID HELIOS-LORA-RX 1.0
CFG freq=915000000 sf=7 bw=250000 cr=5 pre=12 sync=0x12 crc=0 iq=0     (radio=FAIL if no RFM9x)
PKT -78 9.25 32 A55A0118...       a packet: RSSI dBm, SNR dB, length, payload hex
STAT ms=12345 rx=120 last=350 rssi=-78 snr=9.25 noise=-110            every second
OK set sf        OK stats cleared        ERR ...
```

- In `STAT`, `last` is the number of ms since the last packet. `last`, `rssi` and `snr` read
  `-` until the first packet. `noise` is the channel RSSI between packets, the noise floor.
- Each packet's payload goes through the APro framer (`payload: apro`, the default). The
  telemetry is published exactly as the `apro` source publishes it, with `rssi_dbm` and
  `snr_db` added. Set `payload: raw` to publish each packet as hex instead, which helps while
  WINTER's real packet format is pinned down.
- The plugin is WAITING ("weak signal") while the last packet's RSSI is below
  `min_rssi_dbm` (default −118). It is ERROR when the receiver reports `radio=FAIL`.

| Plugin command | Wire | Reply |
|---|---|---|
| `status` | `?` | a `STAT` line |
| `config` | `CFG` | a `CFG` line (also printed at boot, and requested on connect) |
| `reset` | `RESET` | `OK stats cleared` |
| `hello` | `HELLO` | the `ID` line |
| `set` (key, value) | `SET <key> <value>` | `OK set <key>`, then `CFG` |

The `SET` keys are `freq` (Hz), `sf` (6–12), `bw` (Hz), `cr` (5–8, meaning 4/5–4/8), `pre`,
`sync`, `crc` (0/1) and `iq` (0/1). Values may be decimal or `0x…`. Settings last until the
receiver resets. The plugin's `radio` option sends them again on every connect.

Upload: `cd firmware/WINTER_LoRa_Receiver && pio run -t upload`. If the port isn't found,
double-tap the Feather's reset button and run the upload again within 8 s.

## Teensy dual-E32 diversity receiver (WINTER link, future option): ✅

**Not flying at the moment.** WINTER is received by the Feather LoRa receiver above. The
firmware, plugin (`e32_diversity`), simulator and tests stay in the repo so this setup can come
back. In the configs the entry is commented out as `sustainer_winter_div`.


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

**Using it for WINTER again** would mean WINTER imitating an E32. WINTER's settings (see the
LoRa receiver above) can't be set on an E32, which only offers six "air data rate" presets.
- The default 2.4k preset was measured as **500 kHz, SF11, CR 4/5**
  ([IOSR-JVSP paper](https://www.iosrjournals.org/iosr-jvlsi/papers/vol10-issue2/Series-1/D10022534.pdf)).
  If the other presets also use 500 kHz (an inference from their speeds), the faster ones are
  SF10 (4.8k), SF9 (9.6k) and SF7 (19.2k).
- Ebyte documents neither the sync word nor the packet format. E32s also apply "a fixed
  encryption setting"
  ([Wolles Elektronikkiste](https://wolles-elektronikkiste.de/en/using-lora-with-the-ebyte-e220-e22-and-e32-series)).

So WINTER would have to imitate an E32 exactly. Nobody has published how to, so measure it with
[firmware/E32_Beacon](../firmware/E32_Beacon/E32_Beacon.ino). It runs on the Teensy with radio
A, and sends three known packets (all 0x00, all 0xFF, 0x00…0x1F) once a second:

1. Beacon on 2.4k (type `2`). Set WINTER's SX1276 to **receive** at 915 MHz, 500 kHz, SF11,
   CR 4/5, explicit header, CRC check off, and try sync word 0x12, then 0x34. Print every
   packet: length, bytes, RSSI.
2. Nothing heard? Try implicit header with lengths 16 and 32, then the other SFs and
   bandwidths. FEC (`F` on the beacon) may change the coding rate.
3. Once packets arrive, compare them with what was sent. The all-0x00 packet *is* the
   scrambling pattern, if it's a fixed XOR. The other two confirm it, and show any added
   header or length byte.
4. Make WINTER send that way: the same SF, bandwidth, CR, sync word and header, and its
   payload XORed with the pattern. The receiver's E32s then hear it like another E32. Then set
   `OTA_AIR_RATE` in the receiver to match.

19.2k (about SF7) is closest to WINTER's present speed. 2.4k reaches further but carries about
5 packets/s.

## Antenna tracker: ✅

Firmware: [firmware/Antenna_Tracker/Antenna_Tracker.ino](../firmware/Antenna_Tracker/Antenna_Tracker.ino),
for an Alfredo NoU2 (ESP32) with two servos: pan on port 1, tilt on port 2, each −180…+180°.
Codec: [protocols/tracker.py](../src/helios_gs/protocols/tracker.py). Simulator: `sim://tracker`.

The servos are set directly. **The station sends only `AXES <pan> <tilt>`.** It works out the
servo angles itself: pan = ±(azimuth − north) and tilt = ±(elevation − el0). The signs are
`invert_az`/`invert_el`, for a servo mounted the other way round, and can also be set with the
Trackers panel checkboxes. `north` and `el0` come from **Zero on pad**. Because the station
keeps them, a tracker reset doesn't lose the alignment. In the firmware, every angle is
clamped to the limits at the top of the sketch, which never go outside −180…180. Those
constants are also the only settings: the servo pulse range (`US_MIN`/`US_MAX`, the pulse at
−180° and +180°), the pan and tilt limits, and `NORTH_DEFAULT`.

The pan can't pass its seam, the direction straight behind its centre. Mount the tracker with
the pan's centre facing the flight.

USB serial at 115200 baud, one ASCII command per line:

| GS → tracker | | Tracker → GS | |
|---|---|---|---|
| `HELLO` | sent on connect | `ID HELIOS-TRACKER <version> 1 tracker` | reply, and at boot |
| `ENABLE` / `DISABLE` | servos on / off (off = limp) | `POS <az> <el> <state> <az> <el>` | 10 Hz, and after each command |
| `POINT <az> <el>` | point there (degrees) | `ACK <cmd>` | accepted |
| `AXES <pan> <tilt>` | set the servo angles (testing) | `ERR <text>` | rejected |
| `ZERO <az> <el>` | "it points at az/el now" (until reset) | | |
| `HOME` / `STOP` / `RESET` | servos to 0, 0 / nothing to stop / reboot | | |
| `STATUS` | `POS` now | | |

States: `disabled`, `idle`, and `limit` (the last command was outside the limits and was
clamped). A servo has no feedback, so `POS` is where the servos were sent.

**Aligning it:** `ENABLE`, aim the antenna at the rocket on the pad (by hand, or with the
sliders), and press **Zero on pad**. The station keeps the alignment. The firmware's own
`POINT`/`ZERO`/`NORTH_DEFAULT` still work when you type them by hand, but the station doesn't
use them. If you send a raw `ZERO` from the Debug box, the station's readings will be wrong.

The station sends `HELLO` on connect and `STATUS` every `heartbeat_s` (1 s). The codec also
has commands this firmware doesn't use (`SET`, `JOG`…); the firmware answers those with `ERR`.

`az_offset` (station side) corrects the azimuth for auto-aim, and `el_min`/`el_max` clamp every
command before it is sent.

### The stepper tracker

Firmware: [firmware/Stepper_Tracker](../firmware/Stepper_Tracker) (PlatformIO, Teensy MicroMod).
It is a second tracker with stepper motors on both axes. Azimuth reads a relative encoder that
homes on a limit switch, and elevation reads an absolute potentiometer. It speaks this same
protocol, so the station drives it with the same `tracker` plugin and panel. The differences:

- **ENABLE homes azimuth** first if it hasn't yet. `POS` shows state `homing`, and moves are
  refused (`ERR homing`) until the zero is found. **HOME** homes again, then goes to 0, 0.
- It moves slowly (about 10°/s in azimuth and 7°/s in elevation), and states `moving` and `idle`
  come from its closed loop. Within `tol` (4°) it counts as there.
- Elevation runs 0…180. Commands outside that are clamped, and the state becomes `limit`.
- `SET`/`GET`/`CONFIG` tune the motion controller live, and `DEBUG AZ|EL|OFF` prints it. `ZERO`
  and `SAVE` are refused. See its [README](../firmware/Stepper_Tracker/README.md) for bring-up.
- With no command for 5 s it holds where it is (state `nolink`).

## Open questions for the hardware teams

1. Tracker mechanics: servo or DC motor + encoder/pot per axis, gear ratios, travel, home switches.
2. APro framing and message set (WINTER and Eos), plus the Eos OTA telemetry/control protocol.
   WINTER's LoRa sync word (the receiver assumes 0x12). (Diversity receiver, if it comes back:
   confirm the `FREQ_BASE_MHZ` channel bases (862 / 900 MHz) against the E32 datasheets.)
3. Which USB-serial chip each device uses (for stable `hwgrep://` names), and which TeleBT
   listens to which vehicle.
4. Radio frequencies per vehicle (TeleMini, TeleMega, Featherweight).
5. Whether the Featherweight GS should be put in monitor mode (`?state 08`) on connect.
6. Tracker site coordinates: surveyed, or taken from the Featherweight GS's own GPS
   (`location_topic: position.<fw>.gs`).
