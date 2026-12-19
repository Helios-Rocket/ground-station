# Livestream

The broadcast is a full-screen camera feed with live flight graphics on top. The ground station
serves it as one web page, OBS shows that page as a single browser source, and the **Stream**
panel works as the director's console: it cuts cameras, switches looks and puts up lower thirds
during the flight. A built-in **auto-director** cuts to the right stage at liftoff, separation,
apogee and chute deployment, so a one-person crew can leave it running.

![Orbit theme, picture-in-picture](images/overlay_orbit_pip.jpg)

## The original three themes

Switch the look at any time from the Stream panel (**Theme**). The page changes instantly and the
stream doesn't drop.

| Theme | What it is | Best for |
|---|---|---|
| **orbit** (default) | Clean "launch webcast" style. Each stage has an arc gauge for speed and for altitude (with a peak marker), a rocket icon that leans with pitch and shows a flame while the motor burns, and a line of Mach / vertical speed / g. In the centre are the mission clock and a curved timeline of flight events (log-time, so the busy first seconds have room). Big callouts announce each event. | The main broadcast |
| **hud** | Data-heavy heads-up display. Per stage: ALT, SPD, V/S, ACC, MACH, Q and range from the pad, a 3-minute altitude sparkline, an artificial horizon, an offline satellite mini-map with both tracks and landing estimates, and an event ticker. | Technical audiences, or the second half of the flight when there is less to look at |
| **minimal** | Small clock box and two compact stage rows on dark backing. The camera does the talking. | Long descent and recovery, pre-launch "pad cam" |

![HUD theme](images/overlay_hud_pip.jpg)

![Minimal theme, full-screen camera](images/overlay_minimal_full.jpg)

## Designed themes

Twelve more themes, each a complete design with its own layout, type and motion (not a recolour
of the ones above). Pick them from the same **Theme** list. They keep the shared parts
(callouts, lower third, countdown, captions, poll), restyled to match, and they obey the
element switches (Stages, Clock, Timeline, Map...), the units and the dropout hiding.

| Theme | Inspired by | What it shows |
|---|---|---|
| **flightdeck** | Fighter-jet head-up displays | Phosphor-green speed and altitude tapes with boxed readouts, a pitch ladder with a flight-path marker (where the rocket is actually heading), and an event tape across the top where a heading tape would be: past events filled, planned ones hollow. |
| **documentary** | Editorial and documentary films | Letterbox bars and serif type. The flight is told in chapters (*Prologue · On the pad*, *Act I · Ignition*, *Act II · The coast*...): each fills the screen as its phase begins, then settles in the corner. Big figures with plain-English captions, and a sentence about each stage. |
| **apollo** | 1960s mission control | A split-flap departure board (mission, MET, phase, last event) whose letters flip, an instrument panel with cream analogue dials and annunciator lamps that light at each event, a mission patch, a typed teletype log and a warm film stock with grain. |
| **aurora** | Data art | Each stage draws its flight as a line of light across the sky (altitude over time, from liftoff to now), shedding particles while the motor burns, with a column of light from the ground. Thin type, nothing boxed. |
| **tower** | Formula 1 timing graphics | A timing tower ranking the stages by altitude (the readout cycles altitude, speed and interval to the leader) with a "tyre" for the flight phase, a FASTEST box for the records, sectors (boost, coast, descent) with mini-sectors coloured against the flight plan (purple: ahead, green: on time, yellow: late), and RACE CONTROL callouts. |
| **onboard** | Motorsport onboard cameras | A rev-light arc over a big speed readout, the "gear" (stage 1 or 2 under power, C/D/M/L after), thrust and drag "pedal" bars, a G-meter of the along-track acceleration, a driver tag with the delta to the flight plan, and an altitude profile in place of a track map. |
| **holo** | Sci-fi film and game interfaces | A holographic altimeter in rotating rings, segmented bar meters (velocity, Mach, g, Q, vertical speed), a radar scope with sweep and fading blips of both stages around the pad, a scrolling telemetry log, scan lines, and a glitch on every event. |
| **blueprint** | Engineering drawings | The rocket in side profile with leader-line labels: the booster drifts away at separation, the motors show flames while burning, the chute opens. An elevation view with live dimension lines for each stage's altitude and apogee, and a drawing title block holding the numbers (sheet = phase, revision = events so far). |
| **newsroom** | Cable news | A headline strap written from the flight ("STAGES SEPARATE HIGH ABOVE THE DESERT", "SUSTAINER COASTING PAST 45,000 FT"), a BREAKING NEWS tab after each event, and a ticker scrolling every stage's numbers and the next expected event. |
| **jumbotron** | Stadium LED boards | Real dot-matrix lettering (lit and unlit LEDs): a big scoreboard with altitude, clock and speed, a scrolling marquee, and a full-board flash cheering each event. |
| **viewfinder** | Cinema camera viewfinders | Only the frame: corner brackets, a blinking REC and a running timecode, each stage's numbers tucked in the bottom corners, level meters for g and dynamic pressure (with peak hold) and an electronic level that tilts with the roll. |
| **rails** | (edges only) | An altitude rail up each side (sustainer left, booster right, on one scale so they compare honestly) with the value riding the top of each, a hairline flight timeline along the bottom and a small clock. The whole middle is camera. |

