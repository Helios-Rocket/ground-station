// Synthetic skippy-telemetry flight for test_overlay_page.test_dropouts_are_bridged_smoothly.
(() => {
  // Truth: boost 5 s at 120 m/s², coast with drag, drogue descent. Radio: 10 Hz, 40 % random
  // loss, and outages of 3 s (boost/coast) and 5 s (descent). Page: 60 fps.
  const G = 9.80665, k = 2e-4, truth = [];
  let t = 0, alt = 0, vz = 0, desc = false;
  while (t < 70) {
    let a = t < 5 ? 120 - G - k * vz * Math.abs(vz) : (!desc && vz > 0 ? -G - k * vz * vz : (desc = true, -G * (1 - (vz / 25) ** 2)));
    a = Math.max(-60, Math.min(130, a));
    truth.push([alt, vz, a]); alt += vz * 0.001; vz += a * 0.001; t += 0.001;
  }
  const T = (x) => truth[Math.min(truth.length - 1, Math.round(x / 0.001))];
  let seed = 7; const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
  const out = [[8, 11], [40, 45]];
  const samples = [];
  for (let s = 0; s < 70; s += 0.1) if (!out.some(([a, b]) => s >= a && s < b) && rnd() > 0.4) samples.push([s, ...T(s)]);
  const p = HELIOS_PREDICT.create({});
  let si = 0, latest = null, pushed = null, next = 0, prevD = null, prevT = null;
  let maxErr = 0, maxJump = 0, rawJump = 0, prevRaw = null, stale = 0;
  for (let now = 0.2; now < 70; now += 1 / 60) {
    while (si < samples.length && samples[si][0] + 0.05 <= now) latest = samples[si++];
    if (now >= next && latest) {
      const pub = Math.floor((now - 0.04) * 20) / 20;
      pushed = { t: pub, alt_agl: latest[1], vvel: latest[2], hvel: 0, speed: Math.abs(latest[2]), accel: latest[3] + G,
                 phase: "coast", ages: { alt_agl: pub - latest[0], vvel: pub - latest[0] }, stale: pub - latest[0] > 3 ? ["alt_agl"] : [] };
      next = now + 0.1;
    }
    if (!pushed) continue;
    const o = p.update(pushed, now), tr = T(now)[0];
    if (o.stale.length) stale++;
    maxErr = Math.max(maxErr, Math.abs(o.alt_agl - tr));
    if (prevD != null) maxJump = Math.max(maxJump, Math.abs((o.alt_agl - prevD) - (tr - prevT)));
    if (prevRaw != null) rawJump = Math.max(rawJump, Math.abs((pushed.alt_agl - prevRaw) - (tr - prevT)));
    prevD = o.alt_agl; prevT = tr; prevRaw = pushed.alt_agl;
  }
  return { maxErr, maxJump, rawJump, stale };
})()
