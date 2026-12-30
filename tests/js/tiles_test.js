// Pure logic of kiosk/web/tiles.js (tile order, press / swipe classification, weather days, the QR SVG whitelist,
// the refresh planner); run by tests/test_kiosk_tiles.py, which passes the server's real QR SVG as argv[2].
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const T = require(path.join(__dirname, "..", "..", "src", "personal_claude_assistant", "kiosk", "web", "tiles.js"));

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const IDS = ["today", "weather", "lights", "shopping", "plugs", "timer"];

// a tiny XML reader for the tests (elements, attributes, text, comments), shaped like the DOM nodes checkSvg walks
function xml(src) {
  const rootNode = { nodeType: 9, childNodes: [] };
  const stack = [rootNode];
  const re = /<!--([\s\S]*?)-->|<!\[CDATA\[([\s\S]*?)\]\]>|<\/([\w:-]+)\s*>|<([\w:-]+)((?:\s+[\w:-]+\s*=\s*"[^"]*")*)\s*(\/?)>|([^<]+)/g;
  let m;
  while ((m = re.exec(src))) {
    const top = stack[stack.length - 1];
    if (m[1] !== undefined) top.childNodes.push({ nodeType: 8, nodeValue: m[1] });
    else if (m[2] !== undefined) top.childNodes.push({ nodeType: 4, nodeValue: m[2] });
    else if (m[3]) stack.pop();
    else if (m[4]) {
      const attributes = [];
      (m[5] || "").replace(/([\w:-]+)\s*=\s*"([^"]*)"/g, (_, name, value) => { attributes.push({ name, value }); return ""; });
      const n = { nodeType: 1, localName: m[4], attributes, childNodes: [] };
      top.childNodes.push(n);
      if (!m[6]) stack.push(n);
    } else top.childNodes.push({ nodeType: 3, nodeValue: m[7] });
  }
  return rootNode.childNodes.find((n) => n.nodeType === 1);
}