![Flight deck](images/overlay_theme_flightdeck.jpg)
![Documentary](images/overlay_theme_documentary.jpg)
![Apollo](images/overlay_theme_apollo.jpg)
![Aurora](images/overlay_theme_aurora.jpg)
![Timing tower](images/overlay_theme_tower.jpg)
![Onboard](images/overlay_theme_onboard.jpg)
![Holo](images/overlay_theme_holo.jpg)
![Blueprint](images/overlay_theme_blueprint.jpg)
![Newsroom](images/overlay_theme_newsroom.jpg)
![Jumbotron](images/overlay_theme_jumbotron.jpg)
![Viewfinder](images/overlay_theme_viewfinder.jpg)
![Rails](images/overlay_theme_rails.jpg)

Aurora and the altitude traces get the flight so far from the station, so a page opened mid-flight still draws it all.

The **Look** settings below (fonts, readouts, panels, palettes, cards) style the original three
themes; a designed theme brings its own type and materials. The finishes (grain, CRT) and the
vignette apply to every theme.

## Keeping the camera clear: frame and altitude traces

Two look settings (Stream panel, **Look → Frame**) work with every theme:

| Setting | Values | What it does |
|---|---|---|
| `camera` | **full** (default), band, letterbox | *band*: the picture sits above a dark band and the theme's gauges, strap or board live in the band, so nothing covers the camera. Each theme sizes its own band. *letterbox*: the same, plus a bar across the top. |
| `trace` | **off** (default), faint, glow, grid | Each stage's altitude over the whole flight, drawn faintly across the picture behind the graphics. *faint*: thin lines; *glow*: lines of light; *grid*: faint lines with altitude hairlines and the events marked along the bottom. Aurora draws its own and ignores this. |

Look presets `clear_view` (band + grid trace, no panels) and `cinema` (letterbox + glowing
trace, geometric type) start from these.

![Orbit with camera: band and trace: grid](images/overlay_frame_band_grid.jpg)

![Apollo with camera: letterbox and trace: glow](images/overlay_frame_letterbox_glow.jpg)

## Layouts

| Layout | Screen |
|---|---|
| **full** | Program camera only |
| **pip** (default) | Program camera full screen plus a picture-in-picture inset (top right) |
| **split** | Program and PiP side by side, each labelled |

![Orbit theme, split screen](images/overlay_orbit_split.jpg)

## Look: fonts, readouts and finishes

Separately from the theme and layout, the **look** sets how the graphics feel. Each aspect has
its own setting, and the first value of each is the original look:

| Aspect | Values | |
|---|---|---|
| `font` | `clean`, `broadcast`, `mission`, `techno`, `stencil`, `typewriter`, `terminal`, `gothic`, `geometric`, `din`, `space`, `orbitron`, `poster`, `rajdhani`, `grotesk`, `exo` | Typeface. Bundled, so it works offline. `gothic` is Century Gothic if the computer has it (it comes with Microsoft Office), else the look-alike Jost. |
| `readout` | `smooth`, `stepped`, `odometer`, `segment` | How numbers change: eased; refreshed a few times a second like real hardware (each display on its own clock); rolling drums; seven-segment LEDs with the unlit segments faintly visible |
| `gauge` | `arc`, `dial` | Progress arc, or a dial with ticks and a needle |
| `alt_gauge` | `gauge`, `altimeter` | The altitude gauge like the others, or a barometric altimeter. It has a 0–9 dial and three hands: the long hand turns once per 1,000 ft, the short once per 10,000 ft, and the thin needle once per 100,000 ft. The number shows in a counter window. In metric, read metres for feet. |
| `side` | `ladder`, `altimeter` | At the side: the altitude ladder, or one altimeter for both stages. Each stage gets a hand (one turn per 10,000 ft, so the numerals are thousands), a marker on the rim (one turn per 100,000 ft) and a counter window, all in its colour. The ladder's on/off, card and font settings apply to it. |
| `font_stages`, `font_clock`, `font_timeline`, `font_ladder`, `font_callout`, `font_captions` | `auto`, or any `font` | That block's own typeface (Stream panel → LOOK → Blocks). `auto` uses `font`. |
| `readout_stages`, `readout_clock` | `auto`, or any `readout` | That block's own number style, e.g. odometer gauges with an LED clock |
| `motion` | `smooth`, `physical` | Physical needles have mass and a spring: they overshoot, settle, and shake under thrust |
| `finish` | `clean`, `grain`, `crt`, `hardware` | Film grain and vignette; CRT scanlines, glow and flicker; instrument plates with bezels, screws, glass glare and recessed displays |
| `tint` | `color`, `green`, `amber` | Monochrome phosphor. It tints the graphics only, not the cameras. |
| `vignette` | `normal`, `none`, `light`, `heavy`, `extreme` | Darkening toward the corners of the picture |
| `bounce` | `medium`, `none`, `low`, `high` | How far odometer drums and physical needles overshoot before settling |

