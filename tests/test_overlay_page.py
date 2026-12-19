"""The broadcast page itself, run in a real browser engine (QtWebEngine) against a live station."""

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --no-sandbox")
pytest.importorskip("PySide6.QtWebEngineWidgets")

from tests.test_overlay_director import CAMS  # noqa: E402
from tests.test_streaming import free_port  # noqa: E402


@pytest.fixture
def page(qtbot, make_station):
    from PySide6.QtCore import QUrl
    from PySide6.QtWebEngineCore import QWebEnginePage
    from PySide6.QtWebEngineWidgets import QWebEngineView

    port = free_port()
    flight = {"name": "flight", "type": "flight_state", "rate_hz": 10}
    radios = [{"name": "fw_sus", "type": "featherweight", "vehicle": "sustainer",
               "port": "sim://featherweight?rate=20&stage=sustainer"},
              {"name": "fw_boo", "type": "featherweight", "vehicle": "booster",
               "port": "sim://featherweight?rate=20&stage=booster"}]
    ms = {"name": "ms", "type": "milestones"}
    gs = make_station(CAMS + radios + [flight, ms, {"name": "overlay", "type": "overlay", "port": port,
                                                "push_hz": 20}])
    gs.config.ui_settings.booster_color = "#00ff88"  # branding colour must reach the page
    gs.start()
    assert gs.plugin("overlay").wait_ready()
    errors = []

    class Page(QWebEnginePage):
        def javaScriptConsoleMessage(self, level, msg, line, src):  # noqa: N802 - Qt API
            if level != QWebEnginePage.JavaScriptConsoleMessageLevel.InfoMessageLevel:
                errors.append(f"{src}:{line}: {msg}")

    view = QWebEngineView()
    view.setPage(Page(view))
    view.resize(960, 540)
    view.show()
    view.load(QUrl(f"http://127.0.0.1:{port}/"))

    def js(expr, timeout=8000):
        box = []
        view.page().runJavaScript(expr, 0, box.append)
        qtbot.waitUntil(lambda: bool(box), timeout=timeout)
        return box[0]

    def until(expr, timeout=8000):
        qtbot.waitUntil(lambda: bool(js(expr)), timeout=timeout)

    until("window.HELIOS && HELIOS.state && HELIOS.state.vehicle"
          " && Object.keys(HELIOS.state.vehicle).length == 2")
    yield gs, view, js, until, errors
    view.close()
    view.page().deleteLater()  # pages must go before the shared web profile
    qtbot.wait(50)


def test_page_runs_without_errors_and_shows_flight(page):
    gs, view, js, until, errors = page
    until("document.getElementById('orbit-clock').textContent.startsWith('T')")
    until("document.querySelectorAll('#orbit-timeline circle').length > 3")  # events/plan on the arc
    until("document.querySelectorAll('#cams img').length == 2")
    program = gs.plugin("overlay").director_state()["program"]  # the auto-director may have cut already
    until(f"document.querySelector('#cams img.program').alt == '{program}'")
    assert "theme-orbit" in js("document.getElementById('stage').className")
    gauge = js("document.querySelector('#orbit-sustainer .g-val').textContent")
    assert gauge and gauge != "—"
    assert not errors, errors


def test_page_follows_director(page):
    gs, view, js, until, errors = page
    gs.send_command("overlay", "set_theme", theme="hud")
    gs.send_command("overlay", "set_layout", layout="split")
    gs.send_command("overlay", "set_program", camera="boo_cam")
    gs.send_command("overlay", "show", element="map", on=False)
    gs.send_command("overlay", "message", text="HELLO FAR", seconds=20)
    until("document.getElementById('stage').className.includes('theme-hud layout-split')")
    until("(document.querySelector('#cams img.program') || {}).alt == 'boo_cam'")
    until("document.getElementById('hud-map').classList.contains('hide-el')")
    until("document.getElementById('lower3').classList.contains('on')")
    assert js("document.getElementById('l3-text').textContent") == "HELLO FAR"
    until("document.querySelector('#hud-sustainer [data-k=speed]').textContent != '—'")
    gs.send_command("overlay", "set_theme", theme="minimal")
    until("document.getElementById('min-stages').children.length == 2")
    gs.send_command("overlay", "set_units", units="metric")
    until("document.getElementById('min-stages').textContent.includes('KM/H')")
    assert not errors, errors


