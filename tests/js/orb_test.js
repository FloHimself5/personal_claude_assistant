// Port of the app's OrbMorphTest.kt / OrbLogicTest.kt against kiosk/web/orb.js (run by tests/test_kiosk_orb.py).
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const O = require(path.join(__dirname, "..", "..", "src", "personal_claude_assistant", "kiosk", "web", "orb.js"));

const { OrbMorph: M, OrbLogic: L, OrbColor: C, STATES } = O;
const S = Object.fromEntries(STATES.map((n, i) => [n.toUpperCase(), i]));
const accent = 197;
const t = (s, dots = 0) => M.target(s, dots, accent, true);
const morph = (s = S.IDLE) => new M(s, t(s));
const run = (m, seconds, level = 0) => { for (let i = 0; i < Math.trunc(seconds * 60); i++) m.step(1 / 60, level); };
const near = (exp, act, tol, msg) => assert.ok(Math.abs(exp - act) <= tol, `${msg || ""} expected ${exp} got ${act}`);
const tests = [];
const test = (name, fn) => tests.push([name, fn]);

// ---------- OrbMorphTest
test("settlesOnTheTargetWithinAboutHalfASecond", () => {
  const m = morph();
  m.setTarget(S.THINKING, t(S.THINKING));
  run(m, 0.6);
  const goal = t(S.THINKING);
  const start = t(S.IDLE)[M.P_BODY];
  assert.ok(Math.abs(m.v[M.P_BODY] - goal[M.P_BODY]) < 0.1 * Math.abs(goal[M.P_BODY] - start));
  run(m, 2);
  for (let i = 0; i < M.N; i++) near(goal[i], m.v[i], 1e-3, "param " + i);
});

test("interruptedTransitionContinuesFromCurrentValuesWithoutJumps", () => {
  const m = morph();
  m.setTarget(S.RECORDING, t(S.RECORDING));
  run(m, 0.15);
  const before = m.v.slice();
  m.step(1 / 60, 0);
  const mid = m.v.slice();
  const a = t(S.IDLE), b = t(S.RECORDING), c = t(S.THINKING);
  m.setTarget(S.THINKING, c);
  m.step(1 / 60, 0);
  for (let i = 0; i < M.N; i++) {
    const range = Math.max(Math.abs(a[i] - b[i]), Math.abs(b[i] - c[i]), Math.abs(a[i] - c[i]), 1e-3);
    const kink = Math.abs((m.v[i] - mid[i]) - (mid[i] - before[i]));
    assert.ok(kink < 0.06 * range, "param " + i + " kinked");
    assert.ok(Math.abs(m.v[i] - mid[i]) < 0.25 * range, "param " + i + " jumped");
  }
});

test("recordingArrivesInAboutFourHundredMilliseconds", () => {
  const m = morph();
  const goal = t(S.RECORDING), from = t(S.IDLE);
  m.setTarget(S.RECORDING, goal);
  run(m, 0.4);
  const c = M.colour(M.C_CORE1) + 1;
  assert.ok((m.v[c] - from[c]) / (goal[c] - from[c]) > 0.9);
});

test("noOvershootFromRest", () => {
  const m = morph();
  const goal = t(S.LISTENING);
  m.setTarget(S.LISTENING, goal);
  const start = t(S.IDLE)[M.P_BODY];
  for (let i = 0; i < 200; i++) {
    m.step(1 / 60, 0);
    assert.ok(m.v[M.P_BODY] >= start && m.v[M.P_BODY] <= goal[M.P_BODY] + 1e-4);
  }
});

