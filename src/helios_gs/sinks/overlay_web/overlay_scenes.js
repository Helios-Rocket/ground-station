// Helios broadcast scenes: graphics the director can put on air like a camera
// ("scene:map", "scene:3d"). Each scene is a 1920x1080 element inside #cams, so
// it can be the program, the picture-in-picture, or half of a split screen.
//
// A scene gets `api` from overlay.js: { state(), veh(v), tracks, COLORS, TITLES,
// STAGES, U, lonlatToWorld, tiles } and implements { el, draw(now) }.
"use strict";

window.HELIOS_SCENES = (() => {
  const W = 1920, H = 1080;
  const M_PER_DEG = 111_320;

  function canvas(w = W, h = H) {
    const c = document.createElement("canvas");
    c.width = w; c.height = h;
    return c;
  }
  // Local metres east/north of (lon0, lat0) (equirectangular: fine for a few hundred km).
  function enu(lon, lat, lon0, lat0) {
    return [(lon - lon0) * M_PER_DEG * Math.cos(lat0 * Math.PI / 180), (lat - lat0) * M_PER_DEG];
  }
  function tile(api, key) {
    let img = api.tiles[key];
    if (!img) { img = api.tiles[key] = new Image(); img.src = `/tiles/${key}`; }
    return img.complete && img.naturalWidth ? img : null;
  }
  // A tag box beside (x, y). With `placed` (a list of earlier boxes) it steps
  // away from anything already drawn and adds a leader line back to (x, y).
  function label(ctx, text, x, y, color, align = "left", placed = null) {
    ctx.font = "700 22px Inter, 'Helvetica Neue', Arial, sans-serif";
    const w = ctx.measureText(text).width + 22;
    const bx = align === "left" ? x + 16 : x - 16 - w;
    const y0 = y;
    if (placed) {
      const hit = (yy) => placed.some((r) => bx < r[0] + r[2] && r[0] < bx + w && yy - 20 < r[1] + r[3] && r[1] < yy + 20);
      for (let i = 1; i <= 8 && hit(y); i++) y = y0 + Math.ceil(i / 2) * 40 * (i % 2 ? 1 : -1);
      placed.push([bx, y - 18, w, 36]);
      if (y !== y0) {
        ctx.strokeStyle = "rgba(255,255,255,.5)"; ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.moveTo(x, y0); ctx.lineTo(align === "left" ? bx : bx + w, y); ctx.stroke();
      }
    }
    ctx.fillStyle = "rgba(6, 9, 13, .78)";
    ctx.beginPath(); ctx.roundRect(bx, y - 18, w, 36, 8); ctx.fill();
    ctx.fillStyle = color; ctx.fillRect(align === "left" ? bx : bx + w - 4, y - 18, 4, 36);
    ctx.fillStyle = "#fff"; ctx.textBaseline = "middle";
    ctx.fillText(text, bx + 12, y + 1);
  }
  // The pad, or (no station location configured) the first stage position we have.
  function origin(api, site) {
    if (site.pad) return site.pad;
    for (const v of api.STAGES) {
      const tr = api.tracks[v];
      if (tr.length) return { lon: tr[0][0], lat: tr[0][1] };
      const st = api.veh(v);
      if (st && st.lat != null) return { lon: st.lon, lat: st.lat };
    }
    return null;
  }
  function waiting(ctx) {
    ctx.fillStyle = "rgba(255,255,255,.8)"; ctx.font = "700 34px Inter, Arial, sans-serif";
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText("WAITING FOR POSITION", W / 2, H / 2);
    ctx.textAlign = "left";
  }
  function stageLabel(api, v, st) {
    const [a, au] = api.U.alt(st.alt_agl || 0);
    const [s, su] = api.U.speed(st.speed || 0);
    return `${api.TITLES[v]}  ${a} ${au}  ·  ${s} ${su}`;
  }

  // ------------------------------------------------------------------ map
  // Full-screen flight map: offline imagery, both paths with glow, range rings,
  // landing estimates, smooth automatic framing.
  function mapScene(api) {
    const el = canvas();
    el.className = "scene";
    const ctx = el.getContext("2d");
    const view = { z: 12, cx: null, cy: null };
    function draw(now, dt) {
      const S = api.state(), site = (S && S.site) || {}, pad = origin(api, site);
      ctx.fillStyle = "#0a1016"; ctx.fillRect(0, 0, W, H);
      if (!pad) { waiting(ctx); return; }
      const pts = [[pad.lon, pad.lat]];
      for (const v of api.STAGES) {
        for (const p of api.tracks[v]) pts.push(p);
        const st = api.veh(v);
        if (st && st.lat != null) pts.push([st.lon, st.lat]);
        if (st && st.landing_est) pts.push([st.landing_est.lon, st.landing_est.lat]);
      }
      // Target framing: everything within the middle 60% (zoom 8..16), eased.
      let zt = 16;
      for (; zt > 8; zt -= 0.25) {
        const w = pts.map((p) => api.lonlatToWorld(p[0], p[1], zt));
        const xs = w.map((p) => p[0]), ys = w.map((p) => p[1]);
        if (Math.max(...xs) - Math.min(...xs) < W * 0.6 && Math.max(...ys) - Math.min(...ys) < H * 0.55) break;
      }
      const w0 = pts.map((p) => api.lonlatToWorld(p[0], p[1], 0));
      const tcx = (Math.min(...w0.map((p) => p[0])) + Math.max(...w0.map((p) => p[0]))) / 2;
      const tcy = (Math.min(...w0.map((p) => p[1])) + Math.max(...w0.map((p) => p[1]))) / 2;
      const k = 1 - Math.exp(-dt * 1.5);
      if (view.cx == null) { view.cx = tcx; view.cy = tcy; view.z = zt; }
      view.z += (zt - view.z) * k; view.cx += (tcx - view.cx) * k; view.cy += (tcy - view.cy) * k;
      const z = view.z, sc = 2 ** z;
      const ox = view.cx * sc - W / 2, oy = view.cy * sc - H / 2 + 60; // a little high: graphics at the bottom
      const P = (lon, lat) => { const [x, y] = api.lonlatToWorld(lon, lat, z); return [x - ox, y - oy]; };
      const map = site.map;
      if (map) {
        const tz = Math.max(map.minzoom || 0, Math.min(Math.floor(z), map.maxzoom));
        const ts = 256 * 2 ** (z - tz);
        for (let tx = Math.floor(ox / ts); tx <= Math.floor((ox + W) / ts); tx++) {
          for (let ty = Math.floor(oy / ts); ty <= Math.floor((oy + H) / ts); ty++) {
            const img = tile(api, `${tz}/${tx}/${ty}`);
            if (img) ctx.drawImage(img, tx * ts - ox, ty * ts - oy, ts + 0.5, ts + 0.5);
          }
        }
        ctx.fillStyle = "rgba(4, 10, 18, .35)"; ctx.fillRect(0, 0, W, H);
      }
      // Range rings around the pad.
      const [px, py] = P(pad.lon, pad.lat);
      const mpp = 156543.03 * Math.cos(pad.lat * Math.PI / 180) / sc;
      const unit = api.U.dist(1000)[1] === "KM" ? 1000 : 1609.344;
      ctx.lineWidth = 1.5; ctx.font = "600 16px Inter, Arial, sans-serif"; ctx.textBaseline = "bottom";
      for (const r of [1, 2, 5, 10, 20, 50]) {
        const rp = r * unit / mpp;
        if (rp < 40 || rp > W) continue;
        ctx.strokeStyle = "rgba(255,255,255,.28)"; ctx.setLineDash([6, 8]);
        ctx.beginPath(); ctx.arc(px, py, rp, 0, 7); ctx.stroke(); ctx.setLineDash([]);
        ctx.fillStyle = "rgba(255,255,255,.7)";
        ctx.fillText(`${r} ${unit === 1000 ? "KM" : "MI"}`, px + rp * 0.71 + 6, py - rp * 0.71);
      }
      ctx.strokeStyle = "#fff"; ctx.lineWidth = 3; ctx.strokeRect(px - 9, py - 9, 18, 18);
      label(ctx, "PAD", px, py, "#ffffff");
      for (const v of api.STAGES) {
        const tr = api.tracks[v], col = api.COLORS[v];
        if (tr.length > 1) {
          ctx.save();
          ctx.lineJoin = ctx.lineCap = "round";
          ctx.shadowColor = col; ctx.shadowBlur = 18;
          ctx.strokeStyle = col; ctx.lineWidth = 5;
          ctx.beginPath();
          tr.forEach((p, i) => { const [x, y] = P(p[0], p[1]); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
          ctx.stroke();
          ctx.restore();
        }
        const st = api.veh(v);
        if (st && st.landing_est) {
          const [x, y] = P(st.landing_est.lon, st.landing_est.lat);
          const r = Math.max(14, (st.landing_est.radius_m || 200) / mpp);
          ctx.strokeStyle = col; ctx.lineWidth = 2.5; ctx.setLineDash([8, 6]);
          ctx.beginPath(); ctx.arc(x, y, r, 0, 7); ctx.stroke(); ctx.setLineDash([]);
          ctx.beginPath(); ctx.moveTo(x - 8, y - 8); ctx.lineTo(x + 8, y + 8); ctx.moveTo(x + 8, y - 8);
          ctx.lineTo(x - 8, y + 8); ctx.stroke();
        }
        if (st && st.lat != null) {
          const [x, y] = P(st.lon, st.lat);
          const pulse = 10 + 4 * Math.sin(now / 250);
          ctx.fillStyle = col; ctx.globalAlpha = 0.25;
          ctx.beginPath(); ctx.arc(x, y, pulse + 8, 0, 7); ctx.fill(); ctx.globalAlpha = 1;
          ctx.beginPath(); ctx.arc(x, y, 9, 0, 7); ctx.fill();
          ctx.strokeStyle = "#fff"; ctx.lineWidth = 2.5; ctx.stroke();
          label(ctx, stageLabel(api, v, st), x, y, col, v === "booster" ? "right" : "left");
        }
      }
      // North arrow and scale bar.
      ctx.save(); ctx.translate(W - 70, 360);
      ctx.fillStyle = "rgba(6,9,13,.7)"; ctx.beginPath(); ctx.arc(0, 0, 30, 0, 7); ctx.fill();
      ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.moveTo(0, -20); ctx.lineTo(9, 10); ctx.lineTo(0, 4); ctx.lineTo(-9, 10);
      ctx.fill(); ctx.font = "700 14px Inter, Arial"; ctx.textAlign = "center"; ctx.fillText("N", 0, -30);
      ctx.restore();
    }
    return { el, draw };
  }

  // ------------------------------------------------------------------- 3D
  // The whole flight in 3D over the satellite imagery, the camera slowly orbiting.
  // Ground: WebGL textured quad with distance fog; paths, drop lines, shadows,
  // labels and the altitude pole are drawn in 2D with the same projection.
  const mat = {
    persp(fovy, aspect, n, f) {
      const t = 1 / Math.tan(fovy / 2);
      return [t / aspect, 0, 0, 0, 0, t, 0, 0, 0, 0, (f + n) / (n - f), -1, 0, 0, 2 * f * n / (n - f), 0];
    },
    lookAt(e, c, u) {
      const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
      const norm = (a) => { const l = Math.hypot(...a) || 1; return a.map((x) => x / l); };
      const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
      const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
      const z = norm(sub(e, c)), x = norm(cross(u, z)), y = cross(z, x);
      return [x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0, -dot(x, e), -dot(y, e), -dot(z, e), 1];
    },
    mul(a, b) { // column-major a*b
      const o = new Array(16).fill(0);
      for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) for (let k = 0; k < 4; k++) o[c * 4 + r] += a[k * 4 + r] * b[c * 4 + k];
      return o;
    },
  };

  function trajectoryScene(api) {
    const el = document.createElement("div");
    el.className = "scene scene-3d";
    const gl3 = canvas(), ov = canvas();
    el.append(gl3, ov);
    const ctx = ov.getContext("2d");
    const gl = gl3.getContext("webgl", { antialias: true, premultipliedAlpha: false });
    const ground = { ready: false, tex: null, half: 0, key: null };
    let prog = null, buf = null;
    if (gl) {
      const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); return s; };
      prog = gl.createProgram();
      gl.attachShader(prog, sh(gl.VERTEX_SHADER, `
        attribute vec2 p; uniform mat4 m; uniform float half; varying vec2 uv; varying float d;
        uniform vec3 eye;
        void main() { vec3 w = vec3(p * half, 0.0); uv = p * 0.5 + 0.5; d = distance(w, eye);
                      gl_Position = m * vec4(w, 1.0); }`));
      gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, `
        precision mediump float; varying vec2 uv; varying float d; uniform sampler2D t; uniform float fog;
        void main() { vec3 c = texture2D(t, vec2(uv.x, 1.0 - uv.y)).rgb * 0.82;
                      float f = clamp(d / fog, 0.0, 1.0); f = f * f;
                      gl_FragColor = vec4(mix(c, vec3(0.55, 0.68, 0.82), f), 1.0); }`));
      gl.linkProgram(prog);
      buf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    }
    // Ground texture: 8x8 map tiles around the pad stitched into one 2048 px canvas.
    function buildGround(site) {
      const map = site.map, pad = site.pad;
      const key = map && pad ? `${map.name}/${pad.lat}/${pad.lon}` : null;
      if (!gl || !key || ground.key === key) return;
      const z = Math.max(map.minzoom || 0, Math.min(12, map.maxzoom));
      const [wx, wy] = api.lonlatToWorld(pad.lon, pad.lat, z);
      const tx0 = Math.floor(wx / 256) - 4, ty0 = Math.floor(wy / 256) - 4;
      const c = canvas(2048, 2048), cx = c.getContext("2d");
      cx.fillStyle = "#6b6252"; cx.fillRect(0, 0, 2048, 2048);
      let pending = 0;
      const finish = () => {
        // Centre the quad on the pad: pad at pixel (wx - tx0*256, wy - ty0*256) of the canvas.
        const mpp = 156543.03 * Math.cos(pad.lat * Math.PI / 180) / 2 ** z;
        ground.half = 1024 * mpp;
        // quad centre relative to the pad (the pad is off-centre within its tile)
        ground.off = [-(wx - tx0 * 256 - 1024) * mpp, (wy - ty0 * 256 - 1024) * mpp];
        ground.tex = ground.tex || gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, ground.tex);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, c);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.generateMipmap(gl.TEXTURE_2D);
        ground.ready = true;
      };
      ground.key = key;
      for (let i = 0; i < 8; i++) for (let j = 0; j < 8; j++) {
        const img = new Image();
        pending++;
        img.onload = () => { cx.drawImage(img, i * 256, j * 256); if (--pending === 0) finish(); };
        img.onerror = () => { if (--pending === 0) finish(); };
        img.src = `/tiles/${z}/${tx0 + i}/${ty0 + j}`;
      }
    }
    const cam = { az: 0.9, dist: null, tgt: null };
    const FOV = 40 * Math.PI / 180, SHIFT = 0.22;
    function draw(now, dt) {
      const S = api.state(), site = (S && S.site) || {}, pad = origin(api, site);
      if (!pad) { ctx.clearRect(0, 0, W, H); waiting(ctx); return; }
      buildGround({ ...site, pad });
      // Path points in local metres (x east, y north, z up).
      const paths = {};
      let lo = [-1500, -1500, 0], hi = [1500, 1500, 3000];
      for (const v of api.STAGES) {
        paths[v] = api.tracks[v].map((p) => [...enu(p[0], p[1], pad.lon, pad.lat), p[2] || 0]);
        const st = api.veh(v);
        if (st && st.lat != null) paths[v].push([...enu(st.lon, st.lat, pad.lon, pad.lat), st.alt_agl || 0]);
        for (const q of paths[v]) for (let i = 0; i < 3; i++) { lo[i] = Math.min(lo[i], q[i]); hi[i] = Math.max(hi[i], q[i]); }
      }
      // Frame the flight so it fills ~55% of the screen height, in the clear band
      // above the lower third (the projection centre is shifted up by SHIFT).
      const tgt = [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, hi[2] * 0.5];
      const rad = Math.max((hi[0] - lo[0]) * 0.6, (hi[1] - lo[1]) * 0.6, hi[2] * 0.55) + 800;
      const want = rad / Math.tan(FOV / 2) / 0.62;
      const k = 1 - Math.exp(-dt * 0.8);
      if (!cam.tgt) { cam.tgt = tgt; cam.dist = want; }
      cam.tgt = cam.tgt.map((x, i) => x + (tgt[i] - x) * k);
      cam.dist += (want - cam.dist) * k;
      cam.az += dt * 0.07;
      const el = 0.32;
      const eye = [cam.tgt[0] + cam.dist * Math.cos(el) * Math.sin(cam.az),
                   cam.tgt[1] + cam.dist * Math.cos(el) * Math.cos(cam.az),
                   Math.max(200, cam.tgt[2] + cam.dist * Math.sin(el))];
      const far = cam.dist * 6 + 200_000;
      const P = mat.persp(FOV, W / H, Math.max(10, cam.dist * 0.02), far);
      for (let i = 0; i < 4; i++) P[i * 4 + 1] += SHIFT * P[i * 4 + 3];
      const V = mat.lookAt(eye, cam.tgt, [0, 0, 1]);
      const MVP = mat.mul(P, V);
      const proj = (q) => {
        const x = MVP[0] * q[0] + MVP[4] * q[1] + MVP[8] * q[2] + MVP[12];
        const y = MVP[1] * q[0] + MVP[5] * q[1] + MVP[9] * q[2] + MVP[13];
        const w = MVP[3] * q[0] + MVP[7] * q[1] + MVP[11] * q[2] + MVP[15];
        return w <= 1e-3 ? null : [(x / w * 0.5 + 0.5) * W, (1 - (y / w * 0.5 + 0.5)) * H, w];
      };
      // Sky + ground.
      if (gl && ground.ready) {
        gl.viewport(0, 0, W, H);
        gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
        gl.useProgram(prog);
        const T = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, ground.off[0], ground.off[1], 0, 1];
        gl.uniformMatrix4fv(gl.getUniformLocation(prog, "m"), false, new Float32Array(mat.mul(MVP, T)));
        gl.uniform1f(gl.getUniformLocation(prog, "half"), ground.half);
        gl.uniform1f(gl.getUniformLocation(prog, "fog"), Math.max(30_000, cam.dist * 3.2));
        gl.uniform3fv(gl.getUniformLocation(prog, "eye"), new Float32Array([eye[0] - ground.off[0], eye[1] - ground.off[1], eye[2]]));
        gl.bindBuffer(gl.ARRAY_BUFFER, buf);
        const loc = gl.getAttribLocation(prog, "p");
        gl.enableVertexAttribArray(loc);
        gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
        gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, ground.tex);
        gl.uniform1i(gl.getUniformLocation(prog, "t"), 0);
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      }
      ctx.clearRect(0, 0, W, H);
      if (!gl || !ground.ready) { // 2D fallback: a projected grid
        ctx.strokeStyle = "rgba(120,170,220,.25)"; ctx.lineWidth = 1;
        const g = Math.max(2000, Math.round(rad / 4 / 1000) * 1000);
        for (let i = -12; i <= 12; i++) for (const [a, b] of [[[i * g, -12 * g, 0], [i * g, 12 * g, 0]], [[-12 * g, i * g, 0], [12 * g, i * g, 0]]]) {
          const p = proj(a), q = proj(b);
          if (p && q) { ctx.beginPath(); ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]); ctx.stroke(); }
        }
      }
      const line = (pts, style, width, blur = 0) => {
        ctx.save(); ctx.strokeStyle = style; ctx.lineWidth = width; ctx.lineJoin = ctx.lineCap = "round";
        if (blur) { ctx.shadowColor = style; ctx.shadowBlur = blur; }
        ctx.beginPath();
        let on = false;
        for (const q of pts) { const p = proj(q); if (!p) { on = false; continue; } on ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]); on = true; }
        ctx.stroke(); ctx.restore();
      };
      // Altitude pole at the pad, ticks every 10,000 ft / 5 km.
      const step = api.U.alt(1)[1] === "FT" ? 3048 : 5000;
      const top = Math.max(step, Math.ceil(hi[2] / step) * step);
      line([[0, 0, 0], [0, 0, top]], "rgba(255,255,255,.55)", 2);
      // Tick labels go on the side of the pole away from the flight path.
      let lean = 0;
      for (const v of api.STAGES) for (const q of paths[v]) {
        const p = proj(q), b = proj([0, 0, q[2]]);
        if (p && b) lean += p[0] - b[0];
      }
      const leftSide = lean > 0;
      const ticks = [];
      for (let h = step; h <= top; h += step) {
        const p = proj([0, 0, h]);
        if (!p) continue;
        ctx.fillStyle = "rgba(255,255,255,.85)"; ctx.fillRect(p[0] - 6, p[1] - 1, 12, 2);
        ticks.push([p, h]);
      }
      const placed = [];
      for (const v of api.STAGES) {
        const pts = paths[v], col = api.COLORS[v];
        if (pts.length < 2) continue;
        line(pts.map((q) => [q[0], q[1], 0]), "rgba(0,0,0,.45)", 4);           // shadow on the ground
        const every = Math.max(1, Math.floor(pts.length / 14));                // drop lines
        for (let i = 0; i < pts.length; i += every) line([pts[i], [pts[i][0], pts[i][1], 0]], "rgba(255,255,255,.18)", 1);
        line(pts, col, 5, 16);
        // apogee marker
        let ai = 0;
        pts.forEach((q, i) => { if (q[2] > pts[ai][2]) ai = i; });
        const ap = proj(pts[ai]);
        if (ap && pts[ai][2] > 500 && ai < pts.length - 3) {
          const [a, u] = api.U.alt(pts[ai][2]);
          ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.moveTo(ap[0], ap[1] - 8); ctx.lineTo(ap[0] + 8, ap[1]);
          ctx.lineTo(ap[0], ap[1] + 8); ctx.lineTo(ap[0] - 8, ap[1]); ctx.fill();
          label(ctx, `APOGEE ${a} ${u}`, ap[0], ap[1], col, v === "booster" ? "right" : "left", placed);
        }
        const st = api.veh(v), cur = proj(pts[pts.length - 1]);
        if (st && cur) {
          ctx.fillStyle = col; ctx.beginPath(); ctx.arc(cur[0], cur[1], 9 + 3 * Math.sin(now / 250), 0, 7); ctx.fill();
          ctx.strokeStyle = "#fff"; ctx.lineWidth = 2.5; ctx.stroke();
          label(ctx, stageLabel(api, v, st), cur[0], cur[1], col, v === "booster" ? "right" : "left", placed);
        }
      }
      // Tick labels last, skipping any a stage tag already covers.
      ctx.font = "600 17px Inter, Arial, sans-serif"; ctx.fillStyle = "rgba(255,255,255,.85)"; ctx.textBaseline = "middle";
      ctx.textAlign = leftSide ? "right" : "left";
      for (const [p, h] of ticks) {
        const [a, u] = api.U.alt(h), txt = `${a} ${u}`, tw = ctx.measureText(txt).width;
        const x = p[0] + (leftSide ? -12 : 12), x0 = leftSide ? x - tw : x;
        if (placed.some((r) => x0 < r[0] + r[2] && r[0] < x0 + tw && p[1] - 10 < r[1] + r[3] && r[1] < p[1] + 10)) continue;
        ctx.fillText(txt, x, p[1]);
      }
      ctx.textAlign = "left";
      const pp = proj([0, 0, 0]);
      if (pp) { ctx.strokeStyle = "#fff"; ctx.lineWidth = 3; ctx.strokeRect(pp[0] - 8, pp[1] - 8, 16, 16); }
    }
    return { el, draw, webgl: !!gl };
  }

  return {
    create(name, api) {
      if (name === "scene:map") return mapScene(api);
      if (name === "scene:3d") return trajectoryScene(api);
      return null;
    },
  };
})();
