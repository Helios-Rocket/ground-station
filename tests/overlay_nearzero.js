// Near-zero telemetry (a rocket on the pad: noisy altitude around 0, speed and vertical speed
// flickering around 0). Feeds the page for 3 s and counts what a viewer would see blink.
// Used by test_overlay_page.test_gauges_steady_near_zero. Resolves to a JSON string.
(async () => {
  const base = JSON.parse(JSON.stringify(HELIOS.state));
  if (window.__look) base.director.look = { ...base.director.look, ...window.__look };
  const root = document.getElementById("orbit-sustainer");
  const arc = root.querySelector(".g-arc");
  let rebuilds = 0, minus = 0, arcFlips = 0, arcOn = null, texts = new Set();
  const mo = new MutationObserver((recs) => {
    for (const r of recs) {
      if (r.type === "childList" && r.target.classList && r.target.classList.contains("g-val")
          && [...r.addedNodes].some((x) => x.nodeType === 1) && warm()) rebuilds++; // new drums / digit SVGs
    }
  });
  mo.observe(root, { childList: true, subtree: true });
  let seed = 11; const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647) - 0.5;
  const t0 = performance.now();
  const warm = () => performance.now() - t0 > 600; // the switch to pad data itself is a real change
  let n = 0;
  await new Promise((done) => {
    const feed = setInterval(() => {
      const st = JSON.parse(JSON.stringify(base));
      const now = Date.now() / 1000;
      st.t = now;
      st.vehicle = st.vehicle || {};
      st.vehicle.sustainer = {
        vehicle: "sustainer", t: now, phase: "pad", alt_agl: 3 * rnd(), alt_msl: 600, vvel: 1.2 * rnd(),
        hvel: 0.2, speed: Math.abs(0.6 * rnd()), accel: 9.8 + 0.6 * rnd(), mach: 0.001, q_pa: 0,
        max_alt_agl: 1.5, max_speed: 0.4, stale: [], ages: { alt_agl: 0.01, vvel: 0.01 },
      };
      HELIOS.feed(st);
      if (++n >= 60) { clearInterval(feed); done(); }
    }, 50);
    const watch = () => {
      const len = Number((arc.getAttribute("stroke-dasharray") || "0").split(" ")[0]);
      const on = arc.style.visibility !== "hidden" && Number(arc.getAttribute("stroke-dashoffset")) < len - 0.01;
      if (arcOn !== null && on !== arcOn && warm()) arcFlips++;
      arcOn = on;
      for (const el of root.querySelectorAll(".g-val, .os-extra")) {
        const t = el.textContent;
        texts.add(t);
        if (warm() && /[-−]/.test(t) && el.classList.contains("g-val")) minus++;
      }
      if (performance.now() - t0 < 3100) requestAnimationFrame(watch);
    };
    requestAnimationFrame(watch);
  });
  mo.disconnect();
  const extras = [...texts].filter((t) => /G$/.test(t));
  return JSON.stringify({ rebuilds, minus, arcFlips, negZero: extras.filter((t) => /-0\.0 G|−0\.0 G/.test(t)).length,
                          vsMinusZero: [...texts].filter((t) => /V\/S [-−]0 /.test(t)).length, distinct: texts.size });
})()