test("colourPathRunsThroughOklabNotRgbAndLagsTheShape", () => {
  const m = morph();
  const goal = t(S.NEEDS_YOU);
  m.setTarget(S.NEEDS_YOU, goal);
  run(m, 0.3);
  const body = M.P_BODY, c = M.colour(M.C_CORE1), from = t(S.IDLE);
  const frac = (i) => (m.v[i] - from[i]) / (goal[i] - from[i]);
  assert.ok(frac(c) < frac(body) || Math.abs(goal[body] - from[body]) < 1e-6);
  near(frac(c), frac(c + 1), 1e-3);
  near(frac(c), frac(c + 2), 1e-3);
  const rgb = new Float32Array(3);
  C.oklabToRgb(m.v, c, rgb);
  assert.ok(Array.from(rgb).every((x) => x >= 0 && x <= 1));
});

test("oklabRoundTrip", () => {
  const v = new Float32Array(3);
  C.hslToRgb(197, 0.85, 0.44, v);
  const rgb = v.slice();
  C.rgbToOklab(v);
  const back = new Float32Array(3);
  C.oklabToRgb(v, 0, back);
  for (let i = 0; i < 3; i++) near(rgb[i], back[i], 1e-3);
  C.hslToRgb(0, 0, 1, v);
  C.rgbToOklab(v);
  near(1, v[0], 1e-3);
});

test("recordingTurnsClearlyRedButKeepsSize", () => {
  const idle = t(S.IDLE), rec = t(S.RECORDING), c = M.colour(M.C_CORE1);
  const hueDist = (x, y) => Math.hypot(x[c + 1] - y[c + 1], x[c + 2] - y[c + 2]);
  const rose = M.target(S.IDLE, 0, 347, true);
  assert.ok(rec[c + 1] > idle[c + 1]);
  assert.ok(rec[c] >= idle[c]);
  assert.ok(hueDist(rec, rose) < hueDist(rec, idle));
  assert.ok(rec[M.P_BODY] > idle[M.P_BODY]);
  assert.ok(rec[M.P_BODY] < idle[M.P_BODY] * 1.1);
});

test("phasesNeverResetOnStateChange", () => {
  const m = morph();
  run(m, 1.3);
  const angle = m.moonAngle[0], breath = m.breath;
  m.setTarget(S.NEEDS_YOU, t(S.NEEDS_YOU));
  m.step(1 / 60, 0);
  assert.ok(Math.abs(m.moonAngle[0] - angle) < 0.1);
  assert.ok(Math.abs(m.breath - breath) < 0.05);
  assert.ok(m.v[M.moon(0, M.M_SPEED)] < (L.TAU / 2.4) * 0.3);
});

test("moonsFadeInAndOutIndividuallyAndHiddenCometsWaitBehindTheLead", () => {
  const m = morph(S.TOOLS);
  const a = (k) => m.v[M.moon(k, M.M_ALPHA)];
  assert.equal(a(1), 0);
  m.setTarget(S.TOOLS, t(S.TOOLS, 2));
  run(m, 0.1);
  assert.ok(a(1) >= 0.01 && a(1) <= 1);
  assert.equal(a(2), 0);
  run(m, 2);
  near(1, a(0), 1e-3);
  near(1, a(1), 1e-3);
  const gap = (m.moonAngle[0] - m.moonAngle[M.COMET_FIRST] + 2 * L.TAU) % L.TAU;
  near(M.COMET_GAP, gap, 1e-3);
  const before = m.moonAngle[1];
  m.setTarget(S.THINKING, t(S.THINKING, 2));
  run(m, 0.1);
  assert.ok(a(M.COMET_FIRST) > M.HIDDEN);
  assert.ok(a(1) < 1);
  assert.notEqual(m.moonAngle[1], before);
  run(m, 2);
  near(0, a(1), 1e-3);
  near(0, m.v[M.moon(1, M.M_SIZE)], 1e-3);
});

test("levelFollowerAttacksFastAndReleasesSlowly", () => {
  const m = morph(S.RECORDING);
  for (let i = 0; i < 6; i++) m.step(1 / 60, 1);
  assert.ok(m.level > 0.75);
  for (let i = 0; i < 6; i++) m.step(1 / 60, 0);
  assert.ok(m.level > 0.5);
  run(m, 1.5);
  assert.ok(m.level < 0.01);
});

