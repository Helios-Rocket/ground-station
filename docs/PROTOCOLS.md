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
3. IMU raw axes are not converted to units (the doc doesn't give scale factors per IMU part).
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
lat, lon, state`. **When the real spec exists**, update `DECODERS` and, if the framing differs,
`AProFramer`.

## Teensy dual-E32 diversity receiver (WINTER link): ⚠️

Code: [protocols/e32_diversity.py](../src/helios_gs/protocols/e32_diversity.py), plugin
`e32_diversity`. Hardware: a Teensy 3.2 with two Ebyte E32 LoRa modules (E32-900T20D and
E32-915T20D), in Teensyduino **Dual Serial** USB mode, so it appears as **two serial ports**:

| Port | Content | Plugin |
|---|---|---|
| #1 data | Over-the-air packets. The selected radio's copy goes out immediately; the other radio's copy goes out after a 40 ms window if the selected one missed it. | payload protocol, e.g. `apro` |
| #2 control | Status about twice a second, plus text commands | `e32_diversity` |

Status line (as described for the firmware):

```
ms=12345 mode=AUTO sel=A | A q=98.5% rx=120 miss=2 last=350ms | B q=91.0% rx=114 miss=8 last=350ms
```

`q` is **link quality**, not RSSI: E32 modules can't report RSSI over UART, so it's the running
percentage of packets that radio caught out of all packets either radio heard. `(cfg!)` after a
radio means its startup configuration read-back failed, which the Health tab shows as ERROR.
In AUTO mode the receiver switches when the other radio's quality is 10 points better.

| Plugin command | Wire | |
|---|---|---|
| `select_a` / `select_b` | `A` / `B` | force a radio |
| `auto` | `AUTO` | automatic selection |
| `status` | `?` | immediate status line |
| `reset` | `RESET` | clear statistics |
| `config` | `CFG` | re-print the startup configuration result (sent automatically on connect) |

Any non-status line (boot banner, CFG report) is published as `type: message` and shown in the
Radios tab.

⚠️ This was implemented from a *description* of the firmware's output, not the source:
1. The `mode=` value when a radio is forced is unknown (the simulator uses `MANUAL`). The parser
   accepts any value.
2. The exact CFG report text is unknown and isn't parsed, only displayed. Lines containing
   `cfg!` or `FAIL` raise the `cfg_errors` counter.
3. The command line ending is assumed to be `\n` (option `eol`).

**Constraints this link puts on the payload protocol (APro):**
- The E32 sends at most **58 bytes** per transmission, so keep each APro frame ≤ 58 bytes. The
  placeholder telemetry frame is 32 bytes.
- The firmware splits packets on 3 ms of UART silence, and USB serial doesn't preserve packet
  boundaries. The payload must be **self-framing** (sync + length + CRC, as APro is). Leave
  more than 5 ms between packets on the transmitter.
- The E32 checks packets internally, so APro's CRC mostly protects against UART/USB glitches
  and packet merging.
- Both radios and the transmitter must match: the same actual frequency (channel numbers differ
  between the 900T20D and 915T20D), address, air data rate and FEC setting.

## Antenna tracker: 🚧

Code: [protocols/tracker.py](../src/helios_gs/protocols/tracker.py). The placeholder is a
newline-terminated ASCII protocol:

| GS → tracker | | Tracker → GS | |
|---|---|---|---|
| `ENABLE` / `DISABLE` | motors on/off | `POS <az> <el> [state]` | periodic feedback (≈10 Hz) |
| `HOME` / `RESET` | home / reboot | `ACK <cmd>` | accepted |
| `POINT <az> <el>` | degrees, 2 dp | `ERR <text>` | rejected / fault |
| `STATUS` | immediate `POS` | | |

To implement the real protocol, subclass `TrackerCodec` (encode methods + `decode(line)`), then
set `codec: my_module:MyCodec` on each tracker. Binary protocols work too: also give the tracker
plugin a framer (see [PLUGINS.md](PLUGINS.md)).

Conventions: azimuth is degrees clockwise from **true** north, elevation is degrees above the
horizon. `az_offset` corrects mechanical misalignment for auto-aim. `el_min`/`el_max` clamp every
command.

## Open questions for the hardware teams

1. Tracker wire protocol, feedback rate, soft limits, and what "Reset" does.
2. APro framing and message set (WINTER and Eos), plus the Eos OTA telemetry/control protocol.
   Diversity receiver: forced-mode `mode=` text, CFG report format, command line ending; and
   put the Teensy sketch (`E32_Diversity_Receiver.ino`) in this repo so it's versioned with the parser.
3. Which USB-serial chip each device uses (for stable `hwgrep://` names), and which TeleBT
   listens to which vehicle.
4. Radio frequencies per vehicle (TeleMini, TeleMega, Featherweight).
5. Whether the Featherweight GS should be put in monitor mode (`?state 08`) on connect.
6. Tracker site coordinates: surveyed, or taken from the Featherweight GS's own GPS
   (`location_topic: position.<fw>.gs`).
