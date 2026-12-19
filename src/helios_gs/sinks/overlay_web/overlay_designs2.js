/* Helios broadcast overlay: designed themes, part 2 (see overlay_designs.js). */
(() => {
  "use strict";
  const DZ = window.HELIOS_DESIGNS;
  if (!DZ) return;
  const H = DZ.H, define = DZ.define;
  const FT = 0.3048;
  const SVGNS = "http://www.w3.org/2000/svg";

  // ========================================================= 6. ONBOARD
  // Motorsport onboard camera graphics: a rev-light arc over a big speed readout, the
  // "gear" (flight phase), thrust and drag pedal bars, a G-meter and a driver tag.
  const GEAR = { pad: "N", coast: "C", drogue: "D", main: "M", landed: "L" };
  define("onboard", {
    build(r) {
      this.tag = H.el("div", "ob-tag el-clock", r,
        '<div class="ob-pos">P1</div><div class="ob-who"><i></i><b></b><span></span></div><div class="ob-delta"></div>');
      const cl = this.cl = H.el("div", "ob-cluster el-stages", r);
      const s = document.createElementNS(SVGNS, "svg");
      s.setAttribute("viewBox", "0 0 760 300");
      s.setAttribute("class", "ob-arc");
      const N = 28, cx = 380, cy = 330, R = 300;
      let h = "";
      for (let i = 0; i < N; i++) {
        const a0 = Math.PI * (1.08 + 0.84 * i / N) + 0.008, a1 = Math.PI * (1.08 + 0.84 * (i + 1) / N) - 0.008;
        const p = (a, rr) => `${cx + rr * Math.cos(a)} ${cy + rr * Math.sin(a)}`;
        const col = i < 14 ? "g" : i < 21 ? "y" : i < 25 ? "r" : "b";
        h += `<path class="seg ${col}" d="M ${p(a0, R)} A ${R} ${R} 0 0 1 ${p(a1, R)} L ${p(a1, R - 34)} A ${R - 34} ${R - 34} 0 0 0 ${p(a0, R - 34)} Z"/>`;
      }
      s.innerHTML = h;
      cl.appendChild(s);
      this.segs = Array.from(s.querySelectorAll(".seg"));
      this.read = H.el("div", "ob-read", cl,
        '<div class="ob-gear"></div><div class="ob-speed num"></div><div class="ob-unit"></div><div class="ob-sub num"></div>');
      this.pedals = H.el("div", "ob-pedals", cl, '<div class="pd thr"><i></i><span>THR</span></div><div class="pd brk"><i></i><span>DRAG</span></div>');
      this.gm = H.canvas(cl, "ob-g", 220, 220);
      this.map = H.canvas(r, "ob-map el-map", 340, 190);
      this.prev = {};
      this.along = 0;
    },
    draw(A, dt, now) {
      const v = A.focusVeh(), st = A.veh(v), m = A.mission(), t = A.tPlus(m);
      const t2 = this.tag.children;
      const ranks = A.STAGES.map((x) => [x, (A.veh(x) || {}).alt_agl || 0]).sort((a, b) => b[1] - a[1]);
      H.txt(t2[0], "P" + (ranks.findIndex((x) => x[0] === v) + 1));
      t2[1].children[0].style.background = A.COLORS[v];
      H.txt(t2[1].children[1], A.TITLES[v]);
      H.txt(t2[1].children[2], H.clock(t, true));
      // Delta to the flight plan: the last event against its planned time.
      const ev = ((m && m.events) || []).slice(-1)[0];
      const plan = ev && ((m && m.plan) || []).find((p) => p.event === ev.event && (!p.vehicle || p.vehicle === ev.vehicle));
      const d = ev && plan && plan.t != null ? ev.t_plus - plan.t : null;
      H.txt(t2[2], d == null ? "" : `${A.eventName(ev).toUpperCase()}  ${d >= 0 ? "+" : "−"}${Math.abs(d).toFixed(1)}`);
      t2[2].className = "ob-delta " + (d == null ? "" : d <= 0 ? "ahead" : "behind");
      if (!st) return;
      const ph = H.phase(A, v);
      const gm = A.gaugeMax(v);
      const frac = H.clamp((A.ease("ob.s", st.speed || 0, dt, 10) || 0) / Math.max(gm.speed, (st.max_speed || 0) * 1.02), 0, 1);
      const lit = Math.round(frac * this.segs.length);
      const limiter = ph === "boost" && Math.floor(now / 90) % 2 === 0;
      this.segs.forEach((sg, i) => sg.classList.toggle("on", i < lit || (limiter && i >= this.segs.length - 3)));
      H.txt(this.read.children[0], ph === "boost" ? (H.happened(A, "ignition") ? "2" : "1") : (GEAR[ph] || "N"));
      H.txt(this.read.children[1], A.U.speed(A.rd("ob.sp", st.speed || 0, 60))[0]);
      H.txt(this.read.children[2], H.spdUnit(A));
      H.txt(this.read.children[3], `${A.U.alt(Math.max(0, A.rd("ob.a", st.alt_agl || 0, 150))).join(" ")}   ·   M ${A.fx(A.rd("ob.m", st.mach || 0, 150), 2)}`);
      const thr = A.ease("ob.thr", ph === "boost" ? 1 : 0, dt, 12), brk = A.ease("ob.brk", H.clamp((st.q_pa || 0) / 80000, 0, 1), dt, 8);
      this.pedals.children[0].firstChild.style.transform = `scaleY(${thr})`;
      this.pedals.children[1].firstChild.style.transform = `scaleY(${brk})`;
      // Along-track acceleration from the change in speed: positive under thrust, negative coasting.
      const p = this.prev[v];
      if (p && dt > 0) this.along = A.ease("ob.al", H.clamp(((st.speed || 0) - p) / dt, -200, 200), dt, 4);
      this.prev[v] = st.speed || 0;
      this.drawG(A);
      this.drawMap(A, v);
    },
    drawG(A) {
      const c = this.gm, R = 86;
      c.clearRect(0, 0, 220, 220);
      c.save(); c.translate(110, 110);
      c.strokeStyle = "rgba(255,255,255,.35)"; c.lineWidth = 2;
      for (const r of [R, R * 2 / 3, R / 3]) { c.beginPath(); c.arc(0, 0, r, 0, 7); c.stroke(); }
      c.beginPath(); c.moveTo(-R, 0); c.lineTo(R, 0); c.moveTo(0, -R); c.lineTo(0, R); c.stroke();
      const g = this.along / A.G0, y = -H.clamp(g / 15, -1, 1) * R;
      c.fillStyle = "#fff"; c.font = "600 15px 'Barlow Condensed', sans-serif"; c.textAlign = "center";
      c.fillText(`${A.fx(Math.abs(g), 1)} G`, 0, R + 19);
      c.fillStyle = g >= 0 ? "#39d353" : "#ff3b3b";
      c.shadowColor = c.fillStyle; c.shadowBlur = 14;
      c.beginPath(); c.arc(0, y, 10, 0, 7); c.fill();
      c.restore();
    },
    drawMap(A, v) {
      const c = this.map, sp = A.spark[v] || [];
      c.clearRect(0, 0, 340, 190);
      if (sp.length < 2) return;
      let mx = 1; for (const p of sp) mx = Math.max(mx, p[1]);
      const t0 = sp[0][0], t1 = sp[sp.length - 1][0] || t0 + 1;
      const X = (t) => 14 + (t - t0) / Math.max(1, t1 - t0) * 312, Y = (a) => 176 - a / mx * 150;
      c.lineJoin = "round";
      for (const [w, col] of [[9, "rgba(0,0,0,.6)"], [5, "rgba(255,255,255,.9)"]]) {
        c.strokeStyle = col; c.lineWidth = w; c.beginPath();
        sp.forEach((p, i) => (i ? c.lineTo(X(p[0]), Y(p[1])) : c.moveTo(X(p[0]), Y(p[1]))));
        c.stroke();
      }
      const last = sp[sp.length - 1];
      c.fillStyle = A.COLORS[v]; c.beginPath(); c.arc(X(last[0]), Y(last[1]), 8, 0, 7); c.fill();
      c.strokeStyle = "#fff"; c.lineWidth = 2; c.stroke();
    },
  });

  // ============================================================ 7. HOLO
  // Sci-fi interface: rotating rings around the altimeter, segmented bar meters, a radar
  // scope with sweep and persistence, a telemetry log, scan lines and a glitch on events.
  const HOLO_BARS = [["VEL", (A, st) => [H.spdU(A, st.speed || 0), H.spdU(A, Math.max(A.gaugeMax("sustainer").speed, st.max_speed || 0)), H.spdUnit(A)]],
    ["MACH", (A, st) => [st.mach || 0, 3, ""]], ["ACCEL", (A, st) => [Math.abs(st.accel || 0) / A.G0, 15, "G"]],
    ["Q", (A, st) => [(st.q_pa || 0) / 1000, 100, "KPA"]], ["V/S", (A, st) => [H.altU(A, st.vvel || 0), H.altU(A, 600), H.altUnit(A) + "/S"]]];
  define("holo", {
    build(r) {
      H.el("div", "ho-scan", r);
      H.el("div", "ho-hex", r);
      this.status = H.el("div", "ho-status el-clock", r);
      const ring = this.ring = H.el("div", "ho-ring el-stages", r);
      ring.innerHTML = `<svg viewBox="0 0 400 400">
        <circle class="r1" cx="200" cy="200" r="186"/><circle class="r2" cx="200" cy="200" r="168"/>
        <circle class="trk" cx="200" cy="200" r="150"/><circle class="val" cx="200" cy="200" r="150"/>
        <circle class="r3" cx="200" cy="200" r="128"/><path class="tick" d="M 200 20 L 200 44"/></svg>
        <div class="ho-alt"><small>ALT // AGL</small><b class="num"></b><span></span><em></em></div>`;
      this.valArc = ring.querySelector(".val");
      this.bars = H.el("div", "ho-bars el-stages", r);
      this.barEls = HOLO_BARS.map(([n]) => {
        const b = H.el("div", "ho-bar", this.bars, `<span class="k">${n}</span><span class="segs"></span><span class="v num"></span>`);
        const segs = b.querySelector(".segs");
        return { root: b, v: b.querySelector(".v"), segs: Array.from({ length: 24 }, () => H.el("i", "", segs)) };
      });
      this.radar = H.canvas(r, "ho-radar el-map", 340, 340);
      this.log = H.el("div", "ho-log el-timeline", r);
      this.logLines = [];
      this.logAt = 0;
      this.frameN = 0x1a0;
      this.memo = {};
      this.sweep = 0;
      this.blips = {};
    },
    draw(A, dt, now) {
      const S = A.S, site = (S && S.site) || {}, m = A.mission(), t = A.tPlus(m);
      const v = A.focusVeh(), st = A.veh(v);
      if (H.newEvents(this.memo, A).length) { this.root.classList.remove("glitch"); void this.root.offsetWidth; this.root.classList.add("glitch"); }
      H.txt(this.status, `◢ ${(site.mission_name || "HELIOS").toUpperCase()} // ${A.TITLES[v]} ◣   ${A.fmtClock(t)}   ◢ ${(A.PHASES[H.phase(A, v)] || "").toUpperCase()} ◣`);
      if (st) {
        const gm = A.gaugeMax(v);
        const f = A.ease("ho.f", H.clamp((st.alt_agl || 0) / Math.max(gm.alt, (st.max_alt_agl || 0) * 1.05), 0, 1), dt, 5);
        const L = 2 * Math.PI * 150;
        this.valArc.setAttribute("stroke-dasharray", `${f * L} ${L}`);
        const al = this.ring.querySelector(".ho-alt").children;
        const a = A.U.alt(Math.max(0, A.rd("ho.a", st.alt_agl || 0, 80)));
        H.txt(al[1], a[0]); H.txt(al[2], a[1]);
        H.txt(al[3], `MAX ${A.U.alt(st.max_alt_agl || 0).join(" ")}`);
        HOLO_BARS.forEach(([, fn], i) => {
          const [x, max, unit] = fn(A, st), b = this.barEls[i];
          const fr = A.ease("ho.b" + i, Math.abs(x) / max, dt, 8);
          const n = Math.round(H.clamp(fr, 0, 1) * 24);
          b.segs.forEach((sg, k) => { sg.className = k < n ? (fr > 0.92 && k >= 20 ? "hot" : "on") : ""; });
          const shown = A.rd("ho.v" + i, x, 150);
          H.txt(b.v, `${Math.abs(shown) >= 100 ? A.fmtInt(shown) : A.fx(shown, Math.abs(shown) >= 10 ? 1 : 2)} ${unit}`);
        });
      }
      if (now - this.logAt > 450 && t != null) {
        this.logAt = now;
        const parts = A.STAGES.map((x) => {
          const s = A.veh(x);
          if (!s) return "";
          return `${x === "sustainer" ? "SUS" : "BST"} ${String(Math.round(H.altU(A, Math.max(0, s.alt_agl || 0)))).padStart(6, "0")} ${String(Math.round(H.spdU(A, s.speed || 0))).padStart(4, "0")}`;
        }).filter(Boolean).join("  ");
        this.frameN = (this.frameN + 7) & 0xfff;
        this.logLines.push(`0x${this.frameN.toString(16).toUpperCase().padStart(3, "0")}  ${t >= 0 ? "+" : "−"}${Math.abs(t).toFixed(1).padStart(6, "0")}  ${parts}`);
        if (this.logLines.length > 7) this.logLines.shift();
        this.log.innerHTML = this.logLines.map((l, i) => `<div style="opacity:${(0.25 + 0.75 * (i + 1) / this.logLines.length).toFixed(2)}">${l}</div>`).join("");
      }
      this.drawRadar(A, dt);
    },
    drawRadar(A, dt) {
      const c = this.radar, R = 156, site = (A.S && A.S.site) || {};
      const pad = site.pad || site.station;
      c.clearRect(0, 0, 340, 340);
      c.save(); c.translate(170, 170);
      c.fillStyle = "rgba(0,20,28,.55)"; c.beginPath(); c.arc(0, 0, R, 0, 7); c.fill();
      c.strokeStyle = "rgba(95,244,255,.35)"; c.lineWidth = 1.2;
      for (const k of [1, 2, 3, 4]) { c.beginPath(); c.arc(0, 0, R * k / 4, 0, 7); c.stroke(); }
      c.beginPath(); c.moveTo(-R, 0); c.lineTo(R, 0); c.moveTo(0, -R); c.lineTo(0, R); c.stroke();
      this.sweep = (this.sweep + dt * 1.6) % (Math.PI * 2);
      const g = c.createConicGradient ? c.createConicGradient(this.sweep - 1.2, 0, 0) : null;
      if (g) {
        g.addColorStop(0, "rgba(95,244,255,0)"); g.addColorStop(1.2 / (Math.PI * 2), "rgba(95,244,255,.35)"); g.addColorStop(1.2 / (Math.PI * 2) + 0.001, "rgba(95,244,255,0)");
        c.fillStyle = g; c.beginPath(); c.arc(0, 0, R, 0, 7); c.fill();
      }
      c.strokeStyle = "rgba(170,250,255,.9)"; c.beginPath(); c.moveTo(0, 0); c.lineTo(R * Math.cos(this.sweep), R * Math.sin(this.sweep)); c.stroke();
      // Blips: horizontal position from the pad; scale to the farther stage (at least 2 km).
      const pos = {};
      let far = 2000;
      for (const v of A.STAGES) {
        const s = A.veh(v);
        if (!s || s.lat == null || !pad || pad.lat == null) continue;
        const dx = (s.lon - pad.lon) * 111320 * Math.cos(pad.lat * Math.PI / 180), dy = (s.lat - pad.lat) * 110540;
        pos[v] = [dx, -dy];
        far = Math.max(far, Math.hypot(dx, dy) * 1.25);
      }
      this.far = A.ease("ho.far", far, dt, 1);
      for (const [v, [x, y]] of Object.entries(pos)) {
        const px = x / this.far * R, py = y / this.far * R;
        const ang = (Math.atan2(py, px) + Math.PI * 2) % (Math.PI * 2);
        const since = (this.sweep - ang + Math.PI * 2) % (Math.PI * 2);
        const a = Math.max(0.25, 1 - since / (Math.PI * 2));
        c.fillStyle = v === "sustainer" ? `rgba(95,244,255,${a})` : `rgba(255,79,216,${a})`;
        c.shadowColor = c.fillStyle; c.shadowBlur = 12;
        c.beginPath(); c.arc(px, py, 6, 0, 7); c.fill();
        c.shadowBlur = 0;
        c.font = "13px 'Share Tech Mono', monospace"; c.fillText(v === "sustainer" ? "SUS" : "BST", px + 10, py - 8);
      }
      c.restore();
      c.fillStyle = "rgba(95,244,255,.8)"; c.font = "13px 'Share Tech Mono', monospace";
      c.fillText(`RNG ${A.U.dist(this.far).join(" ")}`, 8, 334);
    },
  });

  // ======================================================= 8. BLUEPRINT
  // An engineering drawing come to life: the rocket in side profile with leader-line
  // labels (stages separate, chutes open), an elevation view with a live dimension line
  // for altitude, and a drawing title block holding the numbers.
  define("blueprint", {
    build(r) {
      this.side = H.el("div", "bp-panel bp-side el-stages", r);
      this.side.innerHTML = `<div class="bp-cap">FIG. 1 · VEHICLE</div><svg viewBox="0 0 300 560">
        <g class="sus">
          <g class="chute"><path d="M 70 70 Q 130 0 190 70 Z"/><path d="M 70 70 L 130 150 M 100 62 L 130 150 M 160 62 L 130 150 M 190 70 L 130 150"/></g>
          <path d="M 130 150 C 142 175 146 200 146 225 L 146 330 L 114 330 L 114 225 C 114 200 118 175 130 150 Z"/>
          <path d="M 114 300 L 98 336 L 114 330 M 146 300 L 162 336 L 146 330"/>
          <g class="flame"><path d="M 118 334 L 130 380 L 142 334"/><path d="M 122 334 L 130 362 L 138 334" /></g>
          <line class="ld" x1="138" y1="190" x2="200" y2="170"/><text x="204" y="174">NOSE</text>
          <line class="ld" x1="146" y1="270" x2="200" y2="262"/><text x="204" y="266">SUSTAINER</text>
        </g>
        <g class="boo">
          <path d="M 112 334 L 148 334 L 148 470 L 112 470 Z"/>
          <path d="M 112 430 L 86 482 L 112 470 M 148 430 L 174 482 L 148 470"/>
          <g class="flame"><path d="M 116 474 L 130 530 L 144 474"/><path d="M 121 474 L 130 510 L 139 474"/></g>
          <line class="ld" x1="148" y1="340" x2="200" y2="350"/><text x="204" y="354">INTERSTAGE</text>
          <line class="ld" x1="148" y1="410" x2="200" y2="420"/><text x="204" y="424">BOOSTER</text>
          <text x="130" y="500" class="sep"></text>
        </g></svg>`;
      this.sus = this.side.querySelector(".sus");
      this.boo = this.side.querySelector(".boo");
      this.sepTxt = this.side.querySelector(".sep");
      this.elev = H.el("div", "bp-panel bp-elev el-ladder", r, '<div class="bp-cap">FIG. 2 · ELEVATION</div>');
      this.esvg = document.createElementNS(SVGNS, "svg");
      this.esvg.setAttribute("viewBox", "0 0 380 560");
      this.elev.appendChild(this.esvg);
      this.block = H.el("div", "bp-block el-clock", r);
      const cell = (k, cls = "") => `<div class="c ${cls}"><small>${k}</small><b></b></div>`;
      this.block.innerHTML = `<div class="c proj"><small>PROJECT</small><b></b><em></em></div>`
        + cell("T+", "w") + cell("VELOCITY") + cell("MACH") + cell("ACCEL") + cell("DYN. PRESS.")
        + cell("SHEET") + cell("SCALE") + cell("REV") + cell("DATE");
      this.cells = Array.from(this.block.querySelectorAll(".c b"));
      this.proj = this.block.querySelector(".proj em");
      this.scale = null;
    },
    draw(A, dt) {
      const S = A.S, site = (S && S.site) || {}, m = A.mission(), t = A.tPlus(m);
      const v = A.focusVeh(), st = A.veh(v);
      const sep = H.happened(A, "separation");
      const sph = H.phase(A, "sustainer"), bph = H.phase(A, "booster");
      this.boo.style.transform = sep ? "translate(-26px, 40px) rotate(-9deg)" : "";
      this.boo.classList.toggle("gone", sep);
      const sT = H.eventT(A, ["separation"]);
      H.txt(this.sepTxt, sep && sT != null ? `SEP. ${H.clock(sT)}` : "");
      this.sus.classList.toggle("burn", sph === "boost" && sep);
      this.boo.classList.toggle("burn", !sep && (sph === "boost" || bph === "boost"));
      this.sus.classList.toggle("canopy", sph === "drogue" || sph === "main" || sph === "landed");
      const c = this.cells;
      H.txt(c[0], (site.mission_name || "HELIOS").toUpperCase());
      H.txt(this.proj, `DRAWN: ${(site.station_name || "GROUND STATION").toUpperCase()}`);
      H.txt(c[1], A.fmtClock(t).slice(2));
      if (st) {
        H.txt(c[2], A.U.speed(A.rd("bp.s", st.speed || 0, 150)).join(" "));
        H.txt(c[3], A.fx(A.rd("bp.m", st.mach || 0, 150), 2));
        H.txt(c[4], `${A.fx(A.rd("bp.g", Math.abs(st.accel || 0) / A.G0, 150), 1)} G`);
        H.txt(c[5], `${A.fx(A.rd("bp.q", (st.q_pa || 0) / 1000, 150), 1)} KPA`);
      }
      const order = ["pad", "boost", "coast", "drogue", "main", "landed"];
      H.txt(c[6], `${order.indexOf(H.phase(A, v)) + 1} OF 6`);
      const n = ((m && m.events) || []).length;
      H.txt(c[8], n ? String.fromCharCode(64 + Math.min(26, n)) : "—");
      H.txt(c[9], new Date().toISOString().slice(0, 10));
      this.drawElevation(A, dt, c[7]);
    },
    drawElevation(A, dt, scaleCell) {
      let top = 300;
      for (const v of A.STAGES) { const s = A.veh(v); if (s) top = Math.max(top, s.max_alt_agl || 0, s.alt_agl || 0); }
      this.scale = A.ease("bp.sc", H.nice(H.altU(A, top * 1.15)), dt, 2);
      const GY = 500, TY = 40, Y = (u) => GY - u / this.scale * (GY - TY);
      const unit = H.altUnit(A);
      let h = `<line class="gnd" x1="10" y1="${GY}" x2="370" y2="${GY}"/>`;
      for (let i = 0; i < 18; i++) h += `<line class="hatch" x1="${14 + i * 20}" y1="${GY + 12}" x2="${24 + i * 20}" y2="${GY + 2}"/>`;
      const step = H.nice(this.scale / 5);
      for (let k = 0; k * step <= this.scale; k++) {
        const y = Y(k * step);
        h += `<line class="tk" x1="40" y1="${y}" x2="52" y2="${y}"/>`;
        // no "0k" on the ground line: the hatching says it
        if (k) h += `<text class="tl" x="36" y="${y + 5}">${(k * step / 1000).toLocaleString("en-US")}k</text>`;
      }
      h += `<line class="ax" x1="46" y1="${GY}" x2="46" y2="${TY - 10}"/><text class="tl" x="36" y="${TY - 16}">${unit}</text>`;
      A.STAGES.forEach((v, i) => {
        const s = A.veh(v);
        if (!s || s.alt_agl == null) return;
        const x = i === 0 ? 210 : 310;
        const u = H.altU(A, Math.max(0, A.ease("bp.a" + v, s.alt_agl, dt, 8) || 0)), y = Y(u);
        const mu = H.altU(A, s.max_alt_agl || 0), my = Y(mu);
        if (mu > 0) h += `<line class="apo" x1="${x - 46}" y1="${my}" x2="${x + 46}" y2="${my}"/><text class="note" x="${i === 0 ? x + 14 : x - 14}" y="${my - 6}" style="text-anchor:${i === 0 ? "start" : "end"}">MAX ${A.fmtInt(mu)}</text>`;
        h += `<line class="dim" x1="${x - 30}" y1="${GY - 2}" x2="${x - 30}" y2="${y + 2}"/>`
          + `<path class="arr" d="M ${x - 30} ${y + 2} l -5 12 l 10 0 Z M ${x - 30} ${GY - 2} l -5 -12 l 10 0 Z"/>`
          + `<line class="ext" x1="${x - 40}" y1="${y}" x2="${x + 14}" y2="${y}"/>`
          + `<path class="veh${v === "booster" ? " b" : ""}" d="M ${x} ${y - 22} l 7 14 l 0 22 l -14 0 l 0 -22 Z"/>`;
        const lbl = `${A.fmtInt(A.rd("bp.l" + v, u, 150))} ${unit}`;
        // Along the dimension line when it is long enough, else level beside the vehicle.
        // Along the dimension line when it is long enough, else under the vehicle's name.
        const along = GY - y > 150;
        if (along) h += `<text class="dl" transform="translate(${x - 38} ${(y + GY) / 2}) rotate(-90)">${lbl}</text>`;
        h += `<text class="vn" x="${x}" y="${GY + 30}">${v === "sustainer" ? "SUS." : "BST."}</text>`;
        if (!along) h += `<text class="vn" x="${x}" y="${GY + 48}">${lbl}</text>`;
      });
      this.esvg.innerHTML = h;
      H.txt(scaleCell, `1 : ${Math.round(this.scale / 4.8).toLocaleString("en-US")}`);
    },
  });

  // ======================================================== 9. NEWSROOM
  // Cable news: a headline strap written from the flight ("STAGES SEPARATE HIGH ABOVE THE
  // DESERT"), a BREAKING tab after each event, and a scrolling ticker of the numbers.
  const HEADLINES = {
    liftoff: "LIFTOFF: {M} LEAVES THE PAD", mach1: "{V} BREAKS THE SOUND BARRIER",
    max_q: "ROCKET PUSHES THROUGH MAXIMUM AERODYNAMIC PRESSURE", burnout: "FIRST STAGE MOTOR BURNS OUT",
    separation: "STAGES SEPARATE HIGH ABOVE THE DESERT", ignition: "SECOND STAGE IGNITES",
    burnout2: "SECOND STAGE BURNS OUT; ROCKET COASTS UPWARD", apogee: "{V} PEAKS AT {A}",
    drogue: "{V} DEPLOYS DROGUE PARACHUTE", main: "{V} MAIN PARACHUTE OPENS", landing: "{V} IS BACK ON THE GROUND" };
  define("newsroom", {
    build(r) {
      const band = this.band = H.el("div", "nw-band el-stages", r);
      this.brk = H.el("div", "nw-breaking", band, "BREAKING NEWS");
      const strap = H.el("div", "nw-strap", band);
      H.el("div", "nw-live", strap, "LIVE");
      this.hl = H.el("div", "nw-hl", strap, '<div class="nw-hl-in"></div>');
      this.clock = H.el("div", "nw-clock el-clock", strap, '<b></b><small></small>');
      const tick = H.el("div", "nw-ticker el-timeline", band);
      this.tickLabel = H.el("div", "nw-tl", tick, "HELIOS");
      const win = H.el("div", "nw-win", tick);
      this.marq = H.el("div", "nw-marq", win);
      this.off = 0;
      this.memo = {};
      this.head = "";
      this.breakUntil = 0;
      this.lastEvent = null;
    },
    headline(A) {
      const S = A.S, site = (S && S.site) || {}, m = A.mission();
      const e = this.lastEvent;
      const mission = (site.mission_name || "HELIOS").toUpperCase();
      if (e && HEADLINES[e.event] && A.nowT() - this.lastEventAt < 25) {
        const s = A.veh(e.vehicle) || {};
        return HEADLINES[e.event].replace("{M}", mission).replace("{V}", (A.TITLES[e.vehicle] || "ROCKET"))
          .replace("{A}", A.U.alt(s.max_alt_agl || s.alt_agl || 0).join(" "));
      }
      const v = A.focusVeh(), st = A.veh(v), ph = H.phase(A, v);
      if (!m || m.mode === "idle") return `${mission}: LAUNCH TEAM PREPARES AT THE PAD`;
      if (m.mode === "countdown" || m.mode === "hold") return m.mode === "hold" ? "COUNTDOWN HOLDING" : `COUNTDOWN UNDERWAY FOR ${mission}`;
      const step = A.units === "metric" ? 1000 : 5000;
      const au = st ? Math.floor(H.altU(A, Math.max(0, st.alt_agl || 0)) / step) * step : 0;
      const alt = au > 0 ? `${au.toLocaleString("en-US")} ${H.altUnit(A)}` : "THE PAD";
      return { boost: `${A.TITLES[v]} CLIMBING UNDER POWER`, coast: `${A.TITLES[v]} COASTING PAST ${alt}`,
        drogue: `${A.TITLES[v]} DESCENDING UNDER DROGUE`, main: `${A.TITLES[v]} FLOATING DOWN UNDER MAIN CHUTE`,
        landed: `${mission} FLIGHT COMPLETE`, pad: `${mission}: LAUNCH TEAM PREPARES AT THE PAD` }[ph] || mission;
    },
    tickerText(A) {
      const items = [];
      for (const v of A.STAGES) {
        const s = A.veh(v);
        if (!s) continue;
        const up = (s.vvel || 0) > 1 ? "▲" : (s.vvel || 0) < -1 ? "▼" : "";
        items.push(`<b>${A.TITLES[v]}</b> ALT ${A.U.alt(Math.max(0, s.alt_agl || 0)).join(" ")} ${up}  ·  ${A.U.speed(s.speed || 0).join(" ")}  ·  ${(A.PHASES[H.phase(A, v)] || "").toUpperCase()}`);
        if (s.max_alt_agl) items.push(`<b>${A.TITLES[v]}</b> PEAK ALTITUDE ${A.U.alt(s.max_alt_agl).join(" ")}`);
      }
      const m = A.mission(), t = A.tPlus(m);
      const done = new Set(((m && m.events) || []).map((e) => e.event));
      const next = ((A.planShown() && m && m.plan) || []).filter((p) => !done.has(p.event) && p.t != null && t != null && p.t > t).sort((a, b) => a.t - b.t)[0];
      if (next) items.push(`<b>NEXT</b> ${A.eventName(next).toUpperCase()} EXPECTED IN ${Math.max(0, Math.round(next.t - t))} S`);
      const site = (A.S && A.S.site) || {};
      if (site.station_name) items.push(`<b>LIVE</b> FROM ${site.station_name.toUpperCase()}`);
      return items.map((s) => `<span>${s}</span>`).join("");
    },
    draw(A, dt, now) {
      for (const e of H.newEvents(this.memo, A)) { this.lastEvent = e; this.lastEventAt = A.nowT(); this.breakUntil = now + 15000; }
      this.brk.classList.toggle("on", now < this.breakUntil);
      const head = this.headline(A);
      if (head !== this.head) {
        this.head = head;
        const old = this.hl.firstChild;
        old.classList.add("out");
        const n = H.el("div", "nw-hl-in in", this.hl);
        n.textContent = head;
        setTimeout(() => old.remove(), 600);
        requestAnimationFrame(() => requestAnimationFrame(() => n.classList.remove("in")));
      }
      const S = A.S, site = (S && S.site) || {};
      H.txt(this.clock.children[0], A.fmtClock(A.tPlus(A.mission())));
      H.txt(this.clock.children[1], (site.station_name || "").toUpperCase());
      // Ticker: new text only when the last copy has scrolled past (no jumps).
      const w = this.marq.scrollWidth / 2;
      if (!this.marq.innerHTML || this.off >= w) {
        this.off = this.marq.innerHTML ? this.off - w : 0;
        const tx = this.tickerText(A);
        this.marq.innerHTML = tx + tx;
      }
      this.off += dt * 130;
      this.marq.style.transform = `translateX(${-this.off.toFixed(1)}px)`;
    },
  });

  // ======================================================= 10. JUMBOTRON
  // A stadium LED board: real dot-matrix lettering (lit and unlit dots), a scrolling
  // marquee, and a full-board flash that cheers each event.
  const GLYPHS = {
    0: "01110 10001 10011 10101 11001 10001 01110", 1: "00100 01100 00100 00100 00100 00100 01110",
    2: "01110 10001 00001 00010 00100 01000 11111", 3: "11111 00010 00100 00010 00001 10001 01110",
    4: "00010 00110 01010 10010 11111 00010 00010", 5: "11111 10000 11110 00001 00001 10001 01110",
    6: "00110 01000 10000 11110 10001 10001 01110", 7: "11111 00001 00010 00100 01000 01000 01000",
    8: "01110 10001 10001 01110 10001 10001 01110", 9: "01110 10001 10001 01111 00001 00010 01100",
    A: "01110 10001 10001 11111 10001 10001 10001", B: "11110 10001 10001 11110 10001 10001 11110",
    C: "01110 10001 10000 10000 10000 10001 01110", D: "11100 10010 10001 10001 10001 10010 11100",
    E: "11111 10000 10000 11110 10000 10000 11111", F: "11111 10000 10000 11110 10000 10000 10000",
    G: "01110 10001 10000 10111 10001 10001 01111", H: "10001 10001 10001 11111 10001 10001 10001",
    I: "01110 00100 00100 00100 00100 00100 01110", J: "00111 00010 00010 00010 00010 10010 01100",
    K: "10001 10010 10100 11000 10100 10010 10001", L: "10000 10000 10000 10000 10000 10000 11111",
    M: "10001 11011 10101 10101 10001 10001 10001", N: "10001 10001 11001 10101 10011 10001 10001",
    O: "01110 10001 10001 10001 10001 10001 01110", P: "11110 10001 10001 11110 10000 10000 10000",
    Q: "01110 10001 10001 10001 10101 10010 01101", R: "11110 10001 10001 11110 10100 10010 10001",
    S: "01111 10000 10000 01110 00001 00001 11110", T: "11111 00100 00100 00100 00100 00100 00100",
    U: "10001 10001 10001 10001 10001 10001 01110", V: "10001 10001 10001 10001 10001 01010 00100",
    W: "10001 10001 10001 10101 10101 10101 01010", X: "10001 10001 01010 00100 01010 10001 10001",
    Y: "10001 10001 10001 01010 00100 00100 00100", Z: "11111 00001 00010 00100 01000 10000 11111",
    " ": "00000 00000 00000 00000 00000 00000 00000", ":": "00000 01100 01100 00000 01100 01100 00000",
    ".": "00000 00000 00000 00000 00000 01100 01100", ",": "00000 00000 00000 00000 01100 00100 01000",
    "-": "00000 00000 00000 11111 00000 00000 00000", "+": "00000 00100 00100 11111 00100 00100 00000",
    "/": "00000 00001 00010 00100 01000 10000 00000", "!": "00100 00100 00100 00100 00100 00000 00100",
    "*": "00000 00100 10101 01110 10101 00100 00000", "'": "01100 00100 01000 00000 00000 00000 00000",
    "^": "00100 01110 10101 00100 00100 00100 00100", "~": "00000 00100 01110 11111 01110 00100 00000",
  };
  const GL = {};
  for (const [k, rows] of Object.entries(GLYPHS)) GL[k] = rows.split(" ").map((r) => parseInt(r, 2));
  GL["−"] = GL["-"]; // the minus sign that numbers are printed with
  const LED = { amber: "255,176,0", red: "255,60,40", green: "60,255,110", white: "255,244,225", blue: "80,170,255" };
  function sprite(rgb, p, lit) {
    const c = document.createElement("canvas");
    c.width = c.height = p * 3;
    const x = c.getContext("2d"), m = p * 1.5;
    if (lit) {
      const g = x.createRadialGradient(m, m, 0, m, m, p * 1.4);
      g.addColorStop(0, `rgba(${rgb},.45)`); g.addColorStop(1, `rgba(${rgb},0)`);
      x.fillStyle = g; x.fillRect(0, 0, p * 3, p * 3);
      x.fillStyle = `rgb(${rgb})`;
    } else x.fillStyle = "rgba(255,255,255,.07)";
    x.beginPath(); x.arc(m, m, p * 0.36, 0, 7); x.fill();
    if (lit) { x.fillStyle = "rgba(255,255,255,.55)"; x.beginPath(); x.arc(m - p * 0.08, m - p * 0.08, p * 0.13, 0, 7); x.fill(); }
    return c;
  }
  class Board {
    constructor(x, y, cols, rows, pitch) {
      Object.assign(this, { x, y, cols, rows, pitch });
      this.px = new Uint8Array(cols * rows);
      this.colors = Object.keys(LED);
      this.lit = this.colors.map((k) => sprite(LED[k], pitch, true));
      const bg = this.bg = document.createElement("canvas");
      bg.width = cols * pitch + pitch * 2; bg.height = rows * pitch + pitch * 2;
      const b = bg.getContext("2d");
      b.fillStyle = "rgba(6,6,8,.88)"; b.fillRect(0, 0, bg.width, bg.height);
      b.strokeStyle = "rgba(255,255,255,.14)"; b.lineWidth = 2; b.strokeRect(1, 1, bg.width - 2, bg.height - 2);
      const un = sprite("0,0,0", pitch, false);
      for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) b.drawImage(un, pitch + c * pitch - pitch * 1.5 + pitch / 2, pitch + r * pitch - pitch * 1.5 + pitch / 2);
    }
    clear() { this.px.fill(0); }
    width(s, sc = 1) { return s.length * 6 * sc - sc; }
    text(s, col, row, color = "amber", sc = 1) {
      const ci = this.colors.indexOf(color) + 1;
      s = s.toUpperCase();
      for (const ch of s) {
        const g = GL[ch] || GL[" "];
        for (let r = 0; r < 7; r++) for (let c = 0; c < 5; c++) {
          if (!(g[r] >> (4 - c) & 1)) continue;
          for (let dy = 0; dy < sc; dy++) for (let dx = 0; dx < sc; dx++) {
            const X = col + c * sc + dx, Y = row + r * sc + dy;
            if (X >= 0 && X < this.cols && Y >= 0 && Y < this.rows) this.px[Y * this.cols + X] = ci;
          }
        }
        col += 6 * sc;
      }
    }
    hline(row, color, dash) {
      const ci = this.colors.indexOf(color) + 1;
      for (let c = 0; c < this.cols; c++) if (!dash || c % 4 < 2) this.px[row * this.cols + c] = ci;
    }
    render(ctx) {
      const p = this.pitch;
      ctx.drawImage(this.bg, this.x - p, this.y - p);
      for (let r = 0; r < this.rows; r++) for (let c = 0; c < this.cols; c++) {
        const v = this.px[r * this.cols + c];
        if (v) ctx.drawImage(this.lit[v - 1], this.x + c * p - p * 1.5 + p / 2, this.y + r * p - p * 1.5 + p / 2);
      }
    }
  }
  define("jumbotron", {
    build(r) {
      this.c = H.canvas(r, "jt-canvas el-stages");
      this.main = new Board(152, 811, 232, 33, 7);
      this.small = new Board(46, 40, 98, 17, 6);
      this.flash = new Board(1920 / 2 - 100 * 7 / 2, 380, 100, 25, 7);
      this.memo = {};
      this.mq = { s: "", off: 0 };
      this.flashUntil = 0;
      this.flashText = "";
    },
    marquee(A) {
      const S = A.S, site = (S && S.site) || {}, m = A.mission();
      const last = ((m && m.events) || []).slice(-1)[0];
      const parts = [`*** ${(site.mission_name || "HELIOS").toUpperCase()} ***`];
      if (last) parts.push(`${A.eventName(last).toUpperCase()}!`);
      for (const v of A.STAGES) {
        const s = A.veh(v);
        if (s && s.max_alt_agl) parts.push(`${A.TITLES[v]} PEAK ${A.U.alt(s.max_alt_agl).join(" ")}`);
      }
      parts.push(m && m.mode === "flight" ? "GO ROCKET GO!" : "LAUNCH DAY!");
      return parts.join("   ~   ") + "      ";
    },
    draw(A, dt, now) {
      const c = this.c, v = A.focusVeh(), st = A.veh(v), m = A.mission(), t = A.tPlus(m);
      for (const e of H.newEvents(this.memo, A)) { this.flashText = A.eventName(e).toUpperCase(); this.flashUntil = now + 4000; }
      c.clearRect(0, 0, 1920, 1080);
      const B = this.main;
      B.clear();
      const mq = this.mq;
      mq.off += dt * 34;
      if (!mq.s || mq.off > B.width(mq.s) + B.cols) { mq.s = this.marquee(A); mq.off = 0; }
      B.text(mq.s, Math.round(B.cols - mq.off), 0, "amber");
      B.hline(9, "red", true);
      const met = A.units === "metric";
      B.text(met ? "ALTITUDE M" : "ALTITUDE FT", 2, 11, "green");
      B.text(met ? "SPEED KM/H" : "SPEED MPH", B.cols - 2 - B.width(met ? "SPEED KM/H" : "SPEED MPH"), 11, "green");
      const tl = t == null ? "--:--" : H.clock(t).slice(3);
      const tlabel = t != null && t < 0 ? "T MINUS" : "T PLUS";
      B.text(tlabel, Math.round((B.cols - B.width(tlabel)) / 2), 11, "green");
      if (st) {
        const alt = String(Math.round(H.altU(A, Math.max(0, A.rd("jt.a", st.alt_agl || 0, 120))))), spd = String(Math.round(H.spdU(A, A.rd("jt.s", st.speed || 0, 120))));
        B.text(alt, 2, 19, "amber", 2);
        B.text(spd, B.cols - 2 - B.width(spd, 2), 19, "amber", 2);
      }
      B.text(tl, Math.round((B.cols - B.width(tl, 2)) / 2), 19, "white", 2);
      B.render(c);
      const site = (A.S && A.S.site) || {};
      const name = (site.mission_name || "HELIOS").toUpperCase().slice(0, 16);
      // the board is as wide as its longest line (the name, or a phase like "POWERED")
      const cols = Math.max(name.length, 7) * 6 + 1;
      if (this.small.cols !== cols) this.small = new Board(46, 40, cols, 17, 6);
      const Sm = this.small;
      Sm.clear();
      Sm.text(name, 1, 0, "white");
      Sm.text((A.PHASES[H.phase(A, v)] || "").toUpperCase(), 1, 10, "red");
      Sm.render(c);
      if (now < this.flashUntil) {
        const F = this.flash;
        F.clear();
        const blink = Math.floor(now / 280) % 3;
        const col = ["amber", "red", "white"][blink];
        let sc = 3, w = F.width(this.flashText, sc);
        if (w > F.cols - 4) { sc = 2; w = F.width(this.flashText, sc); }
        if (w > F.cols - 4) { sc = 1; w = F.width(this.flashText, sc); }
        F.text(this.flashText, Math.round((F.cols - w) / 2), Math.round((F.rows - 7 * sc) / 2), col, sc);
        for (let k = 0; k < F.cols; k += 2) { if ((k / 2 + blink) % 3 === 0) { F.px[k] = 2; F.px[(F.rows - 1) * F.cols + k] = 2; } }
        F.render(c);
      }
    },
  });
})();