test("snapForReducedMotion", () => {
  const m = morph();
  const goal = t(S.OFFLINE);
  m.setTarget(S.OFFLINE, goal, true);
  for (let i = 0; i < M.N; i++) assert.equal(m.v[i], goal[i]);
});

test("colourVersionOnlyMovesWhileColoursMove", () => {
  const m = morph();
  run(m, 0.5);
  const v0 = m.colourVersion;
  run(m, 0.5);
  assert.equal(m.colourVersion, v0);
  m.setTarget(S.NEEDS_YOU, t(S.NEEDS_YOU));
  m.step(1 / 60, 0);
  assert.ok(m.colourVersion > v0);
  assert.ok(!Array.from(m.v).some(Number.isNaN));
});

// ---------- the Kotlin constants, pinned (a change in OrbMorph.kt must be mirrored)
test("constantsMatchTheKotlin", () => {
  assert.equal(M.N, 12 + 3 * 6 + 5 * 4 + 6 * 3);
  assert.equal(M.OMEGA, Math.fround(9.5));
  assert.equal(M.OMEGA_COLOUR, Math.fround(7.2));
  assert.equal(M.OMEGA_QUICK, Math.fround(11.5));
  assert.equal(M.SPIN_SPEED, Math.fround(0.12));
  assert.equal(O.FROZEN_LEVEL, Math.fround(0.45));
  assert.deepEqual(M.MOON_RING, [0, 1, 2, 0, 0]);
  assert.deepEqual(STATES, ["idle", "listening", "recording", "cancel", "thinking", "speaking", "tools", "needs_you", "offline"]);
  const th = t(S.THINKING);
  assert.equal(th[M.P_BODY], Math.fround(0.29));
  assert.equal(th[M.P_GLOW], Math.fround(1.7));
  assert.equal(th[M.moon(0, M.M_TRAIL)], 7);
  assert.equal(th[M.ring(1, M.R_ROT)], Math.fround(0.9));
  const off = t(S.OFFLINE);
  assert.equal(off[M.ring(0, M.R_DASH)], 1);
  assert.equal(t(S.SPEAKING)[M.P_SPIN], M.SPIN_SPEED);
  assert.equal(t(S.IDLE)[M.P_BODY], Math.fround(Math.fround(0.33) * Math.fround(0.88)));
  assert.equal(t(S.NEEDS_YOU)[M.P_BEAT], 1);
});

test("everyStateConvergesToItsPose", () => {
  for (const name of STATES) {
    const s = S[name.toUpperCase()];
    for (const from of [S.IDLE, S.THINKING]) {
      const m = morph(from);
      const goal = t(s, 2);
      m.setTarget(s, goal);
      run(m, 3, 0.5);
      for (let i = 0; i < M.N; i++) near(goal[i], m.v[i], 1e-3, name + " param " + i);
      assert.ok(!m.moving, name + " still moving");
    }
  }
});