def test_page_clock_formatting(page):
    gs, view, js, until, errors = page
    assert js("HELIOS.fmtClock(null)") == "T  --:--:--"
    assert js("HELIOS.fmtClock(3725.5)") == "T+ 01:02:05"
    assert js("HELIOS.fmtClock(-9.2)") == "T− 00:00:10"
    assert js("HELIOS.U.alt(1000).join(' ')") == "3,281 FT"
    assert js("HELIOS.U.speed(100).join(' ')") == "224 MPH"


def test_page_uses_configured_stage_colors(page):
    gs, view, js, until, errors = page
    until("document.querySelector('#orbit-booster .os-title').style.color == 'rgb(0, 255, 136)'")
    assert js("document.querySelector('#orbit-booster .gauge .g-arc')"
              ".getAttribute('stroke')") == "#00ff88"
    assert js("getComputedStyle(document.documentElement).getPropertyValue('--boo').trim()") == "#00ff88"
    assert js("document.querySelector('#hud-booster h3').style.color") == "rgb(0, 255, 136)"
    assert not errors, errors


def test_page_scales_to_the_window_with_sharp_layout(page):
    gs, view, js, until, errors = page
    rect = js("JSON.stringify(document.getElementById('stage').getBoundingClientRect())")
    import json

    r = json.loads(rect)
    assert abs(r["width"] - 960) < 2 and abs(r["height"] - 540) < 2, r  # 1920x1080 fitted to 960x540
    assert abs(r["left"]) < 2 and abs(r["top"]) < 2, r
    # Zoom (not a transform) where supported, so text is laid out at the real size.
    assert js("getComputedStyle(document.getElementById('stage')).zoom") in ("0.5", "1")


def test_timeline_labels_never_overlap_or_leave_the_frame(page):
    gs, view, js, until, errors = page
    evs = ["liftoff", "mach1", "max_q", "burnout", "separation", "ignition", "burnout2", "apogee",
           "main", "landing"]
    crowded = {"mode": "flight", "events": [
        {"event": e, "vehicle": v, "t_plus": i * 0.7, "label": e} for i, e in enumerate(evs)
        for v in ("sustainer", "booster")],
        "plan": [{"event": e, "t": 20 + i * 3} for i, e in enumerate(evs)]}
    import json as _json

    for mode in ("hidden", "expected", "windows"):
        gs.send_command("overlay", "set_look", key="plan", value=mode)
        until(f"HELIOS_LOOK.LOOK.plan == '{mode}'")
        for t in (1, 8, 60, 119):
            js(f"HELIOS.renderTimeline({_json.dumps(crowded)}, {t}, 120); 1")
            n = js("document.querySelectorAll('#orbit-timeline text').length")
            assert n >= 1, (mode, t, n)
            check_no_overlap(js)
    assert not errors, errors


def test_timeline_plan_modes(page):
    """Events only by default; the plan's expected times (hollow) or windows (bands) on request."""
    gs, view, js, until, errors = page
    import json as _json

    m = {"mode": "flight", "events": [{"event": "liftoff", "vehicle": "sustainer", "t_plus": 0}],
         "plan": [{"event": "apogee", "vehicle": "sustainer", "t": 40, "t_min": 34, "t_max": 46},
                  {"event": "main", "vehicle": "sustainer", "t": 90}]}
    n = "document.querySelectorAll('#orbit-timeline %s').length"
    count = (f"(HELIOS.renderTimeline({_json.dumps(m)}, 10, 120), "
             f"JSON.stringify([{n % '.ev.done'}, {n % '.ev.todo'}, {n % '.win'}]))")
    assert js("HELIOS_LOOK.LOOK.plan") == "hidden"
    assert _json.loads(js(count)) == [1, 0, 0]  # only what has happened
    # events only: "now" is the right end of the arc, the event to its left
    now_x = js("+document.querySelector('#orbit-timeline .now').getAttribute('cx')")
    ev_x = js("+document.querySelector('#orbit-timeline .ev.done').getAttribute('cx')")
    assert now_x > 650 and ev_x < now_x
    gs.send_command("overlay", "set_look", key="plan", value="expected")
    until("HELIOS_LOOK.LOOK.plan == 'expected'")
    assert _json.loads(js(count)) == [1, 2, 0]
    gs.send_command("overlay", "set_look", key="plan", value="windows")
    until("HELIOS_LOOK.LOOK.plan == 'windows'")
    assert _json.loads(js(count)) == [1, 2, 1]  # a band only where the plan gives a window
    assert not errors, errors


