"""Go/No-Go poll: service, announcer voicing, the Qt panel."""

import os

import pytest

from tests.conftest import wait_for

STATIONS = [{"name": "range", "label": "Range safety"}, {"name": "tracking", "label": "Tracking",
                                                          "requires": ["trk"]},
            {"name": "stream"}]


def station(make_station, **opts):
    gs = make_station([{"name": "gonogo", "type": "gonogo", "stations": STATIONS, **opts},
                       {"name": "ann", "type": "announcer", "engine": "none"}])
    ev = gs.bus.subscribe("event.poll")
    gs.start()
    return gs, gs.plugin("gonogo"), gs.plugin("ann"), ev


def test_poll_calls_each_station_then_go(make_station):
    gs, gng, ann, ev = station(make_station)
    send = lambda c, **kw: gs.send_command("gonogo", c, **kw)  # noqa: E731
    send("start")
    assert wait_for(lambda: gng.current == "range", timeout=3)
    send("set", station="range", status="go")
    assert wait_for(lambda: gng.current == "tracking", timeout=3)
    send("set", station="stream", status="go")  # answered early: still waiting for tracking
    assert wait_for(lambda: gng.answers["stream"] == "go", timeout=3) and gng.current == "tracking"
    send("set", station="tracking", status="go")
    assert wait_for(lambda: gng.result == "go" and not gng.active, timeout=3)
    assert wait_for(lambda: ann.spoken[-1:] == ["All stations go. We are go for launch."], timeout=3)
    assert ann.spoken[:3] == ["Go, no-go poll for launch.", "Range safety?", "Range safety is go."]
    assert "Tracking?" in ann.spoken and "stream is go." in ann.spoken
    kinds = [m.data["kind"] for m in ev.drain()]
    assert kinds[0] == "start" and kinds[-1] == "result"


def test_nogo_stops_the_poll_and_warnings(make_station):
    gs, gng, ann, _ = station(make_station)
    assert gng.warnings() == {"tracking": ["trk"]}  # required plugin missing
    gs.bus.publish("status.trk", {"state": "ok"}, source="station")
    assert wait_for(lambda: gng.warnings() == {}, timeout=3)
    gng.start_poll()
    gng.answer("range", "go")
    gng.answer("tracking", "nogo")
    assert not gng.active and gng.result == "nogo" and gng.current is None
    assert wait_for(lambda: ann.spoken[-1:] == ["Hold, hold, hold. Tracking is no-go."], timeout=3)
    with pytest.raises(ValueError):
        gng.answer("nobody", "go")
    with pytest.raises(ValueError):
        gng.answer("range", "maybe")
    gs.send_command("gonogo", "reset")
    assert wait_for(lambda: gng.result is None and set(gng.answers.values()) == {"pending"}, timeout=3)
    board = gng.board()
    assert [s["label"] for s in board["stations"]] == ["Range safety", "Tracking", "stream"]


def test_overlay_shows_the_poll(make_station):
    from tests.test_streaming import free_port

    gs = make_station([{"name": "gonogo", "type": "gonogo", "stations": STATIONS},
                       {"name": "overlay", "type": "overlay", "port": free_port()}])
    gs.start()
    gs.plugin("gonogo").start_poll()
    ov = gs.plugin("overlay")
    assert wait_for(lambda: '"poll": {"gonogo": {"active": true' in ov.state_json(), timeout=3)
    assert "poll" in ov.director_state()["show"]


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_poll_panel(qtbot, make_station):
    pytest.importorskip("PySide6")
    from helios_gs.ui.api import StationAPI
    from helios_gs.ui.qt.panel_poll import PollPanel

    gs, gng, _, _ = station(make_station)
    p = PollPanel(StationAPI(gs))
    qtbot.addWidget(p)
    p.start.click()
    qtbot.waitUntil(lambda: (p.tick(True), p.board.get("active"))[1] is True, timeout=3000)
    assert p.result.text() == "POLLING…" and p.rows["range"]["label"].text().startswith("▶")
    assert p.rows["tracking"]["warn"].text() == "⚠"
    for n in ("range", "tracking", "stream"):
        p.rows[n]["buttons"]["go"].click()
        qtbot.waitUntil(lambda n=n: gng.answers[n] == "go", timeout=3000)
    qtbot.waitUntil(lambda: (p.tick(True), p.result.text())[1] == "GO FOR LAUNCH", timeout=3000)
    assert p.rows["stream"]["buttons"]["go"].isChecked() and not p.cancel.isEnabled()
