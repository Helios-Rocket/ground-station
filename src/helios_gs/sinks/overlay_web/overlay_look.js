/*
 * Helios broadcast overlay: the LOOK of the graphics, independent of theme and layout.
 *
 * Every option has an "original" value (the first one), so nothing here is forced on:
 *
 *   font     clean | broadcast | mission | techno | stencil | typewriter | terminal | gothic
 *            (Century Gothic if installed, else Jost) | geometric | din | space | orbitron
 *            | poster | rajdhani | grotesk | exo
 *   readout  smooth (eased) | stepped (hardware refresh, a few times a second, each display
 *            on its own clock) | odometer (rolling drums) | segment (seven-segment LED with the
 *            unlit segments faintly visible)
 *   gauge    arc | dial (ticks, needle and hub)
 *   motion   smooth | physical (needles with mass and a spring: overshoot, settle, vibration
 *            under thrust)
 *   finish   clean | grain (film grain + vignette) | crt (scanlines, phosphor glow, flicker)
 *            | hardware (instrument plates, bezels, screws, glass glare, recessed displays)
 *   tint     color | green | amber (monochrome phosphor)
 *   vignette normal | none | light | heavy | extreme (darkening toward the corners)
 *   bounce   medium | none | low | high: overshoot of odometer drums and physical needles
 *
 * Style (CSS only):
 *   corners  square | soft | round | pill | cut (chamfered)
 *   panels   solid | glass (frosted) | smoked (darkening filter, no blur) | outline | none
 *   opacity  normal | sheer | dense | opaque
 *   palette  graphite | midnight | seventies | swiss | paper | neon | deep_blue
 *   arrange  floating (data over the picture) | widgets (each block on its own card)
 *            | scorebar (one band across the bottom)
 *   entrance slide | wipe | pop | fade (callouts, lower third, poll)
 *   trim     bar | top | brackets | stripes | none (callout / poll decoration)
 *
 * The director sends the look (Stream panel → LOOK); URL parameters (?font=…&finish=…)
 * override it for one page. overlay.js calls: apply(), sampled(), hold(), spring(),
 * jitter(), setNum().
 */