def test_cards_per_block_with_their_own_material(page):
    """Gauges floating, the timeline alone on a glass card, the ladder smoked."""
    gs, view, js, until, errors = page
    gs.send_command("overlay", "set_look", look={"arrange": "floating", "panels": "solid",
                                                 "card_timeline": "glass", "card_ladder": "smoked"})
    until("document.getElementById('stage').classList.contains('cardon-timeline')")
    cls = js("document.getElementById('stage').className")
    assert "cardon-clock" not in cls and "cardon-stages" not in cls and "cardon-ladder" in cls
    assert js("document.querySelector('.orbit-tlbox').classList.contains('mat-glass')")
    until("getComputedStyle(document.querySelector('.orbit-tlbox')).backdropFilter.includes('blur')")
    assert js("getComputedStyle(document.querySelector('.orbit-clockbox')).backgroundColor") in (
        "rgba(0, 0, 0, 0)", "transparent")
    assert js("getComputedStyle(document.getElementById('orbit-sustainer')).backdropFilter") in ("none", "")
    assert js("document.getElementById('ladder').classList.contains('mat-smoked')")
    # clock and timeline both on: one card around both, the clock's material
    gs.send_command("overlay", "set_look", look={"card_clock": "outline", "card_timeline": "auto"})
    until("document.querySelector('.orbit-center').classList.contains('mat-outline')")
    assert not js("document.querySelector('.orbit-tlbox').classList.contains('mat-glass')")
    assert not errors, errors


def check_no_overlap(js):
    boxes = js("""JSON.stringify([...document.querySelectorAll('#orbit-timeline text')].map(t => {
        const b = t.getBBox(); return [b.x, b.y, b.x + b.width, b.y + b.height]; }))""")
    import json

    boxes = json.loads(boxes)
    for i, a in enumerate(boxes):
        assert a[0] >= -1 and a[2] <= 721, a
        for b in boxes[i + 1:]:
            overlap = not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])
            assert not overlap, (a, b)


def test_milestone_callout_explainer_and_ladder(page):
    gs, view, js, until, errors = page
    until("document.querySelectorAll('#ladder text').length >= 3")  # famous altitudes on the ladder
    gs.bus.publish("event.milestone", {"vehicle": "sustainer", "kind": "alt", "value": 8849.0,
                                       "label": "Higher than Mt. Everest",
                                       "note": "Highest mountain on Earth", "t_plus": None}, source="ms")
    until("document.getElementById('co-title').textContent == 'HIGHER THAN MT. EVEREST'", timeout=12000)
    assert js("document.getElementById('co-note').textContent") == "Highest mountain on Earth"
    assert "29,032 FT" in js("document.getElementById('co-sub').textContent")
    gs.send_command("overlay", "show", element="ladder", on=False)
    until("document.getElementById('ladder').classList.contains('hide-el')")
    assert not errors, errors


def test_replay_layer_on_and_off(page):
    gs, view, js, until, errors = page
    import time as _t

    _t.sleep(1.5)  # let the replay buffer fill
    gs.send_command("overlay", "replay", camera="sus_cam", seconds=1.0, speed=0.5, label="liftoff")
    until("document.getElementById('replay').classList.contains('on')")
    assert "/replay/" in js("document.getElementById('replay-img').src")
    assert js("document.getElementById('rp-label').textContent") == "LIFTOFF"
    assert js("document.getElementById('rp-speed').textContent") == "2× SLOW"
    gs.send_command("overlay", "stop_replay")
    until("!document.getElementById('replay').classList.contains('on')")
    assert not errors, errors


