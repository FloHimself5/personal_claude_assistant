// Pure logic of kiosk/web/idle.js (day / night, scenes, brightness plan, wake-on-voice state machines);
// run by tests/test_kiosk_idle.py.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const I = require(path.join(__dirname, "..", "..", "src", "personal_claude_assistant", "kiosk", "web", "idle.js"));

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const at = (h, m) => new Date(2026, 0, 15, h, m, 0); // local clock, a fictional winter day
const SUN = { sunrise: "08:10", sunset: "16:30", is_day: true };

test("isDay follows sunrise / sunset times of day", () => {
  assert.equal(I.isDay(at(8, 9), SUN), false);
  assert.equal(I.isDay(at(8, 10), SUN), true);
  assert.equal(I.isDay(at(12, 0), SUN), true);
  assert.equal(I.isDay(at(16, 29), SUN), true);
  assert.equal(I.isDay(at(16, 30), SUN), false);
  assert.equal(I.isDay(at(23, 59), SUN), false);
  assert.equal(I.isDay(at(0, 0), SUN), false);
});
test("isDay ignores a stale is_day when the times are there (glance fetched hours ago)", () => {
  assert.equal(I.isDay(at(20, 0), { sunrise: "08:10", sunset: "16:30", is_day: true }), false);
});
test("isDay uses is_day when the times are missing or broken", () => {
  assert.equal(I.isDay(at(2, 0), { is_day: true }), true);
  assert.equal(I.isDay(at(12, 0), { sunrise: "x", sunset: null, is_day: false }), false);
  assert.equal(I.isDay(at(12, 0), { sunrise: "25:00", sunset: "16:30", is_day: false }), false);
});
test("isDay without sun (no location, polar day / night) uses 07:00-20:00", () => {
  assert.equal(I.isDay(at(6, 59), null), false);
  assert.equal(I.isDay(at(7, 0), null), true);
  assert.equal(I.isDay(at(19, 59), null), true);
  assert.equal(I.isDay(at(20, 0), null), false);
  assert.equal(I.isDay(at(0, 30), undefined), false);
  assert.equal(I.isDay(at(12, 0), { sunrise: "06:00", sunset: "06:00" }), true); // equal times: fallback
});
test("isDay handles a window across midnight (sunset after midnight, custom fallback)", () => {
  const late = { sunrise: "03:40", sunset: "00:20" }; // far north in summer
  assert.equal(I.isDay(at(0, 10), late), true);
  assert.equal(I.isDay(at(0, 20), late), false);
  assert.equal(I.isDay(at(2, 0), late), false);
  assert.equal(I.isDay(at(3, 40), late), true);
  assert.equal(I.isDay(at(23, 0), late), true);
  const fb = { start: 22 * 60, end: 6 * 60 };
  assert.equal(I.isDay(at(23, 0), null, fb), true);
  assert.equal(I.isDay(at(5, 59), null, fb), true);
  assert.equal(I.isDay(at(6, 0), null, fb), false);
});
test("lightFor: the dark look keeps the brightness of the day", () => {
  assert.equal(I.lightFor(at(12, 0), SUN, "night"), "day");
  assert.equal(I.lightFor(at(23, 0), SUN, "night"), "night");
  assert.equal(I.lightFor(at(23, 0), SUN, "day"), "day");
});
test("phaseFor: auto follows the sun, the manual override wins", () => {
  assert.equal(I.phaseFor(at(12, 0), SUN, "auto"), "day");
  assert.equal(I.phaseFor(at(18, 0), SUN, "auto"), "night");
  assert.equal(I.phaseFor(at(12, 0), SUN, "night"), "night");
  assert.equal(I.phaseFor(at(23, 0), SUN, "day"), "day");
  assert.equal(I.phaseFor(at(23, 0), null, "bogus"), "night");
});
test("sceneFor: auto = the sky outside, by day and by night; a fixed style always", () => {
  assert.equal(I.sceneFor("auto", "day"), "sky");
  assert.equal(I.sceneFor("auto", "night"), "stars");
  assert.equal(I.sceneFor("ember", "night"), "ember");
  assert.equal(I.sceneFor("stars", "day"), "stars");
  assert.equal(I.sceneFor("clock", "day"), "clock");
  assert.equal(I.sceneFor(undefined, "night"), "stars");
});
test("forcedAlt: a scene or a day / night picked by hand moves the sun, everything else follows the real one", () => {
  assert.equal(I.forcedAlt(-40, "stars", "auto", "auto"), null);
  assert.equal(I.forcedAlt(20, "sky", "auto", "auto"), null);
  assert.equal(I.forcedAlt(-3, "stars", "auto", "auto"), null); // dusk stays dusk
  assert.equal(I.forcedAlt(20, "stars", "stars", "auto"), -30);
  assert.equal(I.forcedAlt(20, "stars", "auto", "night"), -30);
  assert.equal(I.forcedAlt(-30, "sky", "auto", "day"), 30);
});

