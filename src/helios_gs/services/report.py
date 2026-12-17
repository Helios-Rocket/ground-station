"""Flight report: one self-contained HTML page per flight, written automatically.

When every stage has landed (or on ``generate``, or when the station stops
after a liftoff) this writes ``report.html`` to the session folder: apogee,
top speed, Mach and acceleration per stage; the event timeline against the
plan; where each stage came down (coordinates, distance and bearing from the
pad); milestones passed; radio link quality per source; and altitude and
speed charts. No scripts, no network, no external files: it opens anywhere,
prints, and can be emailed to the team the evening of the launch.

The report is also published on ``report.<name>`` (``{"path", "t_wall"}``).
"""

from __future__ import annotations

import html
import math
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from ..core.messages import Message
from ..core.plugin import Plugin, State, register_plugin
from ..recovery import compass, distance_bearing, fmt_coord, fmt_distance
from .flight import EVENT_LABELS, EVENT_ORDER

COLORS = {"sustainer": "#1e88e5", "booster": "#fb8c00"}


class ReportOptions(BaseModel):
    vehicles: list[str] = ["sustainer", "booster"]
    units: str | None = None  # default: ui_settings.units
    #: Write the report when every vehicle has landed.
    on_landing: bool = True
    #: Write it when the station stops, if anything flew.
    on_stop: bool = True
    #: Samples per second kept for the charts.
    sample_hz: float = 4.0
    filename: str = "report.html"