**Style** settings shape the boxes the graphics sit in:

| Aspect | Values | |
|---|---|---|
| `corners` | `square`, `soft`, `round`, `pill`, `cut` | Corner shape of panels, badges and the PiP (`cut` = chamfered) |
| `panels` | `solid`, `glass`, `smoked`, `outline`, `none` | Panel material. `glass` is frosted (blurs the picture behind it), `smoked` darkens it without blur. |
| `palette` | `graphite`, `midnight`, `seventies`, `swiss`, `paper`, `neon`, `deep_blue` | Panel and text colours (stage colours stay the stage colours) |
| `arrange` | `floating`, `widgets`, `scorebar` | Data over the picture; each block (stages, clock, ladder) on its own card; or one band across the bottom |
| `entrance` | `slide`, `wipe`, `pop`, `fade` | How callouts, the lower third and the poll come in |
| `trim` | `bar`, `top`, `brackets`, `stripes`, `none` | Decoration on callouts and the poll |
| `card_stages`, `card_clock`, `card_timeline`, `card_ladder` | `auto`, `on`, `off`, `solid`, `glass`, `smoked`, `outline` | Put that block on its own card ("widget") or not. `auto` follows `arrange`; the timeline's `auto` follows the clock. When the clock and the timeline both have cards they share one. A material name puts the block on a card of that material, whatever `panels` says: gauges floating with the timeline on glass is `card_stages: off, card_timeline: glass`. |
| `card_callout`, `card_captions` | the same | `off`: the text sits straight on the picture, no panel |
| `plan` | `hidden`, `expected`, `windows` | The timeline (and the flightdeck, rails, HUD and newsroom "next" displays). `hidden`: only events, as they happen; the arc is the flight so far, with now at its right end. `expected`: the flight plan's times as hollow markers too. `windows`: also a band for each planned event that has a window (`t_min`, `t_max` in the `flight_state` plan). |

Sliders (Stream panel → LOOK → Glass; numbers in `look`, `set_look` and URL parameters):

| Setting | Range | Default | |
|---|---|---|---|
| `opacity` | 0–100 % | 82 | How opaque panels and cards are |
| `blur` | 0–40 px | 18 | How much glass blurs the picture behind it |
| `refraction` | 0–100 | 0 | Glass bends the picture behind it |
| `dispersion` | 0–100 | 0 | Colours split where the light bends, like a prism |
| `sheen` | 0–100 | 35 | Light catching the edges of glass |
| `pad` | 0–250 % | 100 | Padding inside cards and panels |
| `odo_pad` | 0–100 | 0 | Room round each odometer digit; more shows a sliver of the digits above and below, like a real counter |

### What the gauges show

Stream panel → LOOK → Data: each stage's two gauges can show speed, altitude, vertical speed,
acceleration, Mach, dynamic pressure, range from the station, downrange, the highest point so
far, or nothing; tick what goes in the line under them, and hide the rocket icon if you like.
Config: `data: {gauges: [speed, accel], extra: [mach, apogee], icon: false}`; bus command
`set_data {gauges, extra, icon}`. Saved presets can hold this too (**Gauge data**).

Presets set every aspect at once. Aspects a preset doesn't name go back to their original value.

