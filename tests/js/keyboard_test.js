// Pure logic of kiosk/web/keyboard.js (layouts, shift state machine, text edits); run by tests/test_kiosk_keyboard.py.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const K = require(path.join(__dirname, "..", "..", "src", "personal_claude_assistant", "kiosk", "web", "keyboard.js"));

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const st = (value, start = value.length, end = start) => ({ value, start, end });
const chars = (rows) => rows.flat().filter((k) => !K.specialOf(k));

test("DE layout is QWERTZ with the umlauts and sharp s", () => {
  const rows = K.layoutFor("de", "alpha", "text");
  assert.equal(rows[0].slice(0, 6).join(""), "qwertz");
  for (const c of ["ä", "ö", "ü", "ß"]) assert.ok(chars(rows).includes(c), c);
  assert.deepEqual(rows.map((r) => r.length), [11, 11, 10, 6]);
  assert.equal(chars(rows).length, 30);
});
test("EN layout is QWERTY with 26 letters and the row counts", () => {
  const rows = K.layoutFor("en", "alpha", "text");
  assert.equal(rows[0].slice(0, 6).join(""), "qwerty");
  assert.equal(chars(rows).length, 26);
  assert.deepEqual(rows.map((r) => r.length), [10, 9, 9, 6]);
  assert.ok(!chars(rows).includes("ä"));
});
test("alpha layouts carry every special key, the symbols layer has no shift", () => {
  for (const lang of ["de", "en"]) {
    const keys = K.layoutFor(lang, "alpha", "text").flat();
    for (const sp of ["shift", "bs", "layer", "left", "right", "space", "enter", "close"]) assert.ok(keys.includes("{" + sp + "}"), lang + sp);
  }
  const sym = K.layoutFor("de", "sym", "text").flat();
  assert.ok(!sym.includes("{shift}") && sym.includes("{layer}") && sym.includes("{bs}"));
});
test("symbols layer carries digits and the required punctuation", () => {
  const sym = chars(K.layoutFor("en", "sym", "text"));
  for (const c of "0123456789.,!?@-_/:;()'\"€&+=".split("")) assert.ok(sym.includes(c), c);
  assert.deepEqual(K.layoutFor("en", "sym", "text").map((r) => r.length), [10, 9, 10, 6]);
});
test("numeric pad: digits, backspace, enter, close; the language does not matter", () => {
  const num = K.layoutFor("de", "alpha", "num");
  assert.deepEqual(num, K.layoutFor("en", "sym", "num"));
  assert.deepEqual(chars(num).sort(), "0123456789".split("").sort());
  for (const sp of ["bs", "enter", "close"]) assert.ok(num.flat().includes("{" + sp + "}"), sp);
});
test("layer switch follows the language; an unknown language is EN", () => {
  assert.equal(K.layoutFor("de", "alpha", "text"), K.LAYOUTS.de);
  assert.equal(K.layoutFor("fr", "alpha", "text"), K.LAYOUTS.en);
  assert.equal(K.layoutFor("de", "sym", "text"), K.LAYOUTS.sym);
});
test("shift: tap = once, tap after a pause = off, quick double tap = caps, tap = off", () => {
  let s = K.SHIFT_OFF;
  s = K.shiftTap(s, 1000); assert.equal(s.mode, "once");
  assert.equal(K.shiftTap(s, 1000 + K.DOUBLE_MS + 1).mode, "off");
  s = K.shiftTap(s, 1200); assert.equal(s.mode, "caps");
  s = K.shiftTap(s, 5000); assert.equal(s.mode, "off");
});
test("a single shift is used up by one character, caps stays", () => {
  assert.equal(K.shiftAfterKey({ mode: "once", at: 1 }).mode, "off");
  assert.equal(K.shiftAfterKey({ mode: "caps", at: 1 }).mode, "caps");
  assert.equal(K.shiftAfterKey(K.SHIFT_OFF).mode, "off");
});
test("applyShift upper-cases letters and umlauts but keeps the sharp s", () => {
  assert.equal(K.applyShift("a", "once"), "A");
  assert.equal(K.applyShift("ä", "caps"), "Ä");
  assert.equal(K.applyShift("ß", "caps"), "ß");
  assert.equal(K.applyShift("a", "off"), "a");
  assert.equal(K.applyShift("1", "caps"), "1");
});
test("insert at the caret and over a selection", () => {
  assert.deepEqual(K.insertText(st("ac", 1), "b"), st("abc", 2));
  assert.deepEqual(K.insertText(st("abcd", 1, 3), "X"), st("aXd", 2));
  assert.deepEqual(K.insertText(st("", 0), "ä"), st("ä", 1));
});
test("insert respects maxlength and counts a replaced selection", () => {
  assert.equal(K.insertText(st("abc"), "d", 3).value, "abc");
  assert.equal(K.insertText(st("abc", 0, 3), "xy", 3).value, "xy");
});
test("backspace: caret, start of text, selection, emoji pair", () => {
  assert.deepEqual(K.backspace(st("abc", 2)), st("ac", 1));
  assert.deepEqual(K.backspace(st("abc", 0)), st("abc", 0));
  assert.deepEqual(K.backspace(st("abcd", 1, 3)), st("ad", 1));
  assert.deepEqual(K.backspace(st("a\u{1F600}", 3)), st("a", 1));
});
test("caret moves, clamps at the ends and a selection collapses to its edge", () => {
  assert.equal(K.moveCaret(st("abc", 1), 1).start, 2);
  assert.equal(K.moveCaret(st("abc", 0), -1).start, 0);
  assert.equal(K.moveCaret(st("abc", 3), 1).start, 3);
  const a = K.moveCaret(st("abcd", 1, 3), -1); assert.deepEqual([a.start, a.end], [1, 1]);
  const b = K.moveCaret(st("abcd", 1, 3), 1); assert.deepEqual([b.start, b.end], [3, 3]);
});
test("which elements get the keyboard, and the Enter key label", () => {
  const el = (tag, attrs = {}, extra = {}) => ({ tagName: tag, getAttribute: (k) => attrs[k] ?? null, ...extra });
  assert.ok(K.isTextInput(el("INPUT")));
  assert.ok(K.isTextInput(el("INPUT", { type: "number" })));
  assert.ok(K.isTextInput(el("TEXTAREA")));
  for (const type of ["button", "checkbox", "range", "submit", "radio", "file", "hidden"]) assert.ok(!K.isTextInput(el("INPUT", { type })), type);
  assert.ok(!K.isTextInput(el("BUTTON")));
  assert.ok(!K.isTextInput(el("INPUT", {}, { readOnly: true })));
  assert.ok(!K.isTextInput(el("INPUT", {}, { disabled: true })));
  assert.ok(!K.isTextInput(null));
  assert.equal(K.kindOf(el("INPUT", { type: "number" })), "num");
  assert.equal(K.kindOf(el("INPUT", { inputmode: "numeric" })), "num");
  assert.equal(K.kindOf(el("INPUT")), "text");
  assert.equal(K.enterKeyFor("send", "input"), "send");
  assert.equal(K.enterKeyFor("add", "input"), "add");
  assert.equal(K.enterKeyFor("start", "input"), "start");
  assert.equal(K.enterKeyFor("", "textarea"), "kbNewline");
  assert.equal(K.enterKeyFor("", "input"), "kbOk");
});

let failed = 0;
for (const [name, fn] of tests) {
  try { fn(); } catch (e) { failed++; console.log("FAIL", name, "\n", e.message); }
}
console.log(`${tests.length - failed}/${tests.length} passed`);
process.exit(failed ? 1 : 0);
