"use strict";
// Kiosk idle screen: day / night by the sun, the sky outside (scene.js) or the Ember glow on a canvas BEHIND the
// idle clock that app.js renders, one line worth knowing (pickLine), night mode (body.night + a screen brightness schedule) and wake on voice.
// Pure logic (isDay, phaseFor, sceneFor, pickLine, planBrightness, WakeDetector, UtteranceWatch) runs under node:
// tests/js/idle_test.js. The browser part is create(hooks); app.js passes its helpers, nothing is duplicated.
(function (root) {
  const FALLBACK = { start: 7 * 60, end: 20 * 60 }; // no home location or a polar day / night: 07:00-20:00
  const STYLES = ["auto", "ember", "stars", "clock"];
  const DAYNIGHT = ["auto", "day", "night"];
  const SKIES = ["decor", "real"]; // the night sky without or with the constellation lines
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
  /** The idle scene: "sky" (the day outside) | "stars" (the night outside) | "ember" | "clock". */
  function sceneFor(style, phase) {
    if (style === "ember" || style === "stars" || style === "clock") return style;
    return phase === "night" ? "stars" : "sky";
  }
  /** The sun height to paint (deg), or null for the real one: a scene or a day / night picked by hand wins. */
  function forcedAlt(real, scene, style, daynight) {
    if (scene === "stars" && (style === "stars" || daynight === "night") && real > -18) return -30;
    if (scene === "sky" && daynight === "day" && real < 12) return 30;
    return null;
  }

  /** After sunset the sky still glows for a while: the clock stays brighter until the stars are out. */
  function isTwilight(phase, alt) { return phase === "night" && alt > -9; }
  /** Where the clock block goes: 0 = centre, else a share of the height down, so the sun or moon never sits in the digits. */
  function clockShift(body) {
    if (!body || Math.abs(body[0] - 0.5) > 0.27 || body[1] < 0.24 || body[1] > 0.7) return 0;
    return body[1] < 0.47 ? 0.17 : -0.15;
  }

  // ---------- the one line under the clock: only what is worth knowing now, else null
  const WET = ["rain", "snow", "storm"];
  /** x = {now, timerLeft (ms), timerText, deps, hourly, days, lights (names that are on), kindOf (sky text -> kind),
   * t (texts)}. First match wins: running timer, late train, lamps left on late, rain soon, tomorrow's change. */
  function pickLine(x) {
    const t = x.t;
    const hour = x.now.getHours();
    const mins = hour * 60 + x.now.getMinutes();
    const fill = (key, ...v) => v.reduce((s, a) => s.replace("%s", a), t(key));
    if (x.timerLeft > 0) return { kind: "timer", text: fill("idle_line_timer", x.timerText) };
    const late = (x.deps || []).find((d) => {
      const at = hm(d && d.time);
      const left = at == null ? -1 : (at - mins + 1440) % 1440;
      return left >= 0 && left <= 45 && (d.cancelled || d.delay_min >= 3);
    });
    if (late) return { kind: "train", text: late.cancelled ? fill("idle_line_cancelled", late.line, late.time) : fill("idle_line_late", late.line, late.time, late.delay_min) };
    const lit = x.lights || [];
    if ((hour >= 23 || hour < 5) && lit.length) return { kind: "lamp", text: lit.length === 1 ? fill("idle_line_lamp", lit[0]) : fill("idle_line_lamps", lit.length) };
    const hours = (x.hourly || []).filter((h) => h && h.rain_pct != null && hm(h.time) != null && hm(h.time) >= hour * 60 && hm(h.time) <= hour * 60 + 300);
    if (hours.length && hours[0].rain_pct < 40) {
      const wet = hours.find((h) => h.rain_pct >= 60);
      if (wet) return { kind: "rain", text: fill(wet.temp <= 0 ? "idle_line_snow" : "idle_line_rain", wet.time) };
    }
    if (hour >= 18) { // the evening looks at tomorrow, and only when it brings something else
      const day = (d) => d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
      const find = (d) => (x.days || []).find((e) => e.date === day(d));
      const today = find(x.now);
      const tom = find(new Date(x.now.getFullYear(), x.now.getMonth(), x.now.getDate() + 1));
      if (tom) {
        const k = x.kindOf(tom.sky);
        const temps = tom.min != null && tom.max != null ? Math.round(tom.min) + "° – " + Math.round(tom.max) + "°" : "";
        if (WET.indexOf(k) >= 0 && !(today && WET.indexOf(x.kindOf(today.sky)) >= 0)) {
          return { kind: "tomorrow", text: [fill("idle_line_tomorrow", t("sky_" + k)), temps].filter(Boolean).join(", ") };
        }
        const cold = (d) => !!d && d.min != null && d.min <= 0;
        if (cold(tom) && !cold(today)) return { kind: "tomorrow", text: fill("idle_line_frost", Math.round(tom.min) + "°") };
      }
    }
    return null;
  }
  /** The light in the room, for the brightness and how bright the idle text is: the sun decides, also with the dark look. */
  function lightFor(now, sun, override) { return phaseFor(now, sun, override === "day" ? "day" : "auto"); }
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
      idle_dn: "Look", idle_dn_auto: "By the sun", idle_dn_day: "Day", idle_dn_night: "Always dark",
      idle_night: "Night mode", idle_night_hint: "Calmer motion and a dimmer screen after sunset.",
      idle_night_bri: "Night screen brightness", idle_day_bri: "Day screen brightness",
      idle_sky: "Night sky", idle_sky_decor: "Stars only", idle_sky_real: "With constellations", idle_sky_names: "Star names",
      idle_sky_hint: "The names need the home location; without it the sky is only roughly the one outside.",
      idle_line_timer: "Timer %s", idle_line_late: "%s at %s is %s min late", idle_line_cancelled: "%s at %s is cancelled",
      idle_line_lamp: "Still on: %s", idle_line_lamps: "%s lights are still on", idle_line_rain: "Rain likely from %s",
      idle_line_snow: "Snow likely from %s", idle_line_tomorrow: "Tomorrow: %s", idle_line_frost: "Frost tomorrow, down to %s",
      idle_voice: "Wake on voice", idle_voice_hint: "The microphone listens locally while the screen is idle; nothing is recorded or sent until you speak.",
      idle_voice_blocked: "Microphone blocked", idle_mic: "Listening for your voice", idle_on: "On", idle_off: "Off",
    },
    de: {
      idle_style: "Ruhebildschirm", idle_auto: "Auto (Sonne)", idle_ember: "Glut", idle_stars: "Sterne", idle_clock: "Nur Uhr",
      idle_dn: "Aussehen", idle_dn_auto: "Nach der Sonne", idle_dn_day: "Tag", idle_dn_night: "Immer dunkel",
      idle_night: "Nachtmodus", idle_night_hint: "Ruhigere Bewegung und dunklerer Bildschirm nach Sonnenuntergang.",
      idle_night_bri: "Helligkeit nachts", idle_day_bri: "Helligkeit tagsüber",
      idle_sky: "Nachthimmel", idle_sky_decor: "Nur Sterne", idle_sky_real: "Mit Sternbildern", idle_sky_names: "Sternnamen",
      idle_sky_hint: "Die Namen brauchen den Heimatort; ohne ihn ist es nur ungefähr der Himmel draußen.",
      idle_line_timer: "Timer %s", idle_line_late: "%s um %s hat %s Min. Verspätung", idle_line_cancelled: "%s um %s fällt aus",
      idle_line_lamp: "Noch an: %s", idle_line_lamps: "%s Lichter sind noch an", idle_line_rain: "Regen wahrscheinlich ab %s",
      idle_line_snow: "Schnee wahrscheinlich ab %s", idle_line_tomorrow: "Morgen: %s", idle_line_frost: "Morgen Frost, bis %s",
      idle_voice: "Mit Stimme wecken", idle_voice_hint: "Das Mikrofon hört nur lokal zu, solange der Ruhebildschirm an ist; erst wenn du sprichst, wird aufgenommen und gesendet.",
      idle_voice_blocked: "Mikrofon blockiert", idle_mic: "Hört auf deine Stimme", idle_on: "An", idle_off: "Aus",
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
      daynight: pick(h.store.get(K + "look"), DAYNIGHT, "night"), // dark all day unless chosen otherwise
      nightMode: h.store.get(K + "nightmode") !== "0",
      nightPct: num(h.store.get(K + "nightpct"), NIGHT_PCTS, 25),
      dayPct: num(h.store.get(K + "daypct"), DAY_PCTS, 100),
      voice: h.store.get(K + "voice") === "1",
      sky: pick(h.store.get(K + "sky"), SKIES, "real"),
      names: h.store.get(K + "skynames") === "1",
    };
    const save = () => {
      h.store.set(K + "style", S.style); h.store.set(K + "look", S.daynight);
      h.store.set(K + "nightmode", S.nightMode ? "1" : "0"); h.store.set(K + "nightpct", String(S.nightPct));
      h.store.set(K + "daypct", String(S.dayPct)); h.store.set(K + "voice", S.voice ? "1" : "0");
      h.store.set(K + "sky", S.sky); h.store.set(K + "skynames", S.names ? "1" : "0");
    };
    let phase = null; // the look: dark ("night") or by day
    let light = null; // the light in the room: "day" | "night"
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
    const SPARKS = sparks();
    const painter = root.JarvisScene ? root.JarvisScene.create() : null; // the sky outside (scene.js)
    let painted = null;
    let raf = 0;
    let wait = 0;
    const t0 = performance.now();

    const shown = () => !idle.hidden && !document.hidden;
    function size() {
      const dpr = Math.min(window.devicePixelRatio || 1, 1.5, Math.max(0.5, 2400 / Math.max(1, idle.clientWidth)));
      const w = Math.round(idle.clientWidth * dpr);
      const hh = Math.round(idle.clientHeight * dpr);
      if (w && hh && (canvas.width !== w || canvas.height !== hh)) { canvas.width = w; canvas.height = hh; }
    }
    function skyOptions() {
      const g = h.getGlance();
      const sun = (g && g.sun) || null;
      const now = new Date();
      const w = h.weatherNow ? h.weatherNow() : {};
      const alt = forcedAlt(root.JarvisScene.sunAt(now, sun).alt, scene, S.style, S.daynight);
      return { now, sun, alt, weather: root.JarvisScene.weather(w.kind || "clear", w.pct), lines: S.sky === "real", names: S.sky === "real" && S.names };
    }
    /** Draw once; returns the frames a second this scene needs. */
    function frame(now) {
      if (!ctx || scene === "clock" || !canvas.width) return 1;
      const night = light === "night";
      const t = (now - t0) / 1000;
      if (scene === "ember") {
        drawEmber(ctx, canvas.width, canvas.height, t, { speed: night ? 0.6 : 1, glare: night ? 0.6 : 0.85, sparks: SPARKS });
        return night ? 20 : 30;
      }
      if (!painter) return 1;
      const o = skyOptions();
      painter.paint(ctx, canvas.width, canvas.height, t, o);
      const st = painter.state;
      if (st !== painted) { // a new minute: text and place follow the sky
        painted = st;
        idle.classList.toggle("idle-twilight", isTwilight(light, st.alt));
        $("idle-block").style.setProperty("--ay", Math.round(clockShift(st.body) * idle.clientHeight) + "px");
      }
      return painter.fps(t, o);
    }
    function stop() { if (raf) cancelAnimationFrame(raf); clearTimeout(wait); raf = 0; wait = 0; }
    function loop(now) { // sleeps between frames: a calm sky wakes the machine about ten times a second
      raf = 0;
      if (!shown() || scene === "clock") return;
      const fps = frame(now);
      wait = setTimeout(() => { wait = 0; raf = requestAnimationFrame(loop); }, Math.max(0, 1000 / fps - 12));
    }
    function run() {
      if (!shown() || scene === "clock") { stop(); return; }
      size();
      if (h.calm()) { stop(); frame(t0 + 600000); return; } // reduced motion: a still frame, renewed every minute
      if (!raf && !wait) raf = requestAnimationFrame(loop);
    }
    if (painter) setTimeout(() => { if (scene === "sky" || scene === "stars") painter.warm(); }, 4000); // ahead of the first idle

    function applyScene() {
      scene = sceneFor(S.style, phase);
      ["sky", "ember", "stars", "clock"].forEach((s) => idle.classList.toggle("scene-" + s, s === scene));
      idle.classList.toggle("idle-night", light === "night");
      canvas.hidden = scene === "clock";
      painted = null; // text and place are set again with the next frame
      if (scene === "clock" || scene === "ember") { idle.classList.remove("idle-twilight"); $("idle-block").style.setProperty("--ay", "0px"); }
      run();
    }
    const darkPage = () => S.daynight === "night" || (phase === "night" && S.nightMode);
    function evaluate(force) {
      const g = h.getGlance();
      const sun = (g && g.sun) || null;
      sunKey = JSON.stringify(sun);
      evalAt = Date.now();
      const prev = force ? null : light;
      phase = phaseFor(new Date(), sun, S.daynight);
      light = lightFor(new Date(), sun, S.daynight);
      h.setNight(darkPage());
      applyScene();
      if (display) {
        const p = planBrightness(prev, light, { nightMode: S.nightMode, available: true, nightPct: S.nightPct, dayPct: S.dayPct });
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
      if (painter) {
        box.appendChild(segRow(t("idle_sky"), [["decor", t("idle_sky_decor")], ["real", t("idle_sky_real")]], S.sky, (v) => { S.sky = v; run(); }));
        if (S.sky === "real") box.appendChild(switchRow(t("idle_sky_names"), t("idle_sky_hint"), S.names, () => { S.names = !S.names; save(); run(); renderSettings(); }));
      }
      box.appendChild(segRow(t("idle_dn"), [["night", t("idle_dn_night")], ["auto", t("idle_dn_auto")], ["day", t("idle_dn_day")]],
        S.daynight, (v) => { S.daynight = v; evaluate(false); if (h.lookChanged) h.lookChanged(); }));
      box.appendChild(switchRow(t("idle_night"), t("idle_night_hint"), S.nightMode, () => {
        S.nightMode = !S.nightMode; save(); evaluate(S.nightMode); renderSettings();
      }));
      if (display && S.nightMode) {
        const setPct = (which) => (v) => { S[which] = v; if ((which === "nightPct") === (light === "night")) h.postScreen(v); };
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
        else if (document.body.classList.contains("night") !== darkPage()) h.setNight(darkPage());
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
      get dark() { return S.daynight === "night"; },
    };
  }

  const api = { isDay, phaseFor, lightFor, sceneFor, forcedAlt, isTwilight, clockShift, pickLine, planBrightness, WakeDetector, UtteranceWatch, STRINGS, FALLBACK, NIGHT_PCTS, DAY_PCTS, create };
  root.JarvisIdle = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
