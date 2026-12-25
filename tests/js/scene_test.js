// Pure logic of kiosk/web/scene.js (sun, weather, light, view, shooting star, star field); run by tests/test_kiosk_scene.py.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const WEB = path.join(__dirname, "..", "..", "src", "personal_claude_assistant", "kiosk", "web");
const C = require(path.join(WEB, "scene.js"));
const S = require(path.join(WEB, "sky.js"));

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const near = (a, b, eps, msg) => assert.ok(Math.abs(a - b) <= eps, `${msg || ""} ${a} vs ${b}`);
const HOME = { lat: 50, lon: 10 }; // a neutral place
const local = (h, m) => new Date(2026, 0, 15, h, m, 0);

test("the sun with a location: high in summer, low in winter, below at night", () => {
  near(C.sunAt(new Date(Date.UTC(2026, 5, 21, 11, 22)), HOME).alt, 63.4, 0.5);
  near(C.sunAt(new Date(Date.UTC(2026, 11, 21, 11, 18)), HOME).alt, 16.6, 0.5);
  assert.ok(C.sunAt(new Date(Date.UTC(2026, 11, 21, 23, 0)), HOME).alt < -55);
});
test("the sun without a location follows sunrise and sunset", () => {
  const sun = { sunrise: "08:00", sunset: "16:00" };
  near(C.sunAt(local(8, 0), sun).alt, 0, 1e-9);
  near(C.sunAt(local(16, 0), sun).alt, 0, 1e-9);
  near(C.sunAt(local(12, 0), sun).alt, 42, 1e-9);
  near(C.sunAt(local(12, 0), sun).az, 180, 1e-9);
  near(C.sunAt(local(0, 0), sun).alt, -42, 1e-9);
  assert.ok(C.sunAt(local(3, 0), null).alt < -18 && C.sunAt(local(12, 0), null).alt > 30); // nothing known
});
test("weather: the day's sky, corrected by this hour's rain chance", () => {
  assert.equal(C.weather("rain", null).kind, "rain");
  assert.equal(C.weather("rain", 10).kind, "cloud");
  assert.equal(C.weather("snow", 80).kind, "snow");
  assert.equal(C.weather("clear", 80).kind, "rain");
  assert.equal(C.weather("fog", 80).kind, "fog");
  assert.equal(C.weather("bogus", undefined).kind, "partly");
  assert.ok(C.weather("snow", null).snow > 0 && C.weather("snow", null).rain === 0);
});
test("light changes in small steps over the whole day: no jump at sunrise or sunset", () => {
  for (const cover of [0, 1]) {
    for (let alt = -30; alt < 70; alt += 0.25) {
      const a = C.light(alt, cover).flat();
      const b = C.light(alt + 0.25, cover).flat();
      a.forEach((x, i) => assert.ok(Math.abs(x - b[i]) < 10 && x >= 0 && x <= 255, `alt ${alt}`));
    }
  }
});
test("night is dark and the day stays muted, so the clock is readable", () => {
  C.light(-30, 0).flat().forEach((x) => assert.ok(x < 40));
  C.light(30, 0).flat().forEach((x) => assert.ok(x < 190));
});
test("stars come out between civil and astronomical dusk", () => {
  assert.equal(C.starlight(5), 0);
  assert.equal(C.starlight(-4), 0);
  assert.ok(C.starlight(-9) > 0.2 && C.starlight(-9) < 0.8);
  assert.equal(C.starlight(-14), 1);
});
test("view: a window to the south, west on the right, horizon near the lower edge", () => {
  const v = C.view(1280, 800, 50);
  const [x, y] = v.at(42, 180);
  near(x, 640, 1e-6);
  near(y, 400, 1e-6);
  near(v.at(0, 180)[1], 400 + 0.47 * 800, 1e-6);
  assert.ok(v.at(20, 230)[0] > 640 && v.at(20, 130)[0] < 640);
  const s = C.view(1280, 800, -35); // southern half: the noon sun stands in the north
  near(s.at(42, 0)[0], 640, 1e-6);
  assert.ok(s.at(20, 310)[0] < 640); // west on the left
});
test("shooting stars are rare, short and the same for the same second", () => {
  let hits = 0;
  let before = false;
  for (let t = 0; t < 86400; t += 0.2) {
    const m = C.meteor(t);
    if (m && !before) hits++;
    if (m) assert.ok(m.p >= 0 && m.p <= 1 && m.dur <= 1.3 && m.x > 0 && m.x < 1 && m.y < 0.4);
    before = !!m;
  }
  assert.ok(hits > 200 && hits < 550, "per day: " + hits); // about every four minutes
  assert.deepEqual(C.meteor(1234.5), C.meteor(1234.5));
});
test("the star field turns with the sky: same place as sky.js", () => {
  const lat = 50;
  const lst = 123;
  const turn = C.horizon(lat, lst);
  for (const [ra, dec] of [[5.919, 7.407], [18.616, 38.784], [2.53, 89.264], [16.49, -26.432]]) {
    const a = ra * 15 * (Math.PI / 180);
    const d = dec * (Math.PI / 180);
    const [e, n, u] = turn([Math.cos(d) * Math.cos(a), Math.cos(d) * Math.sin(a), Math.sin(d)]);
    const h = S.altAz(ra, dec, lat, lst);
    near(Math.asin(u) * (180 / Math.PI), h.alt, 1e-6);
    near(((Math.atan2(e, n) * (180 / Math.PI)) + 360) % 360, h.az, 1e-6);
  }
});
test("the Milky Way lies where it should: densest near the galactic plane", () => {
  const pole = [-0.8676661, -0.1980764, 0.4559838]; // north galactic pole, J2000
  const F = C.starField();
  const off = (v) => Math.abs(Math.asin(v[0] * pole[0] + v[1] * pole[1] + v[2] * pole[2])) * (180 / Math.PI);
  assert.ok(F.haze.every((q) => off(q.v) < 40));
  assert.ok(F.stars.filter((q) => off(q.v) < 12).length > F.stars.length * 0.45);
  F.stars.forEach((q) => near(Math.hypot(...q.v), 1, 1e-4));
});

let failed = 0;
for (const [name, fn] of tests) {
  try { fn(); console.log("ok   " + name); } catch (e) { failed++; console.log("FAIL " + name + "\n" + (e && e.stack)); }
}
console.log(`${tests.length - failed}/${tests.length} passed`);
process.exit(failed ? 1 : 0);