| Preset | |
|---|---|
| `original` | The clean look above |
| `mission_control` | Instrument plates, dials with needles, red LED clock |
| `sports_tv` | Condensed broadcast type, rolling odometers, film grain |
| `retro_crt` | Green phosphor terminal, stepped readouts |
| `field_kit` | Stencil type, amber, hardware plates |
| `techno` | Squared-off type, stepped readouts, grain |
| `glass` | Century Gothic on frosted, rounded cards; things pop in |
| `swiss` | White cards, black DIN-style type, wipes |
| `seventies` | Futura-style type, warm brown and cream, dials, film grain |
| `neon` | Orbitron on violet glass, chamfered corners, glow |
| `scoreboard` | Deep blue scorebar band, poster type, rolling odometers, hazard stripes |
| `field_notes` | Typewriter on paper cards, corner brackets, grain |
| `telemetry` | Wide technical type, smoked chamfered cards, dials, stepped readouts |
| `clear_view` | Camera above a graphics band, grid altitude traces, no panels |
| `cinema` | Letterboxed camera, glowing altitude traces, geometric type |

![Mission control look](images/overlay_look_mission_control.jpg)

![Sports TV look](images/overlay_look_sports_tv.jpg)

![Retro CRT look](images/overlay_look_retro_crt.jpg)

![Field kit look](images/overlay_look_field_kit.jpg)

![Glass look](images/overlay_look_glass.jpg)

![Swiss look](images/overlay_look_swiss.jpg)

![Scoreboard look](images/overlay_look_scoreboard.jpg)

![Telemetry look](images/overlay_look_telemetry.jpg)

![Field notes look](images/overlay_look_field_notes.jpg)

![Neon look](images/overlay_look_neon.jpg)

Change the look live from the Stream panel's **LOOK** row, from config
(`look: {preset: mission_control}` or `look: {font: broadcast, finish: grain}`, with explicit keys
applied on top of a preset), with the bus command `set_look`, or for one page with URL parameters
(`?font=terminal&finish=crt`).

### Saved presets

Save the current setup under a name and load it later: Stream panel → **MY PRESETS**. Tick
which parts the preset holds: **Look**, **Elements** (which graphics are on) and
**Theme/layout** (theme, layout, units). Loading a preset changes only the parts it holds, so a
look preset and an elements preset combine. Presets are kept in `~/.helios_gs/stream_presets.json`
(overlay option `presets_file`), so every config on the computer shares them. `start_preset`
applies one at startup. Bus commands: `save_preset {name, parts}`, `load_preset {name}`,
`delete_preset {name}`.

## Telemetry dropouts

A radio link is skippy. Drawn as received, the numbers would freeze, jump, and show SIGNAL LOST.
On the stream they don't. Between measurements the page predicts the flight: thrust fades into a
ballistic coast with drag, and a descent settles at the last measured rate. When data returns,
the difference is blended in over half a second. In tests, through 40 % packet loss and
3–5 s outages, the shown altitude never moved more than about 1 m per frame beyond the real
motion, and stayed within tens of metres of the truth. The ground station's own displays still
show the real data and the real link state.

| Option | Default | |
|---|---|---|
| `hide_dropouts` | true | Predict across gaps (URL `?predict=0` turns it off for one page) |
| `bridge_s` | 20 | Longest gap to predict across; after that the numbers hold |
| `blend_s` | 0.5 | How long a correction takes to blend in |
| `signal_lost_after_s` | 0 | Show SIGNAL LOST on the stream after a gap this long (0 = never) |

To rehearse a bad link, give a simulated radio `drop=0.4` (lose 40 % of packets) or
`outage=20:4` (silent 4 s out of every 20), e.g. `sim://telebt?stage=sustainer&drop=0.4`.

## The director console (Stream panel)

The Stream panel (Ctrl+5, or tabbed at the bottom of the Flight layout) has:

- **OBS status** and **Setup scene / Start stream / Stop stream / Start record / Stop record**.
- **PROGRAM** row: one button per camera. The red button is on air. Clicking a camera cuts to
  it and turns the auto-director **off**, so it won't fight you.
- **PIP** row: the inset camera, or **None**.
- **AUTO**: re-enable the auto-director. **Swap**: exchange program and PiP.
- **Layout**, **Theme** and **Units** (imperial/metric) for the broadcast. The broadcast units
  are separate from the ground-station display units.
- **Elements**: checkboxes to hide or show each piece of the graphics: `clock`, `timeline`,
  `stages`, `map`, `attitude`, `callouts`, `countdown`, `brand`, `live`, `lower_third`,
  `ladder` (altitude ladder), `explainers` (the plain-English line under callouts),
  `captions` (what the announcer says), `poll` (the Go/No-Go board during a poll) and
  `milestones` ("Faster than Concorde" callouts; `callouts` is the flight events).