@pytest.mark.parametrize("scene", ["scene:map", "scene:3d"])
def test_scenes_go_on_air_like_cameras(page, scene):
    gs, view, js, until, errors = page
    gs.send_command("overlay", "set_program", camera=scene)
    until(f"!!HELIOS.scenes['{scene}'] && HELIOS.scenes['{scene}'].el.classList.contains('program')")
    _ = js("1")
    import time as _t

    _t.sleep(0.6)  # a few frames
    # Something was drawn on the scene's 2D canvas (labels, pad, paths...).
    drawn = js(f"""(() => {{ const el = HELIOS.scenes['{scene}'].el;
        const c = el.tagName === 'CANVAS' ? el : el.querySelectorAll('canvas')[1];
        const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
        let n = 0; for (let i = 3; i < d.length; i += 4 * 97) if (d[i] > 0) n++; return n; }})()""")
    assert drawn > 50, drawn
    gs.send_command("overlay", "set_pip", camera=scene)  # a scene can also be the PiP
    gs.send_command("overlay", "set_program", camera="sus_cam")
    until(f"HELIOS.scenes['{scene}'].el.classList.contains('pip')")
    assert not errors, errors


def test_page_looks_switch_without_errors(page):
    """Every look (presets, plus each readout under each theme) renders without page errors."""
    from helios_gs.sinks.overlay import LOOK_PRESETS

    gs, view, js, until, errors = page
    for name, look in LOOK_PRESETS.items():
        gs.send_command("overlay", "set_look", preset=name)
        want = " ".join(f"{k}-{v}" for k, v in look.items() if isinstance(v, str))
        until(f"'{want}'.split(' ').filter(Boolean).every(c => document.getElementById('stage')"
              ".classList.contains(c))")
    gs.send_command("overlay", "set_look", preset="mission_control")
    until("!!document.querySelector('#orbit-sustainer .g-val svg.seg')")  # seven-segment digits
    until("!!document.querySelector('#orbit-sustainer .g-needle')")
    gs.send_command("overlay", "set_look", key="readout", value="odometer")
    until("!!document.querySelector('#orbit-clock .odo-drum')")
    for theme in ("hud", "minimal", "orbit"):
        gs.send_command("overlay", "set_theme", theme=theme)
        until(f"document.getElementById('stage').classList.contains('theme-{theme}')")
        js("new Promise(r => setTimeout(r, 300))")
    gs.send_command("overlay", "set_look", preset="original")
    until("!document.querySelector('#orbit-clock .odo-drum')")
    assert not errors, errors


PREDICT_SIM = (Path(__file__).parent / "overlay_predict_sim.js").read_text()


def test_dropouts_are_bridged_smoothly(page):
    """Skippy telemetry: the stream never jumps or freezes, stays close to the truth, no SIGNAL LOST."""
    gs, view, js, until, errors = page
    r = json.loads(js(f"JSON.stringify({PREDICT_SIM.split(chr(10), 1)[1].strip().rstrip(';')})"))
    assert r["rawJump"] > 300            # the raw data does jump (the test is meaningful)
    assert r["maxJump"] < 2.0, r         # metres per frame beyond the real motion
    assert r["maxErr"] < 40, r           # through 3-5 s outages at up to ~700 m/s
    assert r["stale"] == 0
    assert js("typeof HELIOS.veh == 'function' && typeof HELIOS.rawVeh == 'function'")
    assert not errors, errors