@register_plugin("report")
class FlightReport(Plugin):
    """Writes ``report.html`` (flight summary, events, landing spots, link quality, charts)."""

    Options = ReportOptions
    publishes = ("report.<name>",)
    stop_order = 90  # after producers, so the last data is in

    def on_start(self) -> None:
        self.reset()
        self.link: dict[str, dict[str, Any]] = {}
        self.written: Path | None = None
        self.subscribe("vehicle.*", "event.*", "mission.*", "status.*", handler=self._on_msgs, maxsize=20_000)
        self.accept_commands()
        self.set_state(State.OK, "waiting for a flight")

    def reset(self) -> None:
        self.series: dict[str, list[tuple[float, float | None, float | None]]] = {
            v: [] for v in self.opts.vehicles}  # (t_plus, alt_agl, speed)
        self.peak: dict[str, dict[str, float]] = {v: {} for v in self.opts.vehicles}
        self.last: dict[str, dict[str, Any]] = {}
        self.events: list[dict[str, Any]] = []
        self.milestones: list[dict[str, Any]] = []
        self.plan: list[dict[str, Any]] = []
        self.t0: float | None = None
        self.landed: set[str] = set()
        self._sample_t: dict[str, float] = {}
        self._auto_done = False

    def on_stop(self) -> None:
        if self.opts.on_stop and self.events and not self._auto_done:
            try:
                self.write()
            except Exception:  # noqa: BLE001
                self.log.exception("report failed")

    def handle_command(self, cmd: dict[str, Any]) -> None:
        if cmd.get("cmd") == "generate":
            self.write()
        elif cmd.get("cmd") == "reset":  # e.g. the simulated flight was restarted
            self.reset()
            self.set_state(State.OK, "waiting for a flight")
        else:
            raise ValueError(f"unknown command {cmd.get('cmd')!r}")

    # ----------------------------------------------------------------- input
    def _on_msgs(self, msgs: list[Message]) -> None:
        for m in msgs:
            cat, _, name = m.topic.partition(".")
            d = m.data
            if not isinstance(d, dict):
                continue
            if cat == "vehicle" and name in self.series:
                self._vehicle(name, d)
            elif m.topic == "event.flight":
                if not any(e["vehicle"] == d.get("vehicle") and e["event"] == d.get("event")
                           for e in self.events):
                    self.events.append(dict(d))
                if d.get("event") == "landing":
                    self.landed.add(str(d.get("vehicle")))
                    self._maybe_auto()
            elif m.topic == "event.milestone":
                self.milestones.append(dict(d))
            elif cat == "mission":
                if d.get("mode") == "idle" and not d.get("events") and self.events:
                    self.reset()  # recycled: next flight
                self.t0 = d.get("t0", self.t0)
                self.plan = d.get("plan") or self.plan
            elif cat == "status" and d.get("counters") and "packets" in d["counters"]:
                self.link[name] = {"vehicle": d.get("vehicle"), "type": d.get("type"),
                                   **{k: d["counters"].get(k, 0) for k in
                                      ("packets", "crc_errors", "parse_errors")}}

    def _vehicle(self, v: str, d: dict[str, Any]) -> None:
        if d.get("phase") in (None, "pad") and not self.events:
            return
        self.last[v] = d
        pk = self.peak[v]
        for key, val in (("alt", d.get("alt_agl")), ("speed", d.get("speed")), ("mach", d.get("mach")),
                         ("accel", d.get("accel")), ("range", d.get("downrange_m"))):
            if isinstance(val, (int, float)) and math.isfinite(val) and val > pk.get(key, -math.inf):
                pk[key] = float(val)
        now = time.time()
        if self.t0 is None or now - self._sample_t.get(v, 0) < 1 / self.opts.sample_hz:
            return
        self._sample_t[v] = now
        self.series[v].append((now - self.t0, d.get("alt_agl"), d.get("speed")))
        self.mark_data()

    def _maybe_auto(self) -> None:
        flown = {e["vehicle"] for e in self.events if e.get("event") == "liftoff"}
        if self.opts.on_landing and flown and flown <= self.landed and not self._auto_done:
            self._auto_done = True
            self.write()

    # ---------------------------------------------------------------- output
    def _units(self) -> str:
        if self.opts.units:
            return self.opts.units
        app = self.ctx.app
        return getattr(app.config.ui_settings, "units", "imperial") if app else "imperial"

    def write(self) -> Path:
        path = Path(self.ctx.session_dir) / self.opts.filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.render())
        self.written = path
        self.publish("report", {"path": str(path), "t_wall": time.time()})
        self.set_state(State.OK, f"wrote {path.name}")
        self.log.info("flight report: %s", path)
        return path

    def render(self) -> str:
        u = self._units()
        st = self.ctx.station
        mission = html.escape(str(getattr(st, "mission_name", "") or "Flight"))
        pad = getattr(st, "pad", None) or getattr(st, "location", None)
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(self.t0 or time.time()))
        alt = (lambda m: f"{m:,.0f} m") if u == "metric" else (lambda m: f"{m / 0.3048:,.0f} ft")
        spd = (lambda s: f"{s:,.0f} m/s") if u == "metric" else (lambda s: f"{s * 2.236936:,.0f} mph")
        out = [_HEAD.format(title=f"{mission} flight report"),
               f"<h1>{mission} <span>flight report</span></h1><p class=sub>{when} · "
               f"{html.escape(str(getattr(st, 'name', '')))}</p>"]
        # summary cards
        out.append("<div class=cards>")
        for v in self.opts.vehicles:
            pk = self.peak.get(v) or {}
            if not pk:
                continue
            rows = [("Apogee", alt(pk["alt"]) if "alt" in pk else "—"),
                    ("Top speed", spd(pk["speed"]) if "speed" in pk else "—"),
                    ("Max Mach", f"{pk['mach']:.2f}" if "mach" in pk else "—"),
                    ("Max accel", f"{pk['accel'] / 9.80665:.1f} g" if "accel" in pk else "—")]
            ev = {e["event"]: e for e in self.events if e.get("vehicle") == v}
            ap = ev.get("apogee", {}).get("t_plus")
            ld = ev.get("landing", {}).get("t_plus")
            if ap is not None:
                rows.append(("Time to apogee", f"{ap:.1f} s"))
            if ld is not None:
                rows.append(("Flight time", f"{ld:.0f} s"))
            land = self.last.get(v) or {}
            if land.get("lat") is not None:
                rows.append(("Came down at", fmt_coord(land["lat"], land["lon"])))
                if pad:
                    dist, brg = distance_bearing(pad.lat, pad.lon, land["lat"], land["lon"])
                    rows.append(("From the pad", f"{fmt_distance(dist, u)} {compass(brg)} ({brg:03.0f}°)"))
            body = "".join(f"<tr><th>{k}</th><td>{html.escape(val)}</td></tr>" for k, val in rows)
            status = "landed" if v in self.landed else "no landing detected"
            out.append(f"<div class=card style='border-top-color:{COLORS.get(v, '#888')}'>"
                       f"<h2>{v.upper()} <small>{status}</small></h2><table>{body}</table></div>")
        out.append("</div>")
        # charts
        out.append("<h3>Altitude</h3>" + self._chart(1, alt, u))
        out.append("<h3>Speed</h3>" + self._chart(2, spd, u))
        # events vs plan
        plan = {(p.get("vehicle"), p["event"]): p["t"] for p in self.plan if "event" in p}
        rows = []
        order = {e: i for i, e in enumerate(EVENT_ORDER)}
        for e in sorted(self.events, key=lambda e: (e.get("t_plus") is None, e.get("t_plus") or 0,
                                                    order.get(e.get("event"), 99))):
            name, v, tp = e.get("event"), e.get("vehicle"), e.get("t_plus")
            planned = plan.get((v, name), plan.get((None, name)))
            delta = "" if planned is None or tp is None else f"{tp - planned:+.1f} s"
            who = html.escape(str(v or "").upper())
            rows.append(f"<tr><td style='color:{COLORS.get(v, '#888')}'>{who}</td>"
                        f"<td>{html.escape(EVENT_LABELS.get(name, str(name)))}</td>"
                        f"<td>{'' if tp is None else f'T+{tp:.1f} s'}</td>"
                        f"<td>{'' if planned is None else f'T+{planned:.1f} s'}</td><td>{delta}</td>"
                        f"<td>{alt(e['alt_agl']) if e.get('alt_agl') is not None else ''}</td></tr>")
        if rows:
            out.append("<h3>Events</h3><table class=grid><tr><th>Stage</th><th>Event</th><th>Actual</th>"
                       "<th>Planned</th><th>Δ</th><th>Altitude</th></tr>" + "".join(rows) + "</table>")
        if self.milestones:
            ms = "".join(f"<li><b>{html.escape(str(m.get('vehicle', '')).title())}</b> "
                         f"{html.escape(str(m.get('label', '')))}"
                         + (f" <span class=dim>T+{m['t_plus']:.1f} s</span>" if m.get("t_plus") is not None
                            else "") + "</li>" for m in self.milestones)
            out.append(f"<h3>Milestones</h3><ul>{ms}</ul>")
        if self.link:
            rows = []
            for n, s in sorted(self.link.items()):
                total = s["packets"] or 0
                bad = (s["crc_errors"] or 0) + (s["parse_errors"] or 0)
                pct = 100 * (total - bad) / total if total else 0
                veh = html.escape(str(s.get("vehicle") or ""))
                rows.append(f"<tr><td>{html.escape(n)}</td><td>{veh}</td>"
                            f"<td>{total:,.0f}</td><td>{bad:,.0f}</td><td>{pct:.1f}%</td></tr>")
            out.append("<h3>Radio links</h3><table class=grid><tr><th>Source</th><th>Stage</th>"
                       "<th>Packets</th><th>Bad</th><th>Good</th></tr>" + "".join(rows) + "</table>")
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        out.append(f"<p class=foot>Generated by Helios Ground Station at {stamp}."
                   " Data files for this flight are in the same folder.</p></body></html>")
        return "\n".join(out)

    def _chart(self, idx: int, fmt: Any, units: str) -> str:
        """Inline SVG line chart of series column ``idx`` (1 alt, 2 speed) for every stage."""
        w, h, ml, mb, mt, mr = 900, 260, 70, 28, 10, 16
        pts = {v: [(s[0], s[idx]) for s in ser if s[idx] is not None and s[0] >= -2]
               for v, ser in self.series.items()}
        allp = [p for ps in pts.values() for p in ps]
        if len(allp) < 2:
            return "<p class=dim>No data.</p>"
        t1 = max(t for t, _ in allp) or 1
        # Round axis ticks in display units: find the display value of the max, pick a nice step.
        top = max(y for _, y in allp) or 1
        per = _display_factor(fmt)
        ystep = _nice_step(top * per / 4) / per
        y1 = ystep * math.ceil(top / ystep)
        x = lambda t: ml + (w - ml - mr) * max(0.0, t) / t1  # noqa: E731
        y = lambda val: h - mb - (h - mb - mt) * val / y1  # noqa: E731
        g = [f"<svg viewBox='0 0 {w} {h}' class=chart>"]
        for i in range(round(y1 / ystep) + 1):
            val = ystep * i
            g.append(f"<line x1={ml} x2={w - mr} y1={y(val):.1f} y2={y(val):.1f} class=gl />"
                     f"<text x={ml - 6} y={y(val) + 4:.1f} text-anchor=end>{html.escape(fmt(val))}</text>")
        step = _nice_step(t1 / 6)
        tt = 0.0
        while tt <= t1:
            g.append(f"<text x={x(tt):.1f} y={h - 8} text-anchor=middle>{tt:.0f} s</text>")
            tt += step
        for v, ps in pts.items():
            if len(ps) > 1:
                d = " ".join(f"{x(t):.1f},{y(val):.1f}" for t, val in ps)
                col = COLORS.get(v, "#888")
                g.append(f"<polyline points='{d}' fill=none stroke='{col}' stroke-width=2.5 />")
        marks = sorted((e["t_plus"], e["event"], e.get("vehicle")) for e in self.events
                       if e.get("event") in ("apogee", "separation", "main") and e.get("t_plus") is not None)
        right_edge: list[float] = []  # per label row, where the last label ends
        seen: list[tuple[float, str]] = []
        for tp, name, veh in marks:
            if any(n == name and abs(t - tp) < 1.0 for t, n in seen):
                continue  # separation is reported by both stages
            seen.append((tp, name))
            colr = "#556" if name == "separation" else COLORS.get(veh or "", "#556")
            xx = x(tp)
            label = EVENT_LABELS.get(name, name)
            width = 6.2 * len(label) + 8
            row = next((i for i, r in enumerate(right_edge) if xx > r), len(right_edge))
            if row >= 4:
                continue
            if row == len(right_edge):
                right_edge.append(0.0)
            right_edge[row] = xx + width
            g.append(f"<line x1={xx:.1f} x2={xx:.1f} y1={mt} y2={h - mb} class=ev />"
                     f"<text x={xx + 4:.1f} y={mt + 12 + 14 * row} style='fill:{colr}'>"
                     f"{html.escape(label)}</text>")
        g.append("</svg>")
        return "".join(g)