- **Lower third**: a headline and a sub-line ("Sustainer passing 40,000 ft" / "Friends of Amateur
  Rocketry · Mojave Desert"), shown for *N* seconds (0 = until **Clear**).
- **REPLAY**: replay the last *N* seconds of the program camera at ¼, ½ or full speed, with a
  stinger wipe in and out. **End replay** cuts back early. See *Instant replay*.
- **LOOK**: a preset, plus one menu per aspect (font, readout, gauge, motion, finish, tint). See
  *Look*. The preset menu shows **Custom** once you change an aspect by hand.
- **VOICE** (only with an `announcer` plugin): type a line and press Enter to have the announcer
  say it and caption it. **Mute voice** silences the speakers; captions keep showing.
- **Last cut**: what the director did last and why (`manual`, `auto: liftoff`, …).
- **Open in browser** and an optional **Live preview** (panel option `preview`) that embeds the
  exact page OBS is showing. The preview costs CPU, so it is off by default.

Panel options (right-click the title bar): `status_pt`, `show_buttons`, `show_director`,
`show_elements`, `show_urls`, `preview`.

## Auto-director

On each flight event from the `flight_state` service, the auto-director looks up a rule and cuts.
Rules name cameras by reference, so the same rules work whatever cameras you have:

| Reference | Means |
|---|---|
| `sustainer_eos_cam1` | That camera |
| `@sustainer`, `@booster` | The stage's onboard camera (any of its cameras if it has no onboard one) |
| `@ground` | The first ground camera (`mount: ground`, e.g. the tracking camera) |
| `@ground:sustainer` | The ground camera following that stage |
| `scene:map`, `scene:3d` | A virtual camera (see *Scenes*) |
| `a\|b\|c` | The first of these that exists (and isn't already the other slot) |

The defaults:

| Event | Stage | Program | PiP | Then |
|---|---|---|---|---|
| liftoff | any | @ground, else @booster | @booster, else @sustainer | — |
| separation | any | @sustainer | @ground, else @booster | — |
| apogee | booster | @booster | @sustainer | after 6 s, back to @sustainer |
| main | booster | @booster | @sustainer | after 10 s, back to @sustainer |
| apogee | sustainer | scene:3d, else @sustainer | @sustainer | after 12 s, back to @sustainer |
| main | sustainer | @sustainer | @booster | — |

Override them in the config (the list replaces the defaults):

```yaml
- name: overlay
  type: overlay
  vehicle: ground
  port: 8765
  auto_director: true
  director_rules:
    - {event: liftoff, program: "@booster", pip: "@sustainer"}
    - {event: separation, program: sustainer_eos_cam1, pip: booster_cam}
    - {event: apogee, vehicle: booster, program: "@booster", hold_s: 8, then: "@sustainer"}
```

Events (as published by `flight_state` on `event.flight`): `liftoff`, `mach1`, `max_q`,
`burnout`, `separation`, `ignition`, `burnout2`, `apogee`, `main`, `landing`.

## Configuration (`overlay` plugin)

| Key | Default | Meaning |
|---|---|---|
| `host`, `port` | `127.0.0.1`, `8765` | Where the page is served. Use `0.0.0.0` to view it from another computer on the LAN. |
| `push_hz` | 10 | How often state is pushed to the page. The page animates at 60 fps between pushes. |
| `mjpeg_fps`, `jpeg_quality` | 30, 80 | Camera re-serving to the page and OBS |
| `theme`, `layout` | `orbit`, `pip` | Startup look (the console changes it live) |
| `units` | `ui_settings.units` | Startup broadcast units |
| `program`, `pip` | first cameras | Startup cameras |
| `auto_director` | true | Start with the auto-director on |
| `director_rules` | see above | Auto-director rules |
| `show` | all on | Startup element visibility, e.g. `{map: false, attitude: false}` |
| `look` | original | Startup look, e.g. `{preset: sports_tv}` or `{font: mission, readout: segment}` (see *Look*) |
| `gauge_max` | sustainer 27.5 km / 900 m/s, booster 4.6 km / 450 m/s | Full scale of the orbit gauges (SI) |
| `timeline_s` | 120 | Half-width of the orbit timeline (s) |
| `maps_dir` | `ui_settings.maps_dir` | Offline maps for the HUD mini-map and the scenes |
| `scenes` | `[map, 3d]` | Virtual cameras to offer (`[]` for none) |
| `replay_s`, `replay_fps`, `replay_width` | 30, 12, 960 | Instant-replay buffer: seconds kept per camera, frame rate, frame width (0 turns replay off) |
| `auto_replays` | liftoff | Automatic replays (see *Instant replay*; `[]` for none) |
| `web_dir` | built-in | Folder with replacement `index.html` / `overlay.css` / `overlay.js` (see *Customising*) |

## Branding

| Setting | Where it shows |
|---|---|
| `station.mission_name` (default `HELIOS`) | Top-left brand, orbit centre, ground-station header |
| `station.logo` (PNG/SVG path) | Next to the mission name on the broadcast and in the header |
| `station.name` | Sub-line under the brand. A name containing "SIM" turns the red **LIVE** pill into an amber **SIMULATION** pill. |
| `ui_settings.sustainer_color`, `booster_color` | Stage colours everywhere: gauges, titles, tracks, plots |

```yaml
station:
  name: Helios GS
  mission_name: HELIOS II
  logo: config/brand/logo.png
ui_settings:
  sustainer_color: "#42a5f5"
  booster_color: "#ffa726"
```

## OBS setup

1. In OBS, enable *Tools → WebSocket Server Settings* and put the port and password in the `obs`
   plugin config.
2. Start the station and click **Setup scene** in the Stream panel. It creates (or updates) a
   scene called **Helios** with one full-canvas browser source pointing at
   `http://127.0.0.1:8765/`. That source contains the cameras *and* the graphics, so there is
   nothing else to arrange.
3. Set the OBS canvas to 1920×1080. The page is designed at that size and scales to fit
   anything else.
4. Cut and change looks from the Stream panel, not from OBS.

**Don't** add the cameras to OBS directly: the ground station already holds them open for
recording. If you want a camera as a separate OBS source, use
`http://127.0.0.1:8765/video/<camera>.mjpg`.

### Page URL options

These are for extra browser sources, previews or testing. Normally you use no options and the
page follows the director.

| Parameter | Effect |
|---|---|
| `?theme=hud`, `?layout=split`, `?units=metric` | Startup look |
| `?program=<camera>&pip=<camera>` | Startup cameras |
| `?font=…&readout=…&gauge=…&motion=…&finish=…&tint=…` | Look for this page only, over the director's look |
| `?lock=1` | Ignore the director and keep the URL's theme, layout and cameras (e.g. a fixed second output) |
| `?bg=transparent` | No camera or background: graphics only, to put over your own OBS sources |
| `?fit=transform` | Scale the 1920×1080 page with a CSS transform instead of `zoom`. The default keeps text sharp at any output size; use this only if a browser mis-handles `zoom`. |

Example: `http://127.0.0.1:8765/?theme=minimal&bg=transparent&lock=1`.

### HTTP API

| Path | |
|---|---|
| `/` | The broadcast page |
| `/ws` | WebSocket with the live state (JSON, `push_hz`) |
| `/api/state` | The same state, once |
| `/api/director` | Director state: cameras, program, PiP, theme, layout, look, auto, last cut |
| `/video/<camera>.mjpg`, `.jpg` | Live camera stream / latest frame |
| `/tiles/{z}/{x}/{y}` | Offline map tiles |
| `/api/tracks` | Flight path so far per stage (`[lon, lat, alt]`), so a page opened mid-flight draws the whole track |
| `/api/profile` | Altitude and speed over time per stage (`[t_wall, alt, speed]`, 4 per second at most) for the altitude traces |
| `/replay/<id>.mjpg` | A replay clip, paced at its playback speed |
| `/brand/logo` | The configured logo |

Anything else can drive the director through bus commands to the overlay plugin
(`cmd.overlay`): `set_program {camera, manual}`, `set_pip {camera}`, `swap`,
`set_layout {layout}`, `set_theme {theme}`, `set_units {units}`, `show {element, on}`,
`set_look {preset}` / `{key, value}` / `{look: {key: value}}`,
`message {text, sub, seconds}`, `clear_message`, `auto {on}`,
`replay {camera, seconds | start, end, speed, label}` and `stop_replay`. A plugin could, for example,
put up a lower third when a tracker reports lock.

## Ground tracking camera

A camera on the ground following the rocket (a camcorder on a tracking mount, or a long lens on
a tripod) is a video plugin with `mount: ground` and the stage it follows as its `vehicle`:

```yaml
- name: sustainer_tracking_cam
  type: video
  vehicle: sustainer
  mount: ground
  device: 3              # see `helios-gs --list-cameras`
  width: 1920
  height: 1080
```

The `@ground` references above pick it up, so with the default rules liftoff goes out on the
tracking camera and the onboard view moves into the PiP.

## Milestones, the altitude ladder and explainers

The optional `milestones` plugin turns numbers into something an audience can picture. The
first time a stage passes a famous altitude or speed (Burj Khalifa, Mt. Whitney, Everest,
airliner cruise, Concorde, the Armstrong limit, the U-2, the SR-71 record; airliner, rifle
bullet and Concorde speeds), it publishes `event.milestone`. The broadcast shows a callout
("HIGHER THAN MT. EVEREST · Highest mountain on Earth"), and the **altitude ladder** on the right
of the orbit look marks each milestone, both stages and the peak so far. Event callouts get an
**explainer** line too ("Apogee: the highest point: the rocket stops climbing and starts to
fall").

```yaml
- name: milestones
  type: milestones
  vehicle: ground
  # milestones:            # replaces the built-in list; values in metres or m/s
  #   - {kind: alt, value: 3000, label: "Above the clouds", short: "Clouds", note: "Typical cumulus tops"}
```

Remove the plugin to turn milestones off. Hide the ladder or explainers with the `ladder` /
`explainers` elements.

## Instant replay

The overlay keeps the last `replay_s` seconds of every camera in memory (small JPEGs, about
20 MB for three cameras). A replay freezes a clip and plays it in slow motion over the program
feed, with a stinger wipe, a "REPLAY · ½× SLOW" bug and a progress bar; the graphics stay live
on top.

- From the Stream panel: **⟲ Replay** (the last *N* seconds of the program camera).
- Automatically: by default, 12 s after liftoff the ground camera (else an onboard one) replays
  liftoff from 2 s before to 5 s after at 0.4× speed. Configure with `auto_replays`:

```yaml
auto_replays:
  - {event: liftoff, camera: "@ground|@booster", before_s: 2, after_s: 5, delay_s: 12, speed: 0.4}
  - {event: separation, camera: "@sustainer", before_s: 1, after_s: 3, delay_s: 8, speed: 0.25,
     label: "STAGE SEPARATION"}
```

## Scenes: flight map and 3D trajectory

Two virtual cameras are drawn by the page itself and can be cut to like any camera (they appear
in the PROGRAM and PIP rows):

- **scene:map** (FLIGHT MAP): the offline satellite map, auto-framed on both stages, with
  glowing tracks, range rings from the pad, landing estimates and live labels.
- **scene:3d** (3D TRAJECTORY): the whole flight path in 3D over the map imagery (WebGL), with
  an altitude pole at the pad, ground shadows, drop lines and apogee tags. The camera orbits
  slowly. Without WebGL it falls back to a projected grid.

By default the director cuts to the 3D view for 12 s at sustainer apogee. Turn scenes off with
`scenes: []`, or remove `scene:3d` from that rule.

## Announcer and captions

The optional `announcer` plugin gives the range a voice and the stream captions. It speaks the
countdown ("T minus ten", "nine", …, holds and resumes), flight events ("Liftoff! Liftoff of
Helios.", "Sustainer apogee, seventy-nine thousand nine hundred feet") and milestones ("Sustainer
is now higher than Mt. Everest") with the computer's own text-to-speech: `say` on macOS,
`spd-say`/`espeak` on Linux, System.Speech on Windows. Every line is also shown as a caption
above the lower third (element `captions`).

```yaml
- name: announcer
  type: announcer
  vehicle: ground
  engine: auto          # auto | say | spd-say | espeak | espeak-ng | powershell | command | none
  voice: en_AU          # a voice name (Karen) or a locale: the best installed voice for it
  excitement: 1.0       # 0 = flat, 1 = lively (default), 2 = hype
  # rate: 190           # words per minute
  # units: metric
  output: both          # both | speakers (laptop) | stream (livestream audio only)
  # command: ["piper-say", "{text}"]    # with engine: command
  # render: ["piper", "--output_file", "{file}", "--text", "{text}"]  # engine: command, for the stream
  # event_lines: {apogee: "{Vehicle} apogee! | *{alt}*!"}   # override any line
```

**Voice and delivery.** Use the Stream panel's VOICE row to switch voices live. Australian voices
are listed first. **Calm / Lively / Hype!** sets how fired up the announcer sounds, and **Test**
says "Stand by for liftoff!" in the current voice. Each line has its own energy: liftoff, stage 2
ignition and apogee are called all-out, the countdown builds from ten to one, and alerts and the
poll stay calm. In a line, `*word*` makes that word punch (higher pitch plus emphasis) and `|` adds
a dramatic pause. That works in `event_lines` and in lines you type in the Stream panel, and
captions show the plain text. On macOS this uses `say`'s pitch, rate, emphasis and pause commands;
on Linux (espeak-ng) and Windows it uses SSML.

macOS includes **Karen** (Australian). For a much more natural voice, download **Karen (Premium)**
or **Lee (Premium)** in System Settings → Accessibility → Spoken Content → System Voice → Manage
Voices, then restart the station. `voice: en_AU` picks a Premium voice over the standard one when
one is installed.

It also speaks `event.alert` messages (disk space, battery from the `system` plugin; option
`alerts`) and the Go/No-Go poll (option `polls`). In flight it calls out link problems: "Sustainer signal lost" when a stage's altitude has
been stale for `link_lost_s` (2 s), and "Sustainer signal back" when it returns (`link_alerts:
false` turns this off).

`engine: none` gives captions without a voice.

**It never falls behind the flight.** Lines wait in a priority queue. The countdown, liftoff,
separation, stage 2 ignition, apogee and critical alerts go first. Every kind of line has a
freshness limit: 3 s for a milestone, 4 s for liftoff, 30 s for an alert. Past it the line is
skipped, never said late, but its caption still shows. While lines are waiting, the voice speaks
faster. Until stage separation both stages are one rocket, so "Helios is now faster than an
airliner!" is called once, not once per stage. On a simulated far80k flight the worst delay for
an important call went from 10.6 s to 0.6 s. Turn off the faster talking with `rush: false`. Commands (`cmd.announcer`): `say {text}`, `mute`,
`unmute`, `test`.

### The voice on the stream

With `output: both` (the default) or `stream`, each line is also saved as a WAV file
(`announcer/0001.wav`, … in the session folder, which also records every call) and the
broadcast page plays it. **Setup scene** turns on *Control audio via OBS* for the Helios Overlay
source. The voice then shows up in OBS's Audio Mixer as **Helios Overlay** and goes into the
stream and the recording. You don't need to capture the laptop's audio, and the range can't
leak into the stream through a microphone. To hear the stream mix in your headphones, set that
source's monitoring to *Monitor and Output* in OBS (Advanced Audio Properties).

Only OBS plays the voice clips. The Stream panel preview and ordinary browser tabs stay silent,
so you never hear a second copy; add `?audio=1` to the page URL to hear it in a browser anyway.
When the flight is recycled (a Sim panel restart or jump, or a scrub), the announcer drops
everything waiting, cuts off the line it's speaking, and the page does the same.

The stream voice has its own worker, so it never waits for the laptop speakers. It starts about
half a second after a line is announced, the time it takes to render it. The page uses the same
priorities and freshness limits, and plays slightly faster while it has a backlog. 

## Customising the page

Copy `src/helios_gs/sinks/overlay_web/` to a folder of your own, edit it and set
`web_dir: path/to/folder`. Any file you leave out falls back to the built-in one. The page reads
`window.HELIOS.state` (the latest server state) and `window.HELIOS.director`. Every page file is
tested in a real browser engine (`tests/test_overlay_page.py`), so run that test after edits.

## Simulated cameras

`config/sim.yaml` uses simulated onboard cameras (`device: "sim:rocket?stage=sustainer&view=down"`)
that render the flight over the offline satellite imagery: a curved earth, the sky darkening
with altitude, the sun, the fin and airframe in frame, and the exhaust plume while the motor
burns. They exist so the broadcast can be rehearsed end to end without hardware.

| Parameter | Values |
|---|---|
| `stage` | `sustainer`, `booster` |
| `view` | `down` (along the body, looking aft), `up` (looking forward), `side` |
| `look` | `digital`, `analog` (scan lines, noise, colour bleed, like a 5.8 GHz FPV link) |
| `fov` | Field of view in degrees (default 100) |
| `scale` | Internal render scale (default 0.5; 1 = sharper but slower) |
| `maps` | MBTiles folder (default `ui_settings.maps_dir`; without maps the ground is procedural) |

![Simulated sustainer camera through the flight: down, up and side views](images/rocketcam_sustainer.jpg)

## Rehearsal

```bash
uv run helios-gs config/sim.yaml
```

Then open <http://127.0.0.1:8765/> in a browser (or tick **Live preview** in the Stream panel).
The simulated flight loops. Use **Recycle** in the Timeline panel to restart it, and
**Countdown** to rehearse a T− count.
