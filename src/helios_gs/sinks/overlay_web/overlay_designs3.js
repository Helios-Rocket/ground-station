/* Helios broadcast overlay: designed themes, part 3: themes that keep the picture clear
 * (everything lives at the edges and corners). See overlay_designs.js. */
(() => {
  "use strict";
  const DZ = window.HELIOS_DESIGNS;
  if (!DZ) return;
  const H = DZ.H, define = DZ.define;

  // ====================================================== 11. VIEWFINDER
  // A cinema camera's viewfinder: frame brackets, REC and a running timecode, stage data
  // tucked in the bottom corners, level meters for g and dynamic pressure, and an
  // electronic level that tilts with the rocket's roll. Nothing crosses the picture.
  define("viewfinder", {
    build(r) {
      H.el("div", "vf-frame", r, '<i class="c tl"></i><i class="c tr"></i><i class="c bl"></i><i class="c br"></i><i class="x"></i>');
      this.rec = H.el("div", "vf-rec el-clock", r, '<span class="dot"></span><b>REC</b><span class="tc num"></span><small></small>');
      this.mode = H.el("div", "vf-mode el-timeline", r);
      this.level = H.el("div", "vf-level el-attitude", r, "<i></i><i></i>");
      this.corner = {};
      for (const v of ["sustainer", "booster"]) {
        this.corner[v] = H.el("div", `vf-data ${v === "sustainer" ? "l" : "r"} el-stages`, r,
          '<div class="h"></div><div class="row num"></div><div class="row num"></div><div class="row num"></div>');
      }
      this.meters = H.el("div", "vf-meters el-stages", r);
      this.mEls = ["G", "Q"].map((n) => {
        const m = H.el("div", "vf-meter", this.meters, `<span class="k">${n}</span><span class="bar"></span><span class="v num"></span>`);
        const bar = m.querySelector(".bar");
        return { segs: Array.from({ length: 30 }, () => H.el("i", "", bar)), v: m.querySelector(".v"), peak: 0, peakAt: 0 };
      });
    },
    draw(A, dt, now) {
      const m = A.mission(), t = A.tPlus(m), site = (A.S && A.S.site) || {};
      const rec = this.rec.children;
      if (t == null) H.txt(rec[2], "--:--:--:--");
      else {
        const a = Math.abs(t), f = Math.floor((a % 1) * 30);
        const p = (n) => String(n).padStart(2, "0");
        H.txt(rec[2], `${t < 0 ? "−" : ""}${p(Math.floor(a / 3600))}:${p(Math.floor(a / 60) % 60)}:${p(Math.floor(a) % 60)}:${p(f)}`);
      }
      H.txt(rec[3], (site.mission_name || "HELIOS").toUpperCase());
      this.rec.classList.toggle("live", !!m && m.mode === "flight");
      const v = A.focusVeh(), st = A.veh(v);
      H.txt(this.mode, `${(A.PHASES[H.phase(A, v)] || "").toUpperCase()}   ·   ${A.TITLES[v]}`);
      // Electronic level: tilts with roll when the stage reports its attitude.
      const att = st && st.attitude;
      this.level.style.opacity = att && att.roll_deg != null && !att.tilt_only ? 1 : 0;
      if (att && att.roll_deg != null) {
        const roll = A.ease("vf.roll", att.roll_deg, dt, 6);
        this.level.style.transform = `translate(-50%, -50%) rotate(${-roll}deg)`;
        this.level.classList.toggle("flat", Math.abs(((roll + 540) % 360) - 180) > 178);
      }
      for (const x of A.STAGES) {
        const s = A.veh(x), el = this.corner[x], rows = el.children;
        el.style.visibility = s ? "visible" : "hidden";
        if (!s) continue;
        H.txt(rows[0], `${H.code(x)} · ${(A.PHASES[H.phase(A, x)] || "").toUpperCase()}`);
        rows[0].style.color = A.COLORS[x];
        H.txt(rows[1], `ALT ${A.U.alt(Math.max(0, A.rd("vf.a" + x, s.alt_agl || 0, 120))).join(" ")}`);
        H.txt(rows[2], `SPD ${A.U.speed(A.rd("vf.s" + x, s.speed || 0, 120)).join(" ")}`);
        H.txt(rows[3], `M ${A.fx(A.rd("vf.m" + x, s.mach || 0, 200), 2)}   V/S ${A.U.vspeed(A.rd("vf.vs" + x, s.vvel || 0, 200)).join(" ")}`);
      }
      if (st) {
        const vals = [[Math.abs(st.accel || 0) / A.G0, 15, (x) => `${A.fx(x, 1)} G`], [(st.q_pa || 0) / 1000, 80, (x) => `${A.fx(x, 1)} KPA`]];
        vals.forEach(([x, max, fmt], i) => {
          const me = this.mEls[i], f = H.clamp(A.ease("vf.m" + i, x / max, dt, 14), 0, 1);
          const n = Math.round(f * 30);
          if (n >= me.peak || now - me.peakAt > 1500) { me.peak = n; me.peakAt = now; } // peak hold, like audio meters
          me.segs.forEach((sg, k) => { sg.className = k < n ? (k >= 26 ? "r" : k >= 20 ? "y" : "g") : k === me.peak - 1 ? "pk" : ""; });
          H.txt(me.v, fmt(A.rd("vf.mv" + i, x, 200)));
        });
      }
    },
  });

  // =========================================================== 12. RAILS
  // Only the edges: an altitude rail up each side (sustainer left, booster right, on one
  // scale so they compare honestly), a hairline timeline of the flight along the bottom and
  // a small clock at the top. The whole middle is camera.
  define("rails", {
    build(r) {
      this.c = H.canvas(r, "rl-canvas el-stages");
      this.tl = H.canvas(r, "rl-tl el-timeline");
      this.top = H.el("div", "rl-top el-clock", r, '<span class="clk num"></span><span class="ph"></span>');
      this.tags = {};
      for (const v of ["sustainer", "booster"]) {
        this.tags[v] = H.el("div", `rl-tag ${v === "sustainer" ? "l" : "r"} el-stages`, r, '<b class="num"></b><span class="num"></span>');
      }
      this.scale = null;
    },
    draw(A, dt) {
      const m = A.mission(), t = A.tPlus(m);
      H.txt(this.top.children[0], A.fmtClock(t));
      H.txt(this.top.children[1], (A.PHASES[H.phase(A)] || "").toUpperCase());
      const c = this.c, pip = A.D.layout === "pip";
      c.clearRect(0, 0, 1920, 1080);
      let hi = 1000;
      for (const v of A.STAGES) { const s = A.veh(v); if (s) hi = Math.max(hi, (s.max_alt_agl || 0) * 1.12, (s.alt_agl || 0) * 1.12); }
      this.scale = A.ease("rl.sc", hi, dt, 1.2);
      const rails = { sustainer: { x: 40, y0: 140, side: 1 }, booster: { x: 1880, y0: pip ? 330 : 140, side: -1 } };
      const Y1 = 1000;
      const step = H.nice(H.altU(A, this.scale) / 6), unit = H.altUnit(A).toLowerCase();
      for (const v of A.STAGES) {
        const s = A.veh(v), rl = rails[v], tag = this.tags[v];
        const Y = (a) => Y1 - H.clamp(a / this.scale, 0, 1) * (Y1 - rl.y0);
        c.fillStyle = "rgba(255,255,255,.18)"; c.fillRect(rl.x - 2, rl.y0, 4, Y1 - rl.y0);
        c.font = "500 13px Jost, sans-serif"; c.textBaseline = "middle"; c.textAlign = rl.side > 0 ? "left" : "right";
        for (let k = 1; k * step < H.altU(A, this.scale); k++) {
          const y = Y(k * step * (A.units === "metric" ? 1 : 0.3048));
          c.fillStyle = "rgba(255,255,255,.4)"; c.fillRect(rl.side > 0 ? rl.x + 4 : rl.x - 12, y - 0.5, 8, 1);
          c.fillStyle = "rgba(255,255,255,.42)"; c.fillText(`${(k * step / 1000).toLocaleString("en-US")}k`, rl.x + rl.side * 16, y);
        }
        if (!s) { tag.style.opacity = 0; continue; }
        const alt = Math.max(0, A.ease("rl.a" + v, s.alt_agl || 0, dt, 8) || 0), y = Y(alt);
        c.fillStyle = A.COLORS[v]; c.fillRect(rl.x - 2, y, 4, Y1 - y);
        c.beginPath(); c.arc(rl.x, y, 6, 0, 7); c.fill();
        if ((s.max_alt_agl || 0) - alt > 20) {
          const py = Y(s.max_alt_agl);
          c.fillStyle = "rgba(255,255,255,.8)"; c.fillRect(rl.side > 0 ? rl.x - 6 : rl.x - 6, py - 1, 12, 2);
        }
        tag.style.opacity = 1;
        tag.style.transform = `translateY(${(y - 22).toFixed(1)}px)`;
        H.txt(tag.children[0], A.U.alt(A.rd("rl.t" + v, alt, 100)).join(" "));
        H.txt(tag.children[1], `${A.U.speed(A.rd("rl.s" + v, s.speed || 0, 150)).join(" ")}  ·  ${H.code(v)}`);
        tag.children[0].style.color = A.COLORS[v];
      }
      this.drawTimeline(A, m, t);
    },
    drawTimeline(A, m, t) {
      const c = this.tl, X0 = 90, X1 = 1830, y = 1046;
      c.clearRect(0, 0, 1920, 1080);
      if (!m) return;
      const items = [];
      const done = new Set();
      for (const e of m.events || []) { done.add(e.event); items.push([e.t_plus, A.eventName(e), true]); }
      for (const p of (A.planShown() && m.plan) || []) if (!done.has(p.event) && p.t != null) items.push([p.t, A.eventName(p), false]);
      const end = Math.max(60, ...items.map((x) => x[0] || 0), t || 0) * 1.03;
      // Square-root time: the busy first seconds get room, the long descent is squeezed.
      const X = (s) => X0 + Math.sqrt(H.clamp(s / end, 0, 1)) * (X1 - X0);
      c.fillStyle = "rgba(255,255,255,.22)"; c.fillRect(X0, y - 1, X1 - X0, 2);
      if (t != null && t > 0) { c.fillStyle = "rgba(255,255,255,.85)"; c.fillRect(X0, y - 1, X(t) - X0, 2); }
      items.sort((a, b) => a[0] - b[0]);
      c.font = "500 13px Jost, sans-serif"; c.textAlign = "center"; c.textBaseline = "bottom";
      const rowEnd = [-1e9, -1e9]; // two rows of labels; one that fits on neither is left out
      const seen = new Set();
      for (const [s, name, isDone] of items) {
        const x = X(s);
        c.beginPath(); c.arc(x, y, isDone ? 4 : 3.5, 0, 7);
        if (isDone) { c.fillStyle = "#fff"; c.fill(); } else { c.strokeStyle = "rgba(255,255,255,.7)"; c.lineWidth = 1.5; c.stroke(); }
        const label = name.toUpperCase();
        if (seen.has(label)) continue; // both stages' apogee etc.: one label is enough
        const w = c.measureText(label).width, row = rowEnd.findIndex((e) => x - w / 2 > e + 12);
        if (row < 0) continue;
        seen.add(label);
        rowEnd[row] = x + w / 2;
        c.fillStyle = isDone ? "rgba(255,255,255,.9)" : "rgba(255,255,255,.55)";
        c.fillText(label, x, y - 9 - row * 16);
      }
      if (t != null) {
        c.fillStyle = "#fff"; c.beginPath(); c.moveTo(X(t), y + 4); c.lineTo(X(t) - 6, y + 13); c.lineTo(X(t) + 6, y + 13); c.fill();
      }
    },
  });
})();
