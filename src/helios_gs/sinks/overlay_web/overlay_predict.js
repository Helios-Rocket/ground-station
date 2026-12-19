/*
 * Helios broadcast overlay: hide telemetry dropouts.
 *
 * The flight_state service publishes each stage at a steady rate, but a radio link is skippy:
 * packets arrive late, in bursts, or not at all for seconds. Drawn as-is, the numbers freeze,
 * then jump. This module keeps a small physical model per stage instead:
 *
 *  - Each new measurement (seen through the per-field ``ages``) re-anchors the model, and the
 *    sample's age is accounted for: it is propagated to "now", not shown late.
 *  - Between measurements the model dead-reckons: altitude from vertical speed; vertical speed
 *    from an acceleration estimated from the recent measurements. Thrust fades into a ballistic
 *    coast (gravity + drag that scales with v²); a descent settles at the last measured descent
 *    rate (drogue / main); it never goes below the ground. Position follows the last ground
 *    velocity.
 *  - When data comes back, the difference between what was shown and the new estimate is not
 *    jumped: it is blended out over ``blend_s``. A very large difference (a recycled flight, a
 *    sim seek) snaps instead.
 *  - "SIGNAL LOST" stays off (the stale list is emptied) unless ``lost_after_s`` > 0 and the
 *    gap is longer than that. After ``bridge_s`` the model stops extrapolating and holds.
 *
 * update(raw, now) returns a copy of the stage state with alt_agl, alt_msl, vvel, hvel, speed,
 * mach, q_pa, accel, lat and lon replaced. ``now`` is server wall time (s).
 */