test("parseOrder accepts a JSON array of strings only", () => {
  assert.deepEqual(T.parseOrder('["lights","today"]'), ["lights", "today"]);
  assert.deepEqual(T.parseOrder('["a", 3, null, "b"]'), ["a", "b"]);
  assert.deepEqual(T.parseOrder("{}"), []);
  assert.deepEqual(T.parseOrder("not json"), []);
  assert.deepEqual(T.parseOrder(null), []);
});
test("mergeOrder: saved order first, unknown ids dropped, duplicates once, new tiles at the end", () => {
  assert.deepEqual(T.mergeOrder(["timer", "today"], IDS), ["timer", "today", "weather", "lights", "shopping", "plugs"]);
  assert.deepEqual(T.mergeOrder(["gone", "plugs", "plugs", "today"], IDS), ["plugs", "today", "weather", "lights", "shopping", "timer"]);
  assert.deepEqual(T.mergeOrder([], IDS), IDS);
  assert.deepEqual(T.mergeOrder(IDS.slice().reverse(), IDS), IDS.slice().reverse());
});
test("moveTile moves among the visible tiles", () => {
  assert.deepEqual(T.moveTile(IDS, IDS, "timer", 0), ["timer", "today", "weather", "lights", "shopping", "plugs"]);
  assert.deepEqual(T.moveTile(IDS, IDS, "today", 5), ["weather", "lights", "shopping", "plugs", "timer", "today"]);
  assert.deepEqual(T.moveTile(IDS, IDS, "lights", 1), ["today", "lights", "weather", "shopping", "plugs", "timer"]);
  assert.deepEqual(T.moveTile(IDS, IDS, "lights", 2), IDS); // already there
  assert.deepEqual(T.moveTile(IDS, IDS, "lights", 99), ["today", "weather", "shopping", "plugs", "timer", "lights"]); // clamped
});
test("moveTile: hidden tiles keep their place in the order", () => {
  const vis = ["today", "lights", "shopping", "plugs", "timer"]; // weather hidden (no data)
  const out = T.moveTile(IDS, vis, "timer", 0);
  assert.equal(out[1], "weather");
  assert.deepEqual(out.filter((x) => x !== "weather"), ["timer", "today", "lights", "shopping", "plugs"]);
  assert.deepEqual(T.moveTile(IDS, vis, "weather", 0), IDS); // a hidden tile is not moved
  assert.deepEqual(T.moveTile(IDS, IDS, "unknown", 0), IDS);
});
test("tileSizes: the size belongs to the place, and no number of tiles leaves a hole in the 6 columns", () => {
  assert.deepEqual(T.tileSizes(6).sizes, ["wide", "half", "half", "small", "small", "small"]);
  assert.deepEqual(T.tileSizes(5).sizes, ["wide", "half", "half", "half", "half"]);
  assert.deepEqual(T.tileSizes(0), { sizes: [], heights: [] });
  const span = { wide: 6, half: 3, small: 2 };
  for (let n = 1; n <= 12; n++) {
    const p = T.tileSizes(n);
    assert.equal(p.sizes.length, n);
    assert.equal(p.sizes.reduce((a, s) => a + span[s], 0), 6 * p.heights.length, "n = " + n);
  }
});
test("slotAt: the slot under the point, else the nearest one", () => {
  const r = [{ left: 0, top: 0, width: 100, height: 100 }, { left: 110, top: 0, width: 100, height: 100 }, { left: 0, top: 110, width: 210, height: 100 }];
  assert.equal(T.slotAt(r, 50, 50), 0);
  assert.equal(T.slotAt(r, 150, 20), 1);
  assert.equal(T.slotAt(r, 200, 200), 2); // the wide last slot
  assert.equal(T.slotAt(r, 105, 50), 0); // the gap: nearest centre (tie keeps the first)
  assert.equal(T.slotAt(r, 400, 40), 1);
  assert.equal(T.slotAt([], 1, 1), -1);
});
test("Press: a short still press is a tap", () => {
  const p = new T.Press(false);
  p.down(0, 100, 100);
  assert.equal(p.move(100, 104, 103), "press");
  assert.equal(p.up(300), "tap");
});
test("Press: held 600 ms without moving is a long-press; moving afterwards is a drag that drops", () => {
  const p = new T.Press(false);
  p.down(0, 100, 100);
  assert.equal(p.tick(599), "press");
  assert.equal(p.tick(600), "long");
  assert.equal(p.move(700, 103, 100), "long"); // still inside the slop
  assert.equal(p.move(750, 160, 100), "drag");
  assert.equal(p.up(900), "drop");
  const q = new T.Press(false);
  q.down(0, 0, 0);
  assert.equal(q.up(650), "long"); // released after the threshold without moving
});
test("Press: moving 10 px before the threshold cancels the long-press (not a drag outside edit mode)", () => {
  const p = new T.Press(false);
  p.down(0, 100, 100);
  assert.equal(p.move(200, 110, 100), "moved");
  assert.equal(p.tick(800), "moved");
  assert.equal(p.up(900), "moved");
  const q = new T.Press(false);
  q.down(0, 100, 100);
  assert.equal(q.move(150, 107, 107), "press"); // 9.9 px: still a press
  assert.equal(q.move(200, 108, 108), "moved"); // the distance counts, not one axis
});
test("Press in edit mode: a move starts the drag at once, a still press stays a tap", () => {
  const p = new T.Press(true);
  p.down(0, 10, 10);
  assert.equal(p.move(50, 30, 10), "drag");
  assert.equal(p.up(100), "drop");
  const q = new T.Press(true);
  q.down(0, 10, 10);
  assert.equal(q.up(100), "tap");
});
test("classifySwipe: horizontal, longer than 60 px, left = next day", () => {
  assert.equal(T.classifySwipe(-80, 5), "next");
  assert.equal(T.classifySwipe(90, -10), "prev");
  assert.equal(T.classifySwipe(60, 0), "none"); // not longer than 60
  assert.equal(T.classifySwipe(-70, 65), "none"); // not horizontal enough
  assert.equal(T.classifySwipe(10, 200), "none");
  assert.equal(T.classifySwipe(0, 0), "none");
});
test("stepDay: clamps to the forecast, bounces before today and after the last day", () => {
  assert.deepEqual(T.stepDay(0, "next", 7), { index: 1, bounce: false });
  assert.deepEqual(T.stepDay(3, "prev", 7), { index: 2, bounce: false });
  assert.deepEqual(T.stepDay(0, "prev", 7), { index: 0, bounce: true });
  assert.deepEqual(T.stepDay(6, "next", 7), { index: 6, bounce: true });
  assert.deepEqual(T.stepDay(5, "none", 7), { index: 5, bounce: false });
  assert.deepEqual(T.stepDay(9, "none", 3), { index: 2, bounce: false }); // a stale index after fewer days
  assert.deepEqual(T.stepDay(0, "next", 1), { index: 0, bounce: true });
  assert.equal(T.clampDay(-2, 7), 0);
  assert.equal(T.clampDay(4, 0), 0);
});
test("usableDays keeps dated days, at most 7; anything else gives none", () => {
  const days = Array.from({ length: 9 }, (_, i) => ({ date: "2026-12-" + String(16 + i).padStart(2, "0"), max: i }));
  assert.equal(T.usableDays(days).length, 7);
  assert.deepEqual(T.usableDays([{ date: "x" }, null, { date: "2026-12-17" }]).map((d) => d.date), ["2026-12-17"]);
  assert.deepEqual(T.usableDays(undefined), []);
  assert.deepEqual(T.usableDays("days"), []);
});
test("sampleHours spreads a full day over at most 8 columns", () => {
  const day = Array.from({ length: 24 }, (_, i) => ({ time: String(i).padStart(2, "0") + ":00", temp: i }));
  const s = T.sampleHours(day);
  assert.equal(s.length, 8);
  assert.deepEqual(s.map((h) => h.time.slice(0, 2)), ["00", "03", "06", "09", "12", "15", "18", "21"]);
  assert.equal(T.sampleHours(day.slice(0, 5)).length, 5);
  assert.deepEqual(T.sampleHours(null), []);
});
test("dayLabel: Today, Tomorrow, then the weekday and date (DE/EN)", () => {
  assert.equal(T.dayLabel({ date: "2026-12-16" }, 0, "en"), "Today");
  assert.equal(T.dayLabel({ date: "2026-12-17" }, 1, "de"), "Morgen");
  assert.match(T.dayLabel({ date: "2026-12-18" }, 2, "en"), /Friday/);
  assert.match(T.dayLabel({ date: "2026-12-18" }, 2, "en"), /18/);
  assert.match(T.dayLabel({ date: "2026-12-18" }, 2, "de"), /Freitag/);
  assert.equal(T.dayLabel({ date: "bad" }, 3, "en"), "");
});
test("checkSvg accepts the server's QR SVG", () => {
  const real = process.argv[2] ? fs.readFileSync(process.argv[2], "utf8") : null;
  const sample = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 29 29" shape-rendering="crispEdges" role="img" aria-label="Wi-Fi QR code">'
    + '<rect width="29" height="29" fill="#ffffff"/><path d="M4 4h1v1h-1zM5 4h1v1h-1z" fill="#000000"/></svg>';
  assert.equal(T.checkSvg(xml(sample)), true);
  if (real) assert.equal(T.checkSvg(xml(real)), true, "the real server SVG");
  assert.equal(T.checkSvg(xml('<svg viewBox="0 0 2 2">\n  <rect x="0" y="0" width="2" height="2" fill="white"/>\n</svg>')), true);
});
test("checkSvg rejects scripts, foreignObject, handlers, links, styles and odd values", () => {
  const bad = [
    '<svg viewBox="0 0 2 2"><script>alert(1)</script></svg>',
    '<svg viewBox="0 0 2 2"><foreignObject width="2" height="2"></foreignObject></svg>',
    '<svg viewBox="0 0 2 2" onload="alert(1)"><rect width="2" height="2"/></svg>',
    '<svg viewBox="0 0 2 2"><rect width="2" height="2" onclick="x()"/></svg>',
    '<svg viewBox="0 0 2 2"><a href="x"><rect width="2" height="2"/></a></svg>',
    '<svg viewBox="0 0 2 2"><use href="#a"/></svg>',
    '<svg viewBox="0 0 2 2"><path d="M0 0" href="x"/></svg>',
    '<svg viewBox="0 0 2 2" xmlns:xlink="x"><rect width="2" height="2"/></svg>',
    '<svg viewBox="0 0 2 2"><rect width="2" height="2" style="fill:red"/></svg>',
    '<svg viewBox="0 0 2 2"><style>rect{}</style></svg>',
    '<svg viewBox="0 0 2 2"><rect width="2" height="2" fill="url(#g)"/></svg>',
    '<svg viewBox="0 0 2 2"><path d="javascript:alert(1)"/></svg>',
    '<svg viewBox="0 0 2 2"><rect width="2" height="2"/>text</svg>',
    '<svg viewBox="0 0 2 2"><!-- note --><rect width="2" height="2"/></svg>',
    '<svg viewBox="0 0 2 2"><![CDATA[x]]></svg>',
    '<svg viewBox="0 0 2 2"><svg viewBox="0 0 1 1"/></svg>', // a nested svg
    '<svg viewBox="0 0 2 2"><path d="M0 0"><script/></path></svg>', // deeper down
    '<rect width="2" height="2"/>', // not an svg root
    '<svg xmlns="x" viewBox="0 0 2 2"/>',
  ];
  bad.forEach((src) => assert.equal(T.checkSvg(xml(src)), false, src));
  assert.equal(T.checkSvg(null), false);
  assert.equal(T.checkSvg({ nodeType: 3, nodeValue: "svg" }), false);
});
test("RefreshPlanner: the first reply refreshes now, a burst folds into one trailing run, one late run after the last", () => {
  const p = new T.RefreshPlanner(800, 2500);
  assert.deepEqual(p.trigger(1000), { runNow: true, trailingAt: null, lateAt: 3500 });
  assert.deepEqual(p.trigger(1200), { runNow: false, trailingAt: 1800, lateAt: 3700 });
  assert.deepEqual(p.trigger(1500), { runNow: false, trailingAt: 1800, lateAt: 4000 }); // no second trailing run
  p.done(1800, "trailing");
  p.done(4000, "late");
  assert.deepEqual(p.trigger(10000), { runNow: true, trailingAt: null, lateAt: 12500 }); // a later reply: at once again
});
test("RefreshPlanner: a reply soon after the late run waits for the gap", () => {
  const p = new T.RefreshPlanner(800, 2500);
  p.trigger(0);
  p.done(2500, "late");
  assert.deepEqual(p.trigger(2700), { runNow: false, trailingAt: 3300, lateAt: 5200 });
});
test("strings exist in DE and EN with the same keys", () => {
  assert.deepEqual(Object.keys(T.STRINGS.de).sort(), Object.keys(T.STRINGS.en).sort());
  ["tiles_done", "set_tiles_reset", "wx_today", "wx_tomorrow", "wifi", "wifi_show", "wifi_pass_show"].forEach((k) => assert.ok(T.STRINGS.en[k] && T.STRINGS.de[k], k));
  assert.equal(T.ORDER_KEY, "jarvis.kiosk.tiles.order");
  assert.equal(T.LONG_MS, 600);
  assert.equal(T.SLOP_PX, 10);
  assert.equal(T.SWIPE_PX, 60);
});

test("fairPick: everybody gets the same share of the lines, the rest as it comes, the order stays", () => {
  const rows = [0, 0, 0, 0, 1, 1, 2].map((who, i) => ({ who, i }));
  const at = (n) => T.fairPick(rows, n).map((x) => x.i);
  assert.deepEqual(at(3), [0, 4, 6]);
  assert.deepEqual(at(5), [0, 1, 2, 4, 6]);
  assert.deepEqual(at(2), [0, 1]); // fewer lines than people: the most urgent
  assert.deepEqual(at(9), [0, 1, 2, 3, 4, 5, 6]);
  assert.deepEqual(T.fairPick([], 3), []);
});

test("the number at the top is what is listed plus the rest", () => {
  for (const [total, listed] of [[10, 3], [10, 7], [3, 3], [0, 0]]) assert.equal(listed + T.todoRest(total, listed), total);
  assert.equal(T.todoRest(undefined, 0), 0);
});

let failed = 0;
for (const [name, fn] of tests) {
  try { fn(); console.log("ok  ", name); } catch (e) { failed++; console.log("FAIL", name, "\n", e && e.message); }
}
console.log(tests.length - failed + "/" + tests.length + " passed");
process.exit(failed ? 1 : 0);
