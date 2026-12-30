// Pure logic of kiosk/web/phones.js ("find a phone"); run by tests/test_kiosk_ring.py.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const P = require(path.join(__dirname, "..", "..", "src", "personal_claude_assistant", "kiosk", "web", "phones.js"));

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const t = (k) => P.STRINGS.en[k];
const view = (p, now) => P.viewOf(Object.assign({ left: 0, wait: 0, seen: null }, p), now || 0, t);

test("strings exist in both languages with the same places", () => {
  assert.deepEqual(Object.keys(P.STRINGS.de).sort(), Object.keys(P.STRINGS.en).sort());
  Object.keys(P.STRINGS.en).forEach((k) => assert.equal(P.STRINGS.de[k].split("%s").length, P.STRINGS.en[k].split("%s").length, k));
});

test("every state has its words and its button", () => {
  assert.deepEqual(view({ state: "asked" }), { head: "Calling ...", note: "", button: "stop" });
  assert.deepEqual(view({ state: "ringing", left: 41 }), { head: "Ringing", note: "It stops by itself in 41 s.", button: "stop" });
  assert.equal(view({ state: "ringing", left: -3 }).note, "It stops by itself in 0 s.");
  assert.equal(view({ state: "stopped" }).button, "again");
  assert.deepEqual(view({ state: "unreachable" }), { head: "Not reachable", note: "It is not ringing.", button: "retry" });
  assert.equal(view({ state: "unreachable", seen: 1000 }, 1000 + 7300).note, "It is not ringing. Last seen 2 h ago.");
  assert.deepEqual(view({ state: "off" }), { head: "Cannot be rung from here", note: "", button: "" });
  assert.equal(view({ state: "pause", wait: 12 }).note, "Again in 12 s.");
  assert.equal(view({ state: "pause", wait: 12 }).button, "");
  assert.equal(view({ state: "pause", wait: 0 }).button, "again");
  assert.equal(view({ state: "limit", wait: 1500 }).note, "Again in 25 min.");
});

test("ago", () => {
  assert.deepEqual([-5, 60, 600, 7200, 3 * 86400].map((s) => P.agoText(s, t)), ["a moment ago", "a moment ago", "10 min ago", "2 h ago", "3 days ago"]);
});

let failed = 0;
for (const [name, fn] of tests) {
  try { fn(); console.log("ok  ", name); } catch (e) { failed++; console.log("FAIL", name, "\n", e && e.message); }
}
process.exit(failed ? 1 : 0);