def test_odometer_rolls_the_short_way(page):
    gs, view, js, until, errors = page
    gs.send_command("overlay", "set_look", key="readout", value="odometer")
    until("document.getElementById('stage').classList.contains('readout-odometer')")
    pos = js("""(() => {
      const el = document.createElement('div'); document.body.appendChild(el);
      const L = HELIOS_LOOK, seen = [];
      for (const v of ['8', '9', '0', '1', '0', '9']) {
        L.setNum(el, v); seen.push(el.querySelector('.odo-drum')._st.pos);
      }
      el.remove(); return JSON.stringify(seen);
    })()""")
    pos = json.loads(pos)
    assert pos == [18, 19, 20, 21, 20, 19]  # 9 → 0 rolls forward one place; 0 → 9 back one
    assert not errors, errors


NEAR_ZERO = (Path(__file__).parent / "overlay_nearzero.js").read_text()


@pytest.mark.parametrize("look", [{"readout": "smooth", "motion": "smooth"},
                                  {"readout": "odometer", "motion": "physical"},
                                  {"readout": "segment", "motion": "physical", "gauge": "dial"}])
def test_gauges_steady_near_zero(page, look):
    """Noise around zero (pad, apogee) must not blink: no minus signs flipping, no arc tip
    popping in and out, no digits torn down and rebuilt."""
    gs, view, js, until, errors = page
    js("window.__r = null; window.__look = " + json.dumps(look) + "; "
       + NEAR_ZERO.split("\n", 3)[3].strip().rstrip(";") + ".then((r) => { window.__r = r; })")
    until("window.__r != null", timeout=10000)
    r = json.loads(js("window.__r"))
    assert r["minus"] == 0 and r["negZero"] == 0 and r["vsMinusZero"] == 0, r
    assert r["arcFlips"] == 0, r
    assert r["rebuilds"] <= 1, r  # at most the first draw in a new style
    assert not errors, errors


def test_gauge_data_cards_and_glass(page):
    gs, view, js, until, errors = page
    gs.send_command("overlay", "set_data", gauges=["accel", "none"], extra=["apogee", "mach"], icon=False)
    until("document.querySelector('#orbit-sustainer .g-label').textContent == 'ACCEL'")
    until("getComputedStyle(document.querySelectorAll('#orbit-sustainer .gauge')[1]).display == 'none'")
    gs.send_command("overlay", "set_look", look={"panels": "glass", "refraction": 50, "dispersion": 60,
                                                 "card_stages": "on", "arrange": "floating"})
    until("!!document.getElementById('hg-glass')")
    until("document.getElementById('stage').style.getPropertyValue('--refract').includes('hg-glass')")
    until("getComputedStyle(document.getElementById('orbit-sustainer')).backdropFilter.includes('blur')")
    assert js("getComputedStyle(document.querySelector('.orbit-center')).backdropFilter") in ("none", "")
    assert not errors, errors


DESIGNS = ("flightdeck", "documentary", "apollo", "aurora", "tower", "onboard", "holo", "blueprint",
           "newsroom", "jumbotron", "viewfinder", "rails")
# Something in each design that only shows once it has drawn real flight data.
DRAWN = {
    "flightdeck": "dz-flightdeck .fd-clock", "documentary": "dz-documentary .doc-fig .n",
    "apollo": "dz-apollo .apo-row:nth-child(2)", "aurora": "dz-aurora .au-clock",
    "tower": "dz-tower .tw-row .val", "onboard": "dz-onboard .ob-speed", "holo": "dz-holo .ho-alt b",
    "blueprint": "dz-blueprint .bp-block .w b", "newsroom": "dz-newsroom .nw-clock b", "jumbotron": None,
    "viewfinder": "dz-viewfinder .vf-rec .tc", "rails": "dz-rails .rl-top .clk",
}


def _painted(sel):
    """JS: how many (sampled) pixels of the canvases under ``sel`` are not transparent."""
    return f"""[...document.querySelectorAll('{sel} canvas')].reduce((n, c) => {{
        const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
        for (let i = 3; i < d.length; i += 4 * 97) if (d[i]) n++;
        return n; }}, 0)"""