(() => {
  "use strict";
  const DEFAULT = { font: "clean", readout: "smooth", gauge: "arc", alt_gauge: "gauge", side: "ladder", motion: "smooth", finish: "clean", tint: "color",
                    vignette: "normal", bounce: "medium",
                    // style: corners, panel material and opacity, colour palette, arrangement,
                    // how callouts come in, and their decoration (overlay.css STYLE section)
                    corners: "square", panels: "solid", palette: "graphite",
                    arrange: "floating", entrance: "slide", trim: "bar",
                    // frame: where the camera sits, and the altitude traces behind the graphics
                    camera: "full", trace: "off",
                    // timeline: events only as they happen, or with the plan's times / windows
                    plan: "hidden",
                    card_stages: "auto", card_clock: "auto", card_timeline: "auto", card_ladder: "auto",
                    card_callout: "auto", card_captions: "auto",
                    // a block's own typeface / number style (auto: the font / readout above)
                    font_stages: "auto", font_clock: "auto", font_timeline: "auto", font_ladder: "auto",
                    font_callout: "auto", font_captions: "auto", readout_stages: "auto", readout_clock: "auto" };
  // Numeric settings (sliders): become CSS variables, and drive the glass filter.
  // pad: card padding (% of the normal); odo_pad: room around odometer digits (%).
  const NUMBERS = { opacity: 82, blur: 18, refraction: 0, dispersion: 0, sheen: 35, pad: 100, odo_pad: 0 };
  const LOOK_CLASS = new RegExp(`^(${Object.keys(DEFAULT).join("|")}|cardon)-`);

  // ------------------------------------------------------------------ cards
  // Each block is on a card or not ("cardon-<block>" on the stage), and a card may have its
  // own material ("mat-<material>" on the block: it redefines the panel variables there).
  const MATERIALS = ["solid", "glass", "smoked", "outline"];
  function cardOn(k) {
    const v = LOOK["card_" + k];
    if (v === "off") return false;
    if (v !== "auto") return true;
    if (k === "callout" || k === "captions") return true;
    if (k === "timeline") return cardOn("clock");
    return LOOK.arrange === "widgets";
  }
  function cardMat(k) {
    const v = LOOK["card_" + k];
    if (MATERIALS.includes(v)) return v;
    return k === "timeline" && v === "auto" ? cardMat("clock") : null;
  }
  function cards() {
    const on = {};
    for (const k of ["stages", "clock", "timeline", "ladder", "callout", "captions"]) on[k] = cardOn(k);
    const together = on.clock && on.timeline; // one card around clock and timeline
    const targets = [[".orbit-stage", cardMat("stages")], ["#ladder", cardMat("ladder")],
                     ["#callout", cardMat("callout")], ["#caption", cardMat("captions")],
                     [".orbit-center", together ? cardMat("clock") : null],
                     [".orbit-clockbox", together ? null : cardMat("clock")],
                     [".orbit-tlbox", together ? null : cardMat("timeline")]];
    for (const [sel, mat] of targets) {
      for (const el of stage.querySelectorAll(sel)) {
        for (const m of MATERIALS) el.classList.toggle("mat-" + m, m === mat);
      }
    }
    return Object.entries(on).filter(([, v]) => v).map(([k]) => "cardon-" + k);
  }
  // -------------------------------------------------- per-block type
  // A block with its own font gets "fown font-X" (overlay.css fonts); one with its own number
  // style gets data-ro, which setNum() and sampled() look up from the element.
  const BLOCKS = { stages: ".orbit-stage", clock: ".orbit-clockbox", timeline: ".orbit-tlbox",
                   ladder: "#ladder, #altimeter", callout: "#callout", captions: "#caption" };
  function blockType() {
    for (const [k, sel] of Object.entries(BLOCKS)) {
      const f = LOOK["font_" + k], ro = LOOK["readout_" + k];
      for (const el of stage.querySelectorAll(sel)) {
        const want = f && f !== "auto" ? ["fown", "font-" + f] : [];
        const have = [...el.classList].filter((c) => c === "fown" || c.startsWith("font-"));
        if (have.join(" ") !== want.join(" ")) { el.classList.remove(...have); el.classList.add(...want); }
        if (ro === undefined) continue;
        if (ro && ro !== "auto") { if (el.dataset.ro !== ro) el.dataset.ro = ro; }
        else if (el.dataset.ro) delete el.dataset.ro;
      }
    }
  }
  /** The readout style that applies to ``el`` (its block's own, else the look's). */
  function readoutAt(el) {
    const b = el && el.closest ? el.closest("[data-ro]") : null;
    return b ? b.dataset.ro : LOOK.readout;
  }
  /** Typeface that applies to ``block`` (its own, else the look's). */
  function fontOf(block) {
    const f = LOOK["font_" + block];
    return f && f !== "auto" ? f : LOOK.font;
  }
  const LOOK = { ...DEFAULT };
  const stage = document.getElementById("stage");

  // ------------------------------------------------------------------ apply
  function apply(look, q) {
    for (const k of Object.keys(DEFAULT)) {
      const v = (q && q.get(k)) || (look && look[k]) || DEFAULT[k];
      LOOK[k] = v;
    }
    const num = {};
    for (const [k, d] of Object.entries(NUMBERS)) {
      const v = Number((q && q.get(k)) ?? (look && look[k]) ?? d);
      num[k] = isFinite(v) ? v : d;
    }
    glass(num);
    const want = Object.entries(LOOK).map(([k, v]) => `${k}-${v}`).concat(cards());
    const have = stage.className.split(/\s+/).filter((c) => LOOK_CLASS.test(c));
    if (want.join(" ") !== have.join(" ")) {
      stage.className = stage.className.split(/\s+/)
        .filter((c) => !LOOK_CLASS.test(c)).concat(want).join(" ");
    }
    blockType();
    grain(LOOK.finish === "grain" || LOOK.finish === "crt");
  }

  // ------------------------------------------------------------------ glass
  // Refraction bends what is behind a panel (smooth noise as the displacement map); dispersion
  // displaces red, green and blue by different amounts, so the bends get prism-coloured edges.
  let lastGlass = "";
  function glass(n) {
    const key = JSON.stringify(n);
    if (key === lastGlass) return;
    lastGlass = key;
    const st = stage.style;
    st.setProperty("--op", (n.opacity / 100).toFixed(3));
    st.setProperty("--blur", `${n.blur}px`);
    st.setProperty("--sheen", (n.sheen / 100).toFixed(3));
    st.setProperty("--padk", (Math.max(0, n.pad) / 100).toFixed(3));
    st.setProperty("--odo-pad", (Math.max(0, n.odo_pad) / 100).toFixed(3));
    const scale = n.refraction * 0.9;          // px of displacement at 100 %
    const split = n.dispersion / 100 * 0.45;   // fraction of extra displacement per colour
    let f = document.getElementById("hg-glass");
    if (!f) {
      const holder = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      holder.setAttribute("width", "0"); holder.setAttribute("height", "0");
      holder.style.position = "absolute";
      holder.innerHTML = `<filter id="hg-glass" x="-5%" y="-5%" width="110%" height="110%" color-interpolation-filters="sRGB">
        <feTurbulence type="fractalNoise" baseFrequency="0.006 0.009" numOctaves="2" seed="7" result="noise"/>
        <feGaussianBlur in="noise" stdDeviation="3" result="map"/>
        ${["r", "g", "b"].map((c, i) => `
        <feDisplacementMap in="SourceGraphic" in2="map" xChannelSelector="R" yChannelSelector="G" data-c="${i}" result="d${c}"/>
        <feColorMatrix in="d${c}" type="matrix" result="${c}"
          values="${i === 0 ? 1 : 0} 0 0 0 0  0 ${i === 1 ? 1 : 0} 0 0 0  0 0 ${i === 2 ? 1 : 0} 0 0  0 0 0 1 0"/>`).join("")}
        <feBlend in="r" in2="g" mode="screen" result="rg"/>
        <feBlend in="rg" in2="b" mode="screen"/>
      </filter>`;
      document.body.appendChild(holder);
      f = document.getElementById("hg-glass");
    }
    f.querySelectorAll("feDisplacementMap").forEach((d) => {
      const c = Number(d.dataset.c);
      d.setAttribute("scale", (scale * (1 + (1 - c) * split)).toFixed(2));
    });
    st.setProperty("--refract", n.refraction > 0 || n.dispersion > 0 ? "url(#hg-glass)" : " ");
    // dispersion alone (no bending) still needs a little displacement to show
    if (n.refraction === 0 && n.dispersion > 0) {
      f.querySelectorAll("feDisplacementMap").forEach((d) => d.setAttribute("scale", ((1 - Number(d.dataset.c)) * n.dispersion * 0.12).toFixed(2)));
    }
  }

  // ------------------------------------------- stepped readouts (hardware refresh)
  const held = {};
  const sampled = (el) => readoutAt(el) !== "smooth";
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
  // Spring damping per bounce setting: none = critically damped (2·√k ≈ 21), high ≈ 30 % overshoot.
  const DAMPING = { none: 21, low: 16, medium: 12, high: 7 };
  const physical = () => LOOK.motion === "physical";
  /** Under-damped spring toward ``target`` (about 10 % overshoot, settles in ~0.6 s). */
  function spring(key, target, dt) {
    let s = springs[key];
    if (!s || !isFinite(s.x)) s = springs[key] = { x: target, v: 0, seed: Math.random() * 100 };
    const k = 110, c = DAMPING[LOOK.bounce] || 12;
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
    return amount * (0.5 * Math.sin(t * 9.3) + 0.3 * Math.sin(t * 15.7 + 1.3) + 0.2 * Math.sin(t * 24.1 + 2.1));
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
  // Odometer drums carry the digits three times over, so a drum always rolls the short way
  // round (9 → 0 goes forward to the next 0, never back through 8…1) and is re-centred,
  // invisibly, when it comes to rest.
  const DRUM = Array.from({ length: 30 }, (_, i) => `<span>${i % 10}</span>`).join("");
  const BOUNCE_CURVE = {
    none: "cubic-bezier(.25, .1, .25, 1)", low: "cubic-bezier(.3, 1.18, .6, 1)",
    medium: "cubic-bezier(.34, 1.45, .55, 1)", high: "cubic-bezier(.3, 1.9, .5, 1)",
  };
  function setDrum(drum, pos, transition) {
    drum.style.transition = transition;
    drum.style.transform = `translateY(${-pos}em)`;
  }
  function roll(drum, d, now) {
    let st = drum._st;
    if (!st) {
      st = drum._st = { pos: 10 + d, at: now };
      setDrum(drum, st.pos, "none");
      drum.addEventListener("transitionend", () => { // re-centre into 10…19, unseen
        if (st.pos < 10 || st.pos >= 20) { st.pos = 10 + (((st.pos % 10) + 10) % 10); setDrum(drum, st.pos, "none"); }
      });
      return;
    }
    const cur = ((st.pos % 10) + 10) % 10;
    if (cur === d) return;
    if (st.pos < 5 || st.pos >= 25) { st.pos = 10 + cur; setDrum(drum, st.pos, "none"); void drum.offsetHeight; }
    const fwd = (d - cur + 10) % 10;
    st.pos += fwd <= 5 ? fwd : fwd - 10;
    // A digit that changes faster than a roll (the ones place of a climbing altitude) turns
    // steadily, like a real counter: linear and just as long as the gap. Slow ones settle with bounce.
    const gap = now - st.at;
    st.at = now;
    const t = gap < 420 ? `transform ${Math.max(60, Math.min(260, gap)) | 0}ms linear`
      : `transform 380ms ${BOUNCE_CURVE[LOOK.bounce] || BOUNCE_CURVE.medium}`;
    setDrum(drum, st.pos, t);
  }
  function odometer(el, text, rebuild) {
    const shape = text.replace(/\d/g, "9");
    if (rebuild || el._odoShape !== shape) {
      // remember each place's digit (from the right) so the new drums start where the old ones were
      const prev = (!rebuild && el._cells) ? el._cells.map((c) => c.firstChild && c.firstChild._st ? c.firstChild._st : null) : [];
      el.innerHTML = [...text].map((ch) => /\d/.test(ch)
        ? `<span class="odo-cell"><span class="odo-drum">${DRUM}</span></span>`
        : `<span class="odo-sep">${ch === " " ? "&nbsp;" : ch}</span>`).join("");
      el._odoShape = shape;
      el._cells = [...el.children];
      const now0 = performance.now();
      for (let k = 1; k <= Math.min(prev.length, el._cells.length); k++) {
        const old = prev[prev.length - k], drum = el._cells[el._cells.length - k].firstChild;
        if (old && drum && drum.classList && drum.classList.contains("odo-drum")) {
          roll(drum, ((old.pos % 10) + 10) % 10, now0); // place the drum, no animation
          drum._st.at = old.at;
        }
      }
    }
    const now = performance.now();
    [...text].forEach((ch, i) => {
      if (/\d/.test(ch)) roll(el._cells[i].firstChild, Number(ch), now);
    });
  }

  /** LED digits: only the characters that changed are redrawn (aligned from the right, so a
   *  value gaining a digit doesn't redraw the rest). */
  function segments(el, text, rebuild) {
    const chars = [...text];
    if (rebuild) { el.innerHTML = ""; el._chars = []; }
    const have = el._chars || (el._chars = []);
    while (have.length < chars.length) { // grow on the left
      const span = document.createElement("span");
      span.className = "seg-cell";
      el.insertBefore(span, el.firstChild);
      have.unshift({ span, ch: null });
    }
    while (have.length > chars.length) { el.removeChild(have[0].span); have.shift(); }
    chars.forEach((ch, i) => {
      const c = have[i];
      if (c.ch !== ch) { c.ch = ch; c.span.innerHTML = segChar(ch); }
    });
  }

  /** Put a readout's text on screen in the current readout style. */
  function setNum(el, text) {
    if (!el) return;
    const ro = readoutAt(el);
    const mode = ro === "odometer" ? "odo" : ro === "segment" ? "seg" : "txt";
    if (el._mode === mode && el._text === text) return;
    if (mode === "txt") {
      // a monospace comma takes a whole digit's width: wrap it so CSS can tuck it in
      if (text.includes(",")) {
        el.innerHTML = text.replace(/[&<>]/g, (c) => `&#${c.charCodeAt(0)};`).replace(/,/g, '<i class="sep">,</i>');
      } else el.textContent = text;
    }
    else if (mode === "seg") segments(el, text, el._mode !== "seg");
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

  window.HELIOS_LOOK = { LOOK, DEFAULT, NUMBERS, apply, sampled, hold, physical, spring, jitter, setNum, segChar,
                         readoutAt, fontOf };
})();
