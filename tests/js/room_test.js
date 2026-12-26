// Logic of kiosk/web/room.js (which device a lamp means, what it shows, day or night) and of kiosk/web/orbgl.js that
// needs no graphics (poses, the frame watch); run by tests/test_kiosk_rooms.py.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const web = (f) => require(path.join(__dirname, "..", "..", "src", "personal_claude_assistant", "kiosk", "web", f));
const R = web("room.js");
const O = web("orbgl.js");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const HOME = {
  groups: [
    { name: "Reading corner", grouped_light: "alias:reading", on: true, brightness: 50, lights: [{ id: "l1", name: "Shelf lamp", on: true, brightness: 50 }] },
    { name: "No bridge group", grouped_light: "", on: true, lights: [{ id: "l2", name: "Globe", on: false, brightness: null }] },
  ],
  other_lights: [{ id: "l3", name: "Star", on: true, brightness: null }],
};
const PLUGS = [
  { name: "Fan", on: true, reachable: true, critical: false },
  { name: "Aquarium", on: true, reachable: true, critical: true },
  { name: "Radio", on: true, reachable: false },
];
const lamp = (kind, target) => ({ kind, target, day_opacity: 0.4 });

test("a light is found by name: groups and aliases first, then single lamps, whatever the case", () => {
  assert.deepEqual(R.findLight(HOME, "reading  CORNER"), { type: "grouped_light", id: "alias:reading", on: true, brightness: 50 });
  assert.equal(R.findLight(HOME, "Globe").id, "l2");
  assert.equal(R.findLight(HOME, "Star").type, "light");
  assert.equal(R.findLight(HOME, "No bridge group"), null);
  assert.equal(R.findLight(null, "Star"), null);
});
test("lampState: on, off, dimmed, critical, unreachable and unknown", () => {
  const dim = R.lampState(lamp("light", "Reading corner"), HOME, PLUGS);
  assert.ok(dim.on && dim.reachable && dim.level > 0.5 && dim.level < 1);
  assert.equal(R.lampState(lamp("light", "Star"), HOME, PLUGS).level, 1);
  assert.equal(R.lampState(lamp("light", "Globe"), HOME, PLUGS).level, 0);
  assert.equal(R.lampState(lamp("plug", "aquarium"), HOME, PLUGS).critical, true);
  const gone = R.lampState(lamp("plug", "Radio"), HOME, PLUGS);
  assert.deepEqual([gone.known, gone.reachable, gone.on, gone.level], [true, false, false, 0]); // never shown as lit
  assert.equal(R.lampState(lamp("plug", "Toaster"), HOME, PLUGS).known, false);
  assert.equal(R.lampState(lamp("light", "Star"), null, null).reachable, false);
});
test("a TV in standby is off although its plug is on; without a reading or a limit the plug decides", () => {
  const tv = Object.assign(lamp("plug", "TV"), { standby_w: 10 });
  const at = (w, l) => R.lampState(l || tv, HOME, [{ name: "TV", on: true, reachable: true, power_w: w }]);
  assert.deepEqual([at(0).on, at(0).standby, at(0).level, at(0).reachable], [false, true, 0, true]);
  assert.equal(at(80).on, true);
  assert.equal(at(null).on, true);
  assert.equal(at(0, lamp("plug", "TV")).on, true);
});
test("All on restarts a TV in standby in one press; an old state is forgotten when the room opens", async () => {
  const lamps = [Object.assign(lamp("plug", "TV"), { standby_w: 10 }), lamp("plug", "Tree")];
  const calls = [];
  const wait = global.setTimeout;
  const now = Date.now;
  global.setTimeout = (fn) => wait(fn, 0);
  try {
    const room = R.create({
      api: async () => ({ ok: true, json: async () => ({ rooms: [{ id: "r", dusk: "d.webp", lamps }] }) }), t: (k) => k, sun: () => null,
      plugSet: async (name, on) => { calls.push(name + (on ? " on" : " off")); }, lightSet: async () => {}, fail: assert.fail, refresh() {},
    });
    await room.load();
    assert.equal(room.waiting(), true);
    room.feed(null, [{ name: "TV", on: true, reachable: true, power_w: 0 }, { name: "Tree", on: false, reachable: true }]);
    assert.equal(room.anyOn("r"), false);
    await room.all("r");
    assert.deepEqual(calls.filter((c) => c.startsWith("TV")), ["TV off", "TV on"]);
    assert.deepEqual(calls.filter((c) => c.startsWith("Tree")), ["Tree on"]);
    room.open();
    assert.equal(room.waiting(), false);
    Date.now = () => now() + 60000;
    room.open();
    assert.equal(room.waiting(), true);
  } finally { global.setTimeout = wait; Date.now = now; }
});
test("a tapped lamp shows the wanted state until the device reports it or the wait is over", () => {
  const off = R.lampState(lamp("light", "Globe"), HOME, PLUGS);
  assert.equal(R.withPending(off, { on: true, until: 100 }, 50).on, true);
  assert.equal(R.withPending(off, { on: true, until: 100 }, 50).level, 1);
  assert.equal(R.withPending(off, { on: true, until: 100 }, 101).on, false);
  assert.equal(R.withPending(off, undefined, 50), off);
});
test("day and night follow the sun, else the clock; lamps are fainter by day", () => {
  assert.equal(R.isDay({ is_day: false }, 12), false);
  assert.equal(R.isDay(null, 12), true);
  assert.equal(R.isDay(null, 22), false);
  assert.equal(R.layerOpacity({ day_opacity: 0.4 }, 1, true), 0.4);
  assert.equal(R.layerOpacity({ day_opacity: 0.4 }, 0.5, false), 0.5);
});
test("room strings exist in DE and EN with the same keys", () => {
  assert.deepEqual(Object.keys(R.STRINGS.de).sort(), Object.keys(R.STRINGS.en).sort());
});
test("orb: every state of the canvas orb has a pose of the same length", () => {
  for (const s of ["idle", "listening", "recording", "cancel", "thinking", "speaking", "tools", "needs_you", "offline"]) {
    const out = O.flatten(O.pose(s, 3, 197), new Float32Array(O.FLAT + 1).fill(NaN));
    assert.ok(out.slice(0, O.FLAT).every((x) => Number.isFinite(x)), s);
    assert.ok(Number.isNaN(out[O.FLAT]), s);
  }
});
test("orb: one dot orbits per running helper, one at rest, three while thinking", () => {
  const dots = (s, n) => O.pose(s, n, 197).moon.filter((m) => m[3] > 0).length;
  assert.deepEqual([dots("idle", 0), dots("tools", 1), dots("tools", 3), dots("thinking", 0), dots("needs_you", 0)], [1, 1, 3, 3, 1]);
});
test("orb: the frame watch reports slow only after a whole slow window, and ignores long gaps", () => {
  const w = new O.FrameWatch(26, 10);
  for (let i = 0; i < 20; i++) assert.equal(w.tick(100), ""); // the first frames do not count
  for (let i = 0; i < 9; i++) assert.equal(w.tick(40), "");
  assert.equal(w.tick(5000), "");
  assert.equal(w.tick(40), "slow");
  for (let i = 0; i < 9; i++) w.tick(16.7);
  assert.equal(w.tick(16.7), "ok");
});

(async () => {
  let failed = 0;
  for (const [name, fn] of tests) {
    try { await fn(); console.log("ok  ", name); } catch (e) { failed++; console.log("FAIL", name, "\n", e && e.message); }
  }
  console.log(tests.length - failed + "/" + tests.length + " passed");
  process.exit(failed ? 1 : 0);
})();