def test_designed_themes_draw_and_switch(page):
    """Every designed theme builds its own layer, draws the flight in it, hides the others,
    and keeps obeying the element switches."""
    gs, view, js, until, errors = page
    from helios_gs.sinks.overlay import THEMES
    assert set(DESIGNS) <= set(THEMES)
    assert js("JSON.stringify(HELIOS_DESIGNS.ids())") == json.dumps(list(DESIGNS), separators=(",", ":"))
    for d in DESIGNS:
        gs.send_command("overlay", "set_theme", theme=d)
        until(f"document.getElementById('stage').classList.contains('theme-{d}')")
        until(f"!!document.querySelector('.dz-{d}.dz-on')")
        assert js("document.querySelectorAll('.dz.dz-on').length") == 1
        assert js("getComputedStyle(document.querySelector('.theme-layer.orbit')).display") == "none"
        if DRAWN[d]:
            until(f"/\\d/.test((document.querySelector('.{DRAWN[d]}') || {{}}).textContent || '')")
        if js(f"document.querySelectorAll('.dz-{d} canvas').length"):
            until(_painted(f".dz-{d}") + " > 0")  # the canvases are not blank
    gs.send_command("overlay", "show", element="stages", on=False)
    until("document.querySelector('.dz-jumbotron .jt-canvas').classList.contains('hide-el')")
    gs.send_command("overlay", "show", element="stages", on=True)
    gs.send_command("overlay", "set_theme", theme="orbit")
    until("!document.querySelector('.dz.dz-on')")
    assert not errors, errors


def test_ladder_steady_and_clear_of_booster_card(page):
    """The altitude ladder must not be rebuilt while nothing changes (its labels flickered),
    and must shrink rather than slide under a taller booster card."""
    gs, view, js, until, errors = page
    until("document.querySelectorAll('#ladder text').length > 2")
    # Freeze the feed: same state over and over, as on the pad.
    js("window.__st = JSON.parse(JSON.stringify(HELIOS.state)); HELIOS.feed(window.__st); true")
    js("window.__t0 = performance.now(); window.__iv = setInterval(() => HELIOS.feed(window.__st), 50); true")
    until("performance.now() - window.__t0 > 800")  # let the smoothing settle first
    js("window.__n = 0; new MutationObserver((m) => { window.__n += m.length; })"
       ".observe(document.getElementById('ladder'),"
       " {childList: true, subtree: true, characterData: true}); true")
    js("window.__t0 = performance.now(); true")
    until("performance.now() - window.__t0 > 1000")
    js("clearInterval(window.__iv); true")
    assert js("window.__n") == 0, "ladder rebuilt while nothing changed"
    # A much taller booster card (big font, dials...): the ladder keeps above it.
    js("document.getElementById('orbit-booster').style.paddingTop = '150px'; true")
    until("""(() => { const card = document.getElementById('orbit-booster').getBoundingClientRect();
        const t = [...document.querySelectorAll('#ladder text')].map((e) => e.getBoundingClientRect().bottom);
        return t.length && Math.max(...t) < card.top; })()""")
    assert not errors, errors


def test_frame_camera_band_and_altitude_traces(page):
    """Look "camera: band" puts the picture above the graphics; "trace" draws each stage's
    altitude over time on any theme (but not twice on aurora, which draws its own)."""
    gs, view, js, until, errors = page
    gs.send_command("overlay", "set_look", key="camera", value="band")
    until("document.getElementById('stage').classList.contains('camera-band')")
    until("document.querySelector('#cams > .program').offsetHeight == 1080 - 320")
    gs.send_command("overlay", "set_theme", theme="newsroom")
    until("document.querySelector('#cams > .program').offsetHeight == 1080 - 210")
    gs.send_command("overlay", "set_look", key="camera", value="full")
    until("document.querySelector('#cams > .program').offsetHeight == 1080")
    gs.send_command("overlay", "set_look", key="trace", value="grid")
    until("getComputedStyle(document.getElementById('trace')).display != 'none'")
    until("(HELIOS.state.vehicle.sustainer || {}).phase !== 'pad'", timeout=20000)
    until(_painted("#stage").replace("'#stage canvas'", "'#trace'") + " > 0", timeout=20000)
    gs.send_command("overlay", "set_theme", theme="aurora")
    until("getComputedStyle(document.getElementById('trace')).display == 'none'")
    assert not errors, errors