test("isTwilight: only after sunset and before the stars", () => {
  assert.equal(I.isTwilight("night", -4), true);
  assert.equal(I.isTwilight("night", -12), false);
  assert.equal(I.isTwilight("day", 1), false);
});
test("clockShift: the clock moves away from a sun or moon behind it", () => {
  assert.equal(I.clockShift(null), 0);
  assert.equal(I.clockShift([0.1, 0.4]), 0);
  assert.equal(I.clockShift([0.5, 0.1]), 0);
  assert.ok(I.clockShift([0.5, 0.35]) > 0); // above the middle: the clock goes down
  assert.ok(I.clockShift([0.6, 0.55]) < 0);
});

const kindOf = (s) => (/snow/.test(s) ? "snow" : /rain/.test(s) ? "rain" : "partly");
const line = (o) => I.pickLine({ now: at(12, 0), t: (k) => I.STRINGS.en[k] || k, kindOf, timerLeft: 0, ...o });
const DAYS = [{ date: "2026-01-15", sky: "partly cloudy", min: 3, max: 8 }, { date: "2026-01-16", sky: "rain", min: 5, max: 9 }];
test("pickLine: nothing to say = no line", () => {
  assert.equal(line({}), null);
  assert.equal(line({ deps: [{ time: "12:10", line: "S7", delay_min: 0 }], hourly: [], days: DAYS, lights: ["Kitchen"] }), null);
});
test("pickLine: a running timer comes before everything", () => {
  const x = line({ timerLeft: 5000, timerText: "0:05", deps: [{ time: "12:10", line: "S7", delay_min: 9 }] });
  assert.deepEqual(x, { kind: "timer", text: "Timer 0:05" });
});
test("pickLine: a late or cancelled train within 45 minutes, also across midnight", () => {
  assert.equal(line({ deps: [{ time: "12:10", line: "S7", delay_min: 2 }, { time: "12:20", line: "U4", delay_min: 6 }] }).text, "U4 at 12:20 is 6 min late");
  assert.equal(line({ deps: [{ time: "12:10", line: "S7", cancelled: true }] }).text, "S7 at 12:10 is cancelled");
  assert.equal(line({ deps: [{ time: "13:10", line: "S7", delay_min: 9 }] }), null);
  assert.equal(line({ deps: [{ time: "11:50", line: "S7", delay_min: 9 }] }), null);
  assert.equal(line({ now: at(23, 50), deps: [{ time: "00:05", line: "S7", delay_min: 9 }] }).kind, "train");
});
test("pickLine: lamps left on, only late at night", () => {
  assert.equal(line({ now: at(22, 30), lights: ["Kitchen"] }), null);
  assert.equal(line({ now: at(23, 30), lights: ["Kitchen"] }).text, "Still on: Kitchen");
  assert.equal(line({ now: at(2, 0), lights: ["Kitchen", "Hall"] }).text, "2 lights are still on");
  assert.equal(line({ now: at(5, 0), lights: ["Kitchen"] }), null);
});
test("pickLine: rain that begins in the next hours, not rain that is already there", () => {
  const h = (time, rain_pct, temp) => ({ time, rain_pct, temp });
  assert.equal(line({ hourly: [h("12:00", 10, 6), h("14:00", 70, 6)] }).text, "Rain likely from 14:00");
  assert.equal(line({ hourly: [h("12:00", 10, 0), h("14:00", 70, 0)] }).text, "Snow likely from 14:00");
  assert.equal(line({ hourly: [h("12:00", 80, 6), h("14:00", 90, 6)] }), null);
  assert.equal(line({ hourly: [h("12:00", 10, 6), h("18:00", 90, 6)] }), null); // too far away
});
test("pickLine: the evening tells what tomorrow changes", () => {
  assert.equal(line({ now: at(17, 0), days: DAYS }), null);
  assert.equal(line({ now: at(19, 0), days: DAYS }).text, "Tomorrow: sky_rain, 5° – 9°");
  assert.equal(line({ now: at(19, 0), days: [{ ...DAYS[0], sky: "rain" }, DAYS[1]] }), null); // no change
  assert.equal(line({ now: at(19, 0), days: [DAYS[0], { date: "2026-01-16", sky: "clear", min: -4, max: 2 }] }).text, "Frost tomorrow, down to -4°");
  assert.equal(line({ now: at(19, 0), days: [DAYS[1]] }).kind, "tomorrow"); // today is missing
});
test("planBrightness: only at a transition or on load, only with night mode and the display control", () => {
  const o = { nightMode: true, available: true, nightPct: 25, dayPct: 100 };
  assert.equal(I.planBrightness(null, "night", o), 25); // page load
  assert.equal(I.planBrightness(null, "day", o), 100);
  assert.equal(I.planBrightness("day", "night", o), 25);
  assert.equal(I.planBrightness("night", "day", o), 100);
  assert.equal(I.planBrightness("night", "night", o), null); // no transition: a manual sun-button level stays
  assert.equal(I.planBrightness("day", "day", o), null);
  assert.equal(I.planBrightness("day", "night", Object.assign({}, o, { nightMode: false })), null);
  assert.equal(I.planBrightness("day", "night", Object.assign({}, o, { available: false })), null);
  assert.equal(I.planBrightness(null, "day", null), null);
  assert.deepEqual(I.NIGHT_PCTS, [10, 25, 50]);
  assert.deepEqual(I.DAY_PCTS, [50, 70, 100]);
});

