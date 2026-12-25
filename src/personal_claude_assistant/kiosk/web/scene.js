"use strict";
// The sky behind the kiosk's idle clock: a window facing the noon sun, from the horizon up to the zenith. One painter
// for the whole day: the real sun height sets the light, the weather sets clouds, rain, snow and fog, and at night the
// real stars, the Milky Way and the moon (sky.js) stand where they stand outside.
// Cheap on purpose: gradient, stars and clouds are painted into off-screen canvases once a minute; a frame is a few
// drawImage calls plus the twinkling stars or the drops. Plain 2D canvas, no WebGL, no requests.
// Pure parts (sun, weather, light, view, meteor) run under node: tests/js/scene_test.js.
(function (root) {
  const SKY = root.JarvisSky || (typeof require !== "undefined" ? require("./sky.js") : null);
  const DATA = root.JarvisSkyData || (typeof require !== "undefined" ? require("./skydata.js") : null);
  const D2R = Math.PI / 180;
  const TAU = 2 * Math.PI;
  const clamp = (x, a, b) => (x < a ? a : x > b ? b : x);
  const smooth = (a, b, x) => { const t = clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };
  const mix = (a, b, t) => a + (b - a) * t;
  const mix3 = (a, b, t) => [mix(a[0], b[0], t), mix(a[1], b[1], t), mix(a[2], b[2], t)];
  const rgba = (c, a) => "rgba(" + Math.round(c[0]) + "," + Math.round(c[1]) + "," + Math.round(c[2]) + "," + (a == null ? 1 : +a.toFixed(4)) + ")";
  function rng(seed) { // mulberry32: the same sky every time
    let a = seed >>> 0;
    return () => {
      a = (a + 0x6d2b79f5) >>> 0;
      let x = Math.imul(a ^ (a >>> 15), 1 | a);
      x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x;
      return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
    };
  }

  // ---------- where the sun is
  const minsOf = (s) => { const m = /^(\d{1,2}):(\d{2})/.exec(typeof s === "string" ? s : ""); return m ? +m[1] * 60 + +m[2] : null; };
  /** The place for the star sky: the home location (rounded by the server), else a neutral one in this time zone. */
  function place(now, sun) {
    if (sun && Number.isFinite(sun.lat) && Number.isFinite(sun.lon)) return { lat: sun.lat, lon: sun.lon, real: true };
    return { lat: 50, lon: -now.getTimezoneOffset() / 4, real: false };
  }
  /** Sun height and direction in degrees: exact with a location, else a curve through sunrise and sunset. */
  function sunAt(now, sun) {
    const at = place(now, sun);
    if (at.real && SKY) {
      const jd = SKY.julianDate(now);
      const s = SKY.sunPos(jd);
      return SKY.altAz(s.ra, s.dec, at.lat, SKY.lstDeg(jd, at.lon));
    }
    let r = minsOf(sun && sun.sunrise);
    let e = minsOf(sun && sun.sunset);
    if (r == null || e == null || r >= e) { r = 7 * 60; e = 20 * 60; }
    const m = now.getHours() * 60 + now.getMinutes() + now.getSeconds() / 60;
    const az = 180 + (m - (r + e) / 2) / 4;
    if (m >= r && m <= e) return { alt: 42 * Math.sin((Math.PI * (m - r)) / (e - r)), az };
    const night = 1440 - (e - r);
    return { alt: -42 * Math.sin((Math.PI * ((m - e + 1440) % 1440)) / night), az };
  }

  // ---------- the weather outside, from the kiosk's own glance
  const KINDS = {
    clear: { cover: 0.1 }, partly: { cover: 0.42 }, cloud: { cover: 0.8 }, fog: { cover: 0.7, fog: 1 },
    rain: { cover: 0.92, rain: 0.75 }, storm: { cover: 1, rain: 1 }, snow: { cover: 0.86, snow: 0.8 },
  };
  /** {kind, cover, rain, snow, fog}; kind = the day's sky, corrected by this hour's rain chance (a rainy day is not
   * wet all day, and a dry-looking one may have a wet hour). */
  function weather(kind, hourPct) {
    let k = KINDS[kind] ? kind : "partly";
    const pct = Number.isFinite(hourPct) ? hourPct : null;
    if (pct != null) {
      if ((k === "rain" || k === "storm" || k === "snow") && pct < 30) k = "cloud";
      else if ((k === "clear" || k === "partly" || k === "cloud") && pct >= 65) k = "rain";
    }
    const w = KINDS[k];
    return { kind: k, cover: w.cover, rain: w.rain || 0, snow: w.snow || 0, fog: w.fog || 0 };
  }

  // ---------- light: zenith, middle and horizon colour by sun height (deg)
  const LIGHT = [
    [-18, [3, 5, 13], [5, 10, 22], [11, 18, 33]],
    [-12, [4, 8, 21], [9, 16, 35], [19, 27, 48]],
    [-7, [8, 16, 39], [24, 34, 64], [66, 56, 74]],
    [-3, [14, 28, 57], [50, 58, 88], [150, 88, 74]],
    [1, [22, 44, 78], [82, 88, 112], [196, 124, 82]],
    [7, [27, 55, 86], [80, 110, 132], [184, 154, 128]],
    [16, [27, 60, 94], [66, 108, 136], [130, 156, 168]],
    [62, [26, 64, 103], [58, 106, 142], [112, 146, 164]],
  ];
  /** Colours of the sky [top, middle, horizon] for a sun height, greyed by the clouds. */
  function light(alt, cover) {
    let i = 0;
    while (i < LIGHT.length - 2 && alt > LIGHT[i + 1][0]) i++;
    const A = LIGHT[i];
    const B = LIGHT[i + 1];
    const t = clamp((alt - A[0]) / (B[0] - A[0]), 0, 1);
    const g = smooth(0.45, 1, cover || 0) * 0.72;
    return [1, 2, 3].map((n) => {
      const c = mix3(A[n], B[n], t);
      const l = (c[0] * 0.3 + c[1] * 0.55 + c[2] * 0.15) * 0.86;
      const blue = l < 40 ? 0.16 : 0.09; // grey nights keep a little blue
      return mix3(c, [l * (1 - blue), l, l * (1 + blue * 1.6)], g);
    });
  }
  /** How much of the stars shows (0..1): they come out between civil and astronomical dusk. */
  const starlight = (alt) => 1 - smooth(-13, -5, alt);

  // ---------- the view: stereographic, centred 42 deg up in the direction of the noon sun
  const VIEW_ALT = 42;
  const vec = (alt, az) => [Math.cos(alt * D2R) * Math.sin(az * D2R), Math.cos(alt * D2R) * Math.cos(az * D2R), Math.sin(alt * D2R)]; // east, north, up
  function view(w, h, lat) {
    const az = lat < 0 ? 0 : 180;
    const f = vec(VIEW_ALT, az);
    const r = vec(0, az + 90);
    const u = vec(VIEW_ALT + 90, az);
    const s = (0.47 * h) / (2 * Math.tan((VIEW_ALT * D2R) / 2)); // the horizon lies just above the lower edge
    const project = (v) => {
      const k = (2 * s) / (1 + Math.max(-0.98, v[0] * f[0] + v[1] * f[1] + v[2] * f[2]));
      return [w / 2 + k * (v[0] * r[0] + v[1] * r[1] + v[2] * r[2]), h / 2 - k * (v[0] * u[0] + v[1] * u[1] + v[2] * u[2])];
    };
    return { project, at: (alt, a) => project(vec(alt, a)), behind: (v) => v[0] * f[0] + v[1] * f[1] + v[2] * f[2] < -0.35 };
  }

  // ---------- a shooting star now and then (on average every four minutes, about a second long)
  const SLOT = 75;
  function meteor(t) {
    const n = Math.floor(t / SLOT);
    const r = rng(n * 7919 + 101);
    if (r() > 0.31) return null;
    const start = n * SLOT + 5 + r() * (SLOT - 10);
    const dur = 0.8 + r() * 0.5;
    const p = (t - start) / dur;
    const left = r() < 0.5;
    const m = { x: left ? 0.12 + r() * 0.22 : 0.66 + r() * 0.22, y: 0.06 + r() * 0.24, ang: (left ? 22 + r() * 22 : 136 + r() * 22) * D2R, len: 0.2 + r() * 0.16, start, dur };
    return p < 0 || p > 1 ? null : { ...m, p };
  }

  // ---------- star field: faint stars and the Milky Way, fixed on the sky (equatorial unit vectors)
  const GAL = [[-0.0548756, 0.4941094, -0.8676661], [-0.8734371, -0.4448296, -0.1980764], [-0.4838350, 0.7469822, 0.4559838]]; // galactic -> J2000
  const galactic = (l, b) => {
    const v = [Math.cos(b) * Math.cos(l), Math.cos(b) * Math.sin(l), Math.sin(b)];
    return GAL.map((q) => q[0] * v[0] + q[1] * v[1] + q[2] * v[2]);
  };
  let field = null;
  function starField() {
    if (field) return field;
    const r = rng(20261216);
    const gauss = () => Math.sqrt(-2 * Math.log(1 - r() * 0.9999)) * Math.cos(TAU * r());
    const stars = [];
    for (let i = 0; i < 2600; i++) {
      let v;
      if (i % 5 < 3) v = galactic(r() * TAU, gauss() * 0.17);
      else { const z = r() * 2 - 1; const a = r() * TAU; const q = Math.sqrt(1 - z * z); v = [q * Math.cos(a), q * Math.sin(a), z]; }
      const m = Math.pow(r(), 2.6); // many faint ones, few brighter ones
      const c = r();
      stars.push({ v, m, c: c < 0.22 ? [255, 214, 176] : c < 0.5 ? [255, 244, 228] : c < 0.8 ? [214, 228, 255] : [176, 204, 255] });
    }
    const haze = [];
    for (let i = 0; i < 520; i++) {
      const l = r() * TAU;
      const core = Math.pow(0.5 + 0.5 * Math.cos(l), 1.6); // brighter and wider towards the galactic centre
      const clump = 0.55 + 0.45 * Math.sin(l * 7 + 1.3) * Math.sin(l * 3 + 0.4);
      haze.push({ v: galactic(l, gauss() * (0.055 + 0.05 * core)), size: 0.05 + r() * 0.09 + 0.05 * core, a: (0.06 + 0.11 * core) * clump, c: r() < 0.35 + 0.3 * core ? 1 : 0 });
    }
    for (let i = 0; i < 90; i++) { // the dark rift along the middle
      const l = (r() - 0.35) * 2.6;
      haze.push({ v: galactic(l, 0.012 + 0.03 * Math.sin(l * 4) + gauss() * 0.014), size: 0.035 + r() * 0.05, a: 0.2, c: 2 });
    }
    field = { stars, haze };
    return field;
  }
  /** Equatorial unit vector -> [east, north, up] for a latitude and the local sidereal time (deg). */
  function horizon(lat, lst) {
    const s = Math.sin(lst * D2R);
    const c = Math.cos(lst * D2R);
    const p = Math.sin(lat * D2R);
    const q = Math.cos(lat * D2R);
    return (v) => {
      const x = v[0] * c + v[1] * s; // towards the meridian
      const y = -v[0] * s + v[1] * c; // east
      return [y, v[2] * q - x * p, v[2] * p + x * q];
    };
  }

  // ---------- clouds: one tileable density field, coloured for the light of the minute
  const CW = 768;
  const CH = 288;
  let density = null;
  function clouds() {
    if (density) return density;
    const r = rng(4711);
    const G = 64;
    const grid = Float32Array.from({ length: G * G }, () => r());
    const val = (x, y, px, py) => { // value noise, periodic in x (px) and y (py)
      const xi = Math.floor(x);
      const yi = Math.floor(y);
      const fx = x - xi;
      const fy = y - yi;
      const sx = fx * fx * (3 - 2 * fx);
      const sy = fy * fy * (3 - 2 * fy);
      const g = (a, b) => grid[((((b % py) + py) % py) % G) * G + ((((a % px) + px) % px) % G)];
      return mix(mix(g(xi, yi), g(xi + 1, yi), sx), mix(g(xi, yi + 1), g(xi + 1, yi + 1), sx), sy);
    };
    const fbm = (x, y, px, py, oct) => {
      let a = 0.5;
      let s = 0;
      let n = 0;
      for (let i = 0; i < oct; i++) { s += a * val(x, y, px, py); n += a; a *= 0.53; x *= 2; y *= 2; px *= 2; py *= 2; }
      return s / n;
    };
    const make = (fx, fy, warp, oct) => {
      const d = new Float32Array(CW * CH);
      for (let y = 0; y < CH; y++) {
        for (let x = 0; x < CW; x++) {
          const u = (x / CW) * fx;
          const v = (y / CH) * fy;
          const wx = fbm(u + 3, v + 5, fx, fy, 2) - 0.5;
          const wy = fbm(u + 7, v + 1, fx, fy, 2) - 0.5;
          d[y * CW + x] = fbm(u + warp * wx, v + warp * wy, fx, fy, oct);
        }
      }
      return d;
    };
    density = { low: make(7, 5, 0.55, 6), high: make(4, 14, 0.9, 5) };
    return density;
  }
  /** Paint a density field into a canvas: `cut` = where clouds begin, lit from above by `hi`, shaded with `lo`. */
  function cloudTile(cv, d, cut, soft, hi, lo, alpha, fadeTop, fadeBottom) {
    cv.width = CW;
    cv.height = CH;
    const c = cv.getContext("2d");
    const im = c.createImageData(CW, CH);
    const p = im.data;
    for (let y = 0; y < CH; y++) {
      const e = smooth(0, fadeTop, y / CH) * (1 - smooth(1 - fadeBottom, 1, y / CH));
      const up = Math.max(0, y - 9) * CW;
      for (let x = 0; x < CW; x++) {
        const i = y * CW + x;
        const q = d[i];
        const a = clamp((q - cut) / soft, 0, 1);
        if (a <= 0 || e <= 0) continue;
        const s = clamp(0.62 + (q - d[up + x]) * 3.4 - a * 0.28, 0, 1); // thinner above = lit from above
        const o = i * 4;
        p[o] = lo[0] + (hi[0] - lo[0]) * s;
        p[o + 1] = lo[1] + (hi[1] - lo[1]) * s;
        p[o + 2] = lo[2] + (hi[2] - lo[2]) * s;
        p[o + 3] = 255 * a * a * (3 - 2 * a) * e * alpha;
      }
    }
    c.putImageData(im, 0, 0);
  }

  // ---------- the moon: earthshine, the lit part in its real shape, a few soft maria
  const MARIA = [[-0.3, -0.38, 0.3, 0.24], [0.2, -0.32, 0.24, 0.2], [0.42, -0.04, 0.2, 0.24], [-0.46, 0.06, 0.24, 0.36], [0.02, -0.02, 0.18, 0.12], [-0.18, 0.4, 0.18, 0.13]];
  function moonDisc(c, x, y, rm, ang, k, alpha) {
    c.save();
    c.translate(x, y);
    c.globalAlpha = alpha;
    const g = c.createRadialGradient(0, 0, rm * 0.8, 0, 0, rm * 9);
    g.addColorStop(0, rgba([196, 212, 238], 0.1 + 0.2 * k));
    g.addColorStop(0.25, rgba([150, 176, 216], 0.03 + 0.07 * k));
    g.addColorStop(1, rgba([120, 150, 200], 0));
    c.fillStyle = g;
    c.fillRect(-rm * 9, -rm * 9, rm * 18, rm * 18);
    c.fillStyle = "#10192a";
    c.beginPath(); c.arc(0, 0, rm, 0, TAU); c.fill();
    c.fillStyle = "rgba(96,114,146,.22)"; // earthshine
    c.beginPath(); c.arc(0, 0, rm, 0, TAU); c.fill();
    if (k > 0.012) {
      c.rotate(ang);
      c.beginPath();
      c.arc(0, 0, rm, -Math.PI / 2, Math.PI / 2, false); // the lit limb
      const rx = rm * Math.abs(1 - 2 * k);
      if (k < 0.5) c.ellipse(0, 0, rx, rm, 0, Math.PI / 2, -Math.PI / 2, true); // crescent
      else c.ellipse(0, 0, rx, rm, 0, Math.PI / 2, (3 * Math.PI) / 2, false); // gibbous
      c.closePath();
      c.clip();
      const b = c.createRadialGradient(rm * 0.35, 0, rm * 0.1, 0, 0, rm * 1.05);
      b.addColorStop(0, "#efe9da");
      b.addColorStop(1, "#c9c6bd");
      c.fillStyle = b;
      c.fillRect(-rm, -rm, 2 * rm, 2 * rm);
      c.rotate(-ang);
      MARIA.forEach(([mx, my, a, d]) => { // blurred seas
        c.save();
        c.translate(mx * rm, my * rm);
        c.scale(a * rm * 1.5, d * rm * 1.5);
        const q = c.createRadialGradient(0, 0, 0.1, 0, 0, 1);
        q.addColorStop(0, "rgba(96,102,116,.42)");
        q.addColorStop(0.55, "rgba(96,102,116,.26)");
        q.addColorStop(1, "rgba(96,102,116,0)");
        c.fillStyle = q;
        c.fillRect(-1, -1, 2, 2);
        c.restore();
      });
    }
    c.restore();
  }

  // ---------- painter
  const PAD = 24; // the whole sky drifts a little against burn-in: painted this much larger
  function create(newCanvas) {
    const make = newCanvas || (() => document.createElement("canvas"));
    const base = make();
    const far = make();
    const near = make();
    const land = make();
    const dot = make();
    const grain = make();
    let key = "";
    let S = null; // what the last base holds
    const drops = (() => { const r = rng(99); return Array.from({ length: 130 }, () => ({ x: r(), y: r(), z: r(), s: r() })); })();

    function sprites() { // a soft round dot, and grain that hides the steps in dark gradients
      dot.width = dot.height = 96;
      let c = dot.getContext("2d");
      const g = c.createRadialGradient(48, 48, 0, 48, 48, 48);
      g.addColorStop(0, "rgba(255,255,255,1)");
      g.addColorStop(0.16, "rgba(255,255,255,.5)");
      g.addColorStop(0.42, "rgba(255,255,255,.14)");
      g.addColorStop(1, "rgba(255,255,255,0)");
      c.fillStyle = g;
      c.fillRect(0, 0, 96, 96);
      grain.width = grain.height = 160;
      c = grain.getContext("2d");
      const im = c.createImageData(160, 160);
      const r = rng(5);
      for (let i = 0; i < im.data.length; i += 4) { im.data[i] = im.data[i + 1] = im.data[i + 2] = 255; im.data[i + 3] = Math.floor(r() * 5); }
      c.putImageData(im, 0, 0);
    }
    const tints = {};
    function tinted(name, col) { // the soft dot in another colour
      if (tints[name]) return tints[name];
      const cv = make();
      cv.width = cv.height = 96;
      const c = cv.getContext("2d");
      c.drawImage(dot, 0, 0);
      c.globalCompositeOperation = "source-in";
      c.fillStyle = rgba(col);
      c.fillRect(0, 0, 96, 96);
      tints[name] = cv;
      return cv;
    }

    function build(w, h, o, sun) {
      if (!dot.width || dot.width !== 96) sprites();
      const at = place(o.now, o.sun);
      const W = w + 2 * PAD;
      const H = h + 2 * PAD;
      const k = h / 800;
      const wx = o.weather;
      const V = view(W, H, at.lat);
      const stars = starlight(sun.alt) * (1 - 0.72 * smooth(0.35, 1, wx.cover)) * (1 - 0.6 * wx.fog);
      const col = light(sun.alt, wx.cover);
      const day = smooth(-6, 8, sun.alt);
      base.width = W;
      base.height = H;
      const c = base.getContext("2d");
      let g = c.createLinearGradient(0, 0, 0, H);
      g.addColorStop(0, rgba(col[0]));
      g.addColorStop(0.3, rgba(mix3(col[0], col[1], 0.42)));
      g.addColorStop(0.68, rgba(col[1]));
      g.addColorStop(1, rgba(col[2]));
      c.fillStyle = g;
      c.fillRect(0, 0, W, H);

      const [sx, sy] = V.at(clamp(sun.alt, -8, 90), sun.az);
      const gx = clamp(sx, -0.15 * W, 1.15 * W);
      const clearness = 1 - 0.85 * smooth(0.35, 1, wx.cover);
      const glow = (x, y, rx, ry, stops) => {
        c.save();
        c.translate(x, y);
        c.scale(rx / ry, 1);
        const q = c.createRadialGradient(0, 0, 0, 0, 0, ry);
        stops.forEach(([p, cc, a]) => q.addColorStop(p, rgba(cc, a)));
        c.fillStyle = q;
        c.fillRect(-ry, -ry, 2 * ry, 2 * ry);
        c.restore();
      };
      const low = smooth(-13, -2, sun.alt) * (1 - smooth(3, 15, sun.alt)); // dawn and dusk: warmth along the horizon
      if (low > 0.01) {
        glow(gx, H * 0.99, W * 0.75, H * 0.52, [[0, [255, 158, 92], 0.5 * low * (0.3 + 0.7 * clearness)], [0.45, [226, 104, 84], 0.2 * low * clearness], [1, [150, 70, 100], 0]]);
        glow(W / 2, H * 0.62, W * 0.95, H * 0.4, [[0, [196, 104, 132], 0.1 * low * clearness], [1, [120, 80, 140], 0]]);
      }

      const twinkle = [];
      let moon = null;
      let body = null; // the sun or the moon on the picture (0..1): the clock keeps out of its way
      if (stars > 0.01) {
        const jd = SKY.julianDate(o.now);
        const lst = SKY.lstDeg(jd, at.lon);
        const turn = horizon(at.lat, lst);
        const sky = SKY.buildSky(o.now, at.lat, at.lon);
        moon = sky.moon;
        const F = starField();
        const wash = 1 - 0.55 * (moon.alt > 0 ? moon.fraction : 0); // moonlight hides the faint ones
        const cool = tinted("cool", [150, 178, 232]);
        const warm = tinted("warm", [232, 206, 186]);
        const dark = tinted("dark", col[0].map((x) => x * 0.8));
        F.haze.forEach((q) => {
          const v = turn(q.v);
          if (v[2] < -0.12 || V.behind(v)) return;
          const [x, y] = V.project(v);
          const r = q.size * H * 1.25;
          if (x < -r || x > W + r || y < -r || y > H + r) return;
          c.globalAlpha = q.a * stars * wash * clamp(0.25 + v[2] * 2.2, 0, 1) * (q.c === 2 ? 1 : 1.25);
          c.drawImage(q.c === 2 ? dark : q.c ? warm : cool, x - r, y - r, 2 * r, 2 * r);
        });
        F.stars.forEach((q) => {
          const v = turn(q.v);
          if (v[2] < 0.01 || V.behind(v)) return;
          const [x, y] = V.project(v);
          if (x < 0 || x > W || y < 0 || y > H) return;
          const r = (0.42 + 0.85 * q.m) * Math.max(1, k * 1.05);
          c.globalAlpha = (0.24 + 0.56 * q.m) * stars * wash * clamp(0.2 + v[2] * 3, 0, 1);
          c.fillStyle = rgba(q.c);
          c.fillRect(x - r, y - r, 2 * r, 2 * r);
        });
        const pos = new Map();
        sky.stars.forEach((s) => { const v = vec(s.alt, s.az); if (s.vis && !V.behind(v)) pos.set(s.name, V.project(v)); });
        if (o.lines !== false) {
          c.globalAlpha = 0.2 * stars;
          c.strokeStyle = "#8fb2d6";
          c.lineWidth = Math.max(1, 1.1 * k);
          c.beginPath();
          DATA.CONSTELLATIONS.forEach((z) => z.lines.forEach(([a, b]) => {
            const A = pos.get(a);
            const B = pos.get(b);
            if (!A || !B) return;
            const L = Math.hypot(B[0] - A[0], B[1] - A[1]) || 1;
            const cut = Math.min(9 * k, L / 3); // the line stops short of its stars
            const ux = ((B[0] - A[0]) / L) * cut;
            const uy = ((B[1] - A[1]) / L) * cut;
            c.moveTo(A[0] + ux, A[1] + uy);
            c.lineTo(B[0] - ux, B[1] - uy);
          }));
          c.stroke();
        }
        sky.stars.forEach((s, i) => {
          const P = pos.get(s.name);
          if (!P || P[0] < -40 || P[0] > W + 40 || P[1] < -40 || P[1] > H + 40) return;
          const cc = SKY.bvColor(s.bv);
          const haze = clamp(0.3 + s.alt / 12, 0.3, 1);
          const a = clamp(0.5 + (3 - s.mag) * 0.2, 0.3, 1) * haze * stars;
          const r = Math.max(1, (2.7 - 0.5 * s.mag) * k);
          if (s.mag < 2.1) { // a soft halo in the star's own colour
            const R = r * (s.mag < 0.6 ? 11 : 8);
            c.globalAlpha = a * (s.mag < 0.6 ? 0.6 : 0.42);
            c.drawImage(tinted("s" + Math.round(s.bv * 4), cc), P[0] - R, P[1] - R, 2 * R, 2 * R);
          }
          twinkle.push({ x: P[0], y: P[1], r, a, col: rgba(cc), f: 0.7 + (i % 7) * 0.16, ph: i * 1.7, d: s.mag < 1.5 ? 0.3 : 0.2 });
          if (o.names && at.real && s.mag < 1.6) {
            c.globalAlpha = 0.42 * stars;
            c.fillStyle = "#a9bccd";
            c.font = "500 " + Math.round(14 * k) + "px Manrope, sans-serif";
            c.fillText(s.name, P[0] + r + 7 * k, P[1] + 5 * k);
          }
        });
        if (moon.vis && moon.alt > -1) {
          const jm = SKY.moonPos(jd);
          const ph = SKY.moonPhase(jd);
          const tip = SKY.offset(jm.ra, jm.dec, ph.limb, 1);
          const a0 = SKY.altAz(jm.ra, jm.dec, at.lat, lst);
          const a1 = SKY.altAz(tip.ra, tip.dec, at.lat, lst);
          const P = V.at(a0.alt, a0.az);
          const Q = V.at(a1.alt, a1.az);
          if (stars > 0.3 && wx.cover < 0.75) body = [(P[0] - PAD) / w, (P[1] - PAD) / h];
          if (!V.behind(vec(a0.alt, a0.az))) moonDisc(c, P[0], P[1], 0.03 * h, Math.atan2(Q[1] - P[1], Q[0] - P[0]), ph.fraction, Math.min(1, 0.25 + stars) * (0.9 - 0.25 * smooth(0.5, 1, wx.cover)));
        }
      }

      c.globalAlpha = 1;
      if (sun.alt > -3) { // the sun: a wide soft light, a small disc only in clear air
        const up = smooth(-3, 2, sun.alt);
        const warmth = 1 - smooth(4, 22, sun.alt);
        const cc = mix3([255, 246, 224], [255, 178, 108], warmth);
        const f = up * (0.25 + 0.75 * clearness);
        glow(sx, sy, H * 0.95, H * 0.95, [[0, cc, 0.4 * f], [0.12, cc, 0.24 * f], [0.42, cc, 0.08 * f], [1, cc, 0]]);
        if (clearness > 0.4) body = [(sx - PAD) / w, (sy - PAD) / h];
        if (clearness > 0.4) glow(sx, sy, H * 0.05, H * 0.05, [[0, [255, 252, 240], 0.9 * f], [0.55, cc, 0.7 * f], [0.75, cc, 0.24 * f], [1, cc, 0]]);
      }
      c.fillStyle = c.createPattern(grain, "repeat");
      c.fillRect(0, 0, W, H);

      // clouds of this minute: white by day, rose at low sun, slate at night
      const D = clouds();
      const nightHi = moon && moon.alt > 0 ? mix3([30, 38, 54], [64, 78, 102], moon.fraction) : [27, 34, 49];
      let hi = mix3(nightHi, [206, 217, 224], day);
      let lo = mix3([9, 13, 22], [104, 126, 146], day);
      hi = mix3(hi, [236, 160, 128], low * 0.75 * (0.12 + 0.88 * clearness));
      lo = mix3(lo, [84, 66, 94], low * 0.6 * (0.2 + 0.8 * clearness));
      const gloom = smooth(0.7, 1, wx.cover) * 0.34;
      hi = hi.map((x) => x * (1 - gloom));
      lo = lo.map((x) => x * (1 - gloom * 0.9));
      const solid = mix(0.8, 0.94, day);
      cloudTile(far, D.high, mix(0.6, 0.3, wx.cover), 0.34, mix3(hi, col[1], 0.25), mix3(lo, col[1], 0.45), mix(0.3, 0.75, wx.cover) * solid, 0.35, 0.3);
      cloudTile(near, D.low, mix(0.72, 0.24, wx.cover), mix(0.2, 0.34, wx.cover), hi, lo, solid * mix(0.75, 0.95, wx.cover), 0.22, 0.42);

      // two quiet ridges far away, so the sky has a ground
      const LH = Math.round(H * 0.16);
      land.width = W;
      land.height = LH;
      const e = land.getContext("2d");
      const ridge = (seed, y0, amp, top, foot) => {
        const r = rng(seed);
        const ph = [r() * 9, r() * 9, r() * 9];
        const q = e.createLinearGradient(0, LH * (y0 - amp), 0, LH);
        q.addColorStop(0, rgba(top));
        q.addColorStop(1, rgba(foot));
        e.fillStyle = q;
        e.beginPath();
        e.moveTo(0, LH);
        for (let x = 0; x <= W; x += 6) {
          const u = x / W;
          e.lineTo(x, LH * (y0 - amp * (0.55 * Math.sin(u * 4.1 + ph[0]) + 0.3 * Math.sin(u * 9.7 + ph[1]) + 0.12 * Math.sin(u * 23 + ph[2]))));
        }
        e.lineTo(W, LH);
        e.fill();
      };
      const ground = mix3([4, 7, 13], [26, 42, 50], day);
      ridge(3, 0.55, 0.24, mix3(ground, col[2], 0.42 + 0.2 * wx.fog), mix3(ground, col[2], 0.72));
      ridge(8, 0.8, 0.16, mix3(ground, col[2], 0.2 + 0.2 * wx.fog), mix3(ground, col[2], 0.05 + 0.2 * wx.fog));

      S = { W, H, k, stars, twinkle, day, low, col, wx, body, alt: sun.alt };
    }

    /** Paint one frame. o = {now: Date, sun: glance.sun, weather: weather(), alt: force a sun height, names, lines}. */
    function paint(c, w, h, t, o) {
      const real = sunAt(o.now, o.sun);
      const sun = o.alt == null ? real : { alt: o.alt, az: real.az };
      const nk = [Math.floor(o.now.getTime() / 60000), w, h, o.alt, o.weather.kind, o.names, o.sun && o.sun.lat, o.sun && o.sun.lon, o.sun && o.sun.sunrise].join("|");
      if (nk !== key) { key = nk; build(w, h, o, sun); }
      const { k, wx, stars, col, day } = S;
      // whole pixels: stars stay sharp, a step every few seconds is not seen
      const dx = Math.round(-PAD + 14 * k * Math.sin(t / 131));
      const dy = Math.round(-PAD + 9 * k * Math.cos(t / 173));
      c.globalAlpha = 1;
      c.drawImage(base, dx, dy);
      if (stars > 0.01) {
        S.twinkle.forEach((s) => {
          c.globalAlpha = s.a * (1 - s.d + s.d * Math.sin(t * s.f + s.ph));
          c.fillStyle = s.col;
          c.beginPath(); c.arc(s.x + dx, s.y + dy, s.r, 0, TAU); c.fill();
        });
        const m = wx.cover < 0.6 && stars > 0.8 ? meteor(t) : null;
        if (m) {
          const q = m.p * m.len * w;
          const tail = Math.min(q, 0.09 * w);
          const x = m.x * w + Math.cos(m.ang) * q;
          const y = m.y * h + Math.sin(m.ang) * q;
          const g = c.createLinearGradient(x, y, x - Math.cos(m.ang) * tail, y - Math.sin(m.ang) * tail);
          g.addColorStop(0, "rgba(232,242,255,.9)");
          g.addColorStop(1, "rgba(160,196,255,0)");
          c.globalAlpha = Math.sin(Math.PI * m.p) * 0.85;
          c.strokeStyle = g;
          c.lineWidth = 1.8 * k;
          c.lineCap = "round";
          c.beginPath(); c.moveTo(x, y); c.lineTo(x - Math.cos(m.ang) * tail, y - Math.sin(m.ang) * tail); c.stroke();
        }
      }
      c.globalAlpha = 1;
      const band = (cv, y, bh, bw, speed) => {
        const off = ((t * speed * k) % bw + bw) % bw;
        for (let x = -off; x < w; x += bw) c.drawImage(cv, x, y, bw + 1, bh);
      };
      band(far, h * 0.02 + dy + PAD, h * 0.95, w * 1.7, 2.2);
      if (wx.cover > 0.05) band(near, -h * 0.12 + dy + PAD, h * 1.02, w * 1.9, 5);
      c.drawImage(land, dx, h - S.H * 0.16 + 10 * k + (dy + PAD) * 0.4);
      if (wx.fog || wx.rain || wx.snow) { // haze that lies on the ground
        const f = Math.max(wx.fog * 0.8, 0.36 * wx.rain, 0.42 * wx.snow);
        const mist = mix3(col[2], [150, 162, 172], 0.4 * day).map((x) => x * (1 - 0.14 * wx.fog));
        const g = c.createLinearGradient(0, h * (wx.fog ? 0 : 0.5), 0, h);
        g.addColorStop(0, rgba(mist, wx.fog * 0.42));
        g.addColorStop(1, rgba(mist, f));
        c.fillStyle = g;
        c.fillRect(0, 0, w, h);
      }
      if (wx.rain) {
        [[0, 80, 0.55, 0.16], [80, 130, 1, 0.24]].forEach(([a, b, z, al]) => {
          c.globalAlpha = al * mix(0.65, 1, day);
          c.strokeStyle = "#cfdeea";
          c.lineWidth = Math.max(1, 1.5 * z * k);
          c.beginPath();
          for (let i = a; i < b * (0.55 + 0.45 * wx.rain); i++) {
            const d = drops[i];
            const len = (26 + 20 * d.s) * z * k;
            const y = ((d.y * (h + 80) + t * (430 + 150 * d.s) * z * k) % (h + 80)) - 40;
            const x = ((((d.x * w - y * 0.1) % w) + w) % w);
            c.moveTo(x, y);
            c.lineTo(x + len * 0.1, y - len);
          }
          c.stroke();
        });
      }
      if (wx.snow) {
        const flake = tinted("flake", [226, 238, 252]);
        drops.forEach((d, i) => {
          const z = 0.35 + 0.65 * d.z * d.z;
          const y = ((d.y * (h + 40) + t * (16 + 26 * z) * k) % (h + 40)) - 20;
          const x = ((d.x * w + Math.sin(t * 0.35 * (0.6 + d.s) + i) * 22 * k * z + t * 5 * k * z) % (w + 20)) - 10;
          const r = (3 + 12 * z * z) * k;
          c.globalAlpha = (0.3 + 0.55 * z) * mix(0.5, 0.95, day);
          c.drawImage(flake, x - r, y - r, 2 * r, 2 * r);
        });
      }
      c.globalAlpha = 1;
    }
    /** Frames a second this sky needs now: drops move, a shooting star is quick, the rest barely changes. */
    function fps(t, o) {
      if (o.weather.rain || o.weather.snow) return 24;
      if (S && S.stars > 0.8 && o.weather.cover < 0.6 && (meteor(t) || meteor(t + 0.12))) return 30;
      return 10;
    }
    /** Prepare the slow parts (cloud and star fields) ahead of the first frame. */
    function warm() { clouds(); starField(); }
    return { paint, fps, warm, get state() { return S; } };
  }

  const api = { place, sunAt, weather, light, starlight, view, meteor, horizon, starField, rng, create };
  root.JarvisScene = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
