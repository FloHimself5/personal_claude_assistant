// Pure logic of kiosk/web/glide.js (the light mode "Colour glide" in the lights panel); run by tests/test_kiosk_glide.py.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const G = require(path.join(__dirname, "..", "..", "src", "personal_claude_assistant", "kiosk", "web", "glide.js"));

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const glide = { palettes: [{ id: "ocean", name: { en: "Ocean", de: "Ozean" } }], speeds: [], default: { palette: "candle", speed: "slow" } };
const lamp = (id, name, color, now) => ({ id, name, color, on: true, glide: now || null });
const home = (now) => ({
  glide,
  groups: [
    { name: "Living room", grouped_light: "g1", lights: [lamp("l1", "Corner", true, now), lamp("l2", "Desk", false)], glide: now || null },
    { name: "Kitchen", grouped_light: "g2", lights: [lamp("l3", "Ceiling", false)], glide: null },
  ],
  other_lights: [lamp("l4", "Floor spot", true)],
});

test("strings exist in both languages", () => assert.deepEqual(Object.keys(G.STRINGS.de).sort(), Object.keys(G.STRINGS.en).sort()));

test("a group has the button only with colour lamps and a server that knows the mode", () => {
  const h = home();
  assert.deepEqual(G.groupTargets(h, h.groups[0]), [{ type: "grouped_light", id: "g1" }]);
  assert.deepEqual(G.groupTargets(h, h.groups[1]), []);
  assert.deepEqual(G.groupTargets(Object.assign(h, { glide: undefined }), h.groups[0]), []);
  assert.deepEqual(G.groupTargets(null, null), []);
});

test("the room picture: its colour lamps as one, each once", () => {
  assert.deepEqual(G.roomTargets(home(), ["corner", "Desk", "Floor  Spot", "Corner", "Unknown"]), [{ type: "light", id: "l1" }, { type: "light", id: "l4" }]);
  assert.deepEqual(G.roomTargets(home(), ["Living room", "Kitchen"]), [{ type: "grouped_light", id: "g1" }]);
  assert.deepEqual(G.roomTargets(undefined, ["Corner"]), []);
});

test("what runs, and what is sent", () => {
  const now = { palette: "ocean", speed: "slow" };
  assert.deepEqual(G.running(home(now), [{ type: "grouped_light", id: "g1" }]), now);
  assert.deepEqual(G.running(home(now), [{ type: "light", id: "l4" }, { type: "light", id: "l1" }]), now);
  assert.equal(G.running(home(), [{ type: "light", id: "l1" }]), null);
  assert.deepEqual(G.anywhere(home(now)), now);
  assert.equal(G.anywhere(home()), null);
  const two = [{ type: "light", id: "l1" }, { type: "light", id: "l4" }];
  assert.deepEqual(G.payload(two, now), { action: "glide", type: "light", id: "l1", on: true, with: [{ type: "light", id: "l4" }], palette: "ocean", speed: "slow" });
  assert.deepEqual(G.payload(two.slice(1), null), { action: "glide", type: "light", id: "l4", on: false });
  assert.equal(G.nameOf(glide.palettes, "ocean", "de"), "Ozean");
  assert.equal(G.nameOf(glide.palettes, "new", "de"), "new");
});

let failed = 0;
for (const [name, fn] of tests) {
  try { fn(); console.log("ok  ", name); } catch (e) { failed++; console.log("FAIL", name, "\n", e && e.message); }
}
process.exit(failed ? 1 : 0);
