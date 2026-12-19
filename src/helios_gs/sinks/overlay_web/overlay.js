/* Helios broadcast overlay.
 *
 * Data: the server pushes the whole live state over /ws (~10 Hz). Values are
 * eased toward their targets every animation frame, so numbers and gauges
 * move smoothly at 60 fps without more network traffic. The mission clock is
 * computed locally from T-0. Everything else (theme, layout, cameras,
 * visible elements, lower-thirds) follows the server's "director" state, which
 * the ground station operator controls (or ?lock=1 + query parameters).
 */
(() => {
  "use strict";
  const W = 1920, H = 1080;
  const Q = new URLSearchParams(location.search);
  const LOCK = Q.get("lock") === "1";
  const $ = (id) => document.getElementById(id);
  const stage = $("stage");
  const STAGES = ["sustainer", "booster"];
  const COLORS = { sustainer: "#4aa3ff", booster: "#ffa726" };
  const TITLES = { sustainer: "SUSTAINER", booster: "BOOSTER" };
  const PHASES = { pad: "ON PAD", boost: "POWERED", coast: "COAST", drogue: "DROGUE", main: "MAIN",
                   landed: "LANDED" };

  if (Q.get("bg") === "transparent") stage.classList.add("transparent");

  // ------------------------------------------------------------ scaling
  // CSS zoom lays the page out again at the real size, so text stays sharp at any
  // scale (a scale() transform can rasterize at 1920x1080 and resample: fuzzy text).
  const ZOOM = !!(window.CSS && CSS.supports && CSS.supports("zoom", "2")) && Q.get("fit") !== "transform";
  function fit() {
    const s = Math.min(innerWidth / W, innerHeight / H);
    const ox = (innerWidth - W * s) / 2, oy = (innerHeight - H * s) / 2;
    if (ZOOM) {
      stage.style.zoom = s;
      stage.style.transform = "";
      stage.style.left = ox / s + "px";
      stage.style.top = oy / s + "px";
    } else {
      stage.style.transform = `translate(${ox}px, ${oy}px) scale(${s})`;
    }
  }
  addEventListener("resize", fit);
  fit();

  // --------------------------------------------------------------- units
  let UNITS = Q.get("units") || "imperial";
  const FT = 0.3048, MPH = 0.44704;
  // Never "-0" / "-0.0": noise around zero must not flip a minus sign on and off.
  // Negative numbers get a real minus sign (−), as wide as a plus, not a short hyphen.
  const fmtInt = (v) => (Math.round(v) || 0).toLocaleString("en-US").replace("-", "−");
  const fx = (v, n) => { const s = v.toFixed(n); return /^-0\.?0*$/.test(s) ? s.slice(1) : s.replace("-", "−"); };
  const U = {
    alt(m) { return UNITS === "metric" ? (Math.abs(m) >= 10000 ? [fx(m / 1000, 1), "KM"] : [fmtInt(m), "M"])
                                        : [fmtInt(m / FT), "FT"]; },
    speed(v) { return UNITS === "metric" ? [fmtInt(v * 3.6), "KM/H"] : [fmtInt(v / MPH), "MPH"]; },
    vspeed(v) { return UNITS === "metric" ? [fmtInt(v), "M/S"] : [fmtInt(v / FT), "FT/S"]; },
    dist(m) { return UNITS === "metric" ? [(m / 1000).toFixed(2), "KM"] : [(m / 1609.344).toFixed(2), "MI"]; },
  };

  // --------------------------------------------------------------- state
  let S = null;            // latest server state
  let recvAt = 0;          // performance.now() of the last message
  let serverSkew = 0;      // server time - local time (s)
  const smooth = {};       // eased display values
  const LK = window.HELIOS_LOOK; // overlay_look.js: font, readout, gauge, motion, finish, tint
  function ease(key, target, dt, rate = 8) {
    if (target == null || !isFinite(target)) { delete smooth[key]; return null; }
    const cur = smooth[key];
    if (cur == null || Math.abs(target - cur) > Math.abs(target) * 0.6 + 500) { smooth[key] = target; return target; }
    const k = 1 - Math.exp(-rate * dt);
    return (smooth[key] = cur + (target - cur) * k);
  }
  // The value a printed number shows. Needles and arcs always move smoothly; text that changed
  // every frame would shimmer, so it refreshes at a steady rate: the hardware rate for stepped
  // looks (LK.hold, 4-7 Hz), else ``period`` ms (0 = every frame, for the big rolling numbers).
  const shown = {};
  function rd(key, x, period = 0, el = null) { // el: whose block's readout style applies
    if (x == null || !isFinite(x)) { delete shown[key]; return null; }
    const now = performance.now();
    if (LK && LK.sampled(el)) return LK.hold(key, x, now);
    if (!period) return x;
    const h = shown[key];
    if (!h || now >= h.next) { shown[key] = { v: x, next: now + period }; return x; }
    return h.v;
  }
  const rawVeh = (v) => (S && S.vehicle && S.vehicle[v]) || null;
  // Dropout hiding (overlay_predict.js): what the graphics draw is the predicted state,
  // computed once per frame per stage. Tracks keep the raw (measured) path.
  const PR = window.HELIOS_PREDICT;
  const predictors = {};
  let predFrame = 0;
  const predCache = {};
  function veh(v) {
    const st = rawVeh(v);
    const po = (S && S.site && S.site.predict) || {};
    if (!PR || !st || Q.get("predict") === "0" || po.enabled === false) return st;
    const c = predCache[v];
    if (c && c.frame === predFrame && c.raw === st) return c.out;
    const p = predictors[v] || (predictors[v] = PR.create(po));
    const out = p.update(st, Date.now() / 1000 + serverSkew);
    predCache[v] = { frame: predFrame, raw: st, out };
    return out;
  }
  const mission = () => {
    if (!S || !S.mission) return null;
    const ms = Object.values(S.mission);
    return ms.length ? ms[0] : null;
  };
  const isLost = (st) => !st || (st.stale || []).includes("alt_agl") || st.alt_agl == null;
  function tPlus(m) {
    if (!m) return null;
    const now = Date.now() / 1000 + serverSkew;
    if (m.t0 != null && (m.mode === "flight" || m.mode === "countdown")) return now - m.t0;
    return m.t_plus;
  }
  function fmtClock(t) {
    if (t == null) return "T  --:--:--";
    const neg = t < 0, s = neg ? Math.ceil(-t) : Math.floor(t);
    const p = (n) => String(n).padStart(2, "0");
    return `T${neg ? "−" : "+"} ${p(Math.floor(s / 3600))}:${p(Math.floor(s % 3600 / 60))}:${p(s % 60)}`;
  }

  // ------------------------------------------------------------ director
  let D = { theme: Q.get("theme") || "orbit", layout: Q.get("layout") || "pip", show: {} };
  const camImgs = {};
  const camOk = {};
  const scenes = {};  // name -> scene object (overlay_scenes.js)
  function camera(name) {
    if (!name) return null;
    if (!camImgs[name] && name.startsWith("scene:") && window.HELIOS_SCENES) {
      const sc = HELIOS_SCENES.create(name, sceneApi);
      if (!sc) return null;
      scenes[name] = sc;
      sc.el.dataset.name = name;
      $("cams").appendChild(sc.el);
      camImgs[name] = sc.el;
      camOk[name] = true;
      return sc.el;
    }
    if (!camImgs[name]) {
      const img = new Image();
      img.alt = name;
      img.onload = () => { camOk[name] = true; };
      img.onerror = () => {
        camOk[name] = false;
        setTimeout(() => { img.src = `/video/${name}.mjpg?r=${Date.now()}`; }, 2000);
      };
      img.src = `/video/${name}.mjpg`;
      $("cams").appendChild(img);
      camImgs[name] = img;
    }
    return camImgs[name];
  }
  function applyDirector(d) {
    if (!LOCK && d) D = { ...d };
    if (LOCK) {
      D.theme = Q.get("theme") || "orbit";
      D.layout = Q.get("layout") || "pip";
      D.program = Q.get("program") || D.program || (S && S.director && S.director.program);
      D.pip = Q.get("pip") || D.pip || (S && S.director && S.director.pip);
      D.cameras = (S && S.director && S.director.cameras) || [];
      D.show = (S && S.director && S.director.show) || {};
    }
    stage.className = stage.className.replace(/\b(theme|layout)-\S+/g, "").trim()
      + ` theme-${D.theme} layout-${D.layout}`;
    if (LK) LK.apply((S && S.director && S.director.look) || D.look, Q);
    if (!LOCK && D.units) UNITS = D.units;
    else if (!Q.get("units") && S && S.site && S.site.units) UNITS = S.site.units;
    for (const el of ["clock", "timeline", "stages", "map", "attitude", "callouts", "countdown", "brand", "live",
                      "lower_third", "ladder", "explainers", "captions", "poll"]) {
      const on = !D.show || D.show[el] !== false;
      document.querySelectorAll(".el-" + el).forEach((n) => n.classList.toggle("hide-el", !on));
    }
    const cams = D.cameras || [];
    cams.forEach((c) => camera(c.name));
    for (const [name, img] of Object.entries(camImgs)) {
      img.classList.toggle("program", name === D.program);
      img.classList.toggle("pip", name === D.pip && D.layout !== "full" && name !== D.program);
    }
    applyReplay(D.replay);
    const label = (n) => { const c = cams.find((c) => c.name === n); return c ? c.label : (n || ""); };
    const pl = $("pip-label");
    pl.textContent = label(D.pip);
    pl.classList.toggle("on", !!D.pip);
    $("sl-left").textContent = label(D.program);
    $("sl-right").textContent = label(D.pip);
    // Slate when the program camera has no picture (never loaded, or frames stale > 3 s).
    const prog = cams.find((c) => c.name === D.program);
    const stale = !prog || prog.age_s == null || prog.age_s > 3 || camOk[D.program] === false;
    $("slate").classList.toggle("on", stale);
    $("slate-sub").textContent = prog ? prog.label : "NO CAMERA";
    // Lower third.
    const msg = D.message;
    $("l3-text").textContent = msg ? msg.text : "";
    $("l3-sub").textContent = msg ? msg.sub || "" : "";
    $("lower3").classList.toggle("on", !!(msg && msg.text));
  }

  // ------------------------------------------------------------ branding
  let brandDone = false;
  function applySite(site) {
    if (!site || brandDone) return;
    brandDone = true;
    $("mission-name").textContent = (site.mission_name || "").toUpperCase();
    $("orbit-mission").textContent = (site.mission_name || "").toUpperCase();
    $("brand-sub").textContent = (site.station_name || "").toUpperCase();
    applyColors(site.colors);
    if (site.logo) { $("logo").src = "/brand/logo"; $("logo").classList.add("on"); }
    if (/SIM/i.test(site.station_name || "")) {
      $("live").classList.add("rehearsal");
      $("live-text").textContent = "SIMULATION";
    }
  }

  // ------------------------------------------------------------- ORBIT
  const SVGNS = "http://www.w3.org/2000/svg";
  const svg = (tag, attrs = {}, parent) => {
    const e = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    if (parent) parent.appendChild(e);
    return e;
  };
  // 270° gauge arc of radius r centred in a 168 px box.
  const GA = { cx: 84, cy: 84, r: 72, start: 135, span: 270 };
  function arcPath(f) {
    const a0 = (GA.start) * Math.PI / 180, a1 = (GA.start + GA.span * f) * Math.PI / 180;
    const p = (a) => [GA.cx + GA.r * Math.cos(a), GA.cy + GA.r * Math.sin(a)];
    const [x0, y0] = p(a0), [x1, y1] = p(a1);
    return `M ${x0} ${y0} A ${GA.r} ${GA.r} 0 ${GA.span * f > 180 ? 1 : 0} 1 ${x1} ${y1}`;
  }
  const FULL_ARC = arcPath(1);
  const ARC_LEN = GA.r * Math.PI * 2 * GA.span / 360;
  // Barometric altimeter face (Look → alt_gauge / side): numerals 0-9 round the dial, 50
  // graduations, "ALT" and the scale. Hands are groups rotated about the centre.
  function altFace(cx, cy, r, scale, kollsman) {
    let h = `<circle class="al-bezel" cx="${cx}" cy="${cy}" r="${r + r * 0.09}"/>
      <circle class="al-face" cx="${cx}" cy="${cy}" r="${r}"/>`;
    for (let i = 0; i < 50; i++) {
      const a = i / 50 * 2 * Math.PI, sn = Math.sin(a), c = -Math.cos(a), major = i % 5 === 0;
      const r1 = r * 0.97, r0 = r * (major ? 0.82 : 0.89);
      h += `<line class="${major ? "al-maj" : "al-min"}" x1="${(cx + r0 * sn).toFixed(2)}" y1="${(cy + r0 * c).toFixed(2)}" x2="${(cx + r1 * sn).toFixed(2)}" y2="${(cy + r1 * c).toFixed(2)}"/>`;
    }
    for (let n = 0; n < 10; n++) {
      const a = n / 10 * 2 * Math.PI, rr = r * 0.69;
      h += `<text class="al-num" x="${(cx + rr * Math.sin(a)).toFixed(2)}" y="${(cy - rr * Math.cos(a)).toFixed(2)}" style="font-size:${(r * 0.22).toFixed(1)}px">${n}</text>`;
    }
    h += `<text class="al-cap" x="${cx}" y="${cy - r * 0.3}" style="font-size:${(r * 0.12).toFixed(1)}px">ALT</text>
      <text class="al-cap al-scale" x="${cx}" y="${cy - r * 0.17}" style="font-size:${(r * 0.075).toFixed(1)}px">${scale}</text>`;
    if (kollsman) {
      const w = r * 0.34, hh = r * 0.14, x = cx + r * 0.3, y = cy - hh / 2;
      h += `<rect class="al-win" x="${x}" y="${y}" width="${w}" height="${hh}" rx="1.5"/>
        <text class="al-kol" x="${x + w / 2}" y="${y + hh * 0.78}" style="font-size:${(hh * 0.8).toFixed(1)}px">${kollsman}</text>`;
    }
    return h;
  }
  // A hand: "long" (broad, pointed), "short" (wide), "thin" (needle with a triangle at the rim).
  function altHand(kind, r, color) {
    if (kind === "short") return `<path d="M -4.5 ${r * 0.12} L -4.5 ${-r * 0.42} L 0 ${-r * 0.55} L 4.5 ${-r * 0.42} L 4.5 ${r * 0.12} Z" fill="${color}"/>`;
    if (kind === "thin") return `<line x1="0" y1="${r * 0.1}" x2="0" y2="${-r * 0.86}" stroke="${color}" stroke-width="1.2"/>
      <path d="M 0 ${-r * 0.86} l -4.5 -${r * 0.1} h 9 z" fill="${color}"/>`;
    return `<path d="M -2.6 ${r * 0.18} L -2.6 ${-r * 0.66} L 0 ${-r * 0.84} L 2.6 ${-r * 0.66} L 2.6 ${r * 0.18} Z" fill="${color}"/>`;
  }
  /** Altitude in the display unit, for the hands (ft, or m when metric). */
  const altUnits = (m) => Math.max(0, UNITS === "metric" ? m : m / FT);
  let gaugeN = 0;
  function makeGauge(label, color) {
    const g = document.createElement("div");
    g.className = "gauge";
    const s = svg("svg", { viewBox: "0 0 168 168" }, g);
    svg("circle", { class: "g-face", cx: GA.cx, cy: GA.cy, r: GA.r + 10 }, s); // dial face (dial look)
    svg("path", { class: "g-track", d: FULL_ARC, fill: "none", stroke: "rgba(255,255,255,.18)", "stroke-width": 7, "stroke-linecap": "round" }, s);
    const val = svg("path", { class: "g-arc", d: FULL_ARC, fill: "none", stroke: color, "stroke-width": 7, "stroke-linecap": "round",
                              "stroke-dasharray": `${ARC_LEN} ${ARC_LEN}`, "stroke-dashoffset": ARC_LEN }, s);
    // Dial look: ticks every 5 % (long every 10 %, longest every 50 %), a needle and a hub.
    const ticks = svg("g", { class: "g-ticks" }, s);
    for (let i = 0; i <= 20; i++) {
      const a = (GA.start + GA.span * i / 20) * Math.PI / 180, c = Math.cos(a), sn = Math.sin(a);
      const len = i % 10 === 0 ? 15 : i % 2 === 0 ? 11 : 6, r0 = GA.r + 3;
      svg("line", { x1: GA.cx + r0 * c, y1: GA.cy + r0 * sn, x2: GA.cx + (r0 - len) * c, y2: GA.cy + (r0 - len) * sn,
                    class: i % 2 === 0 ? "major" : "minor" }, ticks);
    }
    const needle = svg("g", { class: "g-needle" }, s);
    svg("polygon", { points: "-14,-3.5 66,-1.2 69,0 66,1.2 -14,3.5", fill: color }, needle);
    svg("circle", { class: "g-hub", cx: 0, cy: 0, r: 8 }, needle);
    const peak = svg("line", { stroke: "#fff", "stroke-width": 3, opacity: 0 }, s);
    // altimeter face (shown only on the altitude gauge with alt_gauge = altimeter): built on first use
    const altim = svg("g", { class: "g-altim" }, s);
    g.insertAdjacentHTML("beforeend", `<div class="g-val num">—</div><div class="g-unit"></div><div class="g-label">${label}</div>`);
    return { el: g, val, peak, needle, altim, key: "g" + (gaugeN++), num: g.querySelector(".g-val"), unit: g.querySelector(".g-unit"),
             label: g.querySelector(".g-label"), last: "" };
  }
  // The number sits inside the ring whatever the font: a wide font (or a 5-digit altitude)
  // is scaled down to the ring's inner width. Measured only when the length or font changes.
  let fitGen = 0;
  if (document.fonts) document.fonts.addEventListener("loadingdone", () => { fitGen++; });
  function fitGauge(g, text) {
    const own = g.el.closest(".fown");
    const key = `${text.length}|${stage.className.match(/\b(font|readout|gauge)-\S+/g)}|${own ? own.className : ""}|${g.num._mode}|${fitGen}`;
    if (key === g.fitKey) return;
    const now = performance.now();
    if (g.fitRetry && now < g.fitRetry) return;
    const n = g.num;
    n.style.transform = "";
    const box = g.el.getBoundingClientRect().width;
    const r = document.createRange();
    r.selectNodeContents(n);
    const w = r.getBoundingClientRect().width;
    if (!box || !w) { g.fitRetry = now + 500; return; } // not on screen: look again later
    g.fitRetry = 0;
    g.fitKey = key;
    const k = Math.min(1, box * 0.7 / w);
    if (k < 0.995) n.style.transform = `scale(${k.toFixed(3)})`;
  }
  function setGauge(g, frac, text, unit, peakFrac, shake = 0) {
    frac = Math.max(0, Math.min(1, frac || 0));
    if (LK && LK.physical()) { // a needle has mass: it overshoots, settles and shivers under thrust
      const now = performance.now();
      // vibration scales in from zero, so a needle resting on its stop stays put
      const rest = Math.min(1, frac / 0.02);
      frac = LK.spring(g.key, frac, g.dt || 1 / 60) + rest * LK.jitter(g.key, 0.0008 + 0.0025 * shake, now);
      frac = Math.max(-0.01, Math.min(1.02, frac));
    }
    const shownFrac = Math.max(0, Math.min(1, frac));
    g.val.setAttribute("stroke-dashoffset", ARC_LEN * (1 - shownFrac));
    // a zero-length dash still draws its round cap: hide the arc below a hair, with hysteresis
    const arcOn = g.arcOn ? shownFrac > 0.002 : shownFrac > 0.006;
    if (arcOn !== g.arcOn) { g.arcOn = arcOn; g.val.style.visibility = arcOn ? "" : "hidden"; }
    g.needle.setAttribute("transform", `translate(${GA.cx} ${GA.cy}) rotate(${(GA.start + GA.span * frac).toFixed(2)})`);
    if (text !== g.last) { g.last = text; }
    if (LK) LK.setNum(g.num, text); else g.num.textContent = text;
    fitGauge(g, text);
    if (g.unit.textContent !== unit) g.unit.textContent = unit;
    if (peakFrac != null && peakFrac > 0.01) {
      const a = (GA.start + GA.span * Math.min(1, peakFrac)) * Math.PI / 180;
      const c = Math.cos(a), s = Math.sin(a);
      g.peak.setAttribute("x1", GA.cx + (GA.r - 9) * c); g.peak.setAttribute("y1", GA.cy + (GA.r - 9) * s);
      g.peak.setAttribute("x2", GA.cx + (GA.r + 9) * c); g.peak.setAttribute("y2", GA.cy + (GA.r + 9) * s);
      g.peak.setAttribute("opacity", 0.9);
    } else g.peak.setAttribute("opacity", 0);
  }
  const ROCKET = (color) => `<svg viewBox="-16 -60 32 120"><g class="rk">
    <path d="M0 -58 C 9 -44 10 -30 10 -14 L10 40 L-10 40 L-10 -14 C -10 -30 -9 -44 0 -58 Z" fill="${color}" opacity=".95"/>
    <path d="M10 22 L16 46 L10 40 Z M-10 22 L-16 46 L-10 40 Z" fill="${color}"/>
    <path class="flame" d="M-6 41 Q0 70 6 41 Z" fill="#ffd27a" opacity="0"/></g></svg>`;
  // The altitude gauge as a three-pointer altimeter: long hand 1,000 per turn, short hand
  // 10,000, thin needle 100,000 (one numeral = 100 / 1,000 / 10,000). alt = null: normal gauge.
  function gaugeAltimeter(g, alt, v) {
    const on = alt != null;
    if (g.el.classList.contains("altim") !== on) g.el.classList.toggle("altim", on);
    if (!on) return;
    const unit = UNITS === "metric" ? "M" : "FEET";
    if (g.altimUnit !== unit) {
      g.altimUnit = unit;
      const c = GA.cx, r = 80;
      g.altim.innerHTML = altFace(c, GA.cy, r, `100 ${unit}`, null)
        + `<rect class="al-win" x="${c - 30}" y="${GA.cy + 16}" width="60" height="19" rx="2"/>`
        + `<g class="al-h al-h3" transform="translate(${c} ${GA.cy})">${altHand("thin", r, "#e8e8e8")}</g>`
        + `<g class="al-h al-h2" transform="translate(${c} ${GA.cy})">${altHand("short", r, "#f2f2f2")}</g>`
        + `<g class="al-h al-h1" transform="translate(${c} ${GA.cy})">${altHand("long", r, COLORS[v])}</g>`
        + `<circle class="al-hub" cx="${c}" cy="${GA.cy}" r="5"/>`;
      g.altimHands = [".al-h1", ".al-h2", ".al-h3"].map((q) => g.altim.querySelector(q));
      g.altimLast = "";
    }
    const a = altUnits(alt);
    const deg = [a % 1000 / 1000, a % 10000 / 10000, a % 100000 / 100000].map((f) => (f * 360).toFixed(2));
    const k = deg.join();
    if (k === g.altimLast) return;
    g.altimLast = k;
    g.altimHands.forEach((h, i) => h.setAttribute("transform", `translate(${GA.cx} ${GA.cy}) rotate(${deg[i]})`));
  }
  const orbit = {};
  for (const v of STAGES) {
    const root = $("orbit-" + v);
    root.innerHTML = `<div class="os-title" style="color:${COLORS[v]}"><span>${TITLES[v]}</span>
      <span class="phase"></span><span class="lost">SIGNAL LOST</span></div>
      <div class="os-body"><div class="os-gauges"></div><div class="os-extra num"></div></div>`;
    const box = root.querySelector(".os-gauges");
    const speed = makeGauge("SPEED", COLORS[v]), alt = makeGauge("ALTITUDE", COLORS[v]);
    const icon = document.createElement("div");
    icon.className = "os-icon";
    icon.innerHTML = ROCKET(COLORS[v]);
    box.append(speed.el, alt.el, icon);
    orbit[v] = { root, speed, alt, icon: icon.querySelector("svg"), flame: icon.querySelector(".flame"),
                 phase: root.querySelector(".phase"), extra: root.querySelector(".os-extra") };
  }
  // What a stage's gauges and stat line can show (director "data"; Stream panel → DATA).
  // get: value; fmt: [text, unit]; max: full scale; peak: the flight's maximum so far.
  const G0 = 9.80665;
  const QTY = {
    speed: { label: "SPEED", get: (st) => st.speed, fmt: (x) => U.speed(x),
             max: (st, gm) => Math.max(gm.speed, (st.max_speed || 0) * 1.1), peak: (st) => st.max_speed,
             line: (x) => U.speed(x).join(" ") },
    altitude: { label: "ALTITUDE", get: (st) => st.alt_agl, fmt: (x) => U.alt(Math.max(0, x)),
                max: (st, gm) => Math.max(gm.alt, (st.max_alt_agl || 0) * 1.1), peak: (st) => st.max_alt_agl,
                line: (x) => "ALT " + U.alt(Math.max(0, x)).join(" ") },
    vspeed: { label: "VERTICAL", get: (st) => st.vvel, fmt: (x) => U.vspeed(x), max: (st, gm) => gm.speed, abs: true,
              line: (x) => "V/S " + U.vspeed(x).join(" ") },
    accel: { label: "ACCEL", get: (st) => st.accel, fmt: (x) => [fx(x / G0, 1), "G"], max: () => 15 * G0, abs: true,
             line: (x) => `${fx(x / G0, 1)} G` },
    mach: { label: "MACH", get: (st) => st.mach, fmt: (x) => [fx(x, 2), ""], max: (st) => Math.max(3, (st.max_mach || 0) * 1.1),
            peak: (st) => st.max_mach, line: (x) => `MACH ${fx(x, 2)}` },
    q: { label: "DYN. PRESSURE", get: (st) => st.q_pa, fmt: (x) => [fx(x / 1000, 1), "KPA"], max: () => 120000,
         line: (x) => `Q ${fx(x / 1000, 1)} KPA` },
    range: { label: "RANGE", get: (st) => st.range_m, fmt: (x) => U.dist(x), max: () => 40000,
             line: (x) => "RANGE " + U.dist(x).join(" ") },
    downrange: { label: "DOWNRANGE", get: (st) => st.downrange_m, fmt: (x) => U.dist(x), max: () => 20000,
                 line: (x) => "DOWNRANGE " + U.dist(x).join(" ") },
    apogee: { label: "APOGEE", get: (st) => st.max_alt_agl, fmt: (x) => U.alt(Math.max(0, x)),
              max: (st, gm) => Math.max(gm.alt, (st.max_alt_agl || 0) * 1.1),
              line: (x) => "APOGEE " + U.alt(Math.max(0, x)).join(" ") },
  };
  const DATA_DEFAULT = { gauges: ["speed", "altitude"], extra: ["mach", "vspeed", "accel"], icon: true };
  const dataCfg = () => (S && S.director && S.director.data) || D.data || DATA_DEFAULT;

  function drawOrbitStage(v, dt) {
    const o = orbit[v], st = veh(v);
    const lost = isLost(st);
    o.root.classList.toggle("lost-on", lost && !!st);
    o.root.style.visibility = st ? "visible" : "hidden";
    if (!st) return;
    const gm = (S.site && S.site.gauge_max && S.site.gauge_max[v]) || { alt: 30000, speed: 1000 };
    const data = dataCfg();
    const shake = st.phase === "boost" || (st.accel || 0) > 15 ? 1 : 0;
    [o.speed, o.alt].forEach((g, i) => {
      const name = (data.gauges || [])[i] || "none", q = QTY[name];
      g.el.style.display = q ? "" : "none";
      if (!q) return;
      if (g.label.textContent !== q.label) g.label.textContent = q.label;
      g.dt = dt;
      const raw = q.get(st);
      const x = ease(`${v}.${name}.${i}`, raw, dt);
      if (x == null) return;
      const max = q.max(st, gm), mag = q.abs ? Math.abs(x) : x;
      const [t, u] = q.fmt(rd(`${v}.${name}.${i}`, x, 0, o.root));
      setGauge(g, mag / max, t, u, q.peak ? (q.peak(st) || 0) / max : null, shake);
      gaugeAltimeter(g, name === "altitude" && LK && LK.LOOK.alt_gauge === "altimeter" ? x : null, v);
    });
    const ph = PHASES[st.phase] || (st.phase || "").toUpperCase();
    if (o.phase.textContent !== ph) o.phase.textContent = ph;
    const att = st.attitude;
    const pitch = att && att.pitch_deg != null ? att.pitch_deg : 90;
    const lean = ease(v + ".lean", 90 - pitch, dt, 5) || 0;
    // Shrink as it tips over, so a horizontal rocket stays inside its 64 px column.
    const fitK = 1 - 0.55 * Math.abs(Math.sin(lean * Math.PI / 180));
    o.icon.style.transform = `rotate(${(v === "booster" ? -1 : 1) * lean}deg) scale(${fitK.toFixed(3)})`;
    o.flame.setAttribute("opacity", st.phase === "boost" || (st.accel || 0) > 15 ? 0.95 : 0);
    o.icon.parentElement.style.display = data.icon === false ? "none" : "";
    const extra = (data.extra || []).map((name) => {
      const q = QTY[name], x = q ? rd(`${v}.x.${name}`, q.get(st), 200, o.root) : null;
      return x != null ? q.line(x) : "";
    }).filter(Boolean).join("   /   ");
    if (o.extra.textContent !== extra) o.extra.textContent = extra;
  }

  // Curved timeline: now at the top of the arc, past to the left, future to the right.
  // Time is compressed logarithmically so the busy first seconds stay readable. Nodes
  // closer than a few pixels form a cluster labelled with its most important event
  // ("LIFTOFF +3"); labels are placed most important first, in four rows (with leader
  // lines for the outer rows), never overlapping and never leaving the frame.
  const TL_LIVE = $("orbit-timeline");
  let TL = TL_LIVE;  // renderTimeline draws here (an offscreen copy, see drawTimeline)
  // Same class and place as the real one (labels are measured), but hidden.
  const TL_OFF = TL_LIVE.cloneNode(false);
  TL_OFF.removeAttribute("id");
  TL_OFF.classList.remove("el-timeline");
  TL_OFF.setAttribute("aria-hidden", "true");
  TL_OFF.style.cssText = "position:absolute; left:0; top:0; visibility:hidden; pointer-events:none";
  TL_LIVE.parentNode.appendChild(TL_OFF);
  let tlHtml = "";
  const TL_W = 720;
  const TLG = { cx: TL_W / 2, cy: 1700, r: 1700, half: 0.205 }; // gentle arc; half-angle (rad)
  const TL_TOP = 62; // y of "now" (the top of the arc) inside the svg
  const EVENT_NAMES = { liftoff: "Liftoff", mach1: "Mach 1", max_q: "Max-Q", burnout: "Burnout",
    separation: "Stage sep", ignition: "Stage 2 ignition", burnout2: "Stage 2 burnout", apogee: "Apogee",
    main: "Main chute", landing: "Landing" };
  const EVENT_PRIO = { liftoff: 9, apogee: 8, separation: 7, landing: 6, main: 6, ignition: 5,
    drogue: 4, burnout2: 3, burnout: 3, max_q: 2, mach1: 2 };
  const TL_ROWS = [-18, 36, -44, 62]; // label baselines relative to the node
  // Position of an event ``dt`` seconds from now. With the plan shown, now is the top of the arc
  // (past left, future right); events-only (``past``), now is the right end and the whole arc
  // is the flight so far: events appear there as they happen and slide left.
  function tlPos(dt, span, past = false) {
    const k = 8;
    const f = Math.sign(dt) * Math.log1p(Math.abs(dt) / k) / Math.log1p(span / k);
    const g = past ? 2 * Math.max(-1, Math.min(0, f)) + 1 : Math.max(-1, Math.min(1, f));
    const a = g * TLG.half;
    return [TLG.cx + TLG.r * Math.sin(a), TLG.cy - TLG.r * Math.cos(a) + 0, past ? f >= -1 && dt <= 0.5 : Math.abs(f) <= 1];
  }
  function tlClusters(nodes, gap) {
    const out = [];
    for (const n of nodes) {
      const c = out[out.length - 1];
      if (c && n.x - c.items[c.items.length - 1].x < gap) c.items.push(n);
      else out.push({ items: [n] });
    }
    for (const c of out) {
      c.lead = c.items.reduce((a, b) => {
        const pa = EVENT_PRIO[a.ev] || 1, pb = EVENT_PRIO[b.ev] || 1;
        if (pa !== pb) return pb > pa ? b : a;
        if (a.done !== b.done) return b.done ? b : a;
        return b.t > a.t ? b : a;
      });
      c.prio = (EVENT_PRIO[c.lead.ev] || 1) + (c.lead.done ? 0.5 : 0);
    }
    return out;
  }
  let tlLast = 0;
  function drawTimeline(now) {
    if (now - tlLast < 100) return; // 10 Hz is plenty
    tlLast = now;
    const m = mission();
    // Drawn offscreen and copied only when it changed: no needless rebuilds (flicker).
    const font = LK ? LK.fontOf("timeline") : "";
    if (font !== tlFont) { tlFont = font; tlTextH = 0; }
    TL = TL_OFF;
    renderTimeline(m, m ? tPlus(m) ?? 0 : 0, (S.site && S.site.timeline_s) || 120);
    TL = TL_LIVE;
    const h = TL_OFF.innerHTML;
    if (h !== tlHtml) { tlHtml = h; TL_LIVE.replaceChildren(...TL_OFF.childNodes); }
  }
  // Height of a timeline label in the current font (reset when the font changes).
  let tlTextH = 0, tlFont = null;
  if (document.fonts) document.fonts.addEventListener("loadingdone", () => { tlTextH = 0; tlHtml = ""; });
  // Does a label box (with 3 px to spare) cross the arc between x0 and x1?
  function tlCrossesArc(box, x0, x1, yTop) {
    const a = Math.max(box[0], x0), b = Math.min(box[2], x1);
    if (a > b) return false;
    const y = (x) => TLG.cy - Math.sqrt(Math.max(0, TLG.r * TLG.r - (x - TLG.cx) ** 2)) - yTop;
    const xs = [a, b, Math.max(a, Math.min(b, TLG.cx))];
    const lo = Math.min(...xs.map(y)), hi = Math.max(...xs.map(y));
    return hi > box[1] - 3 && lo < box[3] + 3;
  }
  function renderTimeline(m, t, span) {
    TL.textContent = "";
    if (!m) return;
    const yTop = TLG.cy - TLG.r - TL_TOP;
    // plan: hidden (events as they happen), expected (planned times, hollow), windows (bands)
    const mode = (LK && LK.LOOK.plan) || "hidden", past = mode === "hidden";
    const pos = (dt) => tlPos(dt, span, past);
    const arcD = (a, b) => `M ${a[0]} ${a[1] - yTop} A ${TLG.r} ${TLG.r} 0 0 1 ${b[0]} ${b[1] - yTop}`;
    // Arc (the past solid).
    const p0 = pos(-span), p1 = past ? pos(0) : pos(span), pNow = pos(0);
    svg("path", { class: "arc", d: arcD(p0, p1) }, TL);
    svg("path", { class: "arc-done", d: arcD(p0, pNow) }, TL);
    const done = new Set((m.events || []).map((e) => e.vehicle + ":" + e.event));
    const items = [];
    const name = (e) => e.label && e.label !== e.event ? e.label : (EVENT_NAMES[e.event] || e.event);
    for (const e of m.events || []) items.push({ t: e.t_plus, ev: e.event, label: name(e), v: e.vehicle, done: true });
    for (const p of past ? [] : m.plan || []) {
      const vs = p.vehicle ? [p.vehicle] : STAGES;
      for (const v of vs) {
        if (done.has(v + ":" + p.event)) continue;
        items.push({ t: p.t, ev: p.event, label: name(p), v, done: false });
        // The window it should happen in: a band along the arc (until it has happened).
        if (mode === "windows" && p.t_min != null && p.t_max != null && p.t_max - t > -span) {
          const a = pos(Math.max(-span, p.t_min - t)), b = pos(Math.min(span, p.t_max - t));
          if (b[0] - a[0] > 0.5) {
            svg("path", { class: "win", d: arcD(a, b), stroke: p.vehicle ? COLORS[p.vehicle] || "#fff" : "#fff" }, TL);
          }
        }
      }
    }
    // Merge the same event of both stages within 1.5 s (liftoff, separation) into one node.
    items.sort((a, b) => a.t - b.t);
    const merged = [];
    for (const it of items) {
      const prev = merged[merged.length - 1];
      if (prev && prev.ev === it.ev && Math.abs(prev.t - it.t) < 1.5) { prev.v = "both"; continue; }
      merged.push({ ...it });
    }
    const nodes = [];
    for (const it of merged) {
      if (it.t == null) continue;
      const [x, y, inside] = pos(it.t - t);
      if (inside) nodes.push({ ...it, x, y: y - yTop });
    }
    nodes.sort((a, b) => a.x - b.x);
    const clusters = tlClusters(nodes, 12);
    for (const n of nodes) {
      const col = n.v === "both" ? "#ffffff" : COLORS[n.v] || "#fff";
      svg("circle", { cx: n.x, cy: n.y, r: n.done ? 7 : 6, class: "ev " + (n.done ? "done" : "todo"),
                      stroke: col, fill: n.done ? col : undefined }, TL);
    }
    svg("circle", { class: "now", cx: pNow[0], cy: pNow[1] - yTop, r: 5, fill: "#fff" }, TL);
    const placed = [];
    clusters.sort((a, b) => b.prio - a.prio);
    // The same event of each stage apart (both apogees...): say whose it is.
    const count = {};
    for (const c of clusters) count[c.lead.label] = (count[c.lead.label] || 0) + 1;
    for (const c of clusters) {
      const n = c.lead;
      const tx = svg("text", { class: n.done ? "done" : "todo" }, TL);
      tx.textContent = n.label.toUpperCase();
      if (count[n.label] > 1 && STAGES.includes(n.v)) {
        const who = svg("tspan", { class: "more", dx: 5 }, tx);
        who.textContent = n.v === "sustainer" ? "SUS" : "BST";
      }
      if (c.items.length > 1) {
        const more = svg("tspan", { class: "more", dx: 5 }, tx);
        more.textContent = "+" + (c.items.length - 1);
      }
      const w = tx.getComputedTextLength() + 8;
      const th = tlTextH || (tlTextH = tx.getBBox().height || 18);
      const cx = Math.max(w / 2 + 2, Math.min(TL_W - w / 2 - 2, n.x));
      let ok = false;
      for (let r = 0; r < TL_ROWS.length && !ok; r++) {
        const by = n.y + TL_ROWS[r];
        const box = [cx - w / 2, by - th * 0.8, cx + w / 2, by + th * 0.2];
        // 6 px between labels side by side, 4 px between rows
        if (placed.some((b) => !(box[2] + 6 < b[0] || box[0] > b[2] + 6 || box[3] + 4 < b[1] || box[1] > b[3] + 4))) continue;
        if (tlCrossesArc(box, p0[0], p1[0], yTop)) continue; // never written across the line
        placed.push(box);
        tx.setAttribute("x", cx);
        tx.setAttribute("y", by);
        // Leader line for labels on the far rows: straight down (or up) to the node; one nudged
        // in from the edge keeps its line inside the label, never a diagonal across the arc.
        const lx = Math.max(box[0] + 6, Math.min(box[2] - 6, n.x));
        if (r >= 2 && Math.abs(lx - n.x) < 1) {
          const y0 = TL_ROWS[r] < 0 ? by + 5 : by - 17;
          svg("line", { class: "lead", x1: n.x, y1: n.y + (TL_ROWS[r] < 0 ? -8 : 8), x2: n.x, y2: y0 }, TL);
        }
        ok = true;
      }
      if (!ok) tx.remove();
    }
  }

  // Altitude ladder: a vertical scale of famous altitudes (from the milestones service),
  // with each stage's marker climbing past them and a dashed line at its peak.
  const LAD = $("ladder");
  const LAD_H = 400, LAD_TOP = 20, LAD_CARD = ".cardon-ladder";
  const ladderPeak = { sustainer: 0, booster: 0 };
  let ladLast = 0;
  // The ladder is redrawn as markup and only touched when that markup changes: rebuilding it
  // every tick made its labels flicker (most visibly through a glass card on top of it).
  let ladHtml = "";
  function ladderRoom() {
    // Keep the ladder clear of the booster card below it (a large font or gauge makes the card taller).
    const card = orbit.booster && orbit.booster.root;
    const lr = LAD.getBoundingClientRect();
    if (!card || !lr.height || card.style.visibility === "hidden") return LAD_H;
    const cr = card.getBoundingClientRect();
    if (!cr.height || cr.left > lr.right || cr.right < lr.left) return LAD_H;
    const perPx = 440 / lr.height;
    const room = (cr.top - lr.top) * perPx - LAD_TOP - 24;
    return Math.max(80, Math.min(LAD_H, room));
  }
  function drawLadder(now) {
    if (now - ladLast < 100) return;
    ladLast = now;
    const all = ((S.site && S.site.milestones) || []).filter((ms) => ms.kind === "alt");
    if (!all.length) { if (ladHtml) { LAD.textContent = ""; ladHtml = ""; } return; }
    const gm = (S.site && S.site.gauge_max && S.site.gauge_max.sustainer) || {};
    let top = Math.max(gm.alt || 0, ...STAGES.map((v) => ladderPeak[v] * 1.15), 1000);
    const shown = all.filter((ms) => ms.value <= top * 1.02);
    if (shown.length) top = Math.max(top, shown[shown.length - 1].value * 1.05);
    const ladH = Math.round(ladderRoom());
    // On a card the readout must stay inside it: everything moves left.
    const LAD_X = stage.matches(LAD_CARD) ? 168 : 240;
    // sqrt scale: low milestones (buildings, Whitney) don't all pile up at the bottom
    const Y = (h) => +(LAD_TOP + ladH * (1 - Math.sqrt(Math.max(0, h) / top))).toFixed(1);
    let h = `<line class="rail" x1="${LAD_X}" y1="${Y(0)}" x2="${LAD_X}" y2="${Y(top)}"/>`;
    const passed = new Set((S.milestones || []).map((p) => p.value));
    let lastY = 1e9;
    for (const ms of shown.slice().sort((a, b) => a.value - b.value)) {
      const y = Y(ms.value), ok = passed.has(ms.value);
      h += `<line class="tick${ok ? " passed" : ""}" x1="${LAD_X - 8}" y1="${y}" x2="${LAD_X + 8}" y2="${y}"/>`;
      if (lastY - y < 17) continue; // too close to the label below: tick only
      lastY = y;
      h += `<text x="${LAD_X - 14}" y="${y + 4}" class="${ok ? "passed" : ""}">${esc((ms.short || ms.label).toUpperCase())}</text>`;
    }
    for (const v of STAGES) {
      const st = veh(v);
      const alt = st && st.alt_agl != null ? Math.max(0, st.alt_agl) : null;
      if (alt == null) continue;
      ladderPeak[v] = Math.max(ladderPeak[v], alt);
      const y = Y(alt), dx = v === "sustainer" ? 0 : 18;
      if (v === "sustainer" && alt > 1) {
        h += `<line class="fill" x1="${LAD_X}" y1="${Y(0)}" x2="${LAD_X}" y2="${y}" stroke="${COLORS[v]}"/>`;
      }
      if (ladderPeak[v] - alt > 30) {
        const py = Y(ladderPeak[v]);
        h += `<line class="peak" x1="${LAD_X + 4 + dx}" y1="${py}" x2="${LAD_X + 22 + dx}" y2="${py}"/>`;
      }
      h += `<path d="M ${LAD_X + 6 + dx} ${y} l 14 -8 v 16 z" fill="${COLORS[v]}"/>`;
      if (v === "sustainer") {
        const [a, u] = U.alt(rd("lad.alt", alt, 100));
        h += `<text x="${LAD_X + 40}" y="${y + 5}" class="val" fill="${COLORS[v]}">${a} ${u}</text>`;
      }
    }
    if (h !== ladHtml) { LAD.innerHTML = h; ladHtml = h; }
  }

  // Side altimeter (Look → side = altimeter, in place of the ladder): one dial for both stages.
  // Each stage has a long hand (10,000 per turn: the numerals are thousands) and a triangle on
  // the rim (100,000 per turn), in its colour, and a counter window with its altitude.
  const ALTI = $("altimeter");
  let altiUnit = "";
  const alti = {};
  function drawAltimeter(dt) {
    if (!ALTI) return;
    const unit = UNITS === "metric" ? "M" : "FEET";
    if (unit !== altiUnit) {
      altiUnit = unit;
      const c = 100, r = 88;
      let h = `<div class="al-in"><svg viewBox="0 0 200 200">${altFace(c, c, r, `1000 ${unit}`, UNITS === "metric" ? "1013" : "29.92")}`;
      STAGES.forEach((v, i) => {
        h += `<rect class="al-win" x="68" y="${109 + i * 20}" width="64" height="18" rx="2" style="stroke:${COLORS[v]}"/>`;
      });
      for (const v of STAGES.slice().reverse()) {
        h += `<g class="al-h" data-v="${v}" data-k="rim" transform="translate(${c} ${c})"><path d="M 0 ${-r * 0.97} l -5.5 -9 h 11 z" fill="${COLORS[v]}" stroke="#000" stroke-width=".6"/></g>
          <g class="al-h" data-v="${v}" data-k="hand" transform="translate(${c} ${c})">${altHand("long", r, COLORS[v])}</g>`;
      }
      h += `<circle class="al-hub" cx="${c}" cy="${c}" r="6"/></svg>`
        + STAGES.map((v, i) => `<div class="al-count num" data-v="${v}" style="top:${(109 + i * 20) / 2}%;color:${COLORS[v]}"></div>`).join("") + "</div>";
      ALTI.innerHTML = h;
      for (const v of STAGES) {
        alti[v] = { hand: ALTI.querySelector(`[data-v="${v}"][data-k="hand"]`), rim: ALTI.querySelector(`[data-v="${v}"][data-k="rim"]`),
                    count: ALTI.querySelector(`.al-count[data-v="${v}"]`), last: "" };
      }
    }
    for (const v of STAGES) {
      const st = veh(v), o = alti[v];
      const m = st && st.alt_agl != null ? ease("alti." + v, st.alt_agl, dt) : null;
      const a = m == null ? 0 : altUnits(m);
      const k = `${(a % 10000 / 10000 * 360).toFixed(2)}|${(a % 100000 / 100000 * 360).toFixed(2)}`;
      if (k !== o.last) {
        o.last = k;
        const [h1, h2] = k.split("|");
        o.hand.setAttribute("transform", `translate(100 100) rotate(${h1})`);
        o.rim.setAttribute("transform", `translate(100 100) rotate(${h2})`);
      }
      const shown = m == null ? null : rd("alti.n." + v, a, 100, ALTI);
      const text = shown == null ? "—" : fmtInt(shown);
      if (LK) LK.setNum(o.count, text); else setTxt(o.count, text);
    }
  }

  // Stage colours from the config (ui_settings.sustainer_color / booster_color).
  function applyColors(colors) {
    for (const v of STAGES) {
      const c = colors && colors[v];
      if (!c || !/^#[0-9a-fA-F]{3,8}$|^rgba?\([\d\s.,%]+\)$/.test(c) || c === COLORS[v]) continue;
      COLORS[v] = c;
      document.documentElement.style.setProperty(v === "sustainer" ? "--sus" : "--boo", c);
      altiUnit = ""; // altimeters are rebuilt in the new colours
      orbit[v].speed.altimUnit = orbit[v].alt.altimUnit = null;
      const o = orbit[v];
      o.root.querySelector(".os-title").style.color = c;
      o.speed.val.setAttribute("stroke", c);
      o.alt.val.setAttribute("stroke", c);
      o.icon.querySelectorAll("path:not(.flame)").forEach((n) => n.setAttribute("fill", c));
      if (hud[v]) hud[v].root.querySelector("h3").style.color = c;
    }
  }

  // --------------------------------------------------------------- HUD
  const hud = {};
  const spark = { sustainer: [], booster: [] };
  for (const v of STAGES) {
    const root = $("hud-" + v);
    const rows = [["ALT", "alt"], ["SPD", "speed"], ["V/S", "vs"], ["ACC", "acc"], ["MACH", "mach"], ["Q", "q"], ["RNG", "rng"]];
    root.innerHTML = `<h3 style="color:${COLORS[v]}"><span>${TITLES[v]}</span><span class="phase"></span></h3>
      <div class="lost">◆ SIGNAL LOST</div>` + rows.map(([k, id]) =>
      `<div class="hud-row"><span class="k">${k}</span><span><span class="v num" data-k="${id}">—</span><span class="u" data-u="${id}"></span></span></div>`).join("")
      + `<canvas class="hud-spark" width="330" height="70"></canvas>`;
    hud[v] = { root, phase: root.querySelector(".phase"), spark: root.querySelector("canvas"),
               v: Object.fromEntries(rows.map(([, id]) => [id, root.querySelector(`[data-k="${id}"]`)])),
               u: Object.fromEntries(rows.map(([, id]) => [id, root.querySelector(`[data-u="${id}"]`)])) };
  }
  const setTxt = (el, t) => { if (el.textContent !== t) el.textContent = t; };
  function drawHudStage(v, dt) {
    const h = hud[v], st = veh(v);
    h.root.style.visibility = st ? "visible" : "hidden";
    if (!st) return;
    h.root.classList.toggle("lost-on", isLost(st));
    const set = (id, pair) => {
      if (LK) LK.setNum(h.v[id], pair ? pair[0] : "—"); else setTxt(h.v[id], pair ? pair[0] : "—");
      setTxt(h.u[id], pair ? pair[1] : "");
    };
    const alt = rd("h" + v + ".alt", ease("h" + v + ".alt", st.alt_agl, dt));
    const spd = rd("h" + v + ".spd", ease("h" + v + ".spd", st.speed, dt));
    const r = (k, x) => rd("h" + v + "." + k, x, 200);
    const vs = r("vs", st.vvel), acc = r("acc", st.accel), mach = r("mach", st.mach);
    const q = r("q", st.q_pa), rng = r("rng", st.range_m);
    set("alt", alt != null ? U.alt(alt) : null);
    set("speed", spd != null ? U.speed(spd) : null);
    set("vs", vs != null ? U.vspeed(vs) : null);
    set("acc", acc != null ? [fx(acc / 9.80665, 1), "G"] : null);
    set("mach", mach != null ? [fx(mach, 2), ""] : null);
    set("q", q != null ? [fx(q / 1000, 1), "KPA"] : null);
    set("rng", rng != null ? U.dist(rng) : null);
    setTxt(h.phase, PHASES[st.phase] || "");
  }
  function drawSparks() {
    for (const v of STAGES) {
      const c = hud[v].spark, ctx = c.getContext("2d"), pts = spark[v];
      ctx.clearRect(0, 0, c.width, c.height);
      if (pts.length < 2) continue;
      const t1 = pts[pts.length - 1][0], t0 = t1 - 180;
      const max = Math.max(10, ...pts.map((p) => p[1]));
      ctx.strokeStyle = COLORS[v]; ctx.lineWidth = 2.5; ctx.beginPath();
      pts.forEach(([t, a], i) => {
        const x = (t - t0) / 180 * c.width, y = c.height - 4 - a / max * (c.height - 10);
        i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
      });
      ctx.stroke();
      ctx.fillStyle = "rgba(111,247,255,.7)"; ctx.font = "12px monospace";
      ctx.fillText("ALT · 3 MIN", 4, 12);
    }
  }
  // Mini-map: offline tiles from the ground station, both tracks, pad.
  const tiles = {};
  const tracks = { sustainer: [], booster: [] };
  function lonlatToWorld(lon, lat, z) {
    const s = 256 * 2 ** z, la = Math.max(-85, Math.min(85, lat)) * Math.PI / 180;
    return [(lon + 180) / 360 * s, (1 - Math.log(Math.tan(la) + 1 / Math.cos(la)) / Math.PI) / 2 * s];
  }
  function drawMap() {
    const c = $("hud-map"), ctx = c.getContext("2d");
    const site = S.site || {}, pad = site.pad;
    ctx.fillStyle = "#081018"; ctx.fillRect(0, 0, c.width, c.height);
    if (!pad) return;
    const pts = [[pad.lon, pad.lat]];
    for (const v of STAGES) { const st = veh(v); if (st && st.lat != null) pts.push([st.lon, st.lat]); }
    // Zoom so everything fits with margin.
    let z = 15;
    const map = site.map;
    for (; z > 5; z--) {
      const w = pts.map((p) => lonlatToWorld(p[0], p[1], z));
      const xs = w.map((p) => p[0]), ys = w.map((p) => p[1]);
      if (Math.max(...xs) - Math.min(...xs) < c.width * 0.7 && Math.max(...ys) - Math.min(...ys) < c.height * 0.7) break;
    }
    const tz = map ? Math.min(z, map.maxzoom) : z;
    const scale = 2 ** (z - tz);
    const w = pts.map((p) => lonlatToWorld(p[0], p[1], z));
    const cx = (Math.min(...w.map((p) => p[0])) + Math.max(...w.map((p) => p[0]))) / 2;
    const cy = (Math.min(...w.map((p) => p[1])) + Math.max(...w.map((p) => p[1]))) / 2;
    const ox = cx - c.width / 2, oy = cy - c.height / 2;
    if (map) {
      const ts = 256 * scale;
      for (let tx = Math.floor(ox / ts); tx <= Math.floor((ox + c.width) / ts); tx++) {
        for (let ty = Math.floor(oy / ts); ty <= Math.floor((oy + c.height) / ts); ty++) {
          const key = `${tz}/${tx}/${ty}`;
          let img = tiles[key];
          if (!img) { img = tiles[key] = new Image(); img.src = `/tiles/${key}`; }
          if (img.complete && img.naturalWidth) ctx.drawImage(img, tx * ts - ox, ty * ts - oy, ts, ts);
        }
      }
      ctx.fillStyle = "rgba(0,10,20,.35)"; ctx.fillRect(0, 0, c.width, c.height);
    }
    const P = (lon, lat) => { const [x, y] = lonlatToWorld(lon, lat, z); return [x - ox, y - oy]; };
    const [px, py] = P(pad.lon, pad.lat);
    ctx.strokeStyle = "#fff"; ctx.lineWidth = 2; ctx.strokeRect(px - 6, py - 6, 12, 12);
    for (const v of STAGES) {
      const tr = tracks[v];
      if (tr.length > 1) {
        ctx.strokeStyle = COLORS[v]; ctx.lineWidth = 3; ctx.beginPath();
        tr.forEach(([lon, lat], i) => { const [x, y] = P(lon, lat); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
        ctx.stroke();
      }
      const st = veh(v);
      if (st && st.lat != null) {
        const [x, y] = P(st.lon, st.lat);
        ctx.fillStyle = COLORS[v]; ctx.beginPath(); ctx.arc(x, y, 7, 0, 7); ctx.fill();
        ctx.strokeStyle = "#000"; ctx.lineWidth = 2; ctx.stroke();
      }
      if (st && st.landing_est) {
        const [x, y] = P(st.landing_est.lon, st.landing_est.lat);
        ctx.strokeStyle = COLORS[v]; ctx.setLineDash([5, 4]); ctx.beginPath(); ctx.arc(x, y, 10, 0, 7); ctx.stroke();
        ctx.setLineDash([]);
      }
    }
  }
  // Artificial horizon for the stage on the program camera.
  function drawHorizon(dt) {
    const c = $("hud-horizon"), ctx = c.getContext("2d");
    const cams = (D.cameras || []);
    const prog = cams.find((x) => x.name === D.program);
    const v = (prog && STAGES.includes(prog.vehicle)) ? prog.vehicle : "sustainer";
    const att = (veh(v) || {}).attitude;
    const R = c.width / 2;
    ctx.clearRect(0, 0, c.width, c.height);
    ctx.save(); ctx.translate(R, R);
    ctx.beginPath(); ctx.arc(0, 0, R - 4, 0, 7); ctx.clip();
    ctx.fillStyle = "rgba(0,0,0,.35)"; ctx.fillRect(-R, -R, 2 * R, 2 * R);
    if (att && att.pitch_deg != null) {
      const pitch = ease("hz.p", att.pitch_deg, dt, 6), roll = att.tilt_only ? 0 : ease("hz.r", att.roll_deg || 0, dt, 6);
      ctx.rotate(-roll * Math.PI / 180);
      const pxDeg = R / 45;
      ctx.translate(0, pitch * pxDeg);
      ctx.strokeStyle = "#6ff7ff"; ctx.fillStyle = "#6ff7ff"; ctx.lineWidth = 2; ctx.font = "14px monospace";
      ctx.beginPath(); ctx.moveTo(-R * 2, 0); ctx.lineTo(R * 2, 0); ctx.stroke();
      for (let p = -90; p <= 90; p += 10) {
        if (!p) continue;
        const y = -p * pxDeg, w = p % 30 ? 30 : 60;
        ctx.beginPath(); ctx.moveTo(-w, y); ctx.lineTo(w, y); ctx.stroke();
        if (!(p % 30)) ctx.fillText(String(p), w + 6, y + 5);
      }
    }
    ctx.restore();
    ctx.strokeStyle = "rgba(111,247,255,.7)"; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.arc(R, R, R - 4, 0, 7); ctx.stroke();
    ctx.strokeStyle = "#ffd54f"; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.moveTo(R - 40, R); ctx.lineTo(R - 12, R); ctx.lineTo(R, R + 10); ctx.lineTo(R + 12, R);
    ctx.lineTo(R + 40, R); ctx.stroke();
    ctx.fillStyle = COLORS[v]; ctx.font = "bold 13px monospace"; ctx.textAlign = "center";
    ctx.fillText(TITLES[v] + (att && att.tilt_only ? " · TILT" : ""), R, c.height - 14);
  }
  function drawTicker() {
    const m = mission(), el = $("hud-ticker");
    if (!m) { el.textContent = ""; return; }
    const evs = (m.events || []).slice(-4).map((e) => `<span class="tk" style="border-color:${COLORS[e.vehicle]}">${e.label.toUpperCase()} T+${e.t_plus.toFixed(1)}</span>`);
    const done = new Set((m.events || []).map((e) => e.vehicle + ":" + e.event));
    const t = tPlus(m) ?? -1e9;
    const next = planShown() && (m.plan || []).filter((p) => p.t > t && !done.has((p.vehicle || "sustainer") + ":" + p.event))
      .sort((a, b) => a.t - b.t)[0];
    if (next) evs.push(`<span class="tk next">NEXT ${(next.label || next.event).toUpperCase()} T+${Math.round(next.t)}</span>`);
    const html = evs.join("");
    if (el.innerHTML !== html) el.innerHTML = html;
  }

  // ----------------------------------------------------------- MINIMAL
  function drawMinimal(dt) {
    const rows = STAGES.map((v) => {
      const st = veh(v);
      if (!st) return "";
      const altV = rd("m" + v + ".alt", st.alt_agl, 100), spdV = rd("m" + v + ".spd", st.speed, 100);
      const a = altV != null ? U.alt(altV) : ["—", ""], s = spdV != null ? U.speed(spdV) : ["—", ""];
      return `<div class="${isLost(st) ? "lost-on" : ""}"><span class="tag" style="color:${COLORS[v]}">${TITLES[v]}</span>`
        + `<span class="num">${a[0]}</span><span class="u">${a[1]}</span>`
        + `<span class="num">${s[0]}</span><span class="u">${s[1]}</span></div>`;
    }).join("");
    const el = $("min-stages");
    if (el.innerHTML !== rows) el.innerHTML = rows;
  }

  // ----------------------------------------------- callouts and countdown
  // One plain-English line per event, for viewers new to rocketry (element "explainers").
  const EXPLAIN = {
    liftoff: "The motors light and the stack leaves the launch rail.",
    mach1: "Faster than the speed of sound: the shock waves form now.",
    max_q: "Maximum dynamic pressure: the hardest squeeze the airframe takes from the air.",
    burnout: "The first motor has burned out; the rocket coasts upward on momentum.",
    separation: "The booster drops away so the lighter sustainer can fly on alone.",
    ignition: "The sustainer lights its own motor, high above the desert.",
    burnout2: "The sustainer motor is spent; now a long, silent coast to the top.",
    apogee: "The highest point: the rocket stops climbing and starts to fall.",
    drogue: "A small drogue chute opens to keep the fall stable.",
    main: "The main parachute opens for a gentle landing.",
    landing: "Touchdown. Recovery teams can head out.",
  };
  const seen = new Set();
  let firstState = true;
  const callQ = [];
  let callUntil = 0;
  function queueCallouts() {
    const m = mission();
    if (!m) return;
    if (m.mode === "idle" && !(m.events || []).length) { seen.clear(); ladderPeak.sustainer = ladderPeak.booster = 0; }
    for (const e of m.events || []) {
      const key = e.vehicle + ":" + e.event;
      if (seen.has(key)) continue;
      seen.add(key);
      if (firstState) continue; // don't replay history when the page (re)loads
      if (D.show && D.show.callouts === false) continue; // hidden: don't save them up either
      const st = veh(e.vehicle);
      let sub = `T+${(e.t_plus || 0).toFixed(1)} S`;
      if (e.alt_agl != null) { const [a, u] = U.alt(e.alt_agl); sub += `   ·   ${a} ${u}`; }
      // Merge both stages' simultaneous events (e.g. liftoff) into one callout.
      const dup = callQ.find((c) => c.event === e.event && Math.abs(c.t - (e.t_plus || 0)) < 1.5);
      if (dup) { dup.kicker = "BOTH STAGES"; dup.color = "#ffffff"; continue; }
      callQ.push({ event: e.event, t: e.t_plus || 0, title: (e.label || e.event).toUpperCase(),
                   kicker: TITLES[e.vehicle] || "", sub, color: COLORS[e.vehicle] || "#fff", st,
                   note: EXPLAIN[e.event] || "" });
    }
    // Milestones (from the milestones service): "Higher than Mt. Everest".
    for (const ms of S.milestones || []) {
      const key = "ms:" + ms.kind + ":" + ms.value;
      if (seen.has(key)) continue;
      seen.add(key);
      if (firstState || (D.show && (D.show.milestones === false || D.show.callouts === false))) continue;
      const [a, u] = ms.kind === "speed" ? U.speed(ms.value) : U.alt(ms.value);
      callQ.push({ event: "milestone", t: ms.t_plus ?? (tPlus(m) || 0), title: ms.label.toUpperCase(),
                   kicker: TITLES[ms.vehicle] || "", sub: `${a} ${u}`, color: COLORS[ms.vehicle] || "#fff",
                   note: ms.note || "", milestone: true });
    }
    firstState = false;
  }
  function drawCallout(now) {
    const el = $("callout");
    if (now < callUntil) return;
    // Never fall behind the flight: drop callouts more than 10 s old.
    const t = tPlus(mission());
    while (callQ.length && t != null && t - callQ[0].t > 10) callQ.shift();
    if (!callQ.length) { el.classList.remove("on"); return; }
    const c = callQ.shift();
    $("co-kicker").textContent = c.kicker;
    $("co-title").textContent = c.title;
    $("co-title").classList.toggle("long", c.title.length > 20);
    $("co-sub").textContent = c.sub;
    $("co-note").textContent = c.note || "";
    el.style.setProperty("--accent", c.color);
    el.classList.add("on");
    callUntil = now + (callQ.length ? 2200 : 4200); // quicker when more are waiting
  }
  let cdLast = null;
  function drawCountdown(m) {
    const el = $("countdown");
    const t = tPlus(m);
    if (!m || m.mode !== "countdown" || t == null || t < -10 || t >= 0) {
      el.classList.remove("on", "tick"); cdLast = null; return;
    }
    const n = Math.ceil(-t);
    if (n !== cdLast) {
      cdLast = n;
      el.textContent = String(n);
      el.classList.remove("tick"); void el.offsetWidth; el.classList.add("tick", "on");
    }
  }

  // -------------------------------------------------------------- scenes
  const sceneApi = { state: () => S, veh: (v) => veh(v), get tracks() { return tracks; }, COLORS, TITLES, STAGES,
                     U, lonlatToWorld: (lon, lat, z) => lonlatToWorld(lon, lat, z), get tiles() { return tiles; } };
  let sceneLast = 0;
  function drawScenes(now, dt) {
    if (now - sceneLast < 33) return; // 30 fps is plenty for graphics
    const sdt = Math.min(0.5, (now - sceneLast) / 1000);
    sceneLast = now;
    for (const [name, sc] of Object.entries(scenes)) {
      const on = name === D.program || (name === D.pip && D.layout !== "full");
      if (!on) continue; // only draw what is on air
      try { sc.draw(now, sdt); } catch (e) { console.warn("scene", name, e); }
    }
  }
  // Pages that open mid-flight get the path so far from the server.
  // Altitude and speed over time per stage ([t_wall, alt, speed]), for the altitude traces and
  // aurora: the server's copy covers the flight before this page opened.
  const profile = { sustainer: [], booster: [] };
  fetch("/api/profile").then((r) => r.json()).then((d) => {
    for (const v of STAGES) {
      if (!d[v] || !d[v].length) continue;
      const mine = profile[v], t0 = mine.length ? mine[0][0] : Infinity;
      profile[v] = d[v].filter((p) => p[0] < t0).concat(mine);
    }
  }).catch(() => {});
  fetch("/api/tracks").then((r) => r.json()).then((d) => {
    for (const v of STAGES) if (d[v] && d[v].length > tracks[v].length) tracks[v] = d[v].slice();
  }).catch(() => {});

  // -------------------------------------------------------------- replay
  let replayId = null, replayInfo = null;
  function sting() {
    const st = $("stinger");
    st.classList.remove("go"); void st.offsetWidth; st.classList.add("go");
    setTimeout(() => st.classList.remove("go"), 900);
  }
  function applyReplay(rp) {
    const id = rp ? rp.id : null;
    if (id === replayId) return;
    replayId = id;
    replayInfo = rp || null;
    sting();
    setTimeout(() => {  // swap under the stinger, when the screen is covered
      if (rp) {
        $("replay-img").src = `/replay/${rp.id}.mjpg`;
        $("rp-label").textContent = (rp.label || "").toUpperCase();
        const sp = rp.speed || 1;
        $("rp-speed").textContent = sp === 1 ? "" : (sp < 1 ? `${(1 / sp).toFixed(sp >= 0.5 ? 0 : 1)}× SLOW` : `${sp}× FAST`);
        $("replay").classList.add("on");
        stage.classList.add("replaying");
      } else {
        $("replay").classList.remove("on");
        stage.classList.remove("replaying");
        setTimeout(() => { if (!replayId) $("replay-img").removeAttribute("src"); }, 600);
      }
    }, 300);
  }
  // Go/No-Go poll board (gonogo plugin): live during a poll, then the result for a while.
  const POLL_TXT = { go: "GO", nogo: "NO-GO", hold: "HOLD", pending: "" };
  let pollKey = "";
  function drawPoll() {
    const polls = (S && S.poll) || {}, el = $("poll");
    const b = Object.values(polls)[0];
    const now = Date.now() / 1000 + serverSkew;
    const on = !!b && (b.active || (b.result && now - (b.result_t || 0) < (b.show_result_s || 15)));
    el.classList.toggle("on", on);
    if (!on) return;
    const key = JSON.stringify([b.stations, b.current, b.result]);
    if (key === pollKey) return;
    pollKey = key;
    const rows = b.stations.map((s) =>
      `<div class="pr ${s.status}${s.name === b.current ? " cur" : ""}"><span>${esc(s.label)}</span>` +
      `<b>${s.name === b.current && s.status === "pending" ? "…" : POLL_TXT[s.status]}</b></div>`).join("");
    const res = b.result === "go" ? `<div class="pres go">GO FOR LAUNCH</div>`
      : b.result === "nogo" ? `<div class="pres nogo">HOLD</div>` : "";
    $("poll-rows").innerHTML = rows + res;
  }
  const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

  // Announcer captions (event.announce), shown for a few seconds each.
  let captionAt = null;
  function drawCaption() {
    const c = S.caption, el = $("caption");
    const age = c ? Date.now() / 1000 + serverSkew - c.t_wall : 1e9;
    const on = age < (c && c.kind === "countdown" ? 1.6 : 5.5);
    if (on && c.t_wall !== captionAt) {
      captionAt = c.t_wall;
      setTxt($("caption-text"), c.text);
      el.classList.toggle("countdown", c.kind === "countdown");
    }
    el.classList.toggle("on", on);
  }
  // Announcer voice (event.announce_audio): plays each new line once, so the voice is part of
  // the OBS Browser Source audio. Same rules as the announcer: the most important fresh line
  // first (priority), and a line older than its max_age is skipped rather than played late.
  // Lines from before the page loaded are skipped. Only OBS plays them (window.obsstudio),
  // or a page opened with ?audio=1: previews and browser tabs stay silent, so the voice is
  // never heard twice. A flush (flight recycled) stops the clip playing and drops the queue.
  const AUDIO_ON = Q.get("audio") === "1" || (!!window.obsstudio && Q.get("audio") !== "0");
  let audioSeen = null;
  let audioQueue = [];
  let audioBusy = false;
  let audioEl = null;
  let audioFlush;
  const clipAge = (a) => Date.now() / 1000 + serverSkew - (a.t_wall || 0);
  function queueAudio() {
    if (!AUDIO_ON) return;
    const flush = S ? S.audio_flush : null;
    if (audioFlush !== undefined && flush !== audioFlush) {
      audioQueue = [];
      if (audioEl) { audioEl.onended = audioEl.onerror = null; audioEl.pause(); audioEl = null; }
      audioBusy = false;
    }
    audioFlush = flush;
    const list = ((S && S.audio) || []).filter((a) => !flush || (a.t_wall || 0) >= flush);
    const newest = list.length ? list[list.length - 1].id : 0;
    if (audioSeen === null) { audioSeen = newest; return; }
    if (newest < audioSeen) audioSeen = 0; // station restarted: ids start again
    for (const a of list) if (a.id > audioSeen) { audioQueue.push(a); audioSeen = a.id; }
    playAudio();
  }
  function nextClip() {
    audioQueue = audioQueue.filter((a) => clipAge(a) <= (a.max_age != null ? a.max_age : 10));
    if (!audioQueue.length) return null;
    let best = 0;
    for (let i = 1; i < audioQueue.length; i++) {
      const a = audioQueue[i], b = audioQueue[best];
      if ((a.priority || 0) > (b.priority || 0)) best = i;
    }
    return audioQueue.splice(best, 1)[0];
  }
  function playAudio() {
    if (audioBusy) return;
    const a = nextClip();
    if (!a) return;
    audioBusy = true;
    const el = audioEl = new Audio(a.url);
    if (audioQueue.length) el.playbackRate = 1.12; // catching up
    const next = () => { audioBusy = false; audioEl = null; playAudio(); };
    el.onended = next;
    el.onerror = next;
    el.play().catch(next); // a normal browser tab may block autoplay; OBS does not
  }
  function drawReplay() {
    if (!replayInfo) return;
    const now = Date.now() / 1000 + serverSkew;
    const f = Math.max(0, Math.min(1, (now - replayInfo.start) / (replayInfo.duration_s || 1)));
    $("rp-prog").style.width = (f * 100).toFixed(1) + "%";
  }

  // ------------------------------------------------- designed themes
  // overlay_designs*.js: each theme builds its own layer and draws from this API.
  const DZ = window.HELIOS_DESIGNS;
  const focusVeh = () => {
    const prog = (D.cameras || []).find((x) => x.name === D.program);
    return prog && STAGES.includes(prog.vehicle) ? prog.vehicle : "sustainer";
  };
  // The flight plan's expected events on show (Look → plan), or only what has happened.
  function planShown() { return !!LK && LK.LOOK.plan !== "hidden"; }
  const DA = { planShown, veh, rawVeh, mission, tPlus, fmtClock, U, ease, rd, fx, fmtInt, isLost, svg, setTxt,
    STAGES, TITLES, PHASES, EVENT_NAMES, EXPLAIN, QTY, G0, spark, tracks, focusVeh, dataCfg,
    get profile() { return profile; },
    get COLORS() { return COLORS; }, get S() { return S; }, get D() { return D; }, get units() { return UNITS; },
    nowT: () => Date.now() / 1000 + serverSkew,
    gaugeMax: (v) => (S && S.site && S.site.gauge_max && S.site.gauge_max[v]) || { alt: 30000, speed: 1000 },
    eventName: (e) => (e.label && e.label !== e.event ? e.label : (EVENT_NAMES[e.event] || e.event)) };

  // --------------------------------------------------------------- loop
  let lastFrame = performance.now(), slow = 0;
  function frame(now) {
    const dt = Math.min(0.25, (now - lastFrame) / 1000);
    lastFrame = now;
    predFrame++;
    if (S) {
      const m = mission();
      const clock = fmtClock(tPlus(m));
      const hold = m && m.mode === "hold";
      for (const id of ["orbit-clock", "hud-clock", "min-clock"]) {
        const el = $(id);
        if (LK) LK.setNum(el, clock); else setTxt(el, clock);
        el.classList.toggle("hold", !!hold);
      }
      setTxt($("hud-mode"), m ? ({ idle: "STANDBY", countdown: "COUNTDOWN", hold: "HOLD", flight: "FLIGHT" }[m.mode] || "") : "");
      if (D.theme === "orbit") { for (const v of STAGES) drawOrbitStage(v, dt); drawTimeline(now);
        if (LK && LK.LOOK.side === "altimeter") drawAltimeter(dt); else drawLadder(now); }
      else if (D.theme === "hud") {
        for (const v of STAGES) drawHudStage(v, dt);
        drawHorizon(dt);
        if (now - slow > 200) { slow = now; drawMap(); drawSparks(); drawTicker(); }
      } else if (DZ && DZ.has(D.theme)) DZ.draw(D.theme, DA, dt, now);
      else drawMinimal(dt);
      if (DZ) { DZ.sync(D.theme); DZ.trace(DA, LK ? LK.LOOK.trace : "off", dt, now); }
      drawCountdown(m);
      drawCallout(now);
      drawReplay();
      drawCaption();
      drawPoll();
      drawScenes(now, dt);
      $("conn").classList.toggle("on", now - recvAt > 3000);
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);

  function onState(s) {
    S = s;
    recvAt = performance.now();
    serverSkew = s.t - Date.now() / 1000;
    applySite(s.site);
    applyDirector(s.director);
    queueCallouts();
    queueAudio();
    const t = s.t;
    for (const v of STAGES) {
      const st = rawVeh(v);
      if (!st) continue;
      if (st.alt_agl != null) {
        const sp = spark[v];
        if (!sp.length || t - sp[sp.length - 1][0] > 0.5) sp.push([t, st.alt_agl]);
        while (sp.length && sp[0][0] < t - 180) sp.shift();
      }
      if (st.alt_agl != null && st.phase && st.phase !== "pad") {
        const pr = profile[v];
        if (!pr.length || t - pr[pr.length - 1][0] >= 0.25) pr.push([t, st.alt_agl, st.speed || 0]);
        if (pr.length > 8000) pr.splice(0, 2000);
      }
      if (st.lat != null) {
        const tr = tracks[v], last = tr[tr.length - 1];
        if (!last || Math.abs(last[0] - st.lon) + Math.abs(last[1] - st.lat) > 2e-5
            || Math.abs((last[2] || 0) - (st.alt_agl || 0)) > 15) tr.push([st.lon, st.lat, st.alt_agl || 0]);
        if (tr.length > 5000) tr.shift();
      }
    }
    const m = mission();
    if (m && m.mode === "idle" && !(m.events || []).length) {
      for (const v of STAGES) { tracks[v].length = 0; spark[v].length = 0; profile[v].length = 0; }
    }
  }

  let fedByTest = false; // tests: HELIOS.feed(state) replaces the live feed
  function connect() {
    const ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws");
    ws.onmessage = (e) => { if (!fedByTest) onState(JSON.parse(e.data)); };
    ws.onclose = () => setTimeout(connect, 1000);
  }
  connect();
  window.HELIOS = { get state() { return S; }, get director() { return D; }, veh, rawVeh, fmtClock,
    feed(st) { fedByTest = true; onState(st); }, U, renderTimeline, scenes,
                    get audioSeen() { return audioSeen; }, AUDIO_ON };
})();
