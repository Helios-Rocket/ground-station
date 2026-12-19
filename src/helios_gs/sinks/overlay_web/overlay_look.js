/*
 * Helios broadcast overlay: the LOOK of the graphics, independent of theme and layout.
 *
 * Every option has an "original" value (the first one), so nothing here is forced on:
 *
 *   font     clean | broadcast | mission | techno | stencil | typewriter | terminal
 *   readout  smooth (eased) | stepped (hardware refresh, a few times a second, each display
 *            on its own clock) | odometer (rolling drums) | segment (seven-segment LED with the
 *            unlit segments faintly visible)
 *   gauge    arc | dial (ticks, needle and hub)
 *   motion   smooth | physical (needles with mass and a spring: overshoot, settle, vibration
 *            under thrust)
 *   finish   clean | grain (film grain + vignette) | crt (scanlines, phosphor glow, flicker)
 *            | hardware (instrument plates, bezels, screws, glass glare, recessed displays)
 *   tint     color | green | amber (monochrome phosphor)
 *
 * The director sends the look (Stream panel → LOOK); URL parameters (?font=…&finish=…)
 * override it for one page. overlay.js calls: apply(), sampled(), hold(), spring(),
 * jitter(), setNum().
 */
(() => {
  "use strict";
  const DEFAULT = { font: "clean", readout: "smooth", gauge: "arc", motion: "smooth", finish: "clean", tint: "color" };
  const LOOK = { ...DEFAULT };
  const stage = document.getElementById("stage");

  // ------------------------------------------------------------------ apply
  function apply(look, q) {
    for (const k of Object.keys(DEFAULT)) {
      const v = (q && q.get(k)) || (look && look[k]) || DEFAULT[k];
      LOOK[k] = v;
    }
    const want = Object.entries(LOOK).map(([k, v]) => `${k}-${v}`);
    const have = stage.className.split(/\s+/).filter((c) => /^(font|readout|gauge|motion|finish|tint)-/.test(c));
    if (want.join(" ") !== have.join(" ")) {
      stage.className = stage.className.split(/\s+/)
        .filter((c) => !/^(font|readout|gauge|motion|finish|tint)-/.test(c)).concat(want).join(" ");
    }
    grain(LOOK.finish === "grain" || LOOK.finish === "crt");
  }

  // ------------------------------------------- stepped readouts (hardware refresh)
  const held = {};
  const sampled = () => LOOK.readout !== "smooth";
  /** The value a hardware display would show: refreshed every 140-250 ms (each display
   *  its own rate, so they don't tick in lockstep), never interpolated. */
  function hold(key, target, now) {
    if (target == null || !isFinite(target)) { delete held[key]; return null; }
    let h = held[key];
    if (!h) h = held[key] = { v: target, next: 0, period: 140 + Math.random() * 110 };
    if (now >= h.next) { h.v = target; h.next = now + h.period; }
    return h.v;
  }

  // ----------------------------------------------------- physical needles
  const springs = {};
  const physical = () => LOOK.motion === "physical";
  /** Under-damped spring toward ``target`` (about 10 % overshoot, settles in ~0.6 s). */
  function spring(key, target, dt) {
    let s = springs[key];
    if (!s || !isFinite(s.x)) s = springs[key] = { x: target, v: 0, seed: Math.random() * 100 };
    const k = 110, c = 12;
    const steps = Math.max(1, Math.ceil(Math.min(dt, 0.1) / 0.008));
    const h = Math.min(dt, 0.1) / steps;
    for (let i = 0; i < steps; i++) {
      const a = k * (target - s.x) - c * s.v;
      s.v += a * h;
      s.x += s.v * h;
    }
    return s.x;
  }
  /** Small irregular vibration (sum of incommensurate sines), ``amount`` peak. */
  function jitter(key, amount, now) {
    const s = springs[key];
    const t = now / 1000 + (s ? s.seed : 0);
    return amount * (0.5 * Math.sin(t * 23.1) + 0.3 * Math.sin(t * 37.7 + 1.3) + 0.2 * Math.sin(t * 61.3 + 2.1));
  }

  // ---------------------------------------------------- seven-segment digits
  const T = 9; // segment thickness
  const H = (x1, x2, y) => `${x1},${y} ${x1 + T / 2},${y - T / 2} ${x2 - T / 2},${y - T / 2} ${x2},${y} ${x2 - T / 2},${y + T / 2} ${x1 + T / 2},${y + T / 2}`;
  const V = (x, y1, y2) => `${x},${y1} ${x + T / 2},${y1 + T / 2} ${x + T / 2},${y2 - T / 2} ${x},${y2} ${x - T / 2},${y2 - T / 2} ${x - T / 2},${y1 + T / 2}`;
  const L = 10, R = 52, TOP = 6, MID = 50, BOT = 94;
  const SEG = {
    a: H(L + 3, R - 3, TOP), g: H(L + 3, R - 3, MID), d: H(L + 3, R - 3, BOT),
    f: V(L, TOP + 3, MID - 3), b: V(R, TOP + 3, MID - 3), e: V(L, MID + 3, BOT - 3), c: V(R, MID + 3, BOT - 3),
  };
  const DIGITS = { 0: "abcdef", 1: "bc", 2: "abdeg", 3: "abcdg", 4: "bcfg", 5: "acdfg", 6: "acdefg", 7: "abc",
    8: "abcdefg", 9: "abcdfg", "-": "g", "−": "g", " ": "" };
  function segChar(ch) {
    if (ch === ":") {
      return `<svg class="seg seg-colon" viewBox="0 0 24 100"><circle class="on" cx="12" cy="32" r="6"/><circle class="on" cx="12" cy="70" r="6"/></svg>`;
    }
    if (ch === "." || ch === ",") {
      return `<svg class="seg seg-dot" viewBox="0 0 20 100"><circle class="on" cx="8" cy="92" r="6"/></svg>`;
    }
    if (!(ch in DIGITS)) return `<span class="seg-txt">${ch}</span>`;
    const lit = DIGITS[ch];
    const polys = Object.entries(SEG).map(([n, p]) => `<polygon class="${lit.includes(n) ? "on" : "off"}" points="${p}"/>`).join("");
    return `<svg class="seg" viewBox="0 0 62 100"><g transform="skewX(-7) translate(10 0)">${polys}</g></svg>`;
  }

  // ------------------------------------------------------------- odometer
  const DRUM = Array.from({ length: 10 }, (_, i) => `<span>${i}</span>`).join("");
  function odometer(el, text, rebuild) {
    const shape = text.replace(/\d/g, "9");
    if (rebuild || el._odoShape !== shape) {
      el.innerHTML = [...text].map((ch) => /\d/.test(ch)
        ? `<span class="odo-cell"><span class="odo-drum">${DRUM}</span></span>`
        : `<span class="odo-sep">${ch === " " ? "&nbsp;" : ch}</span>`).join("");
      el._odoShape = shape;
      el._cells = [...el.children];
    }
    [...text].forEach((ch, i) => {
      if (!/\d/.test(ch)) return;
      const drum = el._cells[i].firstChild;
      const y = `translateY(${-Number(ch)}em)`;
      if (drum.style.transform !== y) drum.style.transform = y;
    });
  }

  /** Put a readout's text on screen in the current readout style. */
  function setNum(el, text) {
    if (!el) return;
    const mode = LOOK.readout === "odometer" ? "odo" : LOOK.readout === "segment" ? "seg" : "txt";
    if (el._mode === mode && el._text === text) return;
    if (mode === "txt") el.textContent = text;
    else if (mode === "seg") el.innerHTML = [...text].map(segChar).join("");
    else odometer(el, text, el._mode !== "odo");
    el.classList.toggle("ro-seg", mode === "seg");
    el.classList.toggle("ro-odo", mode === "odo");
    el._mode = mode;
    el._text = text;
  }

  // ------------------------------------------------------------ film grain
  let grainCanvas = null, grainTimer = null;
  function grain(on) {
    if (!on) {
      if (grainTimer) { clearInterval(grainTimer); grainTimer = null; }
      if (grainCanvas) grainCanvas.style.display = "none";
      return;
    }
    if (!grainCanvas) {
      grainCanvas = document.createElement("canvas");
      grainCanvas.id = "grain";
      grainCanvas.width = 960; grainCanvas.height = 540; // half-res: fine grain, softened by scaling
      stage.appendChild(grainCanvas);
    }
    grainCanvas.style.display = "block";
    if (grainTimer) return;
    const ctx = grainCanvas.getContext("2d");
    const img = ctx.createImageData(grainCanvas.width, grainCanvas.height);
    const draw = () => {
      const d = img.data;
      for (let i = 0; i < d.length; i += 4) {
        const v = 128 + ((Math.random() - 0.5) * 150) | 0; // centred on mid-grey: overlay leaves the mean alone
        d[i] = d[i + 1] = d[i + 2] = v;
        d[i + 3] = 255;
      }
      ctx.putImageData(img, 0, 0);
    };
    draw();
    grainTimer = setInterval(draw, 1000 / 14); // film runs at a lower rate than the UI
  }

  window.HELIOS_LOOK = { LOOK, DEFAULT, apply, sampled, hold, physical, spring, jitter, setNum, segChar };
})();
