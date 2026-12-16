"use strict";
// Real night sky for the kiosk idle screen: the stars, constellation lines and the moon (with its real phase) as
// they stand over the home location right now. Pure math (Julian date, sidereal time, RA/Dec -> alt/az,
// stereographic projection, low-precision sun and moon) runs under node: tests/js/sky_test.js.
// Needs skydata.js (the catalogue). draw() is the only browser-facing part: a 2D canvas context and a size.
(function (root) {
  const D2R = Math.PI / 180;
  const R2D = 180 / Math.PI;
  const norm360 = (x) => ((x % 360) + 360) % 360;
  const DATA = root.JarvisSkyData || (typeof require !== "undefined" ? require("./skydata.js") : null);

  /** Julian date of a Date (or ms since 1970). */
  function julianDate(d) {
    const ms = d instanceof Date ? d.getTime() : d;
    return ms / 86400000 + 2440587.5;
  }
  /** Local mean sidereal time in degrees (east longitude positive). */
  function lstDeg(jd, lonDeg) {
    return norm360(280.46061837 + 360.98564736629 * (jd - 2451545) + lonDeg);
  }
  /** RA (hours) / Dec (deg) -> {alt, az} in degrees (az from north through east) for lat, and LST in degrees. */
  function altAz(raH, decDeg, latDeg, lst) {
    const H = (lst - raH * 15) * D2R;
    const d = decDeg * D2R;
    const p = latDeg * D2R;
    const sinAlt = Math.sin(d) * Math.sin(p) + Math.cos(d) * Math.cos(p) * Math.cos(H);
    const alt = Math.asin(Math.max(-1, Math.min(1, sinAlt)));
    const az = Math.atan2(Math.sin(H), Math.cos(H) * Math.sin(p) - Math.tan(d) * Math.cos(p)) + Math.PI;
    return { alt: alt * R2D, az: norm360(az * R2D) };
  }
  /** Looking up with north at the top (east is left): stereographic, zenith at (0, 0), horizon at radius 1. */
  function project(alt, az) {
    const z = (90 - alt) * D2R;
    const r = Math.tan(z / 2); // 1 at the horizon
    return { x: -r * Math.sin(az * D2R), y: -r * Math.cos(az * D2R), r };
  }

  /** Sun: {ra (h), dec (deg), lon (ecliptic deg)}; Meeus / Almanac low precision (about 0.01 deg). */
  function sunPos(jd) {
    const n = jd - 2451545;
    const L = norm360(280.46 + 0.9856474 * n);
    const g = norm360(357.528 + 0.9856003 * n) * D2R;
    const lam = (L + 1.915 * Math.sin(g) + 0.02 * Math.sin(2 * g)) * D2R;
    const eps = (23.439 - 0.0000004 * n) * D2R;
    return {
      ra: (norm360(Math.atan2(Math.cos(eps) * Math.sin(lam), Math.cos(lam)) * R2D)) / 15,
      dec: Math.asin(Math.sin(eps) * Math.sin(lam)) * R2D,
      lon: norm360(lam * R2D),
    };
  }
  /** Moon: {ra (h), dec (deg)}; Astronomical Almanac low-precision series (about 0.3 deg), geocentric. */
  function moonPos(jd) {
    const T = (jd - 2451545) / 36525;
    const s = (a, b) => Math.sin((a + b * T) * D2R);
    const lam = (218.32 + 481267.881 * T + 6.29 * s(135.0, 477198.87) - 1.27 * s(259.3, -413335.36) + 0.66 * s(235.7, 890534.22) + 0.21 * s(269.9, 954397.7) - 0.19 * s(357.5, 35999.05) - 0.11 * s(186.5, 966404.05)) * D2R;
    const bet = (5.13 * s(93.3, 483202.03) + 0.28 * s(228.2, 960400.87) - 0.28 * s(318.3, 6003.18) - 0.17 * s(217.6, -407332.2)) * D2R;
    const eps = (23.439 - 0.013 * T) * D2R;
    const x = Math.cos(bet) * Math.cos(lam);
    const y = Math.cos(eps) * Math.cos(bet) * Math.sin(lam) - Math.sin(eps) * Math.sin(bet);
    const z = Math.sin(eps) * Math.cos(bet) * Math.sin(lam) + Math.cos(eps) * Math.sin(bet);
    return { ra: norm360(Math.atan2(y, x) * R2D) / 15, dec: Math.asin(z) * R2D };
  }
  /** Moon phase: fraction lit 0..1, waxing (true until full), and the bright limb's position angle (deg, from
   * celestial north through east) i.e. the direction of the sun as seen from the moon. */
  function moonPhase(jd) {
    const m = moonPos(jd);
    const s = sunPos(jd);
    const a1 = s.ra * 15 * D2R;
    const a2 = m.ra * 15 * D2R;
    const d1 = s.dec * D2R;
    const d2 = m.dec * D2R;
    const cosPsi = Math.sin(d1) * Math.sin(d2) + Math.cos(d1) * Math.cos(d2) * Math.cos(a1 - a2);
    const fraction = (1 - cosPsi) / 2;
    const limb = Math.atan2(Math.cos(d1) * Math.sin(a1 - a2), Math.sin(d1) * Math.cos(d2) - Math.cos(d1) * Math.sin(d2) * Math.cos(a1 - a2));
    const elong = norm360((moonLon(jd) - s.lon)); // 0 new, 180 full
    return { fraction, waxing: elong < 180, limb: norm360(limb * R2D), elongation: elong };
  }
  function moonLon(jd) {
    const T = (jd - 2451545) / 36525;
    const s = (a, b) => Math.sin((a + b * T) * D2R);
    return norm360(218.32 + 481267.881 * T + 6.29 * s(135.0, 477198.87) - 1.27 * s(259.3, -413335.36) + 0.66 * s(235.7, 890534.22) + 0.21 * s(269.9, 954397.7) - 0.19 * s(357.5, 35999.05) - 0.11 * s(186.5, 966404.05));
  }
  /** The point `step` degrees from (ra h, dec deg) towards position angle `pa` (deg from north through east). */
  function offset(raH, decDeg, pa, step) {
    const d = decDeg * D2R;
    const e = step * D2R;
    const c = pa * D2R;
    const dec2 = Math.asin(Math.sin(d) * Math.cos(e) + Math.cos(d) * Math.sin(e) * Math.cos(c));
    const dra = Math.atan2(Math.sin(c) * Math.sin(e) * Math.cos(d), Math.cos(e) - Math.sin(d) * Math.sin(dec2));
    return { ra: raH + (dra * R2D) / 15, dec: dec2 * R2D };
  }

  /** Everything visible at `date` from (lat, lon): stars above the horizon (projected, unit disc), constellation
   * line segments between them and the moon (position, phase, direction of the lit side on screen). */
  function buildSky(date, lat, lon) {
    const jd = julianDate(date);
    const lst = lstDeg(jd, lon);
    const stars = [];
    const idx = new Map();
    DATA.STARS.forEach((row, i) => {
      const [name, ra, dec, mag, bv] = row;
      const aa = altAz(ra, dec, lat, lst);
      const p = project(aa.alt, aa.az);
      const vis = aa.alt > -0.5;
      idx.set(name, i);
      stars.push({ name, mag, bv, alt: aa.alt, az: aa.az, x: p.x, y: p.y, vis });
    });
    const lines = [];
    DATA.CONSTELLATIONS.forEach((c) => c.lines.forEach(([a, b]) => {
      const A = stars[idx.get(a)];
      const B = stars[idx.get(b)];
      if (A && B && A.vis && B.vis) lines.push([A.x, A.y, B.x, B.y]);
    }));
    const mp = moonPos(jd);
    const ph = moonPhase(jd);
    const maa = altAz(mp.ra, mp.dec, lat, lst);
    const mpj = project(maa.alt, maa.az);
    const tip = offset(mp.ra, mp.dec, ph.limb, 1);
    const taa = altAz(tip.ra, tip.dec, lat, lst);
    const tpj = project(taa.alt, taa.az);
    const moon = { alt: maa.alt, x: mpj.x, y: mpj.y, fraction: ph.fraction, waxing: ph.waxing, vis: maa.alt > -1, dx: tpj.x - mpj.x, dy: tpj.y - mpj.y };
    return { stars, lines, moon, jd };
  }

  /** Star colour from B-V: blue-white .. white .. orange. */
  function bvColor(bv) {
    const t = Math.max(-0.3, Math.min(1.8, bv));
    if (t < 0.6) { const k = (t + 0.3) / 0.9; return [170 + 85 * k, 200 + 44 * k, 255 - 30 * k]; }
    const k = (t - 0.6) / 1.2;
    return [255, 244 - 54 * k, 225 - 95 * k];
  }
  /** Draw the moon at (cx, cy) radius rm: faint earthshine disc, then the lit part with its real shape. `ang` =
   * screen angle (rad) of the lit side, `k` = lit fraction 0..1. */
  function drawMoon(c, cx, cy, rm, ang, k, alpha) {
    c.save();
    c.translate(cx, cy);
    c.globalAlpha = alpha;
    const g = c.createRadialGradient(0, 0, rm * 0.9, 0, 0, rm * 3.2);
    g.addColorStop(0, "rgba(190,205,230," + (0.1 + 0.2 * k).toFixed(3) + ")");
    g.addColorStop(1, "rgba(190,205,230,0)");
    c.fillStyle = g;
    c.beginPath(); c.arc(0, 0, rm * 3.2, 0, 6.2832); c.fill();
    c.fillStyle = "rgba(70,84,110,0.55)"; // earthshine
    c.beginPath(); c.arc(0, 0, rm, 0, 6.2832); c.fill();
    if (k > 0.012) {
      c.rotate(ang);
      c.fillStyle = "#e9e6d8";
      c.beginPath();
      c.arc(0, 0, rm, -Math.PI / 2, Math.PI / 2, false); // the lit limb (right half)
      const rx = rm * Math.abs(1 - 2 * k);
      if (k < 0.5) c.ellipse(0, 0, rx, rm, 0, Math.PI / 2, -Math.PI / 2, true); // crescent: terminator bulges right
      else c.ellipse(0, 0, rx, rm, 0, Math.PI / 2, (3 * Math.PI) / 2, false); // gibbous: bulges left
      c.closePath();
      c.fill();
    }
    c.restore();
  }

  let cache = { key: "", sky: null };
  /** The sky, recomputed once a minute. */
  function skyAt(date, lat, lon) {
    const key = Math.floor(date.getTime() / 60000) + ":" + lat + ":" + lon;
    if (cache.key !== key) cache = { key, sky: buildSky(date, lat, lon) };
    return cache.sky;
  }

  /** Paint the real sky. o = {lat, lon, now (Date), glare (0..1), names (bool)}; t = seconds (twinkle, drift). */
  function draw(c, w, h, t, o) {
    c.fillStyle = "#02040a";
    c.fillRect(0, 0, w, h);
    const sky = skyAt(o.now || new Date(), o.lat, o.lon);
    const k = h / 800;
    // slow drift of the whole dome against burn-in (a few pixels over ten minutes)
    const cx = w / 2 + 6 * k * Math.sin(t / 95);
    const cy = h / 2 + 4 * k * Math.cos(t / 140);
    const R = h * 0.58; // the horizon circle slightly overfills the height: low sky stays on screen
    const glare = o.glare == null ? 0.8 : o.glare;
    c.lineWidth = Math.max(1, k);
    c.strokeStyle = "#7fa6c9";
    c.globalAlpha = 0.16 * glare;
    c.beginPath();
    sky.lines.forEach(([x1, y1, x2, y2]) => { c.moveTo(cx + x1 * R, cy + y1 * R); c.lineTo(cx + x2 * R, cy + y2 * R); });
    c.stroke();
    sky.stars.forEach((s, i) => {
      if (!s.vis) return;
      const near = Math.max(0, 1 - Math.max(0, 8 - s.alt) / 8 * 0.7); // dimmer near the horizon (haze)
      const tw = 0.88 + 0.12 * Math.sin(t * (0.7 + (i % 7) * 0.13) + i * 1.7);
      const a = Math.min(1, 0.4 + (3.4 - s.mag) * 0.22) * near * tw * glare;
      const col = bvColor(s.bv);
      const r = Math.max(1, 3 - 0.55 * s.mag) * k * 0.95;
      c.globalAlpha = Math.max(0.05, a);
      c.fillStyle = "rgb(" + (col[0] | 0) + "," + (col[1] | 0) + "," + (col[2] | 0) + ")";
      c.beginPath(); c.arc(cx + s.x * R, cy + s.y * R, r, 0, 6.2832); c.fill();
      if (o.names && s.mag < 2.0) {
        c.globalAlpha = 0.45 * glare;
        c.font = Math.round(13 * k) + "px sans-serif";
        c.fillText(s.name, cx + s.x * R + r + 4 * k, cy + s.y * R + 4 * k);
      }
    });
    const m = sky.moon;
    if (m.vis) {
      const ang = Math.atan2(m.dy, m.dx);
      drawMoon(c, cx + m.x * R, cy + m.y * R, Math.max(13, 0.034 * h), ang, m.fraction, Math.min(1, 0.95 * glare + 0.1));
    }
    c.globalAlpha = 1;
  }

  const api = { julianDate, lstDeg, altAz, project, sunPos, moonPos, moonPhase, offset, buildSky, bvColor, draw };
  root.JarvisSky = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
