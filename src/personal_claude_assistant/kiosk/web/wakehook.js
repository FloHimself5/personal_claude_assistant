"use strict";
// Kiosk "Hey Jarvis" page hook: the server (kiosk/wake.py) sends the SSE event `kiosk.wake`; this wakes the screen,
// starts an auto recording that ends on silence (UtteranceWatch from idle.js) and sends it as a voice message.
// Pure parts (stripWakePhrase, WakeGate, canTrigger) run under node: tests/js/wakehook_test.js.
(function (root) {
  const COOLDOWN_MS = 3000;
  const PHRASE = /^\s*(?:(?:hey|hi|hallo|hej|ok|okay)[\s,.!:;-]+)?jarvis\b[\s,.!:;?-]*/i;

  /** Drop a leading wake phrase ("Hey Jarvis, ...", "jarvis ...") from a transcript shown on the page. */
  function stripWakePhrase(text) {
    const s = String(text == null ? "" : text);
    const out = s.replace(PHRASE, "");
    return out === s ? s : out.replace(/^\s+/, "");
  }

  /** One trigger per COOLDOWN_MS. */
  class WakeGate {
    constructor(cooldownMs) { this.cooldown = cooldownMs || COOLDOWN_MS; this.last = -Infinity; }
    allow(now) {
      if (now - this.last < this.cooldown) return false;
      this.last = now;
      return true;
    }
  }

  /** State guard: ignore a wake while recording, busy with a request, or while a reply plays. */
  function canTrigger(s) { return !!s.token && !s.recording && !s.gesture && !s.speaking && !s.busy; }

  function create(h) {
    const gate = new WakeGate();
    let watch = null, rec = null;
    function onLevel(lvl) {
      if (!watch) return;
      const r = watch.feed(lvl, Date.now());
      if (!r) return;
      const w = rec;
      watch = null; rec = null;
      if (w) w.stop(r === "send");
    }
    function trigger() {
      if (!canTrigger(h.state())) return false;
      if (!gate.allow(Date.now())) return false;
      h.wake(); // leave the idle screen (brightness comes back with the existing wake path)
      const r = h.autoRecord(); // orb shows listening at once; a missing mic says its usual text
      if (!r) return false;
      rec = r;
      watch = new root.JarvisIdle.UtteranceWatch(Date.now(), 0, { minLevel: h.voiceLevel || 0.06, maxMs: 15000, silenceMs: 1200, noSpeechMs: 5000 });
      return true;
    }
    return { trigger, onLevel, get active() { return !!watch; } };
  }

  const api = { stripWakePhrase, WakeGate, canTrigger, create, COOLDOWN_MS };
  root.JarvisWake = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
