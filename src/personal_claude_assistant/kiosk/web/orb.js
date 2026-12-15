/* Jarvis orb: a 1:1 port of the Android app's orb (android/.../ui/OrbLogic.kt, OrbMorph.kt, Orb.kt).
 * Same constants, same spring step, same pose per state, same painter. Keep in sync: a change in Orb*.kt is
 * mirrored here (see docs/kiosk.md, "Orb"). Floats: parameters live in Float32Arrays and constants are
 * Math.fround'ed like the Kotlin Float values; intermediate maths runs in doubles (differences stay at the
 * level of one float ulp).
 *
 * API: JarvisOrb.create(canvas, {diameter, dark, hue, reducedMotion}) ->
 *   {setState(name), setLevel(0..1), setAgents(n), setReducedMotion(bool), setDiameter(px), destroy()}
 * name = the app's OrbState, lowercase: idle listening recording cancel thinking speaking tools needs_you offline.
 * JarvisOrb.KIOSK_STATES maps the kiosk page's own states to those. */
(function (root) {
  "use strict";
  const f = Math.fround;
  const PI = Math.PI;
  const TAU = f(2 * PI);

  // ---------- OrbLogic.kt
  const STATES = ["idle", "listening", "recording", "cancel", "thinking", "speaking", "tools", "needs_you", "offline"];
  const IDLE = 0, LISTENING = 1, RECORDING = 2, CANCEL = 3, THINKING = 4, SPEAKING = 5, TOOLS = 6, NEEDS_YOU = 7, OFFLINE = 8;
  const NEEDS_KINDS = ["approval", "question"];

  const OrbLogic = {
    TAU: TAU,
    NEEDS_KINDS: NEEDS_KINDS,
    /** Highest first: the voice states, then offline, thinking, needs-you, running agents. */
    resolve(i) {
      i = Object.assign({ cancelArmed: false, recording: false, listening: false, speaking: false, sending: false,
        typing: false, connected: true, needsYou: false, agents: 0 }, i || {});
      if (i.cancelArmed) return CANCEL;
      if (i.recording) return RECORDING;
      if (i.listening) return LISTENING;
      if (i.speaking) return SPEAKING;
      if (!i.connected) return OFFLINE;
      if (i.sending || i.typing) return THINKING;
      if (i.needsYou) return NEEDS_YOU;
      if (i.agents > 0) return TOOLS;
      return IDLE;
    },
    needsYou(jobsWaiting, kinds) { return jobsWaiting > 0 || (kinds || []).some((k) => NEEDS_KINDS.indexOf(k) >= 0); },
    style(s) {
      if (s === LISTENING || s === RECORDING || s === CANCEL) return "A";
      if (s === THINKING || s === OFFLINE) return "C";
      return "H";
    },
    voiced(s) { return s === LISTENING || s === RECORDING || s === SPEAKING; },
    buzz(prev, next) {
      if (prev === next) return false;
      if (next === RECORDING) return false;
      if (next === NEEDS_YOU) return true;
      if (prev === THINKING) return next !== OFFLINE && next !== CANCEL;
      return false;
    },
    /** Colours per state: {h, s, h2}; accent states follow accentHue (the prototype is tuned for Blue, 197). */
    hue(s, accentHue) {
      const a = (d) => f((f(f(accentHue + d) % 360) + 360) % 360);
      switch (s) {
        case IDLE: return { h: a(0), s: f(0.85), h2: a(0) };
        case LISTENING: return { h: a(0), s: f(0.9), h2: a(-12) };
        case RECORDING: return { h: 347, s: f(0.75), h2: 330 };
        case THINKING: return { h: a(3), s: f(0.85), h2: a(65) };
        case SPEAKING: return { h: a(-9), s: f(0.9), h2: a(8) };
        case TOOLS: return { h: a(0), s: f(0.85), h2: a(33) };
        case NEEDS_YOU: return { h: 40, s: f(0.95), h2: 25 };
        default: return { h: 200, s: f(0.16), h2: 200 }; // OFFLINE, CANCEL
      }
    },
    period(s) { return f([4.2, 1.6, 1.1, 1.1, 2.4, 2, 3.2, 1.8, 6][s]); },
    amp(s) { return f([0.16, 0.3, 0.34, 0.34, 0.26, 0.28, 0.2, 0.32, 0.04][s]); },
    beat(t, per) { return OrbLogic.beatAt(f(f(t / per) % 1)); },
    /** Heartbeat at a phase 0..1: two beats (the second weaker), then rest. */
    beatAt(ph) {
      const g = (c) => { const x = f(f(ph - c) / f(0.06)); return f(Math.exp(-f(x * x))); };
      return Math.max(g(f(0.08)), f(f(0.7) * g(f(0.3))));
    },
    /** A gentle, speech-like level (0..1) for a spoken reply (the app uses it for every spoken reply). */
    simulatedLevel(t) {
      const w = (fr, ph) => f(0.5 + f(0.5 * f(Math.sin(f(f(t * f(fr)) + f(ph || 0))))));
      const v = f(f(0.7) * f(f(f(0.12) + f(f(f(0.55) * w(2.3)) * w(5.7, 1.2))) + f(f(f(0.28) * w(13.1)) * w(1.1))));
      return Math.min(1, Math.max(0, v));
    },
    orbitDots(agents) { return Math.min(3, Math.max(0, agents | 0)); },
  };

  // ---------- OrbColor (OrbMorph.kt)
  const OrbColor = {
    hslToRgb(h, s, l, out, o) {
      o = o || 0;
      const hh = f(f(f(f(h % 360) + 360) % 360) / 60);
      const c = f(f(1 - Math.abs(f(f(2 * l) - 1))) * s);
      const x = f(c * f(1 - Math.abs(f(f(hh % 2) - 1))));
      const m = f(l - f(c / 2));
      let r, g, b;
      switch (Math.trunc(hh)) {
        case 0: r = c; g = x; b = 0; break;
        case 1: r = x; g = c; b = 0; break;
        case 2: r = 0; g = c; b = x; break;
        case 3: r = 0; g = x; b = c; break;
        case 4: r = x; g = 0; b = c; break;
        default: r = c; g = 0; b = x;
      }
      out[o] = f(r + m);
      out[o + 1] = f(g + m);
      out[o + 2] = f(b + m);
    },
    toLin(c) { return c <= f(0.04045) ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); },
    toSrgb(c) {
      const v = f(c <= 0.0031308 ? 12.92 * c : 1.055 * Math.pow(c, 1 / 2.4) - 0.055);
      return Math.min(1, Math.max(0, v));
    },
    /** sRGB 0..1 (in place at o) -> OKLab (L, a, b). */
    rgbToOklab(v, o) {
      o = o || 0;
      const r = OrbColor.toLin(v[o]), g = OrbColor.toLin(v[o + 1]), b = OrbColor.toLin(v[o + 2]);
      const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
      const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
      const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
      v[o] = f(0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s);
      v[o + 1] = f(1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s);
      v[o + 2] = f(0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s);
    },
    /** OKLab at src/o -> sRGB 0..1 (clamped) into out. */
    oklabToRgb(src, o, out) {
      const ll = src[o], a = src[o + 1], bb = src[o + 2];
      let l = ll + 0.3963377774 * a + 0.2158037573 * bb; l = l * l * l;
      let m = ll - 0.1055613458 * a - 0.0638541728 * bb; m = m * m * m;
      let s = ll - 0.0894841775 * a - 1.2914855480 * bb; s = s * s * s;
      out[0] = OrbColor.toSrgb(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s);
      out[1] = OrbColor.toSrgb(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s);
      out[2] = OrbColor.toSrgb(-0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s);
    },
  };

  // ---------- OrbMorph.kt
  const P_BODY = 0, P_BODY_LEVEL = 1, P_GLOW = 2, P_GLOW_BREATH = 3, P_GLOW_A = 4, P_GLOW_A_BREATH = 5;
  const P_GLOW_LEVEL = 6, P_PERIOD = 7, P_BEAT = 8, P_CORE_BREATH = 9, P_FLEX = 10, P_SPIN = 11;
  const RINGS = 3, R_ALPHA = 0, R_RADIUS = 1, R_TILT = 2, R_ROT = 3, R_WIDTH = 4, R_DASH = 5, R_N = 6;
  const P_RING = 12;
  const MOONS = 5, M_ALPHA = 0, M_SIZE = 1, M_SPEED = 2, M_TRAIL = 3, M_N = 4;
  const P_MOON = P_RING + RINGS * R_N;
  const COMET_FIRST = 3, COMET_GAP = f(0.34);
  const MOON_RING = [0, 1, 2, 0, 0];
  const C_GLOW = 0, C_CORE0 = 1, C_CORE1 = 2, C_CORE2 = 3, C_RING = 4, C_DOT = 5, COLOURS = 6;
  const P_COLOUR = P_MOON + MOONS * M_N;
  const N = P_COLOUR + COLOURS * 3;
  const OMEGA = f(9.5), OMEGA_COLOUR = f(7.2), OMEGA_QUICK = f(11.5);
  const SPIN_SPEED = f(0.12), SPIN_RELAX = f(1.2), ATTACK = f(0.06), RELEASE = f(0.25);
  const MAX_DT = f(0.1), SUB_DT = f(0.008), EPS = f(1e-4), HIDDEN = f(0.02), LOOP = 3600;
  const WARM = f(0.75), LIFT = f(0.03);
  const QUICK = [RECORDING, CANCEL];

  const ring = (i, fl) => P_RING + i * R_N + fl;
  const moon = (k, fl) => P_MOON + k * M_N + fl;
  const colour = (c) => P_COLOUR + c * 3;
  function wrapPi(a) {
    let x = f(a % TAU);
    if (x > PI) x = f(x - TAU);
    if (x < -PI) x = f(x + TAU);
    return x;
  }
  function toolSpeed(k) { return k === 1 ? f(-TAU / 8) : k === 2 ? f(TAU / 10) : f(TAU / 6); }
  const clamp01 = (x) => (x < 0 ? 0 : x > 1 ? 1 : x);

  /** Theme lightness (percent): core stops, glow, rim. */
  const lightness = (dark) => (dark ? [84, 44, 16, 62, 80] : [72, 32, 12, 42, 34]);

  function palette(hu, dim, dark, out) {
    const [l0, l1, l2, gl, rim] = lightness(dark);
    const lb = dim ? -6 : 0;
    const put = (c, s, l) => {
      const o = colour(c);
      OrbColor.hslToRgb(hu.h, clamp01(f(s)), clamp01(f(l / 100)), out, o);
      OrbColor.rgbToOklab(out, o);
    };
    put(C_GLOW, hu.s, gl);
    put(C_CORE0, hu.s, l0 + lb);
    put(C_CORE1, f(hu.s * f(0.95)), f(l1 + f(lb * f(0.6))));
    put(C_CORE2, hu.s, l2);
    put(C_RING, hu.s, rim);
    put(C_DOT, hu.s, rim + 8);
  }

  /** Every parameter of state s (its "pose"); dots: running agents (0..3). */
  function target(s, dots, accentHue, dark) {
    const t = new Float32Array(N);
    for (let i = 0; i < RINGS; i++) {
      t[ring(i, R_RADIUS)] = f(f(0.44) - f(f(0.035) * i));
      t[ring(i, R_TILT)] = f(f(0.42) - f(f(0.1) * i));
      t[ring(i, R_ROT)] = f(f(-0.25) + f(f(1.15) * i));
      t[ring(i, R_WIDTH)] = 1;
    }
    t[ring(0, R_TILT)] = f(0.38);
    for (let k = 0; k < MOONS; k++) t[moon(k, M_SPEED)] = toolSpeed(k);
    t[P_CORE_BREATH] = f(0.03);
    const body = (r, period, amp) => {
      t[P_BODY] = r;
      t[P_PERIOD] = period;
      t[P_GLOW] = f(1.5625);
      t[P_GLOW_BREATH] = f(f(1.25) * f(amp));
      t[P_GLOW_A] = f(0.75);
      t[P_GLOW_A_BREATH] = f(0.35);
    };
    const ringOn = (i, a, r, tilt, rot) => {
      t[ring(i, R_ALPHA)] = a;
      t[ring(i, R_RADIUS)] = r;
      t[ring(i, R_TILT)] = tilt;
      t[ring(i, R_ROT)] = rot;
    };
    const moonOn = (k, size, speed, trail, a) => {
      t[moon(k, M_ALPHA)] = a === undefined ? 1 : a;
      t[moon(k, M_SIZE)] = size;
      t[moon(k, M_SPEED)] = speed;
      t[moon(k, M_TRAIL)] = trail;
    };
    const orbitBody = f(f(0.33) * f(0.88));
    switch (s) {
      case IDLE:
        body(orbitBody, 4.2, 0.16);
        ringOn(0, 0.07, 0.44, 0.38, -0.25);
        moonOn(0, 2, f(TAU / 14), 0);
        break;
      case LISTENING:
        body(0.33, 1.6, 0.3);
        t[P_BODY_LEVEL] = 0.16;
        t[P_GLOW_LEVEL] = 0.5;
        break;
      case RECORDING:
        body(0.31, 1.6, 0.14);
        t[P_BODY_LEVEL] = 0.06;
        t[P_GLOW_LEVEL] = 1;
        t[P_GLOW_A] = 0.9;
        ringOn(0, 0.04, 0.44, 0.38, -0.25);
        moonOn(0, 2, f(TAU / 14), 0, 0.5);
        break;
      case CANCEL:
        body(f(f(0.33) * f(0.9)), 1.1, 0.2);
        break;
      case THINKING:
        body(0.29, 2.4, 0);
        t[P_GLOW] = 1.7;
        t[P_GLOW_A] = 0.8;
        t[P_GLOW_A_BREATH] = 0.2;
        ringOn(0, 0.14, 0.43, 0.38, -0.25);
        ringOn(1, 0.07, 0.43, 0.25, 0.9);
        moonOn(0, 2.6, f(TAU / f(1.5)), 7);
        moonOn(3, 2.2, f(TAU / f(1.5)), 7);
        moonOn(4, 1.8, f(TAU / f(1.5)), 7);
        break;
      case SPEAKING:
        body(orbitBody, 2, 0.28);
        t[P_BODY_LEVEL] = 0.16;
        t[P_GLOW_LEVEL] = 0.3;
        ringOn(0, 0.18, 0.43, 0.4, -0.25);
        t[P_FLEX] = 1;
        t[P_SPIN] = SPIN_SPEED;
        break;
      case TOOLS: {
        body(dots > 0 ? orbitBody : 0.33, 3.2, 0.2);
        const n = Math.min(RINGS, Math.max(0, dots));
        for (let i = 0; i < n; i++) {
          ringOn(i, 0.12, f(f(0.44) - f(f(0.035) * i)), f(f(0.42) - f(f(0.1) * i)), f(f(-0.25) + f(f(1.15) * i)));
          moonOn(i, 2.7, toolSpeed(i), 3);
        }
        break;
      }
      case NEEDS_YOU:
        body(orbitBody, 1.8, 0.32);
        t[P_BEAT] = 1;
        ringOn(0, 0.1, 0.44, 0.38, -0.25);
        moonOn(0, 3.5, f(TAU / f(2.4)), 5);
        break;
      case OFFLINE:
        body(0.29, 6, 0);
        t[P_GLOW] = 1.7;
        t[P_GLOW_A] = 0.4;
        t[P_GLOW_A_BREATH] = 0;
        t[P_CORE_BREATH] = 0.012;
        ringOn(0, 0.22, 0.44, 0.38, -0.25);
        t[ring(0, R_DASH)] = 1;
        break;
    }
    if (t[moon(0, M_SPEED)] === toolSpeed(0) && t[moon(0, M_ALPHA)] === 0) t[moon(0, M_SPEED)] = f(TAU / 14);
    for (let k = COMET_FIRST; k < MOONS; k++) if (t[moon(k, M_ALPHA)] === 0) t[moon(k, M_SPEED)] = t[moon(0, M_SPEED)];
    const dim = s === OFFLINE || s === CANCEL;
    if (s === RECORDING) {
      // the accent, its hue turned toward a warm tint (OKLCh: chroma and lightness kept), then lifted a touch
      palette(OrbLogic.hue(IDLE, accentHue), false, dark, t);
      const warm = new Float32Array(N);
      palette(OrbLogic.hue(RECORDING, accentHue), false, dark, warm);
      for (let c = 0; c < COLOURS; c++) {
        const o = colour(c);
        const chroma = f(Math.hypot(t[o + 1], t[o + 2]));
        const h = f(Math.atan2(t[o + 2], t[o + 1]));
        const h2 = f(h + f(wrapPi(f(f(Math.atan2(warm[o + 2], warm[o + 1])) - h)) * WARM));
        t[o] = f(t[o] + LIFT);
        t[o + 1] = f(chroma * f(Math.cos(h2)));
        t[o + 2] = f(chroma * f(Math.sin(h2)));
      }
    } else {
      palette(OrbLogic.hue(s, accentHue), dim, dark, t);
    }
    return t;
  }

  /** The orb as one living object: critically damped springs from the on-screen values, one running clock. */
  class OrbMorph {
    constructor(state, tgt) {
      this.v = Float32Array.from(tgt);
      this.vel = new Float32Array(N);
      this.goalV = Float32Array.from(tgt);
      this.omega = OMEGA;
      this.omegaColour = OMEGA_COLOUR;
      this.state = state;
      this.breath = f(0.31);
      this.moonAngle = new Float32Array(MOONS);
      for (let k = 1; k <= 2; k++) this.moonAngle[k] = f(k * f(2.4));
      this.spin = 0;
      this.level = 0;
      this.time = 0;
      this.colourVersion = 0;
      this.moving = false;
      this.snapComets();
    }

    /** New goal; transitions touching recording/cancel run quicker (~400 ms). snap: reduced motion. */
    setTarget(s, t, snap) {
      if (s !== this.state) {
        const quick = QUICK.indexOf(s) >= 0 || QUICK.indexOf(this.state) >= 0;
        this.omega = quick ? OMEGA_QUICK : OMEGA;
        this.omegaColour = quick ? OMEGA_QUICK : OMEGA_COLOUR;
        this.state = s;
      }
      this.goalV.set(t);
      if (snap) {
        this.v.set(this.goalV);
        this.vel.fill(0);
        this.colourVersion++;
        this.snapComets();
      }
    }

    goal(i) { return this.goalV[i]; }

    /** 0..1 breathing pulse: a sine, blended into a two-beat heartbeat by P_BEAT. */
    pulse() {
      const sine = f(0.5 + f(0.5 * f(Math.sin(f(TAU * this.breath)))));
      const b = clamp01(this.v[P_BEAT]);
      return b <= 0 ? sine : f(sine + f(f(OrbLogic.beatAt(this.breath) - sine) * b));
    }

    /** Advance by dt seconds; levelIn: the raw voice level 0..1. */
    step(dt, levelIn) {
      const d = f(Math.min(MAX_DT, Math.max(0, dt)));
      if (!(d > 0)) return;
      const v = this.v, vel = this.vel, goal = this.goalV;
      let left = d;
      let colourMoved = false;
      let any = false;
      while (left > 0) {
        const h = Math.min(left, SUB_DT);
        for (let i = 0; i < N; i++) {
          const w = i >= P_COLOUR ? this.omegaColour : this.omega;
          const x = v[i];
          const g = goal[i];
          if (x === g && vel[i] === 0) continue;
          vel[i] = f(vel[i] + f(f(f(f(w * w) * f(g - x)) - f(f(2 * w) * vel[i])) * h));
          v[i] = f(x + f(vel[i] * h));
          if (Math.abs(f(v[i] - g)) < EPS && Math.abs(vel[i]) < f(EPS * 10)) {
            v[i] = g;
            vel[i] = 0;
          }
          any = true;
          if (i >= P_COLOUR) colourMoved = true;
        }
        left = f(left - h);
      }
      this.moving = any;
      if (colourMoved) this.colourVersion++;
      this.breath = f(f(this.breath + f(d / Math.max(v[P_PERIOD], f(0.2)))) % 1);
      for (let k = 0; k < MOONS; k++) {
        this.moonAngle[k] = f(f(this.moonAngle[k] + f(v[moon(k, M_SPEED)] * d)) % TAU);
      }
      this.snapComets();
      // the ring spins while speaking, then settles back to its resting tilt the short way round
      this.spin = wrapPi(f(this.spin + f(v[P_SPIN] * d)));
      const rest = f(1 - clamp01(f(v[P_SPIN] / SPIN_SPEED)));
      this.spin = f(this.spin - f(f(this.spin * rest) * f(1 - f(Math.exp(f(-d / SPIN_RELAX))))));
      const tau = levelIn > this.level ? ATTACK : RELEASE;
      this.level = f(this.level + f(f(clamp01(levelIn) - this.level) * f(1 - f(Math.exp(f(-d / tau))))));
      this.time = f(f(this.time + d) % LOOP);
    }

    /** Hidden comets wait right behind the lead moon, so they fade in at their place in the tail. */
    snapComets() {
      for (let k = COMET_FIRST; k < MOONS; k++) {
        if (this.v[moon(k, M_ALPHA)] < HIDDEN) this.moonAngle[k] = f(this.moonAngle[0] - f(COMET_GAP * (k - COMET_FIRST + 1)));
      }
    }
  }
  Object.assign(OrbMorph, {
    TAU, P_BODY, P_BODY_LEVEL, P_GLOW, P_GLOW_BREATH, P_GLOW_A, P_GLOW_A_BREATH, P_GLOW_LEVEL, P_PERIOD, P_BEAT,
    P_CORE_BREATH, P_FLEX, P_SPIN, RINGS, R_ALPHA, R_RADIUS, R_TILT, R_ROT, R_WIDTH, R_DASH, P_RING, MOONS, M_ALPHA,
    M_SIZE, M_SPEED, M_TRAIL, P_MOON, COMET_FIRST, COMET_GAP, MOON_RING, C_GLOW, C_CORE0, C_CORE1, C_CORE2, C_RING,
    C_DOT, COLOURS, P_COLOUR, N, OMEGA, OMEGA_COLOUR, OMEGA_QUICK, STIFFNESS: f(OMEGA * OMEGA), SPIN_SPEED, HIDDEN,
    WARM, ring, moon, colour, target,
  });

  // ---------- Orb.kt: OrbPainter + drawOrb + orbits
  const FROZEN_LEVEL = f(0.45);
  const S150 = 150;
  const TRAIL_STEP = f(0.07);
  const DASH_STEPS = 10;
  const DASHES = [[]];
  for (let i = 1; i <= DASH_STEPS; i++) DASHES.push([3, f(5 * i / DASH_STEPS)]);
  const HL_ROT = (-28.6 * PI) / 180;
  const HL_COS = Math.cos(HL_ROT), HL_SIN = Math.sin(HL_ROT);

  /** Compose Color(r, g, b) packs sRGB floats to 8 bit: round(x * 255). */
  const byte = (x) => Math.round(clamp01(x) * 255);
  const css = (c, a) => "rgba(" + c[0] + "," + c[1] + "," + c[2] + "," + a + ")";

  /** Theme constants and gradients rebuilt only when a colour moved (nothing allocated at rest). */
  class OrbPainter {
    constructor(ctx, dark) {
      this.ctx = ctx;
      this.ga = dark ? f(0.45) : f(0.32);
      const hl = dark ? f(0.22) : f(0.3);
      this.highlight = ctx.createRadialGradient(0, 0, 0, 0, 0, f(0.34));
      this.highlight.addColorStop(0, css([255, 255, 255], hl));
      this.highlight.addColorStop(1, css([255, 255, 255], 0));
      this.version = -1;
      this.rgb = new Float32Array(3);
      this.cols = [];
      this.solid = [];
      for (let c = 0; c < COLOURS; c++) { this.cols.push([0, 0, 0]); this.solid.push("#000"); }
      this.glow = this.highlight;
      this.core = this.highlight;
    }

    refresh(m) {
      if (m.colourVersion === this.version) return;
      this.version = m.colourVersion;
      for (let c = 0; c < COLOURS; c++) {
        OrbColor.oklabToRgb(m.v, colour(c), this.rgb);
        const col = this.cols[c];
        col[0] = byte(this.rgb[0]); col[1] = byte(this.rgb[1]); col[2] = byte(this.rgb[2]);
        this.solid[c] = css(col, 1);
      }
      const g = this.cols[C_GLOW];
      const ctx = this.ctx;
      this.glow = ctx.createRadialGradient(0, 0, 0, 0, 0, 1);
      this.glow.addColorStop(0, css(g, 1));
      this.glow.addColorStop(0.55, css(g, 0.4));
      this.glow.addColorStop(1, css(g, 0));
      this.core = ctx.createRadialGradient(-0.2, -0.3, 0, -0.2, -0.3, 1.3);
      this.core.addColorStop(0, this.solid[C_CORE0]);
      this.core.addColorStop(0.55, this.solid[C_CORE1]);
      this.core.addColorStop(1, this.solid[C_CORE2]);
    }
  }

  /** Draws in device pixels (the app draws in px): sz = the canvas side, density = devicePixelRatio. */
  function drawOrb(ctx, paints, m, lv, sz, density) {
    paints.refresh(m);
    const v = m.v;
    const cx = sz / 2;
    const p = m.pulse();
    const r = f(f(sz * v[P_BODY]) * f(1 + f(v[P_BODY_LEVEL] * lv)));
    const gLevel = f(v[P_GLOW_LEVEL] * lv);
    const glowR = Math.min(f(f(r * f(v[P_GLOW] + f(v[P_GLOW_BREATH] * p))) * f(1 + f(0.25 * gLevel))), sz / 2);
    unitCircle(ctx, paints.glow, glowR, f(paints.ga * f(f(v[P_GLOW_A] + f(v[P_GLOW_A_BREATH] * p)) + f(0.3 * gLevel))), cx);
    const u = density * (0.55 + (0.45 * sz) / (S150 * density));
    orbits(ctx, paints, m, lv, false, sz, u, cx);
    unitCircle(ctx, paints.core, f(r * f(1 + f(v[P_CORE_BREATH] * p))), 1, cx);
    // the soft light spot top left: translate(-.3r, -.38r), rotate(-28.6 deg), scale(r, .6r), circle .34
    ctx.setTransform(r * HL_COS, r * HL_SIN, -0.6 * r * HL_SIN, 0.6 * r * HL_COS, cx - 0.3 * r, cx - 0.38 * r);
    ctx.globalAlpha = 1;
    ctx.fillStyle = paints.highlight;
    ctx.beginPath();
    ctx.arc(0, 0, f(0.34), 0, 2 * PI);
    ctx.fill();
    orbits(ctx, paints, m, lv, true, sz, u, cx);
  }

  function unitCircle(ctx, brush, r, alpha, cx) {
    if (r <= 0 || alpha <= 0) return;
    ctx.setTransform(r, 0, 0, r, cx, cx);
    ctx.globalAlpha = clamp01(alpha);
    ctx.fillStyle = brush;
    ctx.beginPath();
    ctx.arc(0, 0, 1, 0, 2 * PI);
    ctx.fill();
  }

  /** Ring i's radius in px (ring 0 flexes with the level while speaking). */
  function ringRadius(m, i, lv, sz) {
    const base = f(sz * m.v[ring(i, R_RADIUS)]);
    return i === 0 ? f(base * f(1 + f(f(f(0.08 * lv) * m.v[P_FLEX]) * f(Math.sin(f(m.time * 9)))))) : base;
  }

  const ringRot = (m, i) => f(m.v[ring(i, R_ROT)] + (i === 0 ? m.spin : 0));

  function rotateAbout(ctx, rad, cx) {
    const c = Math.cos(rad), s = Math.sin(rad);
    ctx.setTransform(c, s, -s, c, cx, cx);
  }

  /** Back (top) or front (bottom) halves of every visible ring, then of every visible moon with its trail. */
  function orbits(ctx, paints, m, lv, front, sz, u, cx) {
    const v = m.v;
    for (let i = 0; i < RINGS; i++) {
      const flex = i === 0 ? f(v[P_FLEX] * lv) : 0;
      const a = f(f(v[ring(i, R_ALPHA)] + f(0.4 * flex)) * (front ? 1 : f(0.6)));
      if (a <= f(0.002)) continue;
      const r = ringRadius(m, i, lv, sz);
      const tilt = v[ring(i, R_TILT)];
      const dash = Math.min(DASH_STEPS, Math.max(0, Math.round(f(v[ring(i, R_DASH)] * DASH_STEPS))));
      ctx.globalAlpha = clamp01(a);
      ctx.strokeStyle = paints.solid[C_RING];
      ctx.lineWidth = Math.max(1, f(f(v[ring(i, R_WIDTH)] + f(1.6 * flex)) * u));
      ctx.setLineDash(DASHES[dash]);
      rotateAbout(ctx, ringRot(m, i), cx);
      ctx.beginPath();
      ctx.ellipse(0, 0, Math.max(0, r), Math.max(0, r * tilt), 0, front ? 0 : PI, front ? PI : 2 * PI);
      ctx.stroke();
    }
    for (let k = 0; k < MOONS; k++) {
      const alpha = v[moon(k, M_ALPHA)];
      const sizePx = v[moon(k, M_SIZE)] * u;
      if (alpha <= HIDDEN || sizePx <= 0) continue;
      const ri = MOON_RING[k];
      const r = ringRadius(m, ri, lv, sz);
      const tilt = v[ring(ri, R_TILT)];
      const trail = Math.max(0, v[moon(k, M_TRAIL)]);
      const dir = v[moon(k, M_SPEED)] < 0 ? -1 : 1;
      const angle = m.moonAngle[k];
      rotateAbout(ctx, ringRot(m, ri), cx);
      for (let j = Math.ceil(trail); j >= 0; j--) {
        const aj = f(angle - f(f(j * TRAIL_STEP) * dir));
        const sn = Math.sin(aj);
        if ((sn > 0) !== front) continue;
        const x = r * Math.cos(aj), y = r * tilt * sn;
        const fade = Math.max(0, f(1 - f(j / f(trail + 1))));
        const s = sizePx * (1 - 0.6 * (1 - fade));
        if (j === 0) {
          ctx.globalAlpha = clamp01((front ? 0.35 : 0.18) * alpha);
          ctx.fillStyle = paints.solid[C_GLOW];
          ctx.beginPath();
          ctx.arc(x, y, s * 2.6, 0, 2 * PI);
          ctx.fill();
        }
        ctx.globalAlpha = clamp01((front ? 1 : 0.55) * fade * alpha);
        ctx.fillStyle = paints.solid[C_DOT];
        ctx.beginPath();
        ctx.arc(x, y, s, 0, 2 * PI);
        ctx.fill();
      }
    }
  }

  // ---------- OrbCanvas (Orb.kt): the frame loop
  function stateIndex(name) {
    const i = STATES.indexOf(String(name || "").toLowerCase());
    if (i < 0) throw new Error("unknown orb state: " + name);
    return i;
  }

  function create(canvas, opts) {
    opts = opts || {};
    const ctx = canvas.getContext("2d");
    const dark = opts.dark !== false;
    const hue = typeof opts.hue === "number" ? opts.hue : 197; // Accent.BLUE
    let diameter = opts.diameter || 150; // NowStrip.ORB_FULL
    let reduced = typeof opts.reducedMotion === "boolean" ? opts.reducedMotion
      : !!(root.matchMedia && root.matchMedia("(prefers-reduced-motion: reduce)").matches);
    let state = IDLE;
    let dots = 0;
    let levelNow = 0;
    let dead = false;
    let raf = 0;
    let last = -1;
    let density = 1;
    let sz = 0;
    const morph = new OrbMorph(state, target(state, dots, hue, dark));
    const painter = new OrbPainter(ctx, dark);

    function animate() { return !dead && !reduced && !(root.document && root.document.hidden); }

    function size() {
      density = root.devicePixelRatio || 1;
      sz = Math.max(1, Math.round(diameter * density));
      canvas.width = sz;
      canvas.height = sz;
      canvas.style.width = diameter + "px";
      canvas.style.height = diameter + "px";
    }

    function draw() {
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.globalAlpha = 1;
      ctx.clearRect(0, 0, sz, sz);
      drawOrb(ctx, painter, morph, reduced ? FROZEN_LEVEL : morph.level, sz, density);
    }

    function frame(now) {
      raf = 0;
      if (!animate()) return;
      const dt = last < 0 ? 0 : (now - last) / 1000;
      last = now;
      let lin = 0;
      if (state === SPEAKING) lin = OrbLogic.simulatedLevel(morph.time);
      else if (OrbLogic.voiced(state)) lin = levelNow;
      morph.step(dt, lin);
      draw();
      raf = root.requestAnimationFrame(frame);
    }

    function run() {
      if (animate()) {
        if (!raf) { last = -1; raf = root.requestAnimationFrame(frame); }
      } else {
        if (raf) root.cancelAnimationFrame(raf);
        raf = 0;
        if (!dead) draw(); // a still frame (reduced motion), like a recomposition without a frame clock
      }
    }

    /** SideEffect { morph.setTarget(state, target, snap = reduced) } */
    function retarget() {
      morph.setTarget(state, target(state, dots, hue, dark), reduced);
      if (!animate() && !dead) draw();
    }

    const onVis = () => run();
    const onResize = () => { if ((root.devicePixelRatio || 1) !== density) { size(); if (!animate()) draw(); } };
    if (root.document) root.document.addEventListener("visibilitychange", onVis);
    if (root.addEventListener) root.addEventListener("resize", onResize);
    size();
    retarget();
    run();

    return {
      setState(name) {
        const s = stateIndex(name);
        if (s === state) return;
        state = s;
        retarget();
      },
      setLevel(x) {
        levelNow = clamp01(Number(x) || 0);
      },
      setAgents(n) {
        const d = OrbLogic.orbitDots(n);
        if (d === dots) return;
        dots = d;
        retarget();
      },
      setReducedMotion(on) {
        if (!!on === reduced) return;
        reduced = !!on;
        retarget();
        run();
      },
      setDiameter(px) {
        diameter = Math.max(1, Number(px) || diameter);
        size();
        if (!animate()) draw();
      },
      destroy() {
        dead = true;
        if (raf) root.cancelAnimationFrame(raf);
        raf = 0;
        if (root.document) root.document.removeEventListener("visibilitychange", onVis);
        if (root.removeEventListener) root.removeEventListener("resize", onResize);
      },
      get state() { return STATES[state]; },
      get morph() { return morph; },
    };
  }

  /** The kiosk page's states -> the app's OrbState (docs/kiosk.md). */
  const KIOSK_STATES = {
    idle: "idle",
    listening: "recording", // the held orb is recording the user's voice (the app's push-to-talk state)
    cancel: "cancel", // finger slid away: releasing discards (the app's CANCEL look)
    thinking: "thinking",
    speaking: "speaking",
    alert: "needs_you", // a timer is ringing
    error: "offline",
    offline: "offline",
  };

  /** Port of the app's PushToTalk.kt (pure, times in ms from any monotonic clock): press -> record, release -> send,
   * slid beyond the threshold -> release discards, shorter than MIN_MS -> discarded with a hint. */
  const PTT_IDLE = "idle", PTT_RECORDING = "recording", PTT_CANCEL = "cancel";
  class PushToTalk {
    constructor(minMs) { this.minMs = minMs == null ? PushToTalk.MIN_MS : minMs; this.phase = PTT_IDLE; this.startedAt = 0; }
    get active() { return this.phase !== PTT_IDLE; }
    /** Finger down: "start", or "none" for a second finger / a recording already running / busy. */
    down(now, busy) {
      if (this.active || busy) return "none";
      this.phase = PTT_RECORDING; this.startedAt = now;
      return "start";
    }
    startFailed() { this.phase = PTT_IDLE; }
    /** Distance from the down point; true when the phase flipped. */
    move(distance, threshold) {
      if (this.phase === PTT_RECORDING && distance > threshold) { this.phase = PTT_CANCEL; return true; }
      if (this.phase === PTT_CANCEL && distance <= threshold) { this.phase = PTT_RECORDING; return true; }
      return false;
    }
    /** Finger up: {action: "none"|"send"|"discard", hint: bool}. */
    up(now) {
      const was = this.phase;
      this.phase = PTT_IDLE;
      if (was === PTT_IDLE) return { action: "none", hint: false };
      if (was === PTT_CANCEL) return { action: "discard", hint: false };
      return now - this.startedAt < this.minMs ? { action: "discard", hint: true } : { action: "send", hint: false };
    }
    /** Gesture cancelled / page left / connection lost: discard silently. */
    abort() {
      if (!this.active) return { action: "none", hint: false };
      this.phase = PTT_IDLE;
      return { action: "discard", hint: false };
    }
    /** "0:03", "1:15". */
    static clock(ms) { const s = Math.floor(Math.max(0, ms) / 1000); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); }
  }
  PushToTalk.MIN_MS = 600;
  PushToTalk.CANCEL_PX = 120; // the app's 120 dp, as CSS px

  const api = { create, PushToTalk, STATES, KIOSK_STATES, FROZEN_LEVEL, OrbLogic, OrbColor, OrbMorph };
  root.JarvisOrb = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