// ---------- OrbLogicTest
test("idleWhenNothingHappens", () => assert.equal(L.resolve({}), S.IDLE));
test("voiceStatesWinOverEverything", () => {
  const busy = { typing: true, needsYou: true, agents: 2, connected: false };
  assert.equal(L.resolve({ ...busy, cancelArmed: true, recording: true }), S.CANCEL);
  assert.equal(L.resolve({ ...busy, recording: true, listening: true }), S.RECORDING);
  assert.equal(L.resolve({ ...busy, listening: true, speaking: true }), S.LISTENING);
  assert.equal(L.resolve({ ...busy, speaking: true }), S.SPEAKING);
});
test("offlineBeforeWork", () => assert.equal(L.resolve({ connected: false, typing: true, agents: 1 }), S.OFFLINE));
test("thinkingThenNeedsYouThenTools", () => {
  assert.equal(L.resolve({ sending: true, needsYou: true }), S.THINKING);
  assert.equal(L.resolve({ typing: true, agents: 3 }), S.THINKING);
  assert.equal(L.resolve({ needsYou: true, agents: 3 }), S.NEEDS_YOU);
  assert.equal(L.resolve({ agents: 1 }), S.TOOLS);
});
test("needsYouFromWaitingJobsOrInboxAsks", () => {
  assert.ok(L.needsYou(1, []));
  assert.ok(L.needsYou(0, ["money", "approval"]));
  assert.ok(L.needsYou(0, ["question"]));
  assert.ok(!L.needsYou(0, ["money", "digest", "mail"]));
  assert.ok(!L.needsYou(0, []));
});
test("stylesFollowThePicks", () => {
  const want = { IDLE: "H", LISTENING: "A", RECORDING: "A", THINKING: "C", SPEAKING: "H", TOOLS: "H", NEEDS_YOU: "H", OFFLINE: "C" };
  for (const [k, v] of Object.entries(want)) assert.equal(L.style(S[k]), v, k);
});
test("hapticsOnTheThreeMoments", () => {
  assert.ok(!L.buzz(S.IDLE, S.RECORDING));
  assert.ok(!L.buzz(S.CANCEL, S.RECORDING));
  assert.ok(L.buzz(S.THINKING, S.IDLE));
  assert.ok(L.buzz(S.THINKING, S.SPEAKING));
  assert.ok(!L.buzz(S.THINKING, S.OFFLINE));
  assert.ok(L.buzz(S.TOOLS, S.NEEDS_YOU));
  assert.ok(!L.buzz(S.NEEDS_YOU, S.NEEDS_YOU));
  assert.ok(!L.buzz(S.IDLE, S.TOOLS));
  assert.ok(!L.buzz(S.IDLE, S.OFFLINE));
});
test("coloursFollowAccentExceptFixedStates", () => {
  near(197, L.hue(S.IDLE, 197).h, 0.01);
  near(330, L.hue(S.IDLE, 330).h, 0.01);
  near(35, L.hue(S.THINKING, 330).h2, 0.01);
  near(347, L.hue(S.RECORDING, 145).h, 0.01);
  near(40, L.hue(S.NEEDS_YOU, 145).h, 0.01);
  assert.ok(L.hue(S.OFFLINE, 197).s < 0.2);
});
test("levelsAndDotsStayInRange", () => {
  for (let i = 0; i <= 2000; i++) {
    const v = L.simulatedLevel(i * 0.013);
    assert.ok(v >= 0 && v <= 1);
    const b = L.beat(i * 0.013, 1.8);
    assert.ok(b >= 0 && b <= 1);
  }
  assert.equal(L.orbitDots(0), 0);
  assert.equal(L.orbitDots(7), 3);
  assert.ok(L.voiced(S.SPEAKING));
  assert.ok(!L.voiced(S.THINKING));
});

// ---------- kiosk mapping and the create() contract on a fake canvas
test("kioskStatesMapToAppStates", () => {
  for (const [k, v] of Object.entries(O.KIOSK_STATES)) assert.ok(STATES.includes(v), k);
  for (const k of ["idle", "listening", "thinking", "speaking", "error"]) assert.ok(O.KIOSK_STATES[k], k);
});

