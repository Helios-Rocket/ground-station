/* Helios broadcast overlay: designed themes, part 1.
 *
 * Each theme here is a complete design (its own layout, type, motion and graphics), not a
 * recolour. A theme builds its layer once (``build``) and draws every animation frame
 * (``draw``) from the API overlay.js passes in (A: vehicle state, mission, units, easing...).
 * The shared parts (callouts, lower third, countdown, captions, poll) are restyled per theme
 * in overlay_designs.css. Parts carry the usual ``el-*`` classes so the director's element
 * switches hide them like everywhere else.
 */
(() => {
  "use strict";
  const DESIGNS = {}, ORDER = [];
  const FT = 0.3048, MPH = 0.44704;

  // ------------------------------------------------------------ helpers
  const H = {
    el(tag, cls, parent, html) {
      const e = document.createElement(tag);
      if (cls) e.className = cls;
      if (html != null) e.innerHTML = html;
      if (parent) parent.appendChild(e);
      return e;
    },
    txt(e, s) { s = s == null ? "" : String(s); if (e.textContent !== s) e.textContent = s; },
    clamp: (x, a, b) => Math.max(a, Math.min(b, x)),
    canvas(parent, cls, w = 1920, h = 1080) {
      const c = H.el("canvas", cls, parent);
      c.width = w; c.height = h;
      return c.getContext("2d");
    },
    // Numbers in the display units (not strings): for tapes, dials and bars.
    altU: (A, m) => (A.units === "metric" ? m : m / FT),
    spdU: (A, v) => (A.units === "metric" ? v * 3.6 : v / MPH),
    altUnit: (A) => (A.units === "metric" ? "M" : "FT"),
    spdUnit: (A) => (A.units === "metric" ? "KM/H" : "MPH"),
    // "T+ 01:12" (or with tenths, motorsport style "T+ 1:12.4").
    clock(t, tenths) {
      if (t == null || !isFinite(t)) return tenths ? "T  -:--.-" : "T  --:--";
      const neg = t < 0, a = Math.abs(t);
      const m = Math.floor(a / 60), s = a - m * 60;
      const p = (n) => String(n).padStart(2, "0");
      if (tenths) return `T${neg ? "−" : "+"} ${m}:${p(Math.floor(s))}.${Math.floor((s % 1) * 10)}`;
      const si = neg ? Math.ceil(a) : Math.floor(a);
      return `T${neg ? "−" : "+"} ${p(Math.floor(si / 60))}:${p(si % 60)}`;
    },
    // Mission events that are new since the last call (none on the first call: no replaying
    // the whole history when the page opens mid-flight). A shorter list = a new flight.
    newEvents(memo, A) {
      const m = A.mission(), evs = (m && m.events) || [];
      if (!memo.seen || evs.length < memo.n) {
        const first = !memo.seen;
        memo.seen = new Set(evs.map((e) => e.vehicle + ":" + e.event));
        memo.n = evs.length;
        return first ? [] : evs.slice();
      }
      memo.n = evs.length;
      const out = [];
      for (const e of evs) {
        const k = e.vehicle + ":" + e.event;
        if (!memo.seen.has(k)) { memo.seen.add(k); out.push(e); }
      }
      return out;
    },
    happened(A, name) {
      const m = A.mission();
      return !!(m && (m.events || []).some((e) => e.event === name));
    },
    eventT(A, names, vehicle) {
      const m = A.mission();
      let t = null;
      for (const e of (m && m.events) || []) {
        if (names.includes(e.event) && (!vehicle || e.vehicle === vehicle)) t = t == null ? e.t_plus : Math.max(t, e.t_plus);
      }
      return t;
    },
    planT(A, names) {
      const m = A.mission();
      let t = null;
      for (const p of (m && m.plan) || []) if (names.includes(p.event)) t = t == null ? p.t : Math.max(t, p.t);
      return t;
    },
    // The story so far, in one word, for the vehicle the camera shows.
    phase(A, v) {
      const m = A.mission(), st = A.veh(v || A.focusVeh());
      if (st && st.phase && st.phase !== "pad") return st.phase;
      if (m && m.mode === "flight" && H.happened(A, "landing")) return "landed";
      return "pad";
    },
    code: (v) => ({ sustainer: "SUS", booster: "BST" }[v] || ""), // three letters, timing-screen style
    nice(x) { // round a scale maximum up to 1, 2 or 5 x 10^n
      const e = Math.pow(10, Math.floor(Math.log10(Math.max(x, 1e-9))));
      for (const k of [1, 2, 5, 10]) if (k * e >= x) return k * e;
      return 10 * e;
    },
  };

  function layer(id) {
    const d = DESIGNS[id];
    if (!d.root) {
      d.root = H.el("div", `theme-layer dz dz-${id}`);
      const st = document.getElementById("stage");
      st.insertBefore(d.root, document.getElementById("countdown"));
    }
    return d.root;
  }
  window.HELIOS_DESIGNS = {
    H,
    define(id, d) { DESIGNS[id] = d; ORDER.push(id); },
    ids: () => ORDER.slice(),
    has: (id) => !!DESIGNS[id],
    draw(id, A, dt, now) {
      const d = DESIGNS[id], r = layer(id);
      if (!d.built) { d.built = true; d.build(r, A); }
      d.draw(A, dt, now);
    },
    sync(theme) { for (const id of ORDER) if (DESIGNS[id].root) DESIGNS[id].root.classList.toggle("dz-on", id === theme); },
  };
  const define = window.HELIOS_DESIGNS.define;

  // ================================================== ALTITUDE TRACES
  // Any theme (look "trace"): each stage's altitude over the flight, drawn faintly across the
  // camera picture behind the graphics. faint: thin lines; glow: lines of light; grid: faint
  // lines with altitude hairlines and the flight events marked along the bottom.
  const TR = { c: null, last: 0, scale: null };
  const TRACE_RGB = { sustainer: [120, 200, 255], booster: [255, 170, 90] };
  window.HELIOS_DESIGNS.trace = function (A, mode, dt, now) {
    if (!TR.c) {
      TR.c = H.canvas(null, "trace-canvas");
      TR.c.canvas.id = "trace";
      const st = document.getElementById("stage");
      st.insertBefore(TR.c.canvas, document.getElementById("vignette").nextSibling);
    }
    const c = TR.c, el = c.canvas;
    const on = mode && mode !== "off" && A.D.theme !== "aurora";
    el.style.display = on ? "" : "none";
    if (!on || now - TR.last < 33) return;
    const step = (now - TR.last) / 1000;
    TR.last = now;
    // The picture's area (the camera may sit above a band, or between letterbox bars).
    const prog = document.querySelector("#cams > .program");
    const top = Math.max((prog ? prog.offsetTop : 0) + 130, A.D.layout === "pip" ? 330 : 0), GY = (prog ? prog.offsetTop + prog.offsetHeight : 1080) - 34;
    const tn = A.nowT(), prof = A.profile;
    let hi = 300, t0 = Infinity;
    for (const v of A.STAGES) for (const p of prof[v] || []) { hi = Math.max(hi, p[1]); t0 = Math.min(t0, p[0]); }
    TR.scale = A.ease("trace.sc", hi * 1.15, Math.min(step, 0.25), 1.5);
    const tStart = isFinite(t0) ? Math.max(t0 - 3, tn - 600) : tn - 30, span = Math.max(30, tn - tStart);
    const X0 = 110, X1 = 1790;
    const X = (t) => X0 + (t - tStart) / span * (X1 - X0), Y = (a) => GY - Math.max(0, a) / TR.scale * (GY - top);
    c.clearRect(0, 0, 1920, 1080);
    if (mode === "grid") {
      const st = H.nice(H.altU(A, TR.scale) / 4), unit = H.altUnit(A).toLowerCase();
      c.font = "500 15px Jost, sans-serif"; c.textBaseline = "bottom"; c.lineWidth = 1;
      for (let k = 1; k * st < H.altU(A, TR.scale); k++) {
        const y = Y(k * st * (A.units === "metric" ? 1 : FT));
        c.strokeStyle = "rgba(255,255,255,.12)"; c.beginPath(); c.moveTo(X0, y); c.lineTo(X1, y); c.stroke();
        c.fillStyle = "rgba(255,255,255,.45)"; c.fillText(`${(k * st).toLocaleString("en-US")} ${unit}`, X0 + 4, y - 3);
      }
      const m = A.mission();
      c.textAlign = "center"; c.textBaseline = "top";
      let lastX = -1e9;
      for (const e of (m && m.events) || []) {
        if (m.t0 == null) break;
        const x = X(m.t0 + e.t_plus);
        if (x < X0) continue;
        c.strokeStyle = "rgba(255,255,255,.18)"; c.beginPath(); c.moveTo(x, GY); c.lineTo(x, GY + 8); c.stroke();
        if (x - lastX > 90) { c.fillStyle = "rgba(255,255,255,.5)"; c.fillText(A.eventName(e).toUpperCase(), x, GY + 10); lastX = x; }
      }
      c.textAlign = "left";
    }
    const glow = mode === "glow";
    if (glow) c.globalCompositeOperation = "lighter";
    for (const v of A.STAGES) {
      const pts = (prof[v] || []).filter((p) => p[0] >= tStart).map((p) => [X(p[0]), Y(p[1])]);
      if (pts.length < 2) continue;
      const [R, G, B] = TRACE_RGB[v];
      const passes = glow ? [[14, .07], [6, .16], [2, .7]] : [[4, .22, "0,0,0"], [2, .5]];
      for (const [w, a, rgb] of passes) {
        c.strokeStyle = `rgba(${rgb || `${R},${G},${B}`},${a})`; c.lineWidth = w; c.lineJoin = "round";
        c.beginPath(); c.moveTo(pts[0][0], pts[0][1]);
        for (const p of pts) c.lineTo(p[0], p[1]);
        c.stroke();
      }
      const h = pts[pts.length - 1];
      c.fillStyle = `rgba(${R},${G},${B},${glow ? .9 : .7})`;
      c.beginPath(); c.arc(h[0], h[1], glow ? 5 : 3.5, 0, 7); c.fill();
      if (glow) {
        const g = c.createRadialGradient(h[0], h[1], 0, h[0], h[1], 36);
        g.addColorStop(0, `rgba(${R},${G},${B},.5)`); g.addColorStop(1, `rgba(${R},${G},${B},0)`);
        c.fillStyle = g; c.beginPath(); c.arc(h[0], h[1], 36, 0, 7); c.fill();
      }
    }
    c.globalCompositeOperation = "source-over";
  };

  // ====================================================== 1. FLIGHT DECK
  // A fighter-jet head-up display in phosphor green: speed and altitude tapes, a pitch
  // ladder with a flight-path marker, and an event tape across the top instead of a heading.
  const FD = "#a6ffbf";
  define("flightdeck", {
    build(r) {
      this.att = H.canvas(r, "fd-att el-attitude");
      this.main = H.canvas(r, "fd-main el-stages");
      this.top = H.canvas(r, "fd-top el-timeline");
      this.foot = H.el("div", "fd-foot el-clock", r,
        '<div class="fd-mode"></div><div class="fd-clock"></div><div class="fd-other"></div>');
    },
    draw(A, dt) {
      const v = A.focusVeh(), st = A.veh(v);
      const other = A.STAGES.find((x) => x !== v), so = A.veh(other);
      this.drawTapes(A, st, dt);
      this.drawLadder(A, st, dt);
      this.drawTop(A);
      const f = this.foot;
      H.txt(f.children[0], st ? (A.PHASES[H.phase(A, v)] || "") + "  ·  " + A.TITLES[v] : "");
      H.txt(f.children[1], A.fmtClock(A.tPlus(A.mission())));
      const oa = so && so.alt_agl != null ? A.rd("fd.oa", so.alt_agl, 250) : null;
      H.txt(f.children[2], oa != null ? `${other === "sustainer" ? "SUS" : "BST"}  ${A.U.alt(Math.max(0, oa)).join(" ")}` : "");
    },
    style(c, w = 2) {
      c.strokeStyle = FD; c.fillStyle = FD; c.lineWidth = w;
      c.shadowColor = "rgba(0,0,0,.85)"; c.shadowBlur = 4;
    },
    tape(c, x, side, value, minor, perMinor, every, title, sub) {
      const cy = 560, half = 230;
      this.style(c);
      c.beginPath(); c.moveTo(x, cy - half); c.lineTo(x, cy + half); c.stroke();
      c.font = "26px 'Share Tech Mono', monospace";
      c.textAlign = side < 0 ? "right" : "left"; c.textBaseline = "middle";
      const k0 = Math.floor((value - half / perMinor * minor) / minor), k1 = Math.ceil((value + half / perMinor * minor) / minor);
      for (let k = k0; k <= k1; k++) {
        const y = cy - (k * minor - value) / minor * perMinor;
        const d = Math.abs(y - cy);
        if (d > half) continue;
        c.globalAlpha = 1 - Math.pow(d / half, 3);
        const major = k % every === 0;
        c.beginPath(); c.moveTo(x, y); c.lineTo(x + side * (major ? 22 : 11), y); c.stroke();
        if (major && d > 26) c.fillText(Math.round(k * minor).toLocaleString("en-US"), x + side * 30, y);
      }
      c.globalAlpha = 1;
      // The pointer box with the exact value.
      const bw = 170, bh = 50, bx = side < 0 ? x - 14 - bw : x + 14;
      c.fillStyle = "rgba(0,12,4,.55)";
      c.beginPath();
      if (side < 0) { c.moveTo(x, cy); c.lineTo(x - 14, cy - 12); c.lineTo(x - 14, cy - bh / 2); c.lineTo(bx, cy - bh / 2);
        c.lineTo(bx, cy + bh / 2); c.lineTo(x - 14, cy + bh / 2); c.lineTo(x - 14, cy + 12); }
      else { c.moveTo(x, cy); c.lineTo(x + 14, cy - 12); c.lineTo(x + 14, cy - bh / 2); c.lineTo(bx + bw, cy - bh / 2);
        c.lineTo(bx + bw, cy + bh / 2); c.lineTo(x + 14, cy + bh / 2); c.lineTo(x + 14, cy + 12); }
      c.closePath(); c.fill();
      this.style(c); c.stroke();
      c.font = "34px 'Share Tech Mono', monospace"; c.textAlign = "center";
      c.fillText(Math.round(value).toLocaleString("en-US"), bx + bw / 2, cy + 2);
      c.font = "22px 'Share Tech Mono', monospace"; c.textAlign = side < 0 ? "right" : "left";
      c.fillText(title, x + side * 8, cy - half - 26);
      sub.forEach((s, i) => c.fillText(s, x + side * 8, cy + half + 30 + i * 30));
    },
    drawTapes(A, st, dt) {
      const c = this.main;
      c.clearRect(0, 0, 1920, 1080);
      if (!st) return;
      const met = A.units === "metric";
      const spd = H.spdU(A, A.ease("fd.s", st.speed || 0, dt, 10) || 0);
      const alt = H.altU(A, A.ease("fd.a", Math.max(0, st.alt_agl || 0), dt, 10) || 0);
      const mach = A.rd("fd.m", st.mach || 0, 200), g = A.rd("fd.g", (st.accel || 0) / A.G0, 200);
      const vs = A.rd("fd.vs", H.altU(A, st.vvel || 0), 200), mx = A.rd("fd.mx", H.altU(A, st.max_alt_agl || 0), 500);
      this.tape(c, 420, -1, spd, met ? 20 : 10, 22, 5, "GS " + H.spdUnit(A),
        [`M ${A.fx(mach, 2)}`, `G ${A.fx(g, 1)}`]);
      this.tape(c, 1500, 1, alt, met ? 20 : 100, 22, 5, "ALT " + H.altUnit(A),
        [`VS ${vs >= 0 ? "+" : ""}${A.fmtInt(vs)}`, `MAX ${A.fmtInt(mx)}`]);
    },
    drawLadder(A, st, dt) {
      const c = this.att;
      c.clearRect(0, 0, 1920, 1080);
      const cx = 960, cy = 540, px = 9;
      this.style(c);
      // Boresight: the fixed "W" in the middle.
      c.beginPath(); c.moveTo(cx - 44, cy); c.lineTo(cx - 22, cy); c.lineTo(cx - 11, cy + 14); c.lineTo(cx, cy);
      c.lineTo(cx + 11, cy + 14); c.lineTo(cx + 22, cy); c.lineTo(cx + 44, cy); c.stroke();
      if (!st) return;
      const att = st.attitude || {};
      const sp = st.speed || 0;
      const gamma = sp > 3 ? Math.asin(H.clamp((st.vvel || 0) / sp, -1, 1)) * 180 / Math.PI : 90;
      const pitch = A.ease("fd.p", att.pitch_deg != null ? att.pitch_deg : gamma, dt, 5);
      const roll = A.ease("fd.r", att.tilt_only ? 0 : (att.roll_deg || 0), dt, 5);
      c.save();
      c.beginPath(); c.rect(cx - 330, cy - 300, 660, 600); c.clip();
      c.translate(cx, cy); c.rotate(-roll * Math.PI / 180);
      c.font = "20px 'Share Tech Mono', monospace"; c.textBaseline = "middle";
      for (let p = -90; p <= 90; p += 10) {
        if (p === 0) continue;
        const y = (pitch - p) * px;
        if (Math.abs(y) > 300) continue;
        c.setLineDash(p < 0 ? [12, 8] : []);
        const tip = p > 0 ? 12 : -12;
        c.beginPath();
        c.moveTo(-170, y + tip); c.lineTo(-170, y); c.lineTo(-70, y);
        c.moveTo(70, y); c.lineTo(170, y); c.lineTo(170, y + tip);
        c.stroke();
        c.textAlign = "right"; c.fillText(String(Math.abs(p)), -180, y);
        c.textAlign = "left"; c.fillText(String(Math.abs(p)), 180, y);
      }
      c.setLineDash([]);
      // Horizon line, long.
      const hy = pitch * px;
      if (Math.abs(hy) < 300) { c.beginPath(); c.moveTo(-320, hy); c.lineTo(-60, hy); c.moveTo(60, hy); c.lineTo(320, hy); c.stroke(); }
      // Flight-path marker: where the rocket is actually going.
      const fy = (pitch - gamma) * px;
      if (Math.abs(fy) < 280) {
        c.beginPath(); c.arc(0, fy, 12, 0, Math.PI * 2);
        c.moveTo(-12, fy); c.lineTo(-34, fy); c.moveTo(12, fy); c.lineTo(34, fy); c.moveTo(0, fy - 12); c.lineTo(0, fy - 24);
        c.stroke();
      }
      c.restore();
    },
    drawTop(A) {
      const c = this.top, m = A.mission(), t = A.tPlus(m);
      c.clearRect(0, 0, 1920, 1080);
      if (t == null) return;
      const x0 = 640, x1 = 1280, cx = 960, y = 120, pps = 18;
      this.style(c);
      c.font = "20px 'Share Tech Mono', monospace"; c.textAlign = "center"; c.textBaseline = "bottom";
      for (let s = Math.floor(t - (cx - x0) / pps); s <= t + (x1 - cx) / pps; s++) {
        const x = cx + (s - t) * pps;
        if (x < x0 || x > x1) continue;
        c.globalAlpha = 1 - Math.pow(Math.abs(x - cx) / (cx - x0), 3);
        const major = s % 10 === 0;
        c.beginPath(); c.moveTo(x, y); c.lineTo(x, y - (major ? 16 : 7)); c.stroke();
        if (major && Math.abs(x - cx) > 24) c.fillText((s < 0 ? "−" : "") + Math.abs(s), x, y - 20);
      }
      // Events (done: filled; planned: hollow).
      const seen = new Set();
      const marks = [];
      for (const e of (m && m.events) || []) { seen.add(e.event); marks.push([e.t_plus, A.eventName(e), true]); }
      for (const p of (m && m.plan) || []) if (!seen.has(p.event)) marks.push([p.t, A.eventName(p), false]);
      c.textBaseline = "top";
      marks.sort((a, b) => a[0] - b[0]);
      const rowEnd = [-1e9, -1e9]; // labels on two rows; one that fits on neither is left out
      for (const [et, name, done] of marks) {
        const x = cx + (et - t) * pps;
        if (x < x0 || x > x1 || et == null) continue;
        c.globalAlpha = 1 - Math.pow(Math.abs(x - cx) / (cx - x0), 3);
        c.beginPath(); c.moveTo(x, y + 6); c.lineTo(x - 7, y + 18); c.lineTo(x + 7, y + 18); c.closePath();
        if (done) c.fill(); else c.stroke();
        const label = name.toUpperCase(), w = c.measureText(label).width;
        const row = rowEnd.findIndex((e) => x - w / 2 > e + 14);
        if (row < 0) continue;
        rowEnd[row] = x + w / 2;
        c.fillText(label, x, y + 24 + row * 24);
      }
      c.globalAlpha = 1;
      c.beginPath(); c.moveTo(cx, y - 30); c.lineTo(cx, y + 2); c.stroke();
    },
  });

  // ===================================================== 2. DOCUMENTARY
  // Editorial: a letterboxed film with serif type. The flight is told in chapters
  // ("ACT II · The coast") that fill the screen as each phase begins, then settle in a corner.
  const CHAPTERS = { pad: ["Prologue", "On the pad"], boost: ["Act I", "Ignition"], coast: ["Act II", "The coast"],
    drogue: ["Act III", "The fall"], main: ["Act IV", "Under canopy"], landed: ["Epilogue", "Touchdown"] };
  define("documentary", {
    build(r) {
      H.el("div", "doc-bar top", r);
      H.el("div", "doc-bar bot", r);
      this.head = H.el("div", "doc-head", r, '<span class="doc-title"></span><span class="doc-clock el-clock"></span>');
      this.chap = H.el("div", "doc-chapter el-timeline", r, '<div class="doc-act"></div><div class="doc-name"></div>');
      this.figs = H.el("div", "doc-figs el-stages", r,
        '<div class="doc-fig"><div class="n num"></div><div class="cap"></div></div>'
        + '<div class="doc-fig"><div class="n num"></div><div class="cap"></div></div>');
      this.prose = H.el("div", "doc-prose el-stages", r);
      this.cur = null;
      this.bigUntil = 0;
    },
    sentence(A, v, st) {
      const ph = H.phase(A, v), name = v === "sustainer" ? "The sustainer" : "The booster";
      const a = st && st.alt_agl != null ? A.U.alt(Math.max(0, A.rd("doc.p" + v, st.alt_agl, 1000))).join(" ").toLowerCase() : "";
      return { pad: `${name} waits on the rail.`,
        boost: `${name} climbs under power, ${A.fx((st.accel || 0) / A.G0, 1)} g pressing down.`,
        coast: `${name} coasts upward, slowing every second, ${a} up.`,
        drogue: `${name} falls under its drogue, ${a} above the desert.`,
        main: `${name} drifts down under the main canopy.`,
        landed: `${name} is down. Recovery heads out.` }[ph] || "";
    },
    draw(A, dt, now) {
      const S = A.S, site = (S && S.site) || {};
      const v = A.focusVeh(), st = A.veh(v);
      H.txt(this.head.children[0], (site.mission_name || "Helios") + (site.station_name ? "  —  " + site.station_name : ""));
      H.txt(this.head.children[1], A.fmtClock(A.tPlus(A.mission())));
      const ph = H.phase(A, v);
      if (ph !== this.cur) {
        if (this.cur !== null) this.bigUntil = now + 4500;
        this.cur = ph;
        const [act, name] = CHAPTERS[ph] || ["", ""];
        H.txt(this.chap.children[0], act);
        H.txt(this.chap.children[1], name);
      }
      this.chap.classList.toggle("big", now < this.bigUntil);
      this.root.classList.toggle("doc-hush", now < this.bigUntil);
      const f = this.figs.children;
      if (st) {
        const alt = A.rd("doc.a", Math.max(0, st.alt_agl || 0), 120), spd = A.rd("doc.s", st.speed || 0, 120);
        const met = A.units === "metric";
        H.txt(f[0].children[0], A.U.alt(alt)[0]);
        H.txt(f[0].children[1], met ? "metres above the desert floor" : "feet above the desert floor");
        H.txt(f[1].children[0], A.U.speed(spd)[0]);
        H.txt(f[1].children[1], (st.mach || 0) >= 1 ? `${met ? "km an hour" : "miles an hour"} · Mach ${A.fx(st.mach, 1)}, faster than sound`
          : (met ? "kilometres an hour" : "miles an hour"));
      }
      const other = A.STAGES.find((x) => x !== v), so = A.veh(other);
      const lines = [st ? this.sentence(A, v, st) : ""];
      if (so && H.phase(A, other) !== "pad" && H.happened(A, "separation")) lines.push(this.sentence(A, other, so));
      H.txt(this.prose, lines.filter(Boolean).join("  "));
    },
  });

  // ======================================================= 3. APOLLO 1969
  // Retro-futurist: a split-flap departure board, an analogue instrument cluster with
  // annunciator lamps, a mission patch, a teletype log and a warm film stock.
  const FLAP_CHARS = " ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789:+-./'";
  const LAMPS = [["liftoff", "LIFT OFF"], ["mach1", "MACH 1"], ["max_q", "MAX Q"], ["burnout", "BURN OUT"],
    ["separation", "STAGE SEP"], ["ignition", "IGN 2"], ["apogee", "APOGEE"], ["main", "MAIN CHUTE"]];
  const APO_WORD = { pad: "ON PAD", boost: "POWERED", coast: "COAST", drogue: "DROGUE", main: "MAIN CHUTE", landed: "LANDED" };
  function dial(parent, label, unit) {
    const S = 220, c = S / 2, R = 96;
    const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    s.setAttribute("viewBox", `0 0 ${S} ${S}`);
    s.setAttribute("class", "apo-dial");
    let h = `<circle cx="${c}" cy="${c}" r="${R + 8}" class="bezel"/><circle cx="${c}" cy="${c}" r="${R}" class="face"/>`;
    for (let i = 0; i <= 50; i++) {
      const a = (135 + 270 * i / 50) * Math.PI / 180, len = i % 5 === 0 ? 14 : 6;
      h += `<line x1="${c + (R - 4) * Math.cos(a)}" y1="${c + (R - 4) * Math.sin(a)}" x2="${c + (R - 4 - len) * Math.cos(a)}" y2="${c + (R - 4 - len) * Math.sin(a)}" class="${i % 5 ? "tk" : "tk big"}"/>`;
    }
    h += `<g class="nums"></g><text x="${c}" y="${c + 40}" class="lbl">${label}</text><text x="${c}" y="${c + 58}" class="unit">${unit}</text>`;
    h += `<g class="needle"><path d="M ${c - 4} ${c + 16} L ${c} ${c - R + 14} L ${c + 4} ${c + 16} Z"/></g><circle cx="${c}" cy="${c}" r="9" class="hub"/>`;
    s.innerHTML = h;
    parent.appendChild(s);
    return { svg: s, nums: s.querySelector(".nums"), needle: s.querySelector(".needle"), unit: s.querySelector(".unit"), max: null, c, R };
  }
  function dialScale(d, max, div) {
    if (d.max === max) return;
    d.max = max;
    let h = "";
    for (let i = 0; i <= 10; i++) {
      const a = (135 + 27 * i) * Math.PI / 180, r = d.R - 34;
      h += `<text x="${d.c + r * Math.cos(a)}" y="${d.c + r * Math.sin(a) + 6}">${Math.round(max * i / 10 / div)}</text>`;
    }
    d.nums.innerHTML = h;
  }
  define("apollo", {
    build(r) {
      H.el("div", "apo-grain", r);
      this.board = H.el("div", "apo-board el-clock", r);
      this.rows = [];
      for (let i = 0; i < 4; i++) {
        const row = H.el("div", "apo-row", this.board);
        const cells = [];
        for (let j = 0; j < 15; j++) {
          const cell = H.el("span", "flap", row, "<b> </b>");
          cells.push({ el: cell, b: cell.firstChild, cur: " ", tgt: " ", next: 0, flip: 0 });
        }
        this.rows.push(cells);
      }
      const panel = H.el("div", "apo-panel el-stages", r);
      this.lamps = H.el("div", "apo-lamps", panel);
      this.lampEls = LAMPS.map(([, name]) => H.el("div", "lamp", this.lamps, name));
      const dials = H.el("div", "apo-dials", panel);
      this.dAlt = dial(dials, "ALTITUDE", "");
      this.dVel = dial(dials, "VELOCITY", "");
      this.dG = dial(dials, "ACCEL", "G");
      this.patch = H.el("div", "apo-patch el-brand", r);
      this.tty = H.el("div", "apo-tty el-timeline", r);
      this.lines = [];
      this.memo = {};
      this.patchName = null;
    },
    patchSvg(name) {
      const n = (name || "HELIOS").toUpperCase();
      return `<svg viewBox="0 0 220 220"><defs><path id="apo-ring" d="M 110 110 m -86 0 a 86 86 0 1 1 172 0 a 86 86 0 1 1 -172 0"/></defs>
        <circle cx="110" cy="110" r="106" fill="#d9622b"/><circle cx="110" cy="110" r="100" fill="#efe6cf"/>
        <circle cx="110" cy="110" r="72" fill="#1b2a4a"/>
        <text class="ring"><textPath href="#apo-ring" startOffset="0" textLength="530" lengthAdjust="spacing">${n} · ${n} · ${n} ·</textPath></text>
        <circle cx="70" cy="86" r="2" fill="#efe6cf"/><circle cx="150" cy="74" r="1.6" fill="#efe6cf"/><circle cx="140" cy="128" r="2.2" fill="#efe6cf"/>
        <circle cx="82" cy="140" r="1.4" fill="#efe6cf"/><circle cx="160" cy="104" r="1.2" fill="#efe6cf"/>
        <path d="M 40 150 Q 110 120 180 150 L 180 182 L 40 182 Z" fill="#e0a526" clip-path="circle(72px at 110px 110px)"/>
        <path d="M 110 52 C 120 64 121 90 120 118 L 126 132 L 116 128 L 115 140 L 105 140 L 104 128 L 94 132 L 100 118 C 99 90 100 64 110 52 Z" fill="#efe6cf"/>
        <path d="M 104 142 Q 110 166 116 142 Z" fill="#d9622b"/></svg>`;
    },
    setRow(i, s) {
      s = s.toUpperCase().replace(/[^ A-Z0-9:+\-./']/g, " ").padEnd(15).slice(0, 15);
      this.rows[i].forEach((c, j) => { c.tgt = s[j]; });
    },
    stepFlaps(now) {
      for (const row of this.rows) for (const c of row) {
        if (c.cur === c.tgt || now < c.next) continue;
        const i = FLAP_CHARS.indexOf(c.cur), j = FLAP_CHARS.indexOf(c.tgt);
        // Spin forward through the drum, a few letters per step when far away.
        const dist = (j - i + FLAP_CHARS.length) % FLAP_CHARS.length;
        c.cur = FLAP_CHARS[(i + Math.min(dist, dist > 12 ? 3 : 1)) % FLAP_CHARS.length];
        c.b.textContent = c.cur;
        c.flip ^= 1;
        c.el.className = "flap f" + c.flip;
        c.next = now + 55;
      }
    },
    draw(A, dt, now) {
      const S = A.S, site = (S && S.site) || {}, m = A.mission();
      if (this.patchName !== site.mission_name) { this.patchName = site.mission_name; this.patch.innerHTML = this.patchSvg(site.mission_name); }
      const t = A.tPlus(m), v = A.focusVeh(), st = A.veh(v);
      const last = ((m && m.events) || []).slice(-1)[0];
      this.setRow(0, (site.mission_name || "HELIOS").slice(0, 15));
      this.setRow(1, "MET " + (t == null ? "--:--" : H.clock(t).slice(3)));
      this.setRow(2, APO_WORD[H.phase(A, v)] || "");
      this.setRow(3, last ? A.eventName(last) : "STANDING BY");
      this.stepFlaps(now);
      LAMPS.forEach(([ev], i) => this.lampEls[i].classList.toggle("on", H.happened(A, ev)));
      if (st) {
        const gm = A.gaugeMax(v);
        const altMax = H.nice(H.altU(A, Math.max(gm.alt, (st.max_alt_agl || 0) * 1.05)));
        const spdMax = H.nice(H.spdU(A, Math.max(gm.speed, (st.max_speed || 0) * 1.05)));
        const altDiv = altMax >= 10000 ? 1000 : 100, spdDiv = spdMax >= 1000 ? 100 : 10;
        dialScale(this.dAlt, altMax, altDiv);
        dialScale(this.dVel, spdMax, spdDiv);
        dialScale(this.dG, 15, 1);
        H.txt(this.dAlt.unit, `× ${altDiv.toLocaleString("en-US")} ${H.altUnit(A)}`);
        H.txt(this.dVel.unit, `× ${spdDiv} ${H.spdUnit(A)}`);
        const set = (d, x, key) => {
          const f = A.ease("apo." + key, H.clamp(x / d.max, 0, 1.02), dt, 5);
          d.needle.setAttribute("transform", `rotate(${-135 + 270 * f} ${d.c} ${d.c})`);
        };
        set(this.dAlt, H.altU(A, Math.max(0, st.alt_agl || 0)), "a");
        set(this.dVel, H.spdU(A, st.speed || 0), "v");
        set(this.dG, Math.abs(st.accel || 0) / A.G0, "g");
      }
      // Teletype: one typed line per event (those before the page opened, already typed).
      const fresh = H.newEvents(this.memo, A);
      if (!this.primed) {
        this.primed = true;
        for (const e of ((m && m.events) || []).slice(-6)) {
          const s = `${H.clock(e.t_plus).replace(" ", "")}  ${H.code(e.vehicle)}  ${A.eventName(e).toUpperCase()}`;
          this.lines.push({ s, n: s.length });
        }
      }
      for (const e of fresh) {
        const tag = H.code(e.vehicle);
        this.lines.push({ s: `${H.clock(e.t_plus).replace(" ", "")}  ${tag}  ${A.eventName(e).toUpperCase()}`, n: 0 });
        if (this.lines.length > 6) this.lines.shift();
      }
      let html = "";
      for (const l of this.lines) { l.n = Math.min(l.s.length, l.n + dt * 28); html += `<div>${l.s.slice(0, Math.floor(l.n))}${l.n < l.s.length ? "▌" : ""}</div>`; }
      if (this.tty.innerHTML !== html) this.tty.innerHTML = html;
    },
  });

  // ========================================================= 4. AURORA
  // Data art: each stage draws its flight as a line of light across the sky (altitude over
  // time), shedding particles, with a column of light from the ground up to it.
  define("aurora", {
    build(r) {
      this.c = H.canvas(r, "au-canvas el-stages");
      this.top = H.el("div", "au-top el-clock", r, '<div class="au-clock"></div><div class="au-phase"></div>');
      this.labels = {};
      for (const v of ["sustainer", "booster"]) {
        this.labels[v] = H.el("div", "au-label el-stages", r, '<div class="n num"></div><div class="u"></div>');
      }
      this.hist = { sustainer: [], booster: [] };
      this.parts = [];
      this.scale = null;
      this.lastSample = 0;
    },
    draw(A, dt, now) {
      const c = this.c, tn = A.nowT();
      H.txt(this.top.children[0], A.fmtClock(A.tPlus(A.mission())));
      H.txt(this.top.children[1], A.PHASES[H.phase(A)] || "");
      // History, sampled from the (smoothed) state 10 times a second.
      if (now - this.lastSample > 100) {
        this.lastSample = now;
        for (const v of A.STAGES) {
          const st = A.veh(v), h = this.hist[v];
          if (!st || st.alt_agl == null) continue;
          if (h.length && st.alt_agl < 2 && h[h.length - 1].a > 50 && H.phase(A, v) === "pad") h.length = 0; // new flight
          h.push({ t: tn, a: Math.max(0, st.alt_agl), s: st.speed || 0 });
          while (h.length > 2400) h.shift();
        }
      }
      let top = 300;
      for (const v of A.STAGES) for (const p of this.hist[v]) top = Math.max(top, p.a);
      this.scale = A.ease("au.sc", top * 1.18, dt, 1.5);
      // Time runs from liftoff (mission T-0) to now; before liftoff, the last 30 s.
      const m = A.mission();
      const t0s = A.STAGES.map((v) => (this.hist[v].find((p) => p.a > 3) || {}).t).filter((x) => x != null);
      const t0 = m && m.t0 != null && m.mode === "flight" ? m.t0 : t0s.length ? Math.min(...t0s) : null;
      const tStart = Math.max(t0 != null ? t0 - 3 : tn - 30, tn - 240);
      const span = Math.max(20, tn - tStart);
      const GX0 = 140, GX1 = 1520, GY = 930, TOPY = 250;
      const X = (t) => GX0 + (t - tStart) / span * (GX1 - GX0), Y = (a) => GY - a / this.scale * (GY - TOPY);
      c.clearRect(0, 0, 1920, 1080);
      // Ground glow and altitude hairlines.
      const g = c.createLinearGradient(0, GY - 160, 0, 1080);
      g.addColorStop(0, "rgba(0,0,0,0)"); g.addColorStop(1, "rgba(4,6,20,.75)");
      c.fillStyle = g; c.fillRect(0, GY - 160, 1920, 1080);
      const step = H.nice(H.altU(A, this.scale) / 5);
      c.font = "300 18px Jost, sans-serif"; c.textBaseline = "bottom"; c.fillStyle = "rgba(220,235,255,.55)";
      c.strokeStyle = "rgba(220,235,255,.13)"; c.lineWidth = 1;
      for (let k = 1; k * step < H.altU(A, this.scale); k++) {
        const y = Y(k * step * (A.units === "metric" ? 1 : FT));
        c.beginPath(); c.moveTo(GX0, y); c.lineTo(1780, y); c.stroke();
        c.fillText(`${(k * step).toLocaleString("en-US")} ${H.altUnit(A).toLowerCase()}`, 40, y + 8);
      }
      const hg = c.createLinearGradient(0, 0, 1920, 0);
      hg.addColorStop(0, "rgba(120,180,255,0)"); hg.addColorStop(.5, "rgba(160,210,255,.6)"); hg.addColorStop(1, "rgba(120,180,255,0)");
      c.strokeStyle = hg; c.lineWidth = 2; c.beginPath(); c.moveTo(0, GY); c.lineTo(1920, GY); c.stroke();
      c.globalCompositeOperation = "lighter";
      const COL = { sustainer: [90, 200, 255], booster: [255, 150, 90] };
      for (const v of A.STAGES) {
        const h = this.hist[v], lab = this.labels[v];
        const st = A.veh(v);
        if (h.length < 2 || !st) { lab.style.opacity = 0; continue; }
        const [R, G, B] = COL[v];
        const pts = h.filter((p) => p.t >= tStart).map((p) => [X(p.t), Y(p.a)]);
        if (pts.length < 2) { lab.style.opacity = 0; continue; }
        const head = pts[pts.length - 1];
        const grad = c.createLinearGradient(pts[0][0], 0, head[0], 0);
        grad.addColorStop(0, `rgba(${R},${G},${B},0)`); grad.addColorStop(.7, `rgba(${R},${G},${B},.8)`); grad.addColorStop(1, "rgba(255,255,255,1)");
        for (const [w, a] of [[22, .06], [10, .14], [4, .5], [1.6, 1]]) {
          c.globalAlpha = a; c.strokeStyle = grad; c.lineWidth = w; c.lineJoin = "round";
          c.beginPath(); c.moveTo(pts[0][0], pts[0][1]);
          for (const p of pts) c.lineTo(p[0], p[1]);
          c.stroke();
        }
        c.globalAlpha = 1;
        // Column of light from the ground.
        const col = c.createLinearGradient(0, GY, 0, head[1]);
        col.addColorStop(0, `rgba(${R},${G},${B},.0)`); col.addColorStop(1, `rgba(${R},${G},${B},.55)`);
        c.fillStyle = col; c.fillRect(head[0] - 14, head[1], 28, GY - head[1]);
        c.fillStyle = `rgba(255,255,255,.55)`; c.fillRect(head[0] - 1, head[1], 2, GY - head[1]);
        const glow = c.createRadialGradient(head[0], head[1], 0, head[0], head[1], 60);
        glow.addColorStop(0, "rgba(255,255,255,.95)"); glow.addColorStop(.15, `rgba(${R},${G},${B},.6)`); glow.addColorStop(1, `rgba(${R},${G},${B},0)`);
        c.fillStyle = glow; c.beginPath(); c.arc(head[0], head[1], 60, 0, 7); c.fill();
        // Particles: a stream while the motor burns, a trickle otherwise.
        const burning = H.phase(A, v) === "boost";
        const n = (burning ? 90 : (st.speed || 0) > 5 ? 14 : 0) * dt;
        for (let i = 0; i < n + (Math.random() < n % 1 ? 1 : 0) - (n % 1); i++) {
          this.parts.push({ x: head[0], y: head[1], vx: -40 - Math.random() * 90, vy: (Math.random() - .3) * 60 + (burning ? 60 : 10),
            life: 0, max: 1.2 + Math.random() * 2, r: R, g: G, b: B });
        }
        const altV = A.rd("au.a" + v, Math.max(0, st.alt_agl || 0), 100);
        H.txt(lab.children[0], A.U.alt(altV).join(" ").toLowerCase());
        const sp = A.rd("au.s" + v, st.speed || 0, 150);
        H.txt(lab.children[1], `${A.TITLES[v].toLowerCase()} · ${A.U.speed(sp).join(" ").toLowerCase()}`);
        lab.style.opacity = 1;
        const pip = A.D.layout === "pip";
        lab.style.transform = `translate(${head[0] + 40}px, ${H.clamp(head[1] - 40, pip ? 310 : 60, 960)}px)`;
      }
      for (let i = this.parts.length - 1; i >= 0; i--) {
        const p = this.parts[i];
        p.life += dt; p.x += p.vx * dt; p.y += p.vy * dt; p.vx *= 0.985;
        if (p.life > p.max) { this.parts.splice(i, 1); continue; }
        const a = (1 - p.life / p.max) * .8;
        c.fillStyle = `rgba(${p.r},${p.g},${p.b},${a})`;
        c.fillRect(p.x - 1.5, p.y - 1.5, 3, 3);
      }
      if (this.parts.length > 3000) this.parts.splice(0, this.parts.length - 3000);
      c.globalCompositeOperation = "source-over";
    },
  });

  // ========================================================== 5. TOWER
  // Motorsport timing: a timing tower down the left (stages as cars, ranked by altitude,
  // with the interval to the leader and a "tyre" for the flight phase), sectors with
  // mini-sectors against the flight plan, and race-control messages for events.
  const TYRE = { pad: ["P", "#9aa0a6"], boost: ["B", "#ff3b3b"], coast: ["C", "#ffd400"], drogue: ["D", "#f2f2f2"],
    main: ["M", "#39d353"], landed: ["L", "#3fa9ff"] };
  const TW_MODES = ["ALTITUDE", "SPEED", "INTERVAL"];
  define("tower", {
    build(r) {
      const tw = this.tw = H.el("div", "tw el-stages", r);
      this.head = H.el("div", "tw-head", tw, '<span class="tw-logo"></span><span class="tw-lap"></span>');
      this.clock = H.el("div", "tw-clock el-clock", tw);
      this.mode = H.el("div", "tw-mode", tw);
      const rows = H.el("div", "tw-rows", tw);
      this.rows = {};
      for (const v of ["sustainer", "booster"]) {
        this.rows[v] = H.el("div", "tw-row", rows,
          `<span class="pos"></span><i class="team"></i><span class="drv">${v === "sustainer" ? "SUS" : "BST"}</span>`
          + '<span class="val num"></span><span class="tyre"></span>');
      }
      H.el("div", "tw-sub", tw, "FASTEST");
      this.fast = H.el("div", "tw-fast", tw);
      this.fastRows = ["TOP SPEED", "MAX ALT", "MAX G"].map((n) => H.el("div", "tw-frow", this.fast,
        `<span class="k">${n}</span><span class="who"></span><span class="v num"></span>`));
      this.sec = H.el("div", "tw-sectors el-timeline", r);
      this.secs = ["BOOST", "COAST", "DESCENT"].map((n, i) => {
        const s = H.el("div", "tw-sec", this.sec, `<div class="l">S${i + 1} <b>${n}</b></div><div class="mini"></div><div class="t num"></div>`);
        const mini = s.querySelector(".mini");
        return { root: s, t: s.querySelector(".t"), minis: Array.from({ length: 8 }, () => H.el("i", "", mini)) };
      });
      this.modeI = 0; this.modeAt = 0; this.maxG = {};
    },
    draw(A, dt, now) {
      const S = A.S, site = (S && S.site) || {}, m = A.mission(), t = A.tPlus(m);
      if (now - this.modeAt > 7000) { this.modeAt = now; this.modeI = (this.modeI + 1) % TW_MODES.length; }
      const mode = TW_MODES[this.modeI];
      H.txt(this.head.children[0], (site.mission_name || "HELIOS").toUpperCase());
      const sep = H.happened(A, "separation");
      H.txt(this.head.children[1], `STAGE ${H.happened(A, "ignition") ? 2 : 1}/2`);
      H.txt(this.clock, H.clock(t, true));
      H.txt(this.mode, mode);
      const list = A.STAGES.map((v) => ({ v, st: A.veh(v) })).filter((x) => x.st);
      list.sort((a, b) => (b.st.alt_agl || 0) - (a.st.alt_agl || 0) || (a.v === "sustainer" ? -1 : 1));
      const lead = list[0];
      for (const v of A.STAGES) this.rows[v].style.display = list.find((x) => x.v === v) ? "" : "none";
      list.forEach((x, i) => {
        const row = this.rows[x.v], st = x.st;
        row.style.transform = `translateY(${i * 50}px)`;
        row.querySelector(".team").style.background = A.COLORS[x.v];
        H.txt(row.querySelector(".pos"), String(i + 1));
        let val;
        if (mode === "SPEED") val = A.U.speed(A.rd("tw.s" + x.v, st.speed || 0, 200)).join(" ");
        else if (mode === "INTERVAL" && i > 0 && sep) {
          const gap = A.rd("tw.g" + x.v, (lead.st.alt_agl || 0) - (st.alt_agl || 0), 200);
          val = "−" + A.U.alt(Math.max(0, gap)).join(" ");
        } else if (mode === "INTERVAL") val = i === 0 ? "LEADER" : "+0";
        else val = A.U.alt(Math.max(0, A.rd("tw.a" + x.v, st.alt_agl || 0, 200))).join(" ");
        H.txt(row.querySelector(".val"), val);
        const [ch, col] = TYRE[H.phase(A, x.v)] || TYRE.pad;
        const ty = row.querySelector(".tyre");
        H.txt(ty, ch); ty.style.borderColor = col; ty.style.color = col;
        this.maxG[x.v] = Math.max(this.maxG[x.v] || 0, Math.abs(st.accel || 0));
        if (st.phase === "pad" && (st.speed || 0) < 1) this.maxG[x.v] = 0;
      });
      // Fastest: who holds each record.
      const best = (f) => list.reduce((b, x) => (f(x) > (b ? f(b) : -1) ? x : b), null);
      const recs = [[(x) => x.st.max_speed || 0, (x) => A.U.speed(x.st.max_speed || 0).join(" ")],
        [(x) => x.st.max_alt_agl || 0, (x) => A.U.alt(x.st.max_alt_agl || 0).join(" ")],
        [(x) => this.maxG[x.v] || 0, (x) => `${A.fx((this.maxG[x.v] || 0) / A.G0, 1)} G`]];
      recs.forEach(([f, fmt], i) => {
        const b = best(f), row = this.fastRows[i];
        H.txt(row.querySelector(".who"), b ? (b.v === "sustainer" ? "SUS" : "BST") : "");
        H.txt(row.querySelector(".v"), b && f(b) > 0 ? fmt(b) : "—");
      });
      // Sectors: boost (liftoff to last burnout), coast (to apogee), descent (to landing).
      const ends = [H.eventT(A, ["burnout2", "burnout"], "sustainer") ?? H.eventT(A, ["burnout2", "burnout"]),
        H.eventT(A, ["apogee"], "sustainer") ?? H.eventT(A, ["apogee"]), H.eventT(A, ["landing"], "sustainer") ?? H.eventT(A, ["landing"])];
      if (ends[0] != null && !H.happened(A, "burnout2") && H.planT(A, ["burnout2"]) != null && t != null && t < H.planT(A, ["burnout2"]) + 2) ends[0] = null;
      const plans = [H.planT(A, ["burnout2", "burnout"]), H.planT(A, ["apogee"]), H.planT(A, ["landing"])];
      let start = H.eventT(A, ["liftoff"]) ?? (t != null && t >= 0 ? 0 : null);
      let pStart = 0;
      this.secs.forEach((s, i) => {
        const end = ends[i], plan = plans[i];
        const running = start != null && end == null && t != null && t >= start;
        let dur = start == null ? null : end != null ? end - start : running ? t - start : null;
        if (dur != null) dur = Math.max(0, dur);
        H.txt(s.t, dur == null ? "" : `${Math.floor(dur / 60)}:${String(Math.floor(dur % 60)).padStart(2, "0")}.${Math.floor((dur % 1) * 10)}`);
        const planDur = plan != null ? plan - pStart : null;
        let cls = "";
        if (end != null && planDur) cls = dur < planDur * 0.98 ? "purple" : dur <= planDur * 1.02 ? "green" : "yellow";
        s.root.className = "tw-sec " + (end != null ? "done " + cls : running ? "live" : "");
        const frac = planDur && dur != null ? H.clamp(dur / planDur, 0, 1) : end != null ? 1 : 0;
        s.minis.forEach((mi, k) => { mi.className = (k + 1) / 8 <= frac + 1e-6 ? (end != null ? cls || "green" : "lit") : ""; });
        start = end; pStart = plan != null ? plan : pStart;
      });
    },
  });
})();
