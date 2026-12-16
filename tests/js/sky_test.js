// Pure math of kiosk/web/sky.js (julian date, sidereal time, alt/az, projection, sun, moon phase, catalogue);
// run by tests/test_kiosk_sky.py.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const WEB = path.join(__dirname, "..", "..", "src", "personal_claude_assistant", "kiosk", "web");
const S = require(path.join(WEB, "sky.js"));
const D = require(path.join(WEB, "skydata.js"));

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const near = (a, b, eps, msg) => assert.ok(Math.abs(a - b) <= eps, `${msg || ""} ${a} vs ${b}`);
const utc = (y, mo, d, h, mi) => new Date(Date.UTC(y, mo - 1, d, h, mi));
const BERLIN = [52.5, 13.4];

test("julian date of J2000 and the unix epoch", () => {
  near(S.julianDate(utc(2000, 1, 1, 12, 0)), 2451545.0, 1e-9);
  near(S.julianDate(0), 2440587.5, 1e-9);
});
test("sidereal time at J2000 is 280.46 deg at Greenwich", () => {
  near(S.lstDeg(2451545.0, 0), 280.46, 0.01);
  near(S.lstDeg(2451545.0, 15), 295.46, 0.01);
});
test("Polaris stands at about the latitude, due north", () => {
  const aa = S.altAz(2.53, 89.264, 52.5, 123);
  near(aa.alt, 52.5 + 0.7, 1.0);
  assert.ok(aa.az < 2 || aa.az > 358, "az " + aa.az);
});
test("a star on the meridian south of the zenith: due south", () => {
  const aa = S.altAz(6, 0, 50, 90); // LST = RA: transit
  near(aa.alt, 40, 0.01);
  near(aa.az, 180, 0.01);
});
test("east is left of the north-up chart, zenith at the centre, horizon at radius 1", () => {
  const e = S.project(0, 90);
  near(e.x, -1, 1e-9); near(e.y, 0, 1e-9);
  near(S.project(90, 0).r, 0, 1e-9);
  near(S.project(0, 180).y, 1, 1e-9); // south at the bottom
});
test("sun: declination at the solstices and equinox", () => {
  near(S.sunPos(S.julianDate(utc(2026, 12, 21, 12, 0))).dec, -23.4, 0.3);
  near(S.sunPos(S.julianDate(utc(2026, 6, 21, 12, 0))).dec, 23.4, 0.3);
  near(S.sunPos(S.julianDate(utc(2026, 3, 20, 12, 0))).dec, 0, 0.6);
});
test("moon phase: new 2026-12-09, full 2026-12-24, waxing in between", () => {
  const nm = S.moonPhase(S.julianDate(utc(2026, 12, 9, 23, 52)));
  assert.ok(nm.fraction < 0.02, "new " + nm.fraction);
  const fm = S.moonPhase(S.julianDate(utc(2026, 12, 24, 1, 28)));
  assert.ok(fm.fraction > 0.98, "full " + fm.fraction);
  const q = S.moonPhase(S.julianDate(utc(2026, 12, 16, 22, 0)));
  assert.ok(q.waxing && q.fraction > 0.35 && q.fraction < 0.65, "first quarter " + q.fraction);
  assert.equal(S.moonPhase(S.julianDate(utc(2026, 12, 20, 12, 0))).waxing, true);
  assert.equal(S.moonPhase(S.julianDate(utc(2026, 12, 28, 12, 0))).waxing, false);
});
test("Orion is up over Berlin on a December evening, Scorpius is not", () => {
  const sky = S.buildSky(utc(2026, 12, 16, 22, 0), BERLIN[0], BERLIN[1]);
  const by = (n) => sky.stars.find((s) => s.name === n);
  assert.ok(by("Betelgeuse").alt > 15 && by("Rigel").vis && by("Alnilam").vis);
  assert.ok(!by("Antares").vis);
  assert.ok(sky.lines.length > 20);
  assert.ok(sky.stars.filter((s) => s.vis).length > 60);
  assert.ok(Math.hypot(sky.moon.dx, sky.moon.dy) > 0);
});
test("catalogue: about 150 stars, unique names, sane values, constellation stars exist", () => {
  const names = new Set(D.STARS.map((s) => s[0]));
  assert.equal(names.size, D.STARS.length);
  assert.ok(D.STARS.length >= 140 && D.STARS.length <= 190, "" + D.STARS.length);
  D.STARS.forEach(([n, ra, dec, mag, bv]) => {
    assert.ok(ra >= 0 && ra < 24 && dec >= -90 && dec <= 90 && mag > -2 && mag < 5 && bv > -0.5 && bv < 2, n);
  });
  assert.ok(D.CONSTELLATIONS.length >= 12);
  D.CONSTELLATIONS.forEach((c) => c.lines.forEach((l) => l.forEach((n) => assert.ok(names.has(n), c.name + ": " + n))));
});
test("settings strings exist in both languages", () => {
  const I = require(path.join(WEB, "idle.js"));
  for (const k of ["idle_sky", "idle_sky_decor", "idle_sky_real", "idle_sky_names", "idle_sky_hint"]) {
    assert.ok(I.STRINGS.en[k] && I.STRINGS.de[k], k);
  }
});

let failed = 0;
for (const [name, fn] of tests) {
  try { fn(); } catch (e) { failed++; console.log("FAIL", name, "\n", e.message); }
}
console.log(`${tests.length - failed}/${tests.length} passed`);
process.exit(failed ? 1 : 0);
