"""The broadcast page itself, run in a real browser engine (QtWebEngine) against a live station."""

import os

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
    gs = make_station(CAMS + radios + [flight, {"name": "overlay", "type": "overlay", "port": port,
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
    assert js("document.querySelector('#orbit-booster .gauge path:nth-child(2)')"
              ".getAttribute('stroke')") == "#00ff88"
    assert js("getComputedStyle(document.documentElement).getPropertyValue('--boo').trim()") == "#00ff88"
    assert js("document.querySelector('#hud-booster h3').style.color") == "rgb(0, 255, 136)"
    assert not errors, errors
