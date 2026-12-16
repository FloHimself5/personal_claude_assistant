"use strict";
// Kiosk idle screen: day / night by the sun, the Ember (day) and Stars (night) scenes drawn on a canvas BEHIND the
// idle clock that app.js renders, night mode (body.night + a screen brightness schedule) and wake on voice.
// Pure logic (isDay, phaseFor, sceneFor, planBrightness, WakeDetector, UtteranceWatch) runs under node:
// tests/js/idle_test.js. The browser part is create(hooks); app.js passes its helpers, nothing is duplicated.
(function (root) {
  const FALLBACK = { start: 7 * 60, end: 20 * 60 }; // no home location or a polar day / night: 07:00-20:00
  const STYLES = ["auto", "ember", "stars", "clock"];
  const DAYNIGHT = ["auto", "day", "night"];
  const SKIES = ["decor", "real"]; // night sky: the decorative star field or the real sky over home (sky.js)
  const NIGHT_PCTS = [10, 25, 50];
  const DAY_PCTS = [50, 70, 100];
  const EVAL_MS = 60000; // the day / night decision is re-evaluated every minute

  /** "HH:MM" -> minutes after midnight, or null. */
  function hm(s) {
    const m = /^(\d{1,2}):(\d{2})/.exec(typeof s === "string" ? s : "");
    if (!m || +m[1] > 23 || +m[2] > 59) return null;
    return +m[1] * 60 + +m[2];
  }
  function within(mins, start, end) { return start < end ? mins >= start && mins < end : mins >= start || mins < end; }
  /** Is it day at `now` (local clock)? Uses glance.sun ({sunrise, sunset, is_day}) when present, else the fallback. */
  function isDay(now, sun, fallback) {
    const fb = fallback || FALLBACK;
    const mins = now.getHours() * 60 + now.getMinutes();
    if (sun) {
      const r = hm(sun.sunrise);
      const s = hm(sun.sunset);
      // times of day, so a glance fetched yesterday still answers today (the sun moves a few minutes a day)
      if (r != null && s != null && r !== s) return within(mins, r, s);
      if (typeof sun.is_day === "boolean") return sun.is_day;
    }
    return within(mins, fb.start, fb.end);
  }
  /** "day" | "night"; override = "auto" (sun) | "day" | "night" (manual, from Settings). */
  function phaseFor(now, sun, override) {
    if (override === "day" || override === "night") return override;
    return isDay(now, sun) ? "day" : "night";
  }
  /** The idle scene: "ember" | "stars" | "clock". */
  function sceneFor(style, phase) {
    if (style === "ember" || style === "stars" || style === "clock") return style;
    return phase === "night" ? "stars" : "ember";
  }
  /** Brightness to set now (percent) or null. prev = the phase before (null = page load / night mode just enabled). */
  function planBrightness(prev, phase, o) {
    if (!o || !o.nightMode || !o.available || prev === phase) return null;
    return phase === "night" ? o.nightPct : o.dayPct;
  }

  // ---------- wake on voice: pure state machines fed with mic levels (0..1, like the orb's meter) and a clock in ms
  function decay(cur, target, dt, tau) { return cur + (target - cur) * (1 - Math.exp(-Math.max(0, dt) / tau)); }
  class WakeDetector {
    constructor(o) {
      o = o || {};
      this.triggerMs = o.triggerMs || 400; // a sustained voice level this long wakes
      this.gapMs = o.gapMs || 20000; // at least this long between two triggers
      this.perHour = o.perHour || 10; // and at most this many per hour
      this.warmMs = o.warmMs != null ? o.warmMs : 1000; // learn the room first
      this.minLevel = o.minLevel || 0.05;
      this.floor = null;
      this.started = null;
      this.last = null;
      this.since = null; // start of the current loud stretch
      this.loudAt = 0;
      this.armed = true;
      this.history = [];
    }
    threshold() { return Math.max(this.minLevel, (this.floor || 0) * 2.5, (this.floor || 0) + 0.04); }
    allowed(now) {
      this.history = this.history.filter((x) => now - x < 3600000);
      const prev = this.history[this.history.length - 1];
      return (prev == null || now - prev >= this.gapMs) && this.history.length < this.perHour;
    }
    /** Feed one level sample; true = wake now. */
    feed(level, now) {
      if (this.started == null) { this.started = now; this.floor = level; this.last = now; }
      const dt = now - this.last;
      this.last = now;
      const loud = level > this.threshold();
      // adaptive noise floor: follows quiet levels quickly, rises only slowly while it is loud (steady noise is learnt)
      this.floor = decay(this.floor, level, dt, level < this.floor ? 400 : loud ? 20000 : 2000);
      if (now - this.started < this.warmMs) return false;
      if (loud) {
        if (this.since == null && this.armed) this.since = now;
        this.loudAt = now;
      } else if (now - this.loudAt > 120) {
        this.since = null; // a gap longer than a syllable break ends the stretch
        this.armed = true; // and re-arms after a trigger (one loud stretch wakes once)
      }
      if (!loud || this.since == null || now - this.since < this.triggerMs) return false;
      this.since = null;
      this.armed = false;
      if (!this.allowed(now)) return false;
      this.history.push(now);
      return true;
    }
  }
  /** After the wake: "send" after 1.2 s of silence following speech or at 10 s, "cancel" without speech in 5 s. */
  class UtteranceWatch {
    constructor(start, floor, o) {
      o = o || {};
      this.start = start;
      this.silenceMs = o.silenceMs || 1200;
      this.maxMs = o.maxMs || 10000;
      this.noSpeechMs = o.noSpeechMs || 5000;
      this.speechMs = o.speechMs || 150;
      this.thr = Math.max(o.minLevel || 0.05, (floor || 0) * 2.5, (floor || 0) + 0.04);
      this.spoke = false;
      this.since = null;
      this.voiceAt = start;
    }
    feed(level, now) {
      if (level > this.thr) {
        if (this.since == null) this.since = now;
        if (now - this.since >= this.speechMs) this.spoke = true;
        this.voiceAt = now;
      } else {
        this.since = null;
      }
      if (now - this.start >= this.maxMs) return this.spoke ? "send" : "cancel";
      if (!this.spoke) return now - this.start >= this.noSpeechMs ? "cancel" : null;
      return now - this.voiceAt >= this.silenceMs ? "send" : null;
    }
  }

  // ---------- strings (merged into app.js's table)
  const STRINGS = {
    en: {
      idle_style: "Idle screen", idle_auto: "Auto (sun)", idle_ember: "Ember", idle_stars: "Stars", idle_clock: "Clock only",
      idle_dn: "Day / night", idle_dn_auto: "By the sun", idle_dn_day: "Day", idle_dn_night: "Night",
      idle_night: "Night mode", idle_night_hint: "Calmer motion and a dimmer screen after sunset.",
      idle_night_bri: "Night screen brightness", idle_day_bri: "Day screen brightness",
      idle_sky: "Night sky", idle_sky_decor: "Decorative", idle_sky_real: "Real", idle_sky_names: "Star names",
      idle_sky_hint: "The real sky needs the home location; without it the decorative sky is shown.",
      idle_voice: "Wake on voice", idle_voice_hint: "The microphone listens locally while the screen is idle; nothing is recorded or sent until you speak.",
      idle_voice_blocked: "Microphone blocked", idle_mic: "Listening for your voice", idle_on: "On", idle_off: "Off",
    },
    de: {
      idle_style: "Ruhebildschirm", idle_auto: "Auto (Sonne)", idle_ember: "Glut", idle_stars: "Sterne", idle_clock: "Nur Uhr",
      idle_dn: "Tag / Nacht", idle_dn_auto: "Nach der Sonne", idle_dn_day: "Tag", idle_dn_night: "Nacht",
      idle_night: "Nachtmodus", idle_night_hint: "Ruhigere Bewegung und dunklerer Bildschirm nach Sonnenuntergang.",
      idle_night_bri: "Helligkeit nachts", idle_day_bri: "Helligkeit tagsueber",
      idle_sky: "Nachthimmel", idle_sky_decor: "Dekorativ", idle_sky_real: "Echt", idle_sky_names: "Sternnamen",
      idle_sky_hint: "Der echte Himmel braucht den Heimatort; ohne ihn erscheint der dekorative Himmel.",
      idle_voice: "Mit Stimme wecken", idle_voice_hint: "Das Mikrofon hoert nur lokal zu, solange der Ruhebildschirm an ist; erst wenn du sprichst, wird aufgenommen und gesendet.",
      idle_voice_blocked: "Mikrofon blockiert", idle_mic: "Hoert auf deine Stimme", idle_on: "An", idle_off: "Aus",
    },
  };

  // ---------- scenes (canvas, capped fps, one static frame with reduced motion)
  function rng(seed) { // mulberry32: the same sky every time
    let a = seed >>> 0;
    return () => {
      a = (a + 0x6d2b79f5) >>> 0;
      let x = Math.imul(a ^ (a >>> 15), 1 | a);
      x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x;
      return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
    };
  }
  const CONST = [[0, 0], [80, 50], [170, 30], [240, 100], [110, 160], [220, 190]]; // a small constellation (design page)
  const CONST_LINES = [[0, 1], [1, 2], [2, 3], [1, 4], [4, 5]];
  function drawEmber(c, w, h, t, o) {
    const k = h / 800;
    c.fillStyle = "#070403";
    c.fillRect(0, 0, w, h);
    const flick = 0.8 + 0.08 * Math.sin(t * 1.96) + 0.05 * Math.sin(t * 4.7 + 1.3) + 0.03 * Math.sin(t * 7.3 + 0.4);
    const sway = Math.sin(t / 47) * w * 0.04 + Math.sin(t / 113) * w * 0.02; // the glow wanders: no fixed bright spot
    const glow = (cx, cy, rx, ry, stops, a) => {
      c.save();
      c.globalAlpha = Math.max(0, Math.min(1, a)) * o.glare;
      c.translate(cx, cy);
      c.scale(rx / ry, 1);
      const g = c.createRadialGradient(0, 0, 0, 0, 0, ry);
      stops.forEach(([p, col]) => g.addColorStop(p, col));
      c.fillStyle = g;
      c.fillRect(-ry, -ry, ry * 2, ry * 2);
      c.restore();
    };
    const by = h - 50 * k + Math.sin(t / 71) * 12 * k;
    glow(w / 2 + sway, by, w * 0.6, 310 * k, [[0, "rgba(255,120,40,.5)"], [0.6, "rgba(170,40,10,.16)"], [1, "rgba(0,0,0,0)"]], flick);
    const flick2 = 0.8 + 0.1 * Math.sin(t * 2.7 + 2) + 0.05 * Math.sin(t * 5.9);
    glow(w / 2 - sway * 0.6, by + 20 * k, w * 0.3, 300 * k, [[0, "rgba(255,180,80,.3)"], [0.7, "rgba(0,0,0,0)"], [1, "rgba(0,0,0,0)"]], flick2);
    o.sparks.forEach((s) => {
      const p = ((t * o.speed + s.ph) % s.dur) / s.dur;
      const a = (p < 0.1 ? p / 0.1 : 1 - (p - 0.1) / 0.9) * 0.75 * o.glare;
      const x = s.x * w + p * 40 * k + Math.sin(p * 6 + s.ph) * 8 * k;
      const y = h - 60 * k - p * 460 * k;
      c.globalAlpha = a * 0.25;
      c.fillStyle = "#ff8c28";
      c.beginPath(); c.arc(x, y, 6 * k, 0, 6.2832); c.fill();
      c.globalAlpha = a;
      c.fillStyle = "#ffb25c";
      c.beginPath(); c.arc(x, y, 2.2 * k, 0, 6.2832); c.fill();
    });
    c.globalAlpha = 1;
  }
  function drawStars(c, w, h, t, o) {
    if (o.real && root.JarvisSky) { root.JarvisSky.draw(c, w, h, t, o.real); return; }
    c.fillStyle = "#02040a";
    c.fillRect(0, 0, w, h);
    const k = h / 800;
    o.layers.forEach((L) => {
      const off = (t * o.speed * w) / L.period; // a full screen width per period
      L.stars.forEach((s) => {
        const x = (((s.x * w - off) % w) + w) % w;
        c.globalAlpha = s.a * L.alpha * o.glare * (0.8 + 0.2 * Math.sin(t * s.tw + s.ph));
        c.fillStyle = s.blue ? "#b9cfe8" : "#e6edf5";
        c.beginPath(); c.arc(x, s.y * h, s.r * k * 0.6 + 0.4, 0, 6.2832); c.fill();
      });
    });
    // a constellation draws in and fades, each time somewhere else (30 s cycle, 40 % of it visible)
    const cyc = 30 / o.speed;
    const n = Math.floor(t / cyc);
    const q = (t % cyc) / cyc;
    const env = q < 0.15 || q > 0.85 ? 0 : q < 0.35 ? (q - 0.15) / 0.2 : q > 0.65 ? (0.85 - q) / 0.2 : 1;
    if (env > 0) {
      const r = rng(n * 7919 + 13);
      const ax = (r() < 0.5 ? 0.06 + r() * 0.18 : 0.62 + r() * 0.16) * w;
      const ay = (0.08 + r() * 0.2) * h;
      c.globalAlpha = env * 0.4 * o.glare;
      c.strokeStyle = "#7fa6c9";
      c.lineWidth = 1.2;
      c.beginPath();
      CONST_LINES.forEach(([i, j]) => {
        c.moveTo(ax + CONST[i][0] * k, ay + CONST[i][1] * k);
        c.lineTo(ax + CONST[j][0] * k, ay + CONST[j][1] * k);
      });
      c.stroke();
      c.globalAlpha = env * 0.7 * o.glare;
      c.fillStyle = "#cfe2f5";
      CONST.forEach(([x, y]) => { c.beginPath(); c.arc(ax + x * k, ay + y * k, 2.6 * k, 0, 6.2832); c.fill(); });
    }
    c.globalAlpha = 1;
  }
  function sky() {
    const r = rng(20261216);
    const layer = (count, period, alpha, size) => ({
      period, alpha,
      stars: Array.from({ length: count }, () => ({ x: r(), y: r(), r: size + (r() < 0.2 ? 1 : 0), a: 0.35 + r() * 0.55, tw: 0.2 + r() * 0.5, ph: r() * 6.28, blue: r() < 0.4 })),
    });
    return [layer(90, 400, 1, 2), layer(50, 240, 0.65, 1.5)];
  }
  function sparks() {
    const r = rng(7);
    return Array.from({ length: 10 }, () => ({ x: 0.16 + r() * 0.68, dur: 6 + r() * 4, ph: r() * 10 }));
  }

  // ---------- browser runtime
  function create(h) {
    const $ = (id) => document.getElementById(id);
    const idle = $("idle");
    const K = "jarvis.kiosk.idle.";
    const pick = (v, list, d) => (list.indexOf(v) >= 0 ? v : d);
    const num = (v, list, d) => (list.indexOf(Number(v)) >= 0 ? Number(v) : d);
    const S = {
      style: pick(h.store.get(K + "style"), STYLES, "auto"),
      daynight: pick(h.store.get(K + "daynight"), DAYNIGHT, "auto"),
      nightMode: h.store.get(K + "nightmode") !== "0",
      nightPct: num(h.store.get(K + "nightpct"), NIGHT_PCTS, 25),
      dayPct: num(h.store.get(K + "daypct"), DAY_PCTS, 100),
      voice: h.store.get(K + "voice") === "1",
      sky: pick(h.store.get(K + "sky"), SKIES, "decor"),
      names: h.store.get(K + "skynames") === "1",
    };
    const save = () => {
      h.store.set(K + "style", S.style); h.store.set(K + "daynight", S.daynight);
      h.store.set(K + "nightmode", S.nightMode ? "1" : "0"); h.store.set(K + "nightpct", String(S.nightPct));
      h.store.set(K + "daypct", String(S.dayPct)); h.store.set(K + "voice", S.voice ? "1" : "0");
      h.store.set(K + "sky", S.sky); h.store.set(K + "skynames", S.names ? "1" : "0");
    };
    let phase = null;
    let evalAt = 0;
    let sunKey = "";
    let display = null; // null = not known yet, else available (bool)
    let scene = "clock";

    const canvas = document.createElement("canvas");
    canvas.className = "idle-scene";
    canvas.setAttribute("aria-hidden", "true");
    idle.insertBefore(canvas, idle.firstChild);
    const mic = document.createElement("span");
    mic.className = "idle-mic";
    mic.setAttribute("role", "img");
    mic.hidden = true;
    idle.appendChild(mic);
    const ctx = canvas.getContext("2d", { alpha: false });
    const SKY = sky();
    const SPARKS = sparks();
    let raf = 0;
    let lastFrame = 0;
    const t0 = performance.now();

    const shown = () => !idle.hidden && !document.hidden;
    function size() {
      const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      const w = Math.round(idle.clientWidth * dpr);
      const hh = Math.round(idle.clientHeight * dpr);
      if (w && hh && (canvas.width !== w || canvas.height !== hh)) { canvas.width = w; canvas.height = hh; }
    }
    function frame(now) {
      if (!ctx || scene === "clock" || !canvas.width) return;
      const night = phase === "night";
      const o = { speed: night ? 0.6 : 1, glare: night ? (scene === "stars" ? 0.8 : 0.6) : 0.85, sparks: SPARKS, layers: SKY }; // calmer at night
      const t = (now - t0) / 1000;
      const g = h.getGlance();
      const sun = g && g.sun;
      if (scene === "stars" && S.sky === "real" && sun && Number.isFinite(sun.lat) && Number.isFinite(sun.lon)) {
        o.real = { lat: sun.lat, lon: sun.lon, now: new Date(), glare: o.glare, names: S.names };
      }
      if (scene === "ember") drawEmber(ctx, canvas.width, canvas.height, t, o);
      else drawStars(ctx, canvas.width, canvas.height, t, o);
    }
    function loop(now) {
      raf = 0;
      if (!shown() || scene === "clock") return;
      const fps = phase === "night" ? 20 : 30; // capped; calmer motion at night
      if (now - lastFrame >= 1000 / fps - 2) { lastFrame = now; frame(now); }
      raf = requestAnimationFrame(loop);
    }
    function run() {
      if (!shown() || scene === "clock") { if (raf) cancelAnimationFrame(raf); raf = 0; return; }
      size();
      if (h.calm()) { frame(t0 + 600000); return; } // reduced motion: one still frame
      if (!raf) raf = requestAnimationFrame(loop);
    }

    function applyScene() {
      scene = sceneFor(S.style, phase);
      ["ember", "stars", "clock"].forEach((s) => idle.classList.toggle("scene-" + s, s === scene));
      idle.classList.toggle("idle-night", phase === "night");
      canvas.hidden = scene === "clock";
      run();
    }
    function evaluate(force) {
      const g = h.getGlance();
      const sun = (g && g.sun) || null;
      sunKey = JSON.stringify(sun);
      evalAt = Date.now();
      const prev = force ? null : phase;
      phase = phaseFor(new Date(), sun, S.daynight);
      h.setNight(phase === "night" && S.nightMode);
      applyScene();
      if (display) {
        const p = planBrightness(prev, phase, { nightMode: S.nightMode, available: true, nightPct: S.nightPct, dayPct: S.dayPct });
        if (p != null) h.postScreen(p);
      }
    }

    // ---------- wake on voice
    let listen = null; // {stream, ctx, an, buf, timer, watch, rec}
    let micFailAt = 0;
    function level(L) {
      L.an.getByteTimeDomainData(L.buf);
      let sum = 0;
      for (let i = 0; i < L.buf.length; i++) { const v = (L.buf[i] - 128) / 128; sum += v * v; }
      return Math.min(1, Math.sqrt(sum / L.buf.length) * 4);
    }
    const det = new WakeDetector(); // one per page: the rate limit survives stop / start
    function stopListening() {
      const L = listen;
      if (!L) return;
      listen = null;
      clearInterval(L.timer);
      if (L.rec) L.rec.stop(false);
      L.stream.getTracks().forEach((x) => x.stop());
      try { L.ctx.close(); } catch (e) { /* ignore */ }
      mic.hidden = true;
    }
    async function startListening() {
      if (listen || Date.now() - micFailAt < 60000 || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return;
      const L = { stream: null };
      listen = L;
      let stream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      } catch (e) { listen = null; micFailAt = Date.now(); return; } // blocked / no mic: try again in a minute
      if (listen !== L || !wantListening()) { stream.getTracks().forEach((x) => x.stop()); if (listen === L) listen = null; return; }
      try {
        const AC = window.AudioContext || window.webkitAudioContext;
        L.ctx = new AC();
        L.an = L.ctx.createAnalyser(); // levels only: no recorder, nothing leaves the page
        L.an.fftSize = 512;
        L.ctx.createMediaStreamSource(stream).connect(L.an);
        if (L.ctx.state === "suspended") L.ctx.resume().catch(() => {});
      } catch (e) { stream.getTracks().forEach((x) => x.stop()); listen = null; return; }
      L.stream = stream;
      L.buf = new Uint8Array(L.an.fftSize);
      mic.hidden = false;
      L.timer = setInterval(() => sample(L), 50);
    }
    function sample(L) {
      if (listen !== L) return;
      const now = Date.now();
      const lv = level(L);
      if (L.watch) {
        const r = L.watch.feed(lv, now);
        if (r) { const rec = L.rec; L.rec = null; L.watch = null; if (rec) rec.stop(r === "send"); stopListening(); }
        return;
      }
      if (!det.feed(lv, now)) return;
      h.wake(); // wake animation "clock to corner"
      const rec = h.autoRecord();
      if (!rec) { stopListening(); return; }
      mic.hidden = true;
      L.rec = rec;
      L.watch = new UtteranceWatch(now, det.floor);
    }
    function wantListening() { return S.voice && shown(); }
    function syncListening() {
      if (listen && listen.watch) return; // an auto recording is running: idle.js ends it
      if (wantListening()) startListening(); else stopListening();
    }

    // ---------- settings rows (one box, rebuilt by renderSettings)
    function seg(label, on, fn) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "seg" + (on ? " on" : "");
      b.textContent = label;
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.addEventListener("click", fn);
      return b;
    }
    function row(label, col, extra) {
      const r = document.createElement("div");
      r.className = "srow" + (col ? " col" : "");
      const l = document.createElement("span");
      l.className = "lbl";
      l.textContent = label;
      r.appendChild(l);
      if (extra) { const p = document.createElement("span"); p.className = "idle-hint muted"; p.textContent = extra; l.appendChild(p); }
      return r;
    }
    function segRow(label, opts, cur, set) {
      const r = row(label, true);
      const box = document.createElement("div");
      box.className = "segs";
      opts.forEach(([v, text]) => box.appendChild(seg(text, v === cur, () => { set(v); save(); renderSettings(); })));
      r.appendChild(box);
      return r;
    }
    function switchRow(label, hint, on, fn) {
      const r = row(label, false, hint);
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = on ? h.t("idle_on") : h.t("idle_off");
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.setAttribute("aria-label", label);
      b.addEventListener("click", fn);
      r.appendChild(b);
      return r;
    }
    let voiceMsg = "";
    async function toggleVoice() {
      voiceMsg = "";
      if (S.voice) { S.voice = false; save(); stopListening(); renderSettings(); return; }
      try { // this tap asks for the permission once; the stream is closed at once
        const s = await navigator.mediaDevices.getUserMedia({ audio: true });
        s.getTracks().forEach((x) => x.stop());
        S.voice = true;
        micFailAt = 0;
      } catch (e) { voiceMsg = h.t("idle_voice_blocked"); }
      save();
      renderSettings();
    }
    function renderSettings() {
      const body = $("settings-body");
      if (!body) return;
      let box = $("set-idle");
      if (!box) {
        box = document.createElement("div");
        box.id = "set-idle";
        const dim = $("set-dim");
        const after = dim && dim.closest(".srow");
        if (after && after.parentNode === body) body.insertBefore(box, after.nextSibling); else body.appendChild(box);
      }
      box.textContent = "";
      const t = h.t;
      box.appendChild(segRow(t("idle_style"), [["auto", t("idle_auto")], ["ember", t("idle_ember")], ["stars", t("idle_stars")], ["clock", t("idle_clock")]],
        S.style, (v) => { S.style = v; applyScene(); }));
      if (root.JarvisSky) {
        box.appendChild(segRow(t("idle_sky"), [["decor", t("idle_sky_decor")], ["real", t("idle_sky_real")]], S.sky, (v) => { S.sky = v; }));
        if (S.sky === "real") box.appendChild(switchRow(t("idle_sky_names"), t("idle_sky_hint"), S.names, () => { S.names = !S.names; save(); renderSettings(); }));
      }
      box.appendChild(segRow(t("idle_dn"), [["auto", t("idle_dn_auto")], ["day", t("idle_dn_day")], ["night", t("idle_dn_night")]],
        S.daynight, (v) => { S.daynight = v; evaluate(false); }));
      box.appendChild(switchRow(t("idle_night"), t("idle_night_hint"), S.nightMode, () => {
        S.nightMode = !S.nightMode; save(); evaluate(S.nightMode); renderSettings();
      }));
      if (display && S.nightMode) {
        const setPct = (which) => (v) => { S[which] = v; if ((which === "nightPct") === (phase === "night")) h.postScreen(v); };
        box.appendChild(segRow(t("idle_night_bri"), NIGHT_PCTS.map((p) => [p, p + " %"]), S.nightPct, setPct("nightPct")));
        box.appendChild(segRow(t("idle_day_bri"), DAY_PCTS.map((p) => [p, p + " %"]), S.dayPct, setPct("dayPct")));
      }
      const v = switchRow(t("idle_voice"), voiceMsg || t("idle_voice_hint"), S.voice, toggleVoice);
      v.id = "set-voice";
      box.appendChild(v);
      mic.setAttribute("aria-label", t("idle_mic"));
    }

    new MutationObserver(() => { run(); syncListening(); }).observe(idle, { attributes: true, attributeFilter: ["hidden"] });
    document.addEventListener("visibilitychange", () => { if (document.hidden) stopListening(); run(); syncListening(); });
    window.addEventListener("pagehide", stopListening);
    window.addEventListener("resize", () => { size(); if (h.calm()) run(); });
    evaluate(true);

    return {
      /** Called every second by app.js's idleTick. */
      tick() {
        const g = h.getGlance();
        if (Date.now() - evalAt >= EVAL_MS || JSON.stringify((g && g.sun) || null) !== sunKey) evaluate(false);
        else if (document.body.classList.contains("night") !== (phase === "night" && S.nightMode)) h.setNight(phase === "night" && S.nightMode);
        syncListening();
      },
      /** app.js's loadScreen: whether the host display control is there; the first answer applies the schedule. */
      display(on) {
        const first = display == null;
        display = !!on;
        if (first && display) evaluate(true);
      },
      /** True when night mode sets the brightness (then app.js does not re-apply its own saved level at load). */
      ownsScreen() { return S.nightMode; },
      renderSettings,
      get phase() { return phase; },
    };
  }

  const api = { isDay, phaseFor, sceneFor, planBrightness, WakeDetector, UtteranceWatch, STRINGS, FALLBACK, NIGHT_PCTS, DAY_PCTS, create };
  root.JarvisIdle = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
