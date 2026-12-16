// Pure parts of kiosk/web/wakehook.js; run by tests/test_kiosk_wakehook.py.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const WEB = path.join(__dirname, "..", "..", "src", "personal_claude_assistant", "kiosk", "web");
globalThis.JarvisIdle = require(path.join(WEB, "idle.js"));
const W = require(path.join(WEB, "wakehook.js"));

const tests = [];
const test = (name, fn) => tests.push([name, fn]);

test("strips the wake phrase, case-insensitive, DE and EN", () => {
  assert.equal(W.stripWakePhrase("Hey Jarvis, turn on the light"), "turn on the light");
  assert.equal(W.stripWakePhrase("hey, jarvis what time is it"), "what time is it");
  assert.equal(W.stripWakePhrase("JARVIS: mach das Licht an"), "mach das Licht an");
  assert.equal(W.stripWakePhrase("Hallo Jarvis, wie spaet ist es?"), "wie spaet ist es?");
  assert.equal(W.stripWakePhrase("  hey jarvis"), "");
});
test("leaves other text alone", () => {
  assert.equal(W.stripWakePhrase("ask Jarvis later"), "ask Jarvis later");
  assert.equal(W.stripWakePhrase("Jarvisly speaking"), "Jarvisly speaking");
  assert.equal(W.stripWakePhrase(""), "");
  assert.equal(W.stripWakePhrase(null), "");
});
test("rate limiter allows one trigger per 3 s", () => {
  const g = new W.WakeGate();
  assert.equal(g.allow(10000), true);
  assert.equal(g.allow(11000), false);
  assert.equal(g.allow(12999), false);
  assert.equal(g.allow(13000), true);
});
test("state guards", () => {
  const ok = { token: true, recording: false, gesture: false, speaking: false, busy: false };
  assert.equal(W.canTrigger(ok), true);
  for (const k of ["recording", "gesture", "speaking", "busy"]) assert.equal(W.canTrigger({ ...ok, [k]: true }), false, k);
  assert.equal(W.canTrigger({ ...ok, token: false }), false);
});
test("trigger wakes, records, ends on silence; second trigger within 3 s is ignored", () => {
  const log = [];
  const state = { token: true, recording: false, gesture: false, speaking: false, busy: false };
  const h = W.create({ wake: () => log.push("wake"), autoRecord: () => ({ stop: (s) => log.push(s ? "send" : "cancel") }), state: () => state, voiceLevel: 0.06 });
  assert.equal(h.trigger(), true);
  assert.equal(h.trigger(), false);
  assert.deepEqual(log, ["wake"]);
  const realNow = Date.now;
  let t = realNow();
  Date.now = () => t;
  try {
    for (let i = 0; i < 10; i++) { t += 50; h.onLevel(0.5); } // speech
    t += 1300; h.onLevel(0); // silence
  } finally { Date.now = realNow; }
  assert.deepEqual(log, ["wake", "send"]);
  assert.equal(h.active, false);
});
test("no mic: autoRecord null means no watch", () => {
  const h = W.create({ wake() {}, autoRecord: () => null, state: () => ({ token: true }) });
  assert.equal(h.trigger(), false);
  assert.equal(h.active, false);
});

let failed = 0;
for (const [name, fn] of tests) {
  try { fn(); } catch (e) { failed++; console.log("FAIL", name, "\n", e.message); }
}
console.log(`${tests.length - failed}/${tests.length} passed`);
process.exit(failed ? 1 : 0);