(() => {
  "use strict";
  const G = 9.80665, R_EARTH = 6371008.8, DEG = Math.PI / 180;
  const DEFAULTS = { enabled: true, bridge_s: 20, blend_s: 0.5, lost_after_s: 0 };
  const STEP = 0.05;          // integration step (s)
  const SNAP_M = 1500;        // altitude disagreement that snaps instead of blending

  const fin = (x) => typeof x === "number" && isFinite(x);
  const sampleTime = (st, k) => (st.ages && fin(st.ages[k]) ? st.t - st.ages[k] : null);

  function create(options) {
    const opt = { ...DEFAULTS, ...(options || {}) };
    let m = null;                 // model: anchored at the last measurement, propagated to m.t
    let err = null;               // display offset at err.t, decaying
    let lastAltT = null, lastVzT = null;
    let lastPhase = null;

    function accelAt(s) {
      // Acceleration of the model state s during a gap.
      const since = s.t - m.ts;
      if (m.ground) return 0;
      if (s.vz >= 0) {
        // Climbing: thrust (if any) fades into a coast; coast = gravity + drag ∝ v².
        const coast = -G - m.dragK * s.vz * s.vz;
        if (m.a > coast) return coast + (m.a - coast) * Math.exp(-since / 1.5);
        return coast;
      }
      // Descending: settle at the terminal (parachute) rate.
      const r = s.vz / m.vterm;
      return -G * (1 - r * r);
    }

    function advance(to) {
      const limit = m.ts + opt.bridge_s;
      const end = Math.min(to, limit);
      while (m.t < end - 1e-9) {
        const h = Math.min(STEP, end - m.t);
        const a = accelAt(m);
        m.alt += m.vz * h + 0.5 * a * h * h;
        m.vz += a * h;
        m.aNow = a;
        if (m.alt <= 0 && !m.ground) { m.alt = 0; m.vz = 0; m.aNow = 0; m.ground = m.altMeas <= 50; }
        if (fin(m.lat) && fin(m.ve)) {
          m.lat += (m.vn * h) / R_EARTH / DEG;
          m.lon += (m.ve * h) / (R_EARTH * Math.cos(m.lat * DEG)) / DEG;
        }
        m.t += h;
      }
      if (to > m.t) m.t = to; // past the bridge: hold
    }

    function display(now) {
      const out = { alt: m.alt, vz: m.vz, lat: m.lat, lon: m.lon };
      if (err) {
        const k = Math.exp(-Math.max(0, now - err.t) / Math.max(0.05, opt.blend_s));
        out.alt += err.alt * k; out.vz += err.vz * k;
        if (fin(out.lat) && fin(err.lat)) { out.lat += err.lat * k; out.lon += err.lon * k; }
        if (k < 0.002) err = null;
      }
      return out;
    }

    function anchor(st, now) {
      // A new measurement: rebuild the model from it, propagated to now.
      const altT = sampleTime(st, "alt_agl") ?? st.t;
      const vzT = sampleTime(st, "vvel") ?? altT;
      let vz = st.vvel;
      let a = 0;
      if (m && fin(m.altMeas) && altT > m.ts + 0.02) {
        const dtm = altT - m.ts;
        if (!fin(vz)) vz = (st.alt_agl - m.altMeas) / dtm; // only altitude: differentiate it
        if (fin(m.vzMeas) && dtm < 3) {
          const ai = (vz - m.vzMeas) / dtm;
          const k = 1 - Math.exp(-dtm / 0.4);
          a = fin(m.aMeas) ? m.aMeas + (ai - m.aMeas) * k : ai;
        } else a = fin(m.aMeas) ? m.aMeas : 0;
      } else if (m && fin(m.aMeas)) a = m.aMeas;
      if (!fin(vz)) vz = 0;
      const prevDesc = m ? m.vterm : 25;
      const old = m;
      m = {
        ts: altT, t: altT, alt: st.alt_agl, vz, a, aMeas: a, altMeas: st.alt_agl, vzMeas: vz,
        aNow: a, ground: false,
        lat: st.lat, lon: st.lon, ve: st.ve, vn: st.vn,
        // drag: from the measured coast deceleration (a = -g - k v²), bounded
        dragK: vz > 30 && a < -G ? Math.min(0.02, (-G - a) / (vz * vz)) : old ? old.dragK : 1e-4,
        vterm: vz < -3 && Math.abs(a) < 4 ? -vz : prevDesc,
      };
      if (["pad", "landed", "idle"].includes(st.phase) || (st.alt_agl < 3 && Math.abs(vz) < 2)) m.ground = true;
      // Velocity was measured at its own time: bring it to the altitude's time.
      if (fin(vzT) && altT > vzT) m.vz += a * Math.min(1, altT - vzT);
      advance(now);
    }

    function update(st, now) {
      if (!opt.enabled || !st || !fin(st.alt_agl) || !fin(st.t)) { m = null; err = null; return st; }
      const altT = sampleTime(st, "alt_agl") ?? st.t;
      const vzT = sampleTime(st, "vvel");
      const fresh = altT > (lastAltT ?? -Infinity) + 1e-3 || (vzT != null && vzT > (lastVzT ?? -Infinity) + 1e-3);
      const phaseReset = st.phase !== lastPhase && (st.phase === "pad" || lastPhase == null);
      if (!m || phaseReset) {
        m = null; err = null;
        anchor(st, now);
      } else {
        advance(now);
        if (fresh) {
          const before = display(now);
          anchor(st, now);
          const d = { t: now, alt: before.alt - m.alt, vz: before.vz - m.vz,
                      lat: fin(before.lat) && fin(m.lat) ? before.lat - m.lat : null,
                      lon: fin(before.lon) && fin(m.lon) ? before.lon - m.lon : null };
          err = Math.abs(d.alt) > Math.max(SNAP_M, 0.25 * Math.abs(m.alt)) ? null : d;
        }
      }
      lastAltT = altT; lastVzT = vzT; lastPhase = st.phase;

      const p = display(now);
      const out = { ...st };
      const gap = now - m.ts;
      out.alt_agl = Math.max(0, p.alt);
      if (fin(st.alt_msl)) out.alt_msl = st.alt_msl + (out.alt_agl - st.alt_agl);
      out.vvel = p.vz;
      const hv = fin(st.hvel) ? st.hvel : 0;
      out.speed = Math.hypot(p.vz, hv);
      if (fin(st.speed) && st.speed > 1) {
        const r = out.speed / st.speed;
        if (fin(st.mach)) out.mach = st.mach * r;
        if (fin(st.q_pa)) out.q_pa = st.q_pa * r * r;
      }
      // An accelerometer reads kinematic acceleration plus gravity: shift it by how much the
      // model's acceleration has changed since the measurement.
      if (fin(st.accel)) out.accel = st.accel + ((m.aNow ?? m.a) - m.a);
      if (fin(p.lat)) { out.lat = p.lat; out.lon = p.lon; }
      out.predicted_s = Math.max(0, gap);
      out.stale = opt.lost_after_s > 0 && gap > opt.lost_after_s ? st.stale : [];
      return out;
    }

    return { update, get model() { return m; }, options: opt };
  }

  window.HELIOS_PREDICT = { create, DEFAULTS };
})();