// synthetic mic levels, 50 ms per sample
function run(det, levels, start, step) {
  const hits = [];
  let now = start;
  for (const lv of levels) { if (det.feed(lv, now)) hits.push(now); now += step || 50; }
  return { hits, now };
}
const rep = (lv, ms) => Array(Math.round(ms / 50)).fill(lv);

test("wake detector: quiet room never triggers, sustained voice for 400 ms does", () => {
  const d = new I.WakeDetector();
  let r = run(d, rep(0.01, 3000), 0);
  assert.deepEqual(r.hits, []);
  r = run(d, rep(0.3, 350), r.now); // 350 ms: too short
  assert.deepEqual(r.hits, []);
  r = run(d, rep(0.01, 500), r.now);
  const s = r.now;
  r = run(d, rep(0.3, 600), s);
  assert.equal(r.hits.length, 1);
  assert.ok(r.hits[0] - s >= 400 && r.hits[0] - s <= 450, String(r.hits[0] - s));
});
test("wake detector: short syllable gaps do not reset, longer gaps do", () => {
  const d = new I.WakeDetector();
  let r = run(d, rep(0.01, 2000), 0);
  r = run(d, [...rep(0.3, 200), ...rep(0.01, 100), ...rep(0.3, 250)], r.now);
  assert.equal(r.hits.length, 1);
  const e = new I.WakeDetector();
  r = run(e, rep(0.01, 2000), 0);
  r = run(e, [...rep(0.3, 250), ...rep(0.01, 300), ...rep(0.3, 250), ...rep(0.01, 300)], r.now);
  assert.deepEqual(r.hits, []);
});
test("wake detector: the noise floor adapts (steady noise stops triggering, louder voice still wakes)", () => {
  const d = new I.WakeDetector({ gapMs: 1 });
  let r = run(d, rep(0.01, 2000), 0);
  r = run(d, rep(0.12, 90000), r.now); // a fan / TV for 90 s
  assert.ok(r.hits.length <= 1, String(r.hits.length)); // at most the first moment
  assert.ok(d.floor > 0.08, String(d.floor));
  const late = run(d, rep(0.12, 5000), r.now);
  assert.deepEqual(late.hits, []);
  const v = run(d, rep(0.5, 600), late.now);
  assert.equal(v.hits.length, 1);
});
test("wake detector: the floor falls back quickly when the room gets quiet", () => {
  const d = new I.WakeDetector();
  let r = run(d, rep(0.15, 30000), 0);
  r = run(d, rep(0.01, 3000), r.now);
  assert.ok(d.floor < 0.03, String(d.floor));
  assert.ok(d.threshold() <= 0.08);
});
test("wake detector: warm-up, 20 s between triggers and 10 per hour", () => {
  const d = new I.WakeDetector();
  assert.deepEqual(run(d, rep(0.4, 900), 0).hits, []); // still learning the room
  const e = new I.WakeDetector();
  let r = run(e, rep(0.01, 1500), 0);
  const hits = [];
  for (let i = 0; i < 40; i++) { // a burst of speech every 10 s for 400 s
    r = run(e, rep(0.4, 500), r.now);
    hits.push(...r.hits);
    r = run(e, rep(0.01, 9500), r.now);
  }
  for (let i = 1; i < hits.length; i++) assert.ok(hits[i] - hits[i - 1] >= 20000);
  assert.equal(hits.length, 10); // the hourly cap
  r = run(e, rep(0.01, 3600000 - (r.now - hits[0]) + 1000, 1000), r.now, 1000); // an hour after the first
  r = run(e, rep(0.4, 500), r.now);
  assert.equal(r.hits.length, 1);
});
test("utterance watch: send after 1.2 s of silence following speech", () => {
  const w = new I.UtteranceWatch(0, 0.01);
  let now = 0;
  let out = null;
  for (const lv of [...rep(0.3, 1500), ...rep(0.01, 2000)]) { out = w.feed(lv, now); if (out) break; now += 50; }
  assert.equal(out, "send");
  assert.ok(now - 1450 >= 1200 && now - 1450 <= 1300, String(now));
});
test("utterance watch: nothing said in 5 s cancels, a long talk is cut at 10 s", () => {
  const w = new I.UtteranceWatch(0, 0.01);
  let now = 0;
  let out = null;
  while (!out && now < 20000) { out = w.feed(0.01, now); now += 50; }
  assert.equal(out, "cancel");
  assert.ok(now >= 5000 && now <= 5100);
  const x = new I.UtteranceWatch(0, 0.01);
  now = 0; out = null;
  while (!out && now < 20000) { out = x.feed(0.3, now); now += 50; }
  assert.equal(out, "send");
  assert.ok(now >= 10000 && now <= 10100);
  const y = new I.UtteranceWatch(0, 0.01); // a click (shorter than speech) is not speech
  now = 0; out = null;
  while (!out && now < 20000) { out = y.feed(now === 1000 ? 0.5 : 0.01, now); now += 50; }
  assert.equal(out, "cancel");
});
test("strings exist in both languages with the same keys", () => {
  assert.deepEqual(Object.keys(I.STRINGS.en).sort(), Object.keys(I.STRINGS.de).sort());
  for (const k of ["idle_style", "idle_ember", "idle_stars", "idle_clock", "idle_night", "idle_night_bri", "idle_day_bri", "idle_voice", "idle_voice_hint", "idle_mic"]) {
    assert.ok(I.STRINGS.en[k] && I.STRINGS.de[k], k);
  }
});

let failed = 0;
for (const [name, fn] of tests) {
  try { fn(); } catch (e) { failed++; console.log("FAIL", name, "\n", e.message); }
}
console.log(`${tests.length - failed}/${tests.length} passed`);
process.exit(failed ? 1 : 0);