test("createDrivesTheMorphAndStopsOnDestroy", () => {
  const calls = { stroke: 0, fill: 0 };
  const grad = { addColorStop() {} };
  const ctx = new Proxy({}, {
    get(_, k) {
      if (k === "createRadialGradient") return () => grad;
      if (k === "fill" || k === "stroke") return () => { calls[k]++; };
      return () => {};
    },
    set() { return true; },
  });
  const canvas = { getContext: () => ctx, style: {}, width: 0, height: 0 };
  const queue = [];
  const g = globalThis;
  g.requestAnimationFrame = (fn) => { queue.push(fn); return queue.length; };
  g.cancelAnimationFrame = () => { queue.length = 0; };
  g.devicePixelRatio = 2;
  const orb = O.create(canvas, { diameter: 240, dark: true, reducedMotion: false });
  assert.equal(canvas.width, 480);
  assert.equal(canvas.style.width, "240px");
  orb.setState("thinking");
  orb.setLevel(0.8);
  orb.setAgents(2);
  let now = 0;
  for (let i = 0; i < 120 && queue.length; i++) { const fn = queue.shift(); now += 1000 / 60; fn(now); }
  near(t(S.THINKING, 2)[M.P_BODY], orb.morph.v[M.P_BODY], 1e-3);
  assert.ok(calls.fill > 0 && calls.stroke > 0);
  assert.throws(() => orb.setState("bogus"));
  orb.setReducedMotion(true); // snaps and stops the loop
  assert.equal(queue.length, 0);
  orb.setState("offline");
  for (let i = 0; i < M.N; i++) assert.equal(orb.morph.v[i], orb.morph.goal(i));
  orb.setReducedMotion(false);
  assert.equal(queue.length, 1);
  orb.destroy();
  assert.equal(queue.length, 0);
});

// ---------- PushToTalk (port of the app's PushToTalk.kt)
test("pttPressRecordsSecondFingerAndBusyAreIgnored", () => {
  const p = new O.PushToTalk();
  assert.equal(p.down(0, true), "none");
  assert.equal(p.down(0, false), "start");
  assert.equal(p.down(10, false), "none");
  assert.equal(p.phase, "recording");
});
test("pttReleaseSendsAfterTheMinimumAndDiscardsWithHintBefore", () => {
  let p = new O.PushToTalk();
  p.down(1000, false);
  assert.deepEqual(p.up(1000 + O.PushToTalk.MIN_MS), { action: "send", hint: false });
  p = new O.PushToTalk();
  p.down(1000, false);
  assert.deepEqual(p.up(1000 + O.PushToTalk.MIN_MS - 1), { action: "discard", hint: true });
  assert.equal(p.phase, "idle");
});
test("pttSlideBeyondThresholdArmsCancelAndReleaseDiscards", () => {
  const p = new O.PushToTalk();
  p.down(0, false);
  assert.equal(p.move(120, 120), false); // exactly on the threshold is still recording
  assert.equal(p.move(121, 120), true);
  assert.equal(p.phase, "cancel");
  assert.equal(p.move(500, 120), false);
  assert.equal(p.move(100, 120), true); // sliding back re-arms the recording
  assert.equal(p.phase, "recording");
  p.move(300, 120);
  assert.deepEqual(p.up(99999), { action: "discard", hint: false });
});
test("pttAbortDiscardsSilentlyAndIdleEventsDoNothing", () => {
  const p = new O.PushToTalk();
  assert.equal(p.up(5).action, "none");
  assert.equal(p.abort().action, "none");
  assert.equal(p.move(999, 120), false);
  p.down(0, false);
  assert.deepEqual(p.abort(), { action: "discard", hint: false });
  assert.equal(p.active, false);
  p.down(0, false);
  p.startFailed();
  assert.equal(p.active, false);
});
test("pttClockAndThresholdConstants", () => {
  assert.equal(O.PushToTalk.clock(3999), "0:03");
  assert.equal(O.PushToTalk.clock(75000), "1:15");
  assert.equal(O.PushToTalk.CANCEL_PX, 120);
  assert.equal(O.PushToTalk.MIN_MS, 600);
  assert.equal(O.KIOSK_STATES.cancel, "cancel");
  assert.ok(O.STATES.includes("cancel"));
});

let failed = 0;
for (const [name, fn] of tests) {
  try { fn(); } catch (e) { failed++; console.log("FAIL " + name + ": " + e.message); }
}
console.log(`${tests.length - failed}/${tests.length} passed`);
process.exit(failed ? 1 : 0);