def _display_factor(fmt: Any) -> float:
    """Display units per SI unit for a formatter (e.g. 3.28 for feet), probed from its output."""
    try:
        return float(fmt(1e6).split()[0].replace(",", "")) / 1e6 or 1.0
    except (ValueError, IndexError):
        return 1.0


def _nice_step(raw: float) -> float:
    if raw <= 0:
        return 1.0
    mag = 10 ** math.floor(math.log10(raw))
    return next(m * mag for m in (1, 2, 5, 10) if m * mag >= raw)


_HEAD = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body {{ font: 15px/1.45 -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; color: #1b1f24;
       max-width: 960px; margin: 32px auto; padding: 0 16px; }}
h1 {{ font-size: 30px; letter-spacing: 4px; margin: 0; }}
h1 span {{ font-weight: 400; color: #667; letter-spacing: 1px; }}
h2 {{ font-size: 16px; letter-spacing: 3px; margin: 0 0 8px; }}
h2 small {{ font-weight: 400; color: #889; letter-spacing: 0; }}
h3 {{ margin: 28px 0 8px; font-size: 15px; letter-spacing: 2px; text-transform: uppercase; color: #445; }}
.sub, .dim, .foot {{ color: #778; }} .foot {{ margin-top: 40px; font-size: 12px; }}
.cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px;
          margin-top: 20px; }}
.card {{ border: 1px solid #dde; border-top: 4px solid; border-radius: 8px; padding: 14px 16px; }}
.card th {{ text-align: left; font-weight: 500; color: #667; padding: 2px 16px 2px 0; }}
.card td {{ font-variant-numeric: tabular-nums; font-weight: 600; }}
table.grid {{ border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums; }}
table.grid th, table.grid td {{ text-align: left; padding: 5px 10px; border-bottom: 1px solid #eef; }}
table.grid th {{ color: #667; font-weight: 600; }}
svg.chart {{ width: 100%; height: auto; font-size: 11px; fill: #667; }}
svg .gl {{ stroke: #e6e8ee; }} svg .ev {{ stroke: #aab; stroke-dasharray: 4 4; }} svg .evt {{ fill: #556; }}
@media print {{ body {{ margin: 0; }} }}
</style></head><body>"""
