"use strict";
// Jarvis kiosk, layout "Bento" (orb + glance tiles; a tile grows into its panel). Vanilla JS, same-origin requests only, token only in localStorage.
// Sections: i18n, helpers, api, orb, voice, chat/events, audio, panels, timer, glance, tiles, idle, boot.
(function () {
  const API = "/api/v1";
  const KEY = "jarvis.kiosk.token";
  const LANG_KEY = "jarvis.kiosk.lang";
  const SPEAK_KEY = "jarvis.kiosk.speaker";
  const TIMER_KEY = "jarvis.kiosk.timer";
  const TIMER_TOTAL_KEY = "jarvis.kiosk.timer.total"; // the timer's length, for the ring on the tile
  const MAX_REC_MS = 30000;
  const VOICE_LEVEL = 0.06; // mic level (0..1, as drawn by the orb) that counts as speech
  const MIN_VOICED_FRAMES = 8; // about 0.13 s of speech; less means nothing was said: do not upload
  const DIM_KEY = "jarvis.kiosk.dim";
  const IDLE_EXTRAS_KEY = "jarvis.kiosk.idle_extras"; // "1" = departures and to-dos on the idle screen (default: clock, date and weather only)
  const DEPS_KEY = "jarvis.kiosk.deps"; // "0" = departures off (Today tile, idle clock)
  const LINES_KEY = "jarvis.kiosk.lines"; // every line seen at the stop (JSON array, grows)
  const LINES_HIDDEN_KEY = "jarvis.kiosk.lines.hidden"; // lines the user switched off (JSON array)
  const DIM_CHOICES = [1, 2, 5, 10];
  const LIGHT_PRESETS = [0, 25, 50, 75, 100]; // brightness buttons per room; 0 = off
  const MAX_SCENES = 6;
  const SHIFT_MS = 300000; // idle block moves a few pixels this often (burn-in)
  const NAME_KEY = "jarvis.kiosk.name";
  const PAIR_AT_KEY = "jarvis.kiosk.autopair"; // time of the last self-pairing try (survives reloads)
  const PAIR_GAP_MS = 30000; // at most one self-pairing try per 30 s
  const LOOPBACK = ["localhost", "127.0.0.1", "[::1]"];
  const BACKOFF_MIN_MS = 1000; // events stream reconnect: 1 s doubling to 30 s, with jitter
  const BACKOFF_MAX_MS = 30000;
  const STALL_MS = 90000; // no bytes (the server pings every 15 s) for this long: reconnect
  const BANNER_AFTER_MS = 8000; // "Reconnecting..." appears after this much failure
  const HEARD_SHOW_MS = 5000; // how long the "I heard" block stays after it shows
  const TRANSCRIBE_GUARD_MS = 45000; // still "Transcribing..." this long after sending: say it was not understood
  const LONG_DOWN_MS = 180000; // back after this long: page code may have changed, reload when idle
  const UPDATE_MS = 600000; // look for new page code every 10 minutes
  const SCRIPT_URL = "/kiosk/app.js";
  const SHIFTS = [[0, 0], [14, 9], [-11, 15], [9, -13], [-15, -7], [6, 12]];
  const TILE_MS = 30000; // glance tiles refresh this often while home is on screen
  const PANEL_GROW_MS = 420; // "grow from tile" open; the close takes 300 ms (style.css)
  const WAKE_MS = 650; // "clock to corner" wake from the idle clock

  // ---------- i18n: one table, DE/EN
  const T = {
    en: {
      kbLabel: "On-screen keyboard", kbSpace: "Space", kbShift: "Shift", kbCaps: "Caps lock", kbBack: "Backspace", kbLeft: "Cursor left",
      kbRight: "Cursor right", kbClose: "Close keyboard", kbSym: "Numbers and symbols", kbAbc: "Letters", kbOk: "OK", kbNewline: "Enter",
      title: "Jarvis kiosk", hint: "Enter the one-time kiosk code.", pair: "Pair", send: "Send", msg: "Message",
      ready: "ready", notready: "server not ready", unreach: "Jarvis not reachable - retrying", reconnecting: "Reconnecting...", reconnected: "Reconnected", notpaired: "not paired",
      badcode: "Invalid or expired code.", other: "DE", talk: "Hold to talk", hold: "Hold the orb to talk", recording: "RECORDING %s · slide away to cancel", release: "Release to cancel", sending: "SENDING…", offlinehold: "Connecting · hold to talk",
      st_idle: "Hold the orb to talk", st_listening: "Listening ...", st_thinking: "Jarvis is working", st_speaking: "Speaking ...",
      shopping: "Shopping", lights: "Lights", plugs: "Plugs", timer: "Timer", today: "Today", type: "Type", close: "Close",
      enablesound: "Tap to enable sound", sound_on: "Sound on", sound_off: "Sound off",
      micblocked: "Microphone blocked. Allow it for this page in the browser, or use Type.",
      nomic: "No microphone available here (needs https or localhost).",
      toolong: "Stopped after 30 s.", uploadfail: "Could not send the recording.", add: "Add", item: "Add item ...",
      empty: "Nothing here.", clearDone: "Clear ticked", remove: "Remove", done: "Done", off: "Off", on: "On",
      unavailable: "Not available.", allLights: "All lights", confirmOff: "Confirm off", unreachDev: "not reachable",
      minutes: "min", custom: "Custom minutes", start: "Start", stopTimer: "Stop timer", timerDone: "Timer done - tap to dismiss",
      departures: "Departures", weather: "Weather", scenes: "Scenes", todosTitle: "To do", overdue: "overdue", todosToday: "%s to-dos today", slipped: "%s slipped", todosOld: "%s: as of %s", rain: "rain", noData: "Nothing configured.", cancelled: "cancelled",
      speaking: "Speaking", loading: "Loading ...",
      iheard: "I heard", transcribing: "Transcribing...", nounderstand: "I could not understand that, please try again", silent: "I could not hear anything. Hold the orb and speak.",
      sendfail: "Could not send, please try again",       leave_title: "Leave kiosk?", leave_yes: "Leave", leave_no: "Stay",
      leave_fail: "This window cannot close itself. Press Alt+F4, or Steam button + X for the keyboard, then Alt+F4",
      settings: "Settings", set_lang: "Language", set_sound: "Sound", set_dim: "Dim to clock after", set_screen: "Screen",
      fs_on: "Full screen: on", fs_off: "Full screen: off", fs_na: "Full screen not available",
      forget: "Forget this kiosk", forget_sure: "Really forget? Tap again", set_about: "About", srv_ok: "Server: ok", srv_bad: "Server: not reachable",
      exit_kiosk: "Exit kiosk", gear: "Settings", screen_title: "Screen brightness",
      tile_on: "%s on", tile_alloff: "All off", tile_plugs: "%s of %s on", tile_newtimer: "Set one", tile_notimer: "None running", tile_shopempty: "The list is empty",
      tile_more: "%s more", tile_next: "Next", tile_then: "then %s", tile_left: "left", tile_notodo: "Nothing due today", tile_nolight: "Everything is dark", tile_low: "low %s", tile_rainlow: "Rain unlikely, %s %", tile_rain: "Rain %s %", tile_late: "+%s min",
      wx_min: "Low", wx_max: "High", wx_rain: "Rain chance", wx_sky: "Sky", wx_hourly: "Next hours", wx_none: "No weather data.",
      sky_clear: "Clear", sky_partly: "Partly cloudy", sky_cloud: "Cloudy", sky_rain: "Rain", sky_snow: "Snow", sky_storm: "Thunderstorm", sky_fog: "Fog",
      set_idle_extras: "Idle screen: departures and to-dos", set_deps: "Show departures", set_lines: "Show these lines", set_reset: "Reset", set_nolines: "Lines appear here once they show up at the stop.",
    },
    de: {
      kbLabel: "Bildschirmtastatur", kbSpace: "Leertaste", kbShift: "Umschalt", kbCaps: "Feststelltaste", kbBack: "Rücktaste", kbLeft: "Cursor links",
      kbRight: "Cursor rechts", kbClose: "Tastatur schließen", kbSym: "Zahlen und Symbole", kbAbc: "Buchstaben", kbOk: "OK", kbNewline: "Eingabe",
      title: "Jarvis Kiosk", hint: "Einmal-Code des Kiosks eingeben.", pair: "Koppeln", send: "Senden", msg: "Nachricht",
      ready: "bereit", notready: "Server nicht bereit", unreach: "Jarvis nicht erreichbar - neuer Versuch", reconnecting: "Verbinde neu...", reconnected: "Wieder verbunden", notpaired: "nicht gekoppelt",
      badcode: "Code ungültig oder abgelaufen.", other: "EN", talk: "Halten zum Sprechen", hold: "Orb halten zum Sprechen", recording: "AUFNAHME %s · zum Abbrechen wegwischen", release: "Loslassen zum Abbrechen", sending: "WIRD GESENDET…", offlinehold: "Verbindet · halten zum Sprechen",
      st_idle: "Orb halten zum Sprechen", st_listening: "Ich höre zu ...", st_thinking: "Jarvis arbeitet", st_speaking: "Ich spreche ...",
      shopping: "Einkauf", lights: "Licht", plugs: "Steckdosen", timer: "Timer", today: "Heute", type: "Tippen", close: "Schließen",
      enablesound: "Zum Aktivieren des Tons tippen", sound_on: "Ton an", sound_off: "Ton aus",
      micblocked: "Mikrofon gesperrt. In den Browser-Einstellungen für diese Seite erlauben, oder Tippen nutzen.",
      nomic: "Hier ist kein Mikrofon verfügbar (braucht https oder localhost).",
      toolong: "Nach 30 s beendet.", uploadfail: "Aufnahme konnte nicht gesendet werden.", add: "Hinzufügen", item: "Artikel hinzufügen ...",
      empty: "Nichts vorhanden.", clearDone: "Erledigte löschen", remove: "Entfernen", done: "Erledigt", off: "Aus", on: "An",
      unavailable: "Nicht verfügbar.", allLights: "Alle Lichter", confirmOff: "Aus bestätigen", unreachDev: "nicht erreichbar",
      minutes: "Min", custom: "Minuten frei", start: "Start", stopTimer: "Timer stoppen", timerDone: "Timer fertig - tippen zum Beenden",
      departures: "Abfahrten", weather: "Wetter", scenes: "Szenen", todosTitle: "Aufgaben", overdue: "überfällig", todosToday: "%s Aufgaben heute", slipped: "%s liegengeblieben", todosOld: "%s: Stand %s", rain: "Regen", noData: "Nichts eingerichtet.", cancelled: "fällt aus",
      speaking: "Ich spreche", loading: "Lädt ...",
      iheard: "Ich habe verstanden", transcribing: "Ich höre nach...", nounderstand: "Das habe ich nicht verstanden, bitte noch einmal versuchen", silent: "Ich habe nichts gehört. Orb halten und sprechen.",
      sendfail: "Senden fehlgeschlagen, bitte noch einmal versuchen",       leave_title: "Kiosk verlassen?", leave_yes: "Verlassen", leave_no: "Bleiben",
      leave_fail: "Dieses Fenster kann sich nicht selbst schließen. Alt+F4 drücken, oder Steam-Taste + X für die Tastatur, dann Alt+F4",
      settings: "Einstellungen", set_lang: "Sprache", set_sound: "Ton", set_dim: "Uhr anzeigen nach", set_screen: "Bildschirm",
      fs_on: "Vollbild: an", fs_off: "Vollbild: aus", fs_na: "Vollbild nicht verfügbar",
      forget: "Diesen Kiosk vergessen", forget_sure: "Wirklich vergessen? Nochmal tippen", set_about: "Info", srv_ok: "Server: ok", srv_bad: "Server: nicht erreichbar",
      exit_kiosk: "Kiosk beenden", gear: "Einstellungen", screen_title: "Bildschirmhelligkeit",
      tile_on: "%s an", tile_alloff: "Alles aus", tile_plugs: "%s von %s an", tile_newtimer: "Stellen", tile_notimer: "Keiner läuft", tile_shopempty: "Die Liste ist leer",
      tile_more: "%s weitere", tile_next: "Als Nächstes", tile_then: "dann %s", tile_left: "übrig", tile_notodo: "Heute steht nichts an", tile_nolight: "Alles ist dunkel", tile_low: "min. %s", tile_rainlow: "Kaum Regen, %s %", tile_rain: "Regen %s %", tile_late: "+%s Min",
      wx_min: "Tief", wx_max: "Hoch", wx_rain: "Regenwahrscheinlichkeit", wx_sky: "Himmel", wx_hourly: "Nächste Stunden", wx_none: "Keine Wetterdaten.",
      sky_clear: "Klar", sky_partly: "Teils bewölkt", sky_cloud: "Bewölkt", sky_rain: "Regen", sky_snow: "Schnee", sky_storm: "Gewitter", sky_fog: "Nebel",
      set_idle_extras: "Ruhebildschirm: Abfahrten und Aufgaben", set_deps: "Abfahrten zeigen", set_lines: "Diese Linien zeigen", set_reset: "Zurücksetzen", set_nolines: "Linien erscheinen hier, sobald sie an der Haltestelle auftauchen.",
    },
  };
  const $ = (id) => document.getElementById(id);
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode: not remembered */ } },
    del(k) { try { localStorage.removeItem(k); } catch (e) { /* ignore */ } },
  };
  let lang = (new URLSearchParams(location.search).get("lang") || store.get(LANG_KEY) || "en").toLowerCase();
  if (lang !== "de") lang = "en";
  Object.assign(T.en, window.JarvisIdle.STRINGS.en); // idle screen strings (idle.js)
  Object.assign(T.de, window.JarvisIdle.STRINGS.de);
  Object.assign(T.en, window.JarvisTiles.STRINGS.en); // tiles, weather days, guest Wi-Fi strings (tiles.js)
  Object.assign(T.de, window.JarvisTiles.STRINGS.de);
  Object.assign(T.en, window.JarvisRoom.STRINGS.en); // the room picture (room.js)
  Object.assign(T.de, window.JarvisRoom.STRINGS.de);
  Object.assign(T.en, window.JarvisPhones.STRINGS.en); // find a phone (phones.js)
  Object.assign(T.de, window.JarvisPhones.STRINGS.de);
  Object.assign(T.en, window.JarvisGlide.STRINGS.en); // the light mode "Colour glide" (glide.js)
  Object.assign(T.de, window.JarvisGlide.STRINGS.de);
  const t = (k) => T[lang][k] || T.en[k] || k;

  // ---------- state
  let token = store.get(KEY);
  let speakerOn = store.get(SPEAK_KEY) !== "0";
  let lastEvent = 0;
  let streamRun = 0;
  let orbState = "idle";
  let busy = false; // upload or reply pending
  const PTT = window.JarvisOrb.PushToTalk; // the app's PushToTalk, ported into orb.js
  const ptt = new PTT();
  let pttStart = 0; // Date.now() at finger down (the RECORDING clock)
  let sending = false; // upload in flight: the label says SENDING until the reply starts
  let gesture = null; // {id, x, y, done}: the one finger holding the orb
  let audioWindow = 0; // play spoken replies only shortly after we asked
  let pendingAudio = null;
  let panel = null;
  let dimMin = DIM_CHOICES.indexOf(Number(store.get(DIM_KEY))) >= 0 ? Number(store.get(DIM_KEY)) : 2;
  let serverOk = null;
  const seen = new Map();

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function button(label, cls, onclick) {
    const b = el("button", cls, label);
    b.type = "button";
    b.addEventListener("click", onclick);
    return b;
  }
  function show(which) {
    $("pair").hidden = which !== "pair";
    $("home").hidden = which !== "home";
  }
  function setState(text, cls) {
    const s = $("state");
    s.textContent = text;
    s.className = "pill " + (cls || "");
    s.hidden = cls !== "bad"; // all is well: nothing to read
  }
  function banner(text) {
    $("banner").hidden = !text;
    $("banner").textContent = text || "";
  }
  function say(text, isErr) {
    $("say").textContent = text || "";
    $("say").className = "say" + (isErr ? " err" : "");
    renderLabel();
    fitOrb();
  }

  // the "I heard" block: what Jarvis understood, kept until the next recording or typed message
  let transcribeGuard = 0; // id of the newest "Transcribing..." wait; older timers do nothing
  let heard = { mode: "none", text: "" };
  let heardTimer = 0;
  function setHeard(mode, text) {
    clearTimeout(heardTimer);
    heard = { mode: mode, text: text || "" };
    renderHeard();
    if (mode !== "none" && mode !== "transcribing") { // the block fades 10 s after it shows; "Transcribing..." waits
      heardTimer = setTimeout(() => { if (heard.mode === mode) setHeard("none"); }, HEARD_SHOW_MS);
    }
  }
  function renderHeard() {
    const box = $("heard");
    const m = heard.mode;
    box.hidden = m === "none";
    box.className = "heard " + m;
    $("heard-label").textContent = m === "transcribing" ? t("transcribing") : m === "text" ? t("iheard") : "";
    fitOrbSoon();
    $("you").textContent = m === "text" ? "\u201C" + heard.text + "\u201D" : m === "fail" ? t("nounderstand") : m === "silent" ? t("silent") : m === "sendfail" ? t("sendfail") : "";
  }
  function sayMore() { // a long answer scrolls; its last visible line fades while there is more
    const s = $("say");
    s.classList.toggle("more", s.scrollHeight - s.clientHeight - s.scrollTop > 6);
  }
  $("say").addEventListener("scroll", sayMore);
  function fitOrbSoon() { requestAnimationFrame(fitOrb); } // after the block has its new text
  function hasWords(s) { return /[\p{L}\p{N}]/u.test(s || ""); }
  // The server echoes the transcript of a voice message as an assistant message: 🎙️ "text" (core/router.py)
  const VOICE_ECHO = /^\s*\u{1F399}️?\s*"([\s\S]*)"\s*$/u;
  function echoText(m) {
    if (!m || m.role === "user") return null;
    const x = VOICE_ECHO.exec(m.text || "");
    return x ? window.JarvisWake.stripWakePhrase(x[1]) : null; // no "Hey Jarvis" in the shown transcript
  }

  const KB = window.JarvisKeyboard.create({ root: $("kb"), t: (k) => t(k), getLang: () => lang, onLayout: () => fitOrbSoon(), isCalm: () => calm() });
  function applyLang() {
    document.documentElement.lang = lang;
    document.querySelectorAll("[data-i18n]").forEach((n) => { n.textContent = t(n.getAttribute("data-i18n")); });
    document.querySelectorAll("[data-i18n-label]").forEach((n) => { n.setAttribute("aria-label", t(n.getAttribute("data-i18n-label"))); });
    $("home-date").textContent = dateText(true);
    $("chat-text").setAttribute("aria-label", t("msg"));
    $("lang").textContent = t("other");
    $("pair-lang").textContent = t("other");
    applySpeaker();
    renderTalk();
    renderSettings();
    renderLabel();
    renderHeard();
    renderTiles();
    KB.relabel();
    PHONES.relabel();
    if (panel) openPanel(panel);
  }
  function setLang() {
    lang = lang === "de" ? "en" : "de";
    store.set(LANG_KEY, lang);
    applyLang();
  }

  // ---------- api
  async function api(path, opts) {
    const o = Object.assign({}, opts);
    const quiet = o.quiet; // a refused optional feed must not unpair the kiosk
    delete o.quiet;
    o.headers = Object.assign({}, o.headers, token ? { Authorization: "Bearer " + token } : {});
    const r = await fetch(API + path, o);
    if ((r.status === 401 || r.status === 403) && !(quiet && r.status === 403)) { lostAuth(); throw new Error("unauthorized"); }
    return r;
  }
  async function post(path, body) {
    return api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  }
  // ---------- self-healing pairing (loopback only; the server must allow it, else the code screen stays)
  let healing = false;
  let toastTimer = null;
  function toast(text) {
    const n = $("toast");
    n.textContent = text;
    n.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { n.hidden = true; }, 4000);
  }
  async function autoPair() {
    if (LOOPBACK.indexOf(location.hostname) < 0) return false;
    const gap = Date.now() - Number(store.get(PAIR_AT_KEY) || 0);
    if (gap >= 0 && gap < PAIR_GAP_MS) return false;
    store.set(PAIR_AT_KEY, String(Date.now()));
    try {
      const r = await fetch(API + "/kiosk/pair/local", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: (store.get(NAME_KEY) || "kiosk").slice(0, 40) }),
      });
      if (!r.ok) return false; // 404: feature off or not local; 429: too many
      const j = await r.json();
      if (!j || !j.token) return false;
      token = j.token;
      store.set(KEY, token);
      return true;
    } catch (e) { return false; }
  }
  function lostAuth() { // a core call was refused: try to pair again by ourselves, else show the code screen
    if (healing) return;
    healing = true;
    token = null;
    streamRun++;
    autoPair().then((ok) => {
      healing = false;
      if (ok) { toast(t("reconnected")); start(); } else unpair();
    });
  }
  function unpair() {
    token = null;
    streamRun++;
    store.del(KEY);
    gestureAbort();
    stopRecording(true);
    stopAudio();
    closePanel();
    PHONES.close();
    show("pair");
    $("pair-error").textContent = t("notpaired");
  }

  // ---------- orb
  // orbgl.js draws it (WebGL); without WebGL, or when that is lost or too slow here, orb.js does (a port of the app's
  // Orb.kt). Both sit in one box; #orb takes the touches. Kiosk states map to the app's via KIOSK_STATES
  let orb = null;
  let orbName = "idle"; // the app's state name shown now
  function canvasOrb() {
    $("orb-gl").hidden = true;
    orb = window.JarvisOrb.create($("orb"), { diameter: orbSize, dark: true });
    orb.setState(orbName);
  }
  function makeOrb() {
    orbSize = orbPx();
    const force2d = new URLSearchParams(location.search).get("orb") === "2d";
    const gl = $("orb-gl");
    gl.hidden = false;
    let made = null;
    try { made = force2d || !window.JarvisOrbGL ? null : window.JarvisOrbGL.create(gl, { diameter: orbSize, state: orbName, onFail: canvasOrb }); } catch (e) { made = null; }
    if (!made) { canvasOrb(); return; }
    orb = made;
    sizeOrb();
  }
  function sizeOrb() { // the touch canvas keeps the size of the drawn one
    $("orb").style.width = orbSize + "px";
    $("orb").style.height = orbSize + "px";
    orb.setDiameter(orbSize);
  }
  function pauseOrb() { if (orb && orb.setPaused) orb.setPaused(!$("idle").hidden && !waking); } // nothing to draw behind the idle scene
  // the canvas (sphere, glow and orbit) takes the room the stage has left after "I heard", the reply and the talk row
  function orbPx() {
    const st = $("stage");
    const w = st.clientWidth || window.innerWidth / 2;
    const h = (st.clientHeight || window.innerHeight * 0.8) - parseFloat(getComputedStyle(st).paddingTop || "0");
    let used = 0;
    Array.from(st.children).forEach((c) => {
      if (c.classList.contains("orbbox") || c.hidden || !c.offsetParent) return;
      const max = parseFloat(getComputedStyle(c).maxHeight);
      used += Math.min(c.scrollHeight, isNaN(max) ? Infinity : max) + 10; // + the flex gap
    });
    const room = Math.min(460, h * 0.68, w * 0.9, h - used + 8); // the canvas has air around the sphere
    if (document.body.classList.contains("kb-open")) { // the keyboard leaves little height: a small orb, or none
      document.querySelector(".orbbox").classList.toggle("off", room < 72);
      return Math.round(Math.max(72, room));
    }
    document.querySelector(".orbbox").classList.remove("off");
    return Math.round(Math.max(h < 420 ? 84 : 130, room)); // on a small screen the words come first
  }
  let orbSize = 0;
  function fitOrb() {
    if (!orb) return;
    const px = orbPx();
    if (px !== orbSize) { orbSize = px; sizeOrb(); }
    sayMore();
  }
  function orbShow(kioskState) {
    orbName = window.JarvisOrb.KIOSK_STATES[kioskState] || "idle";
    if (!orb) makeOrb();
    orb.setState(orbName);
    if (kioskState !== "listening" && kioskState !== "cancel") orb.setLevel(0);
  }
  function setOrb(state, view) {
    orbState = state;
    orbShow(view || state);
    renderTalk();
  }
  // the label under the orb, as the app's: hold hint / RECORDING m:ss / Release to cancel / SENDING... / state text
  function renderLabel() {
    let s;
    if (ptt.phase === "cancel") s = t("release");
    else if (ptt.active) s = t("recording").replace("%s", PTT.clock(Date.now() - pttStart));
    else if (sending) s = t("sending");
    else if (failing && orbState === "idle") s = t("offlinehold");
    else if (orbState === "idle" && $("say").textContent) s = ""; // his line stands there; the button says how to talk
    else s = t("st_" + orbState);
    $("orb-state").textContent = s;
  }
  function ringing() { return !$("timer-done").hidden; }
  function refreshOrb() {
    if (ptt.active) return setOrb("listening", ptt.phase === "cancel" ? "cancel" : "listening");
    if (audioEl && !audioEl.paused) return setOrb("speaking");
    if (failing) return setOrb(busy ? "thinking" : "idle", "offline");
    if (busy) return setOrb("thinking");
    if (ringing()) { orbShow("alert"); return renderTalk(); }
    setOrb("idle");
  }

  // ---------- voice (hold the orb or the button: down records, up sends, slide > 120 px away cancels; 30 s cap)
  let rec = null; // {mr, stream, chunks, ctx, timer, tick, started, cancel}
  function pickMime() {
    const list = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4", "audio/webm"];
    if (!window.MediaRecorder) return "";
    return list.find((m) => MediaRecorder.isTypeSupported(m)) || "";
  }
  function renderTalk() {
    const b = $("talk");
    if (ptt.active) {
      $("talk-txt").textContent = PTT.clock(Date.now() - pttStart);
      b.className = "talk rec";
    } else {
      $("talk-txt").textContent = t("talk");
      b.className = "talk";
    }
    b.disabled = busy && !ptt.active && orbState !== "speaking";
    renderLabel();
  }
  // a start that cannot go on (no mic, blocked, ...): the finger may still be down, nothing is recorded
  function startAborted(g, msg) {
    if (gesture !== g) return;
    gesture = null;
    ptt.startFailed();
    if (msg) say(msg, true);
    refreshOrb();
  }
  async function startRecording(g) {
    if (rec || !token) return startAborted(g, "");
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.MediaRecorder) {
      return startAborted(g, t("nomic"));
    }
    stopAudio();
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (e) {
      return startAborted(g, t("micblocked"));
    }
    if (gesture !== g) { stream.getTracks().forEach((x) => x.stop()); return; } // released/aborted while the mic opened
    const mime = pickMime();
    let mr;
    try {
      mr = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
    } catch (e) {
      stream.getTracks().forEach((x) => x.stop());
      return startAborted(g, t("nomic"));
    }
    const r = { mr: mr, stream: stream, chunks: [], started: Date.now(), cancel: false, ctx: null, raf: 0, timer: 0, tick: 0, metered: false, voiced: 0 };
    rec = r;
    say("");
    setHeard("none");
    mr.ondataavailable = (ev) => { if (ev.data && ev.data.size) r.chunks.push(ev.data); };
    mr.onstop = () => finishRecording(r, mime || mr.mimeType || "audio/webm");
    mr.start();
    meterStart(r);
    r.timer = setTimeout(() => { say(t("toolong")); gestureUp(); }, MAX_REC_MS); // the cap sends, like a release
    r.tick = setInterval(renderTalk, 250);
    refreshOrb();
  }
  function meterStart(r) {
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      r.ctx = new AC();
      const an = r.ctx.createAnalyser();
      an.fftSize = 512;
      r.ctx.createMediaStreamSource(r.stream).connect(an);
      const buf = new Uint8Array(an.fftSize);
      const loop = () => {
        if (rec !== r) return;
        an.getByteTimeDomainData(buf);
        let sum = 0;
        for (let i = 0; i < buf.length; i++) { const v = (buf[i] - 128) / 128; sum += v * v; }
        const lvl = Math.min(1, Math.sqrt(sum / buf.length) * 4);
        if (orb) orb.setLevel(lvl);
        r.metered = true;
        if (lvl > VOICE_LEVEL) r.voiced++;
        WAKEHOOK.onLevel(lvl);
        r.raf = requestAnimationFrame(loop);
      };
      loop();
    } catch (e) { /* no meter: the listening colour still shows the state */ }
  }
  function stopRecording(cancel) {
    const r = rec;
    if (!r) return;
    r.cancel = !!cancel;
    clearTimeout(r.timer);
    clearInterval(r.tick);
    cancelAnimationFrame(r.raf);
    try { if (r.mr.state !== "inactive") r.mr.stop(); else finishRecording(r, ""); } catch (e) { finishRecording(r, ""); }
  }
  async function finishRecording(r, mime) {
    if (rec !== r) return;
    rec = null;
    r.stream.getTracks().forEach((x) => x.stop());
    if (r.ctx) { try { r.ctx.close(); } catch (e) { /* ignore */ } }
    if (r.cancel || !r.chunks.length) { busy = false; sending = false; refreshOrb(); return; }
    if (r.metered && r.voiced < MIN_VOICED_FRAMES) { // only silence: answer at once, nothing to upload or transcribe
      busy = false; sending = false;
      setHeard("silent");
      refreshOrb();
      return;
    }
    const base = (mime.split(";")[0] || "audio/webm");
    const ext = base.indexOf("mp4") >= 0 ? "m4a" : base.indexOf("ogg") >= 0 ? "ogg" : "webm";
    const blob = new Blob(r.chunks, { type: base });
    busy = true;
    sending = true;
    setHeard("transcribing");
    refreshOrb();
    // The server drops a voice message whose transcript is empty or failed (no message, no event): never wait forever.
    const guardId = ++transcribeGuard;
    setTimeout(() => {
      if (guardId !== transcribeGuard || heard.mode !== "transcribing") return;
      setHeard("fail");
      busy = false; sending = false;
      refreshOrb();
    }, TRANSCRIBE_GUARD_MS);
    const fd = new FormData();
    fd.append("file", blob, "voice." + ext);
    fd.append("lang", lang);
    fd.append("client_msg_id", "kv" + Date.now());
    try {
      audioWindow = Date.now() + 120000;
      const resp = await api("/upload?lang=" + lang, { method: "POST", body: fd });
      if (!resp.ok) throw new Error("upload " + resp.status);
      const m = (await resp.json()).message;
      if (m) render(m);
    } catch (e) {
      busy = false; sending = false;
      if (token) { say(t("uploadfail"), true); banner(""); setHeard("sendfail"); }
      refreshOrb();
    }
  }

  // ---------- chat / events
  let answer = null; // id of the answer on screen: a streamed one grows by edits of the same message
  function render(m) {
    if (!m || m.id == null) return;
    const had = seen.get(m.id);
    seen.set(m.id, true);
    const echo = echoText(m);
    if (m.role === "user") {
      if (!had) { say(""); answer = null; }
      // a voice note arrives with empty text: its transcript follows as a 🎙️ echo message, so empty is not a failure
      if (!had && hasWords(m.text)) setHeard("text", m.text); // only a NEW message: a redraw must not restart the fade
    } else if (echo !== null) { // the transcript of a voice message: "I heard", not Jarvis's answer
      if (hasWords(echo)) { if (!had) setHeard("text", echo); }
      else if (!had) { setHeard("fail"); busy = false; sending = false; }
    } else if (!had || m.text) {
      if (!had) {
        if (heard.mode === "transcribing") setHeard("fail"); // the server said why it could not transcribe
        busy = false; sending = false;
        if (m.text) say(m.text);
        answer = m.id;
        wake();
        TILES.replyArrived(); // a command may have changed lights, plugs, the list: refresh tiles and panel now
      } else if (m.id === answer) say(m.text);
    }
    if (m.role !== "user" && m.audio && m.audio.url) playReply(m.audio.url);
    if (!had) refreshOrb();
  }
  async function loadHistory() { // page load: restore the last reply; nothing is replayed or spoken (no old "I heard")
    const r = await api("/messages?limit=10");
    if (!r.ok) return;
    const msgs = (await r.json()).messages || [];
    msgs.forEach((m) => seen.set(m.id, true));
    const lastBot = msgs.filter((m) => m.role !== "user" && echoText(m) === null).pop();
    if (lastBot) say(lastBot.text || "");
  }
  // connection state shared by the events stream and the status poll
  let downSince = 0;
  let downTimer = null;
  let reloadWanted = false;
  function markDown() {
    if (!downSince) {
      downSince = Date.now();
      downTimer = setTimeout(() => { if (downSince && token) banner(t("reconnecting")); }, BANNER_AFTER_MS);
    }
  }
  function markUp() {
    if (!downSince) return;
    const away = Date.now() - downSince;
    downSince = 0;
    clearTimeout(downTimer);
    banner("");
    if (away > LONG_DOWN_MS) reloadWanted = true; // code may have changed meanwhile; reloaded once idle
    recover();
  }
  function recover() { // after a reconnect: refresh what is on screen
    try {
      if (panel && panel !== "timer") openPanel(panel);
      loadGlance();
      loadTodos();
      checkUpdate();
    } catch (e) { /* the timers must keep running */ }
  }
  async function stream(run) {
    let delay = BACKOFF_MIN_MS;
    while (run === streamRun && token) {
      let watch = null;
      try {
        const ctl = new AbortController();
        let lastBytes = Date.now();
        watch = setInterval(() => { if (Date.now() - lastBytes > STALL_MS) ctl.abort(); }, 5000);
        const r = await api("/events?last_event_id=" + lastEvent, { signal: ctl.signal });
        if (!r.ok || !r.body) throw new Error("events " + r.status);
        markUp();
        delay = BACKOFF_MIN_MS;
        const rd = r.body.getReader();
        const dec = new TextDecoder();
        let buf = "";
        while (run === streamRun) {
          const { value, done } = await rd.read();
          if (done) break;
          lastBytes = Date.now();
          buf += dec.decode(value, { stream: true });
          let i;
          while ((i = buf.indexOf("\n\n")) >= 0) {
            handle(buf.slice(0, i));
            buf = buf.slice(i + 2);
          }
        }
        if (run === streamRun) markDown(); // the server closed the stream
      } catch (e) {
        if (run === streamRun && token && !(e && e.message === "unauthorized")) markDown();
      }
      clearInterval(watch);
      if (run !== streamRun || !token) break;
      await new Promise((res) => setTimeout(res, delay * (0.5 + Math.random() * 0.5)));
      delay = Math.min(delay * 2, BACKOFF_MAX_MS);
    }
  }
  function handle(block) {
    let id = null, type = "", data = "";
    block.split("\n").forEach((l) => {
      if (l.startsWith("id:")) id = parseInt(l.slice(3), 10);
      else if (l.startsWith("event:")) type = l.slice(6).trim();
      else if (l.startsWith("data:")) data += l.slice(5).trim();
    });
    if (id !== null && !isNaN(id)) lastEvent = id;
    if (type === "kiosk.wake") { WAKEHOOK.trigger(); return; }
    if (type === "ring.show") { // somebody asked by voice for a phone: whose, or how the call stands
      try { PHONES.open(JSON.parse(data || "{}").who); } catch (e) { /* ignore a broken frame */ }
      return;
    }
    if (type === "ring.changed") { PHONES.refresh(); return; }
    if (type === "todos.changed") { // somebody's to-dos on the household's display
      if (panel === "today") pToday($("drawer-body")); else loadTodos();
      return;
    }
    if (type === "message.created" || type === "message.edited") {
      try { render(JSON.parse(data)); } catch (e) { /* ignore a broken frame */ }
    }
  }
  async function sendText(text) {
    busy = true;
    audioWindow = Date.now() + 120000;
    setHeard("text", text);
    say("");
    answer = null; // a late edit of the answer before must not come back
    refreshOrb();
    try {
      const r = await post("/chat?lang=" + lang, { text: text, lang: lang, client_msg_id: "k" + Date.now() });
      if (!r.ok) throw new Error("chat " + r.status);
    } catch (e) {
      busy = false; sending = false;
      if (token) banner(t("unreach"));
      refreshOrb();
    }
  }

  // ---------- audio playback of the spoken reply
  let audioEl = null;
  function applySpeaker() {
    const b = $("speaker");
    b.setAttribute("aria-pressed", speakerOn ? "true" : "false");
    $("speaker-txt").textContent = speakerOn ? t("sound_on") : t("sound_off");
  }
  function stopAudio() {
    pendingAudio = null;
    $("sound-prompt").hidden = true;
    if (audioEl) { try { audioEl.pause(); } catch (e) { /* ignore */ } audioEl = null; }
  }
  async function playReply(url) {
    if (!speakerOn || Date.now() > audioWindow || typeof url !== "string" || url.indexOf("/api/v1/files/") !== 0) return;
    audioWindow = 0; // one reply, one playback
    stopAudio();
    const a = new Audio(url);
    audioEl = a;
    const end = () => { if (audioEl === a) { audioEl = null; refreshOrb(); } };
    a.addEventListener("ended", end);
    a.addEventListener("error", end);
    a.addEventListener("pause", end);
    try {
      await a.play();
      refreshOrb();
    } catch (e) {
      audioEl = null;
      if (e && e.name === "NotAllowedError") { pendingAudio = url; $("sound-prompt").hidden = false; }
      refreshOrb();
    }
  }
  $("sound-prompt").addEventListener("click", () => {
    const u = pendingAudio;
    $("sound-prompt").hidden = true;
    pendingAudio = null;
    if (u) { audioWindow = Date.now() + 5000; playReply(u); }
  });
  $("speaker").addEventListener("click", () => {
    speakerOn = !speakerOn;
    store.set(SPEAK_KEY, speakerOn ? "1" : "0");
    if (!speakerOn) { stopAudio(); refreshOrb(); }
    applySpeaker();
  });

  // ---------- panels: a tile grows into its panel in place ("grow from tile"); the stage stays usable
  let drawerAnim = 0;
  function calm() { return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches); }
  function aimDrawer(name) { // scale/origin that map the panel (the whole tile area) onto the tile it grows from
    const tile = document.querySelector('.tile[data-panel="' + name + '"]');
    const side = $("side");
    if (!tile || tile.hidden || !side.clientWidth) return;
    const gx = Math.min(0.95, tile.offsetWidth / side.clientWidth);
    const gy = Math.min(0.95, tile.offsetHeight / side.clientHeight);
    const d = $("drawer");
    d.style.setProperty("--gx", gx.toFixed(3));
    d.style.setProperty("--gy", gy.toFixed(3));
    d.style.setProperty("--ox", Math.round(tile.offsetLeft / (1 - gx)) + "px");
    d.style.setProperty("--oy", Math.round(tile.offsetTop / (1 - gy)) + "px");
  }
  function closePanel(animated) {
    const d = $("drawer");
    if (KB.isOpen() && d.contains(KB.active())) KB.hide();
    const was = panel;
    panel = null;
    roomView = "";
    ROOM.close();
    GLIDE.close();
    clearInterval(timerView);
    clearTimeout(drawerAnim);
    d.classList.remove("grow");
    TILES.panelClosed();
    if (animated === true && was && !d.hidden && !calm()) {
      aimDrawer(was);
      d.classList.add("shrink");
      drawerAnim = setTimeout(() => { d.classList.remove("shrink"); if (!panel) d.hidden = true; }, 300);
    } else {
      d.classList.remove("shrink");
      d.hidden = true;
    }
    renderTiles();
  }
  function openPanel(name) {
    clearInterval(timerView);
    const d = $("drawer");
    d.dataset.panel = name;
    const opening = d.hidden || d.classList.contains("shrink") || panel !== name;
    TILES.endEdit();
    panel = name;
    if (name !== "lights" || opening) GLIDE.close();
    if (name !== "lights") roomView = "";
    else if (opening) roomView = (ROOM.list()[0] || { id: "" }).id; // the room first, the lists one tap away
    clearTimeout(drawerAnim);
    d.classList.remove("shrink");
    d.hidden = false;
    if (opening && !calm()) {
      aimDrawer(name);
      d.classList.remove("grow");
      void d.offsetWidth; // restart the animation
      d.classList.add("grow");
      drawerAnim = setTimeout(() => d.classList.remove("grow"), PANEL_GROW_MS);
    }
    drawViews();
    const body = $("drawer-body");
    body.textContent = "";
    if (!roomView) body.appendChild(el("p", "muted", t("loading")));
    const fn = { shopping: pShopping, lights: pLights, plugs: pPlugs, timer: pTimer, today: pToday, weather: pWeather }[name];
    fn(body).catch((e) => { if (panel === name && token) { body.textContent = ""; body.appendChild(el("p", "err", t("unavailable"))); } });
  }
  // the room picture (room.js): the lights panel opens with it when there is one; the header switches between the room(s),
  // the list of lights and the list of plugs
  let roomView = ""; // id of the room shown in the lights panel, "" = the list
  function drawViews() {
    const rooms = ROOM.list();
    const on = rooms.length > 0 && (panel === "lights" || panel === "plugs");
    const box = $("drawer-views");
    $("drawer-title").textContent = t(panel);
    $("drawer-title").classList.toggle("sr", on);
    const glides = GLIDE.isOpen();
    if (glides) { // the choices of "Colour glide": the button beside the title goes back
      $("drawer-title").textContent = GLIDE.title();
      $("drawer-title").classList.remove("sr");
    }
    box.hidden = !on || glides;
    box.textContent = "";
    $("drawer-body").classList.toggle("room", !!roomView && !glides);
    paintAll();
    if (box.hidden) return;
    rooms.map((r) => [r.name, "lights", r.id]).concat([[t("room_lights"), "lights", ""], [t("room_plugs"), "plugs", ""]]).forEach(([label, name, id]) => {
      const here = panel === name && roomView === id;
      const b = button(label, "seg" + (here ? " on" : ""), () => { if (panel !== name || roomView !== id) showView(name, id); });
      b.setAttribute("aria-pressed", String(here));
      box.appendChild(id ? b : shortFor(b, name)); // the room's name needs the width of a small screen
    });
  }
  function showView(name, id) {
    clearInterval(timerView);
    panel = name;
    $("drawer").dataset.panel = name;
    roomView = id;
    renderTiles();
    drawViews();
    const body = fill($("drawer-body"));
    if (!id) body.appendChild(el("p", "muted", t("loading")));
    (name === "plugs" ? pPlugs : pLights)(body).catch(() => { if (panel === name && token) unavailable(body); });
  }
  function paintAll() { // "All off" beside the picture, and its "Colour glide"
    const b = $("drawer-all");
    if (GLIDE.isOpen()) { b.hidden = false; b.textContent = t("glide_back"); return; }
    glideOnPicture();
    b.hidden = !roomView || ROOM.waiting(); // no button before the devices answered
    if (roomView) b.textContent = t(ROOM.anyOn(roomView) ? "room_alloff" : "room_allon");
  }
  // ----- "Colour glide" (glide.js): the button on the picture and in the rows; its choices take the panel's body
  const GLIDE = window.JarvisGlide.create({
    t, el, button, lang: () => lang, home: () => tileCache.home,
    post: async (payload) => {
      const r = await post("/home", payload);
      if (!r.ok) throw new Error("glide " + r.status);
      const j = await r.json();
      if (j.home) { lastHome = j.home; tileCache.home = j.home; }
    },
    refresh: async () => { keep("home", await feed("/home?refresh=1", (j) => j)); renderTiles(); },
    opened: () => { clearInterval(timerView); drawViews(); GLIDE.show(fill($("drawer-body"))); },
    changed: () => renderTiles(),
    fail: () => { if (token) banner(t("unavailable")); setTimeout(() => banner(""), 5000); },
  });
  let glidePill = "";
  function glideOnPicture() {
    const body = $("drawer-body");
    const old = body.querySelector(".gl-pic");
    const lamps = panel === "lights" && roomView && body.querySelector(".roompic") ? ROOM.lights(roomView) : [];
    const targets = window.JarvisGlide.roomTargets(tileCache.home, lamps);
    const key = targets.length ? JSON.stringify([lang, roomView, targets, window.JarvisGlide.running(tileCache.home, targets)]) : "";
    if (old && key === glidePill) return; // the same button stays under the finger
    if (old) old.remove();
    glidePill = key;
    if (!key) return;
    const b = GLIDE.pill(ROOM.list().find((r) => r.id === roomView).name, targets);
    b.classList.add("gl-pic");
    body.appendChild(b);
  }
  function glideBack() {
    GLIDE.close();
    drawViews();
    const body = fill($("drawer-body"));
    if (!roomView) body.appendChild(el("p", "muted", t("loading")));
    pLights(body).catch(() => { if (panel === "lights" && token) unavailable(body); });
  }
  async function pRoom(body) {
    ROOM.open();
    ROOM.show(body, roomView);
    paintAll();
    const tick = async () => { if (panel === "lights" && roomView && !GLIDE.isOpen()) await roomFeeds(); };
    clearInterval(timerView);
    timerView = setInterval(tick, 10000); // a lamp switched elsewhere shows here soon
    await tick();
  }
  async function roomFeeds() {
    const [home, plugs] = await Promise.all([feed("/home?refresh=1", (j) => j), feed("/plugs", (j) => j.plugs || [])]);
    keep("home", home);
    keep("plugs", plugs);
    ROOM.feed(home, plugs);
    paintAll();
    renderTiles();
  }
  const ROOM = window.JarvisRoom.create({
    api, t, sun: () => (IDLE.dark ? { is_day: false } : glance && glance.sun),
    plugSet: (name, on, confirm) => plugPost({ name }, on, confirm),
    lightSet: async (payload) => { const r = await post("/home", payload); if (!r.ok) throw new Error("light " + r.status); },
    fail: () => { if (token) banner(t("unavailable")); setTimeout(() => banner(""), 5000); },
    painted: () => paintAll(),
    refresh: () => { paintAll(); setTimeout(roomFeeds, 700); setTimeout(roomFeeds, 3000); },
  });
  $("drawer-all").addEventListener("click", () => { if (GLIDE.isOpen()) glideBack(); else if (roomView) ROOM.all(roomView); });
  function shortFor(b, icon) { // on a small screen (style.css, .short) this icon stands for the button's word
    const svg = $("drawer-close").firstElementChild.cloneNode(true);
    svg.classList.add("sm");
    svg.firstElementChild.setAttribute("href", "#i-" + icon);
    b.setAttribute("aria-label", b.textContent);
    b.classList.add("short");
    b.appendChild(svg);
    return b;
  }
  function fill(body) { body.textContent = ""; return body; }
  function unavailable(body) { fill(body).appendChild(el("p", "muted", t("unavailable"))); }

  // shopping
  async function pShopping(body) {
    const r = await api("/kitchen/shopping");
    if (!r.ok) return unavailable(body);
    drawShopping(body, (await r.json()).items || []);
  }
  function drawShopping(body, items) {
    tileCache.shop = items;
    renderTiles();
    fill(body);
    const form = el("form");
    const inp = el("input");
    inp.placeholder = t("item");
    inp.dataset.kb = "add";
    inp.setAttribute("aria-label", t("item"));
    const add = el("button", "", t("add"));
    add.type = "submit";
    form.append(inp, add);
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const name = inp.value.trim();
      if (name) shopAct(body, { action: "add", items: [{ name: name }] });
    });
    body.appendChild(form);
    if (!items.length) body.appendChild(el("p", "muted", t("empty")));
    items.forEach((it) => {
      const row = el("div", "row" + (it.checked ? " done" : ""));
      const label = el("span", "grow", (it.qty && it.unit !== "pcs" ? it.qty + " " + (it.unit || "") + " " : "") + (it.text || it.name || ""));
      row.append(label);
      if (!it.checked) row.append(button(t("done"), "", () => { row.classList.add("done"); shopAct(body, { action: "check", id: it.id }, 450); }));
      row.append(shortFor(button(t("remove"), "", () => shopAct(body, { action: "remove", id: it.id })), "close"));
      body.appendChild(row);
    });
    if (items.some((i) => i.checked)) body.appendChild(button(t("clearDone"), "", () => shopAct(body, { action: "clear" })));
  }
  async function shopAct(body, payload, settleMs) {
    const t0 = Date.now();
    try {
      const r = await post("/kitchen/shopping", payload);
      if (!r.ok) return banner(t("unavailable"));
      banner("");
      const items = (await r.json()).items || [];
      const wait = (settleMs || 0) - (Date.now() - t0); // let the strike finish before the list is redrawn
      if (wait > 0) await new Promise((res) => setTimeout(res, wait));
      if (panel === "shopping") drawShopping(body, items); else { tileCache.shop = items; renderTiles(); }
    } catch (e) { if (token) banner(t("unreach")); }
  }

  // lights
  let plugLights = []; // plugs flagged light:true (GET /plugs); empty hides the block
  let lastHome = {};
  async function loadPlugLights() {
    try {
      const r = await api("/plugs", { quiet: true }); // a refusal here must not unpair the kiosk
      const all = r.ok ? ((await r.json()).plugs || []) : null;
      tileCache.plugs = all;
      plugLights = all ? all.filter((p) => p && p.light === true) : [];
    } catch (e) { if (e && e.message === "unauthorized") throw e; plugLights = []; }
  }
  async function pLights(body) {
    if (GLIDE.isOpen()) return GLIDE.show(body);
    if (roomView) return pRoom(body);
    const r = await api("/home");
    await loadPlugLights();
    if (!r.ok && !plugLights.length) return unavailable(body);
    lastHome = r.ok ? await r.json() : {};
    tileCache.home = r.ok ? lastHome : null;
    drawLights(body, lastHome);
    timerView = setInterval(async () => { // reconcile with the bridge and the plugs while the panel is open
      try {
        const q = await api("/home");
        await loadPlugLights();
        const h = q.ok ? await q.json() : {};
        tileCache.home = q.ok ? h : null;
        if (panel === "lights" && !roomView && !GLIDE.isOpen()) drawLights(body, h);
      } catch (e) { /* keep what is shown */ }
    }, 30000);
  }
  async function plugPost(p, on, confirm) { // quiet: a refused plug call must not unpair the kiosk
    const r = await api("/plugs/" + encodeURIComponent(p.name), {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(confirm ? { on: on, confirm: true } : { on: on }), quiet: true,
    });
    if (!r.ok) throw new Error("plug " + r.status);
  }
  async function plugLightsAll(body, on) { // "All lights" Off / any level / On also switch the plug lights (they only know on or off)
    const todo = plugLights.filter((p) => p.reachable !== false && (on || !p.critical) && !!p.on !== on);
    todo.forEach((p) => { p.on = on; });
    try { await Promise.all(todo.map((p) => plugPost(p, on))); } catch (e) { /* the next refresh shows the truth */ }
    if (panel === "lights") { await loadPlugLights(); drawLights(body, lastHome); }
  }
  // light toggle = "fill sweep": one highlight per bar slides to the chosen button; the bulb brightens with the level
  function sweepBar() {
    const bar = el("div", "lp sweep");
    bar.appendChild(el("i", "hl"));
    return bar;
  }
  function sweepTo(bar, b) {
    const hl = bar.firstChild;
    const go = () => {
      if (!b) { hl.style.opacity = "0"; return; }
      hl.classList.toggle("off", b.dataset.p === "0"); // amber is for "on" only
      hl.style.width = b.offsetWidth + "px";
      hl.style.transform = "translateX(" + b.offsetLeft + "px)";
      hl.style.opacity = "1";
    };
    if (bar.dataset.placed) return go();
    requestAnimationFrame(() => { // first placement (row just drawn): no slide
      bar.classList.add("still");
      go();
      void hl.offsetWidth;
      bar.classList.remove("still");
      bar.dataset.placed = "1";
    });
  }
  function bulbAt(bulb, on, pct) {
    bulb.style.opacity = String(!on ? 0.2 : 0.4 + 0.6 * (pct == null ? 1 : Math.max(0, Math.min(100, pct)) / 100));
  }
  function plugLightRow(body, p) {
    const row = el("div", "row light");
    const bulb = el("span", "bulb");
    row.append(bulb, el("span", "grow", p.name));
    const bar = sweepBar();
    const btns = [];
    const mark = () => {
      row.className = "row light" + (p.on ? " on" : "");
      btns.forEach((b) => b.classList.toggle("on", (b.dataset.p === "1") === !!p.on));
      bulbAt(bulb, !!p.on, null);
      sweepTo(bar, btns.find((b) => b.classList.contains("on")));
    };
    [false, true].forEach((on) => {
      const label = on ? t("on") : t("off");
      const b = button(label, "", async () => {
        if (!on && p.critical && !b.dataset.sure) { b.dataset.sure = "1"; b.textContent = t("confirmOff"); return; }
        const prev = p.on;
        p.on = on;
        mark();
        try { await plugPost(p, on, !on && !!p.critical); } catch (e) { p.on = prev; mark(); if (token) banner(t("unavailable")); }
      });
      b.dataset.p = on ? "1" : "0";
      b.disabled = p.reachable === false;
      b.setAttribute("aria-label", p.name + " " + label);
      btns.push(b);
      bar.appendChild(b);
    });
    row.appendChild(bar);
    mark();
    return row;
  }
  function nearestPreset(g) {
    if (!g.on) return 0;
    if (g.brightness == null) return null;
    const lit = LIGHT_PRESETS.filter((p) => p > 0);
    return lit.reduce((best, p) => (Math.abs(p - g.brightness) < Math.abs(best - g.brightness) ? p : best), lit[0]);
  }
  function markPresets(row, btns, g) {
    const now = nearestPreset(g);
    row.className = "row light" + (g.on ? " on" : "");
    btns.forEach((b) => b.classList.toggle("on", Number(b.dataset.p) === now));
    if (row.bulb) bulbAt(row.bulb, !!g.on, g.brightness);
    if (row.bar) sweepTo(row.bar, btns.find((b) => b.classList.contains("on")));
  }
  function drawLights(body, home) {
    renderTiles();
    if (panel !== "lights" || roomView || GLIDE.isOpen()) return; // another view was chosen meanwhile
    fill(body);
    const groups = (home.groups || []).filter((g) => g.grouped_light);
    const rooms = groups.slice();
    if (home.all && home.all.grouped_light) rooms.unshift({ name: t("allLights"), grouped_light: home.all.grouped_light, on: home.all.on, brightness: null, all: true });
    if (!rooms.length && !plugLights.length) body.appendChild(el("p", "muted", t("empty")));
    rooms.forEach((g) => {
      const row = el("div", "row light");
      row.bulb = el("span", "bulb");
      row.append(row.bulb, el("span", "grow", g.name));
      const glides = window.JarvisGlide.groupTargets(tileCache.home, g);
      if (glides.length) row.appendChild(GLIDE.pill(g.name, glides));
      const bar = sweepBar();
      row.bar = bar;
      const dimmable = g.all || g.brightness != null;
      const btns = [];
      const choices = dimmable ? LIGHT_PRESETS : [0, -1]; // not dimmable: Off / On only
      choices.forEach((p) => {
        const label = p === 0 ? t("off") : p < 0 ? t("on") : p + "%";
        const b = button(label, "", () => {
          g.on = p !== 0;
          if (p > 0 && dimmable) g.brightness = p;
          markPresets(row, btns, g);
          if (g.all && plugLights.length) plugLightsAll(body, p !== 0);
          const pl = { action: "light", type: "grouped_light", id: g.grouped_light };
          if (p < 0) pl.on = true; else pl.brightness = p;
          lightAct(body, pl);
        });
        b.dataset.p = String(p);
        b.setAttribute("aria-label", g.name + " " + label);
        btns.push(b);
        bar.appendChild(b);
      });
      row.appendChild(bar);
      markPresets(row, btns, g);
      body.appendChild(row);
    });
    plugLights.forEach((p) => body.appendChild(plugLightRow(body, p)));
    const scenes = [];
    groups.forEach((g) => (g.scenes || []).forEach((sc) => { if (sc.id) scenes.push({ id: sc.id, name: g.name + ": " + sc.name, active: !!sc.active }); }));
    scenes.sort((x, y) => Number(y.active) - Number(x.active));
    if (scenes.length) {
      body.appendChild(el("div", "lab head", t("scenes")));
      const wrap = el("div", "lp scenes");
      scenes.slice(0, MAX_SCENES).forEach((sc) => wrap.appendChild(button(sc.name, sc.active ? "on" : "", () => lightAct(body, { action: "scene", id: sc.id }))));
      body.appendChild(wrap);
    }
  }
  async function lightAct(body, payload) {
    const t0 = Date.now();
    try {
      const r = await post("/home", payload);
      if (!r.ok) return banner(t("unavailable"));
      banner("");
      const j = await r.json();
      const wait = 320 - (Date.now() - t0); // let the sweep land before the rows are redrawn
      if (wait > 0) await new Promise((res) => setTimeout(res, wait));
      if (panel !== "lights" || roomView || GLIDE.isOpen()) return;
      if (j.home) { lastHome = j.home; tileCache.home = j.home; drawLights(body, j.home); } else pLights(body);
    } catch (e) { if (token) banner(t("unreach")); }
  }

  // plugs
  async function pPlugs(body) {
    const r = await api("/plugs");
    if (!r.ok) return unavailable(body);
    drawPlugs(body, (await r.json()).plugs || []);
  }
  function drawPlugs(body, plugs) {
    tileCache.plugs = plugs;
    renderTiles();
    if (panel !== "plugs") return;
    fill(body);
    if (!plugs.length) body.appendChild(el("p", "muted", t("empty")));
    plugs.forEach((p) => {
      const row = el("div", "row" + (p.on ? " on" : ""));
      const label = el("span", "grow", p.name);
      if (!p.reachable) label.appendChild(el("span", "sub", t("unreachDev")));
      else if (p.power_w != null) label.appendChild(el("span", "sub", Math.round(p.power_w) + " W"));
      row.appendChild(label);
      const b = button(p.on ? t("on") : t("off"), p.on ? "on" : "", () => {
        if (p.on && p.critical && !b.dataset.sure) { b.dataset.sure = "1"; b.textContent = t("confirmOff"); b.className = "warn"; return; }
        plugAct(body, p, b.dataset.sure ? { on: false, confirm: true } : { on: !p.on });
      });
      b.disabled = !p.reachable;
      row.appendChild(b);
      body.appendChild(row);
    });
  }
  async function plugAct(body, p, payload) {
    try {
      const r = await post("/plugs/" + encodeURIComponent(p.name), payload);
      if (!r.ok) return banner(t("unavailable"));
      banner("");
      pPlugs(body);
    } catch (e) { if (token) banner(t("unreach")); }
  }

  // today (glance)
  let glance = null;
  async function loadGlance() {
    if (!token) return null;
    try {
      const r = await api("/kiosk/glance?lang=" + lang);
      if (r.ok) { glance = await r.json(); noteLines(); }
    } catch (e) { /* keep the last one */ }
    renderIdle();
    renderTiles();
    return glance;
  }
  function weatherLine(w) {
    if (!w) return "";
    return [w.sky ? t("sky_" + skyKind(w.sky)) : "", w.min != null && w.max != null ? Math.round(w.min) + "° – " + Math.round(w.max) + "°" : ""].filter(Boolean).join(", ");
  }
  // departures: the "Show departures" switch and the line filter (both kept in localStorage)
  function readSet(key) {
    try { const v = JSON.parse(store.get(key) || "[]"); return new Set(Array.isArray(v) ? v.filter((x) => typeof x === "string") : []); } catch (e) { return new Set(); }
  }
  function writeSet(key, set) { store.set(key, JSON.stringify(Array.from(set))); }
  function idleExtras() { return store.get(IDLE_EXTRAS_KEY) === "1"; }
  function showDeps() { return store.get(DEPS_KEY) !== "0"; }
  function noteLines() { // every line ever seen at the stop becomes a toggle in Settings
    const items = (glance && glance.departures && glance.departures.items) || [];
    const seenLines = readSet(LINES_KEY);
    const before = seenLines.size;
    items.forEach((d) => { if (d && d.line) seenLines.add(String(d.line)); });
    if (seenLines.size !== before) writeSet(LINES_KEY, seenLines);
  }
  function visibleDeps() { // the departures the user wants to see, wherever departures appear
    if (!showDeps()) return [];
    const hidden = readSet(LINES_HIDDEN_KEY);
    return ((glance && glance.departures && glance.departures.items) || []).filter((d) => d && !hidden.has(String(d.line)));
  }
  // weather: the sky text from the server picks one of a few calm icons
  function skyKind(sky) {
    const s = String(sky || "").toLowerCase();
    if (/thunder|storm|gewitter/.test(s)) return "storm";
    if (/snow|sleet|schnee/.test(s)) return "snow";
    if (/rain|drizzle|shower|regen|niesel|schauer/.test(s)) return "rain";
    if (/fog|mist|nebel/.test(s)) return "fog";
    if (/mostly clear|clear|sunny|klar|heiter/.test(s) && !/partly/.test(s)) return "clear";
    if (/partly|mixed|teils|wechselhaft/.test(s)) return "partly";
    return "cloud";
  }
  function weatherNow() { // the sky for the idle scene: today's kind and this hour's rain chance
    const w = glance && glance.weather;
    const hour = String(new Date().getHours()).padStart(2, "0");
    const x = ((glance && glance.hourly) || []).find((p) => p && String(p.time).slice(0, 2) === hour);
    return { kind: w && w.sky ? skyKind(w.sky) : null, pct: x ? x.rain_pct : null };
  }
  function setSkyIcon(svg, w) {
    const night = !!(glance && glance.sun && glance.sun.is_day === false);
    svg.setAttribute("class", "wxi k-" + skyKind(w && w.sky) + (night ? " night" : ""));
  }
  // open todos (read-only feed; 403/404/empty = no block)
  // the server already filters for the wall (household-safe, due today / overdue, short titles): max 7 rows
  let todos = [];
  // the household's own Jarvis sends everybody's: `people` with a badge each, `who` on every item (todos/wall.py)
  const NO_TODOS = { today: 0, slipped: 0, slipped_items: [], slipped_who: [], people: [], old: [] };
  let todoInfo = NO_TODOS;
  async function loadTodos() {
    if (!token) return;
    try {
      const r = await api("/todos", { quiet: true });
      if (r.ok) {
        const body = await r.json();
        todos = pickTodos(body.items || [], 7);
        todoInfo = {};
        Object.keys(NO_TODOS).forEach((k) => { todoInfo[k] = body[k] || NO_TODOS[k]; });
      } else {
        todos = [];
        todoInfo = NO_TODOS;
      }
    } catch (e) { /* keep the last list */ }
    renderIdle();
    renderTiles();
  }
  function pickTodos(items, max) {
    const rank = (x) => (x.overdue ? 0 : x.today ? 1 : 2);
    return items.filter((x) => x && !x.done && x.text).sort((x, y) => rank(x) - rank(y)).slice(0, max);
  }
  function whoBadge(who) { // whose to-do it is: letters in the person's colour; nothing when there is one person
    const p = todoInfo.people[who];
    if (!p) return null;
    const b = el("i", "who" + (p.since ? " old" : ""), p.badge);
    b.style.setProperty("--who", p.color);
    b.style.setProperty("--whot", p.ink);
    b.setAttribute("role", "img");
    b.setAttribute("aria-label", p.name);
    return b;
  }
  function todoRow(text, late, who) {
    const row = el("div", "row todo" + (late ? " late" : ""));
    const mark = whoBadge(who);
    if (!mark) { row.textContent = text; return row; }
    row.appendChild(mark);
    row.appendChild(el("span", "txt", text));
    return row;
  }
  function depText(d, long) {
    return d.time + "  " + d.line + (long ? "  " + d.direction : "") + (d.cancelled ? "  " + t("cancelled") : d.delay_min ? "  +" + d.delay_min : "");
  }
  function fillLines(box, lines, cls) {
    box.textContent = "";
    box.hidden = !lines.length;
    lines.forEach((x) => box.appendChild(el("div", cls || "ln", x)));
  }
  function todoLine(x) {
    return (x.overdue ? "! " : "") + x.text;
  }
  function dateText(long) {
    return new Date().toLocaleDateString(lang === "de" ? "de-DE" : "en-GB", long ? { weekday: "long", day: "numeric", month: "long" } : { weekday: "short", day: "numeric", month: "short" });
  }
  async function pToday(body) {
    await loadTodos();
    if (panel !== "today") return;
    fill(body);
    body.appendChild(el("div", "lab head", t("todosTitle") + (todoInfo.today ? "  " + todoInfo.today : "")));
    if (!todos.length) body.appendChild(el("p", "muted", t("tile_notodo")));
    if (todos.length) {
      todos.slice(0, 7).forEach((x) => body.appendChild(todoRow(x.text, x.overdue, x.who)));
    }
    const rest = window.JarvisTiles.todoRest(todoInfo.today, Math.min(todos.length, 7));
    if (rest) body.appendChild(el("p", "muted", t("tile_more").replace("%s", rest)));
    todoInfo.old.forEach((p) => body.appendChild(el("p", "muted", t("todosOld").replace("%s", p.name).replace("%s", p.since))));
    if (todoInfo.slipped) { // collapsed until tapped; the texts stay on the phone otherwise
      const list = el("div", "slipped-list");
      list.hidden = true;
      todoInfo.slipped_items.forEach((x, i) => list.appendChild(todoRow(x, true, todoInfo.slipped_who[i])));
      const head = el("div", "lab head slipped-head", t("slipped").replace("%s", todoInfo.slipped) + " \u25B8");
      head.onclick = () => { list.hidden = !list.hidden; };
      body.appendChild(head);
      body.appendChild(list);
    }
  }
  // weather panel: the big version of the tile with every field of the glance, plus the next hours when there are any
  function wxField(label, value) {
    const f = el("div", "wxf");
    f.appendChild(el("span", "wxl", label));
    f.appendChild(el("span", "wxv", value));
    return f;
  }
  async function pWeather(body) {
    const g = await loadGlance();
    if (panel !== "weather") return;
    fill(body);
    const w = g && g.weather;
    if (!w) return body.appendChild(el("p", "muted", t("wx_none")));
    // index 0 = today (the glance's own fields and next hours); later days come from weather.days (tiles.js pager)
    const days = window.JarvisTiles.usableDays(w.days);
    TILES.weatherPager(body, days, (i, box) => (i ? wxDay(box, days[i], window.JarvisTiles.sampleHours(days[i].hourly), false)
      : wxDay(box, w, (g.hourly || []).slice(0, 8), true)));
  }
  function wxDay(body, w, hours, today) {
    const top = el("div", "wxbig");
    const icon = $("tile-weather-icon").cloneNode(true);
    icon.removeAttribute("id");
    setSkyIcon(icon, w);
    if (!today) icon.classList.remove("night"); // a forecast day shows its day sky
    top.appendChild(icon);
    const temp = el("div", "wxtemp");
    temp.appendChild(el("span", "wxmax", w.max != null ? Math.round(w.max) + "\u00B0" : "-"));
    temp.appendChild(el("span", "wxmin", w.min != null ? Math.round(w.min) + "\u00B0" : ""));
    top.appendChild(temp);
    body.appendChild(top);
    const grid = el("div", "wxgrid");
    grid.appendChild(wxField(t("wx_max"), w.max != null ? Math.round(w.max) + " \u00B0C" : "-"));
    grid.appendChild(wxField(t("wx_min"), w.min != null ? Math.round(w.min) + " \u00B0C" : "-"));
    grid.appendChild(wxField(t("wx_rain"), w.rain_pct != null ? Math.round(w.rain_pct) + " %" : "-"));
    grid.appendChild(wxField(t("wx_sky"), t("sky_" + skyKind(w.sky))));
    body.appendChild(grid);
    if (hours.length) {
      body.appendChild(el("div", "lab head", today ? t("wx_hourly") : t("wx_hours_day")));
      const row = el("div", "wxhours");
      hours.forEach((h) => {
        const col = el("div", "wxh");
        col.appendChild(el("span", "wxl", String(h.time || "").split(":")[0]));
        col.appendChild(el("span", "wxv", h.temp != null ? Math.round(h.temp) + "\u00B0" : "-"));
        const bar = el("span", "bar v");
        const fillBar = document.createElement("i");
        fillBar.style.setProperty("--p", String(Math.max(0, Math.min(100, h.rain_pct || 0)) / 100));
        bar.appendChild(fillBar);
        col.appendChild(bar);
        col.appendChild(el("span", "wxl", h.rain_pct != null ? Math.round(h.rain_pct) + "%" : ""));
        row.appendChild(col);
      });
      body.appendChild(row);
    }
  }

  // ---------- glance tiles: the same feeds as the panels (cached both ways), refreshed every 30 s while home shows;
  // a feed that is refused or missing hides its tile quietly
  const tileCache = { shop: undefined, home: undefined, plugs: undefined }; // undefined = not loaded yet
  async function feed(path, pick) {
    try {
      const r = await api(path, { quiet: true }); // an optional feed: a refusal must not unpair the kiosk
      return r.ok ? pick(await r.json()) : null;
    } catch (e) { return undefined; } // offline: keep what is shown
  }
  function litNames() { // rooms and plug lights that are on, as last seen
    const groups = ((tileCache.home && tileCache.home.groups) || []).filter((g) => g.grouped_light && g.on);
    return groups.concat((tileCache.plugs || []).filter((p) => p && p.light === true && p.on)).map((x) => x.name);
  }
  let lateAt = 0;
  async function lateLights() { // the tiles rest behind the idle screen: late at night look every 10 minutes for lamps left on
    const hour = new Date().getHours();
    if (!token || document.hidden || (hour < 23 && hour >= 5) || Date.now() - lateAt < 600000) return;
    lateAt = Date.now();
    const [home, plugs] = await Promise.all([feed("/home", (j) => j), feed("/plugs", (j) => j.plugs || [])]);
    keep("home", home);
    keep("plugs", plugs);
  }
  function keep(key, v) { if (v !== undefined) tileCache[key] = v; }
  async function loadTiles() {
    if (!token || $("home").hidden || !$("idle").hidden || document.hidden) return;
    const [shop, home, plugs] = await Promise.all([
      feed("/kitchen/shopping", (j) => j.items || []),
      feed("/home", (j) => j),
      feed("/plugs", (j) => j.plugs || []),
    ]);
    keep("shop", shop);
    keep("home", home);
    keep("plugs", plugs);
    if (plugs) plugLights = plugs.filter((p) => p && p.light === true);
    renderTiles();
  }
  // tile text never breaks inside a word: a line that is too long loses whole words, a list that is too long loses
  // whole lines and counts them ("3 more")
  function fitWords(n) {
    if (!n.clientWidth || n.scrollWidth <= n.clientWidth) return;
    const words = n.textContent.split(" ");
    while (words.length > 1 && n.scrollWidth > n.clientWidth) {
      words.pop();
      n.textContent = words.join(" ").replace(/[\s,;:·-]+$/, "") + " …";
    }
  }
  function put(id, text) { const n = $(id); n.textContent = text || ""; fitWords(n); }
  function tileLine(box, text, cls, mark) {
    const ln = el("span", "ln" + (cls ? " " + cls : ""));
    if (mark) ln.appendChild(mark);
    const tx = el("span", "tx", text);
    ln.appendChild(tx);
    box.appendChild(ln);
    fitWords(tx);
  }
  const full = (box) => box.clientHeight && box.scrollHeight > box.clientHeight + 2;
  function todoLines(box) { // a fair share of the lines that fit; the number in the corner = lines + "more"
    const list = pickTodos(todos, 7);
    const draw = (count) => {
      box.textContent = "";
      const rows = window.JarvisTiles.fairPick(list, count);
      rows.forEach((x) => tileLine(box, x.text, x.overdue ? "late" : "", whoBadge(x.who) || el("i", "dot")));
      const rest = window.JarvisTiles.todoRest(todoInfo.today, rows.length);
      const words = [];
      if (rest) words.push(t("tile_more").replace("%s", rest));
      if (todoInfo.slipped) words.push(t("slipped").replace("%s", todoInfo.slipped)); // not part of the number
      while (words.length) { // no room for both on the line: the panel tells about the slipped ones
        const ln = el("span", "ln m");
        const tx = el("span", "tx", words.join(" · "));
        ln.appendChild(tx);
        box.appendChild(ln);
        if (words.length < 2 || !tx.clientWidth || tx.scrollWidth <= tx.clientWidth) break;
        ln.remove();
        words.pop();
      }
    };
    let count = list.length;
    draw(count);
    while (count > 1 && full(box)) draw(--count);
    if (!box.firstChild) tileLine(box, t("tile_notodo"), "m");
  }
  function tileLines(box, list) { // list: [text, class]
    const draw = (count) => {
      box.textContent = "";
      list.slice(0, count).forEach((x) => tileLine(box, x[0], x[1]));
      if (count < list.length) box.appendChild(el("span", "ln m", t("tile_more").replace("%s", list.length - count)));
    };
    let count = list.length;
    draw(count);
    while (count > 1 && full(box)) draw(--count);
  }
  function lateText(d) { return d.cancelled ? t("cancelled") : d.delay_min ? t("tile_late").replace("%s", d.delay_min) : ""; }
  function layTiles() { // the size follows the place: the first tile is wide, the next two half, the last three small
    const shown = [];
    document.querySelectorAll(".tile[data-panel]").forEach((n) => {
      n.classList.toggle("open", n.getAttribute("data-panel") === panel);
      n.classList.remove("s-wide", "s-half", "s-small");
      if (!n.hidden) shown.push(n);
    });
    const plan = window.JarvisTiles.tileSizes(shown.length);
    shown.forEach((n, i) => n.classList.add("s-" + plan.sizes[i]));
    $("tiles").style.gridTemplateRows = plan.heights.map((x) => "minmax(0, " + x + "fr)").join(" ");
  }
  function renderTiles() {
    const today = $("tile-today");
    if (!today) return;
    const w = glance && glance.weather;
    const shop = tileCache.shop;
    const home = tileCache.home;
    const plugs = tileCache.plugs;
    const pl = (plugs || []).filter((p) => p && p.light === true);
    $("tile-weather").hidden = !w;
    $("tile-shopping").hidden = shop === null;
    $("tile-lights").hidden = home === null && !pl.length;
    $("tile-plugs").hidden = plugs === null || (plugs !== undefined && !plugs.length);
    layTiles(); // before the texts: they are fitted to the size
    // Today: the next departure (when shown) beside the top to-dos
    const deps = visibleDeps();
    $("tile-today-next").hidden = !deps.length;
    today.classList.toggle("solo", !deps.length);
    if (deps.length) {
      const d = deps[0];
      put("tile-today-big", d.time);
      $("tile-today-late").textContent = lateText(d);
      put("tile-today-mid", d.line + (d.direction ? "  " + d.direction : ""));
      put("tile-today-then", deps[1] ? t("tile_then").replace("%s", deps[1].time + " " + deps[1].line) : "");
    }
    $("tile-today-count").textContent = String(todoInfo.today || "");
    $("tile-today-list").classList.toggle("several", todoInfo.people.length > 0);
    todoLines($("tile-today-list"));
    // Weather: today's high, the low, the sky and the rain chance; hidden without weather
    if (w) {
      setSkyIcon($("tile-weather-icon"), w);
      $("tile-weather-big").textContent = w.max != null ? Math.round(w.max) + "\u00B0" : "";
      $("tile-weather-min").textContent = w.min != null ? t("tile_low").replace("%s", Math.round(w.min) + "\u00B0") : "";
      put("tile-weather-mid", t("sky_" + skyKind(w.sky)));
      put("tile-weather-pct", w.rain_pct == null ? "" : t(w.rain_pct < 20 ? "tile_rainlow" : "tile_rain").replace("%s", Math.round(w.rain_pct)));
    }
    // Shopping: the open items that fit
    const open = (shop || []).filter((it) => !it.checked);
    $("tile-shopping-count").textContent = open.length ? String(open.length) : "";
    const sl = open.map((it) => [it.text || it.name || "", ""]);
    if (shop && !open.length) sl.push([t("tile_shopempty"), "m"]);
    tileLines($("tile-shopping-list"), sl);
    // Lights: rooms (and plug lights) that are on
    const rooms = ((home && home.groups) || []).filter((g) => g.grouped_light);
    const lit = rooms.filter((g) => g.on).map((g) => g.name).concat(pl.filter((p) => p.on).map((p) => p.name));
    $("tile-lights").classList.toggle("on", lit.length > 0);
    const lightsKnown = home !== undefined || pl.length > 0;
    put("tile-lights-big", !lightsKnown ? "" : lit.length ? t("tile_on").replace("%s", lit.length) : t("tile_alloff"));
    const glides = GLIDE.badge(); // the running "Colour glide": its name instead of the rooms, its colours at the top
    put("tile-lights-mid", !lightsKnown ? "" : glides ? glides.text : lit.length ? lit.join(", ") : t("tile_nolight"));
    const mark = $("tile-lights-glide");
    mark.textContent = "";
    mark.hidden = !glides;
    if (glides) mark.appendChild(glides.strip);
    // Plugs: the power they draw, and how many are on
    const on = (plugs || []).filter((p) => p.on);
    const watts = Math.round(on.reduce((sum, p) => sum + (p.power_w != null ? p.power_w : 0), 0));
    const count = plugs ? t("tile_plugs").replace("%s", on.length).replace("%s", plugs.length) : "";
    $("tile-plugs").classList.toggle("on", on.length > 0);
    put("tile-plugs-big", watts > 0 ? watts + " W" : count);
    put("tile-plugs-mid", watts > 0 ? count : on.map((p) => p.name).join(", "));
    renderTimerTile();
  }
  // tiles.js: rearranging, the weather day pager, guest Wi-Fi, and the instant refresh after a reply
  async function refreshNow() { // the tile feeds and the open panel, without a "Loading" flash
    await Promise.all([loadTiles(), loadTodos(), loadGlance()]);
    const fn = { shopping: pShopping, lights: pLights, plugs: pPlugs, today: pToday, weather: pWeather }[panel];
    if (!fn || (KB.isOpen() && $("drawer").contains(KB.active()))) return; // never under a finger typing in it
    clearInterval(timerView);
    await fn($("drawer-body"));
  }
  const TILES = window.JarvisTiles.create({ $, t, store, calm, api, lang: () => lang, panel: () => panel,
    onReorder: () => renderTiles(), refresh: refreshNow });
  function renderTimerTile() {
    const tile = $("tile-timer");
    const left = timerEnd ? Math.max(0, timerEnd - Date.now()) : 0;
    const total = Number(store.get(TIMER_TOTAL_KEY)) || Math.max(left, 60000);
    tile.classList.toggle("run", !!timerEnd);
    tile.classList.toggle("ringing", ringing());
    $("tile-timer-ring").style.setProperty("--p", timerEnd ? (left / total).toFixed(4) : ringing() ? "1" : "0");
    $("tile-timer-big").textContent = timerEnd ? fmt(left) : ringing() ? t("done") : t("tile_newtimer");
    $("tile-timer-mid").textContent = timerEnd ? t("tile_left") : ringing() ? "" : t("tile_notimer");
  }

  // ---------- timer (client side only, survives reload)
  let timerView = 0;
  let timerEnd = 0;
  let timerCtx = null;
  function loadTimer() {
    const v = parseInt(store.get(TIMER_KEY) || "0", 10);
    timerEnd = v > 0 ? v : 0;
  }
  function fmt(ms) {
    const s = Math.max(0, Math.ceil(ms / 1000));
    return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
  }
  function startTimer(min) {
    if (!(min > 0) || min > 600) return;
    timerEnd = Date.now() + Math.round(min * 60000);
    store.set(TIMER_KEY, String(timerEnd));
    store.set(TIMER_TOTAL_KEY, String(Math.round(min * 60000)));
    try { const AC = window.AudioContext || window.webkitAudioContext; timerCtx = timerCtx || new AC(); timerCtx.resume(); } catch (e) { /* chime may stay silent */ }
    if (panel === "timer") openPanel("timer");
  }
  function clearTimer() {
    timerEnd = 0;
    store.del(TIMER_KEY);
    store.del(TIMER_TOTAL_KEY);
    if (panel === "timer") openPanel("timer");
  }
  function chime() {
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      timerCtx = timerCtx || new AC();
      timerCtx.resume();
      [0, 0.35, 0.7].forEach((d) => {
        const o = timerCtx.createOscillator();
        const g = timerCtx.createGain();
        o.frequency.value = 880;
        g.gain.setValueAtTime(0.0001, timerCtx.currentTime + d);
        g.gain.exponentialRampToValueAtTime(0.4, timerCtx.currentTime + d + 0.03);
        g.gain.exponentialRampToValueAtTime(0.0001, timerCtx.currentTime + d + 0.3);
        o.connect(g).connect(timerCtx.destination);
        o.start(timerCtx.currentTime + d);
        o.stop(timerCtx.currentTime + d + 0.32);
      });
    } catch (e) { /* no audio: orb pulse and banner still show it */ }
  }
  let chimeLoop = 0;
  function ring() {
    $("timer-done").textContent = t("timerDone");
    $("timer-done").hidden = false;
    wake();
    chime();
    clearInterval(chimeLoop);
    chimeLoop = setInterval(chime, 4000);
    refreshOrb();
    renderTimerTile();
  }
  function dismissRing() {
    clearInterval(chimeLoop);
    $("timer-done").hidden = true;
    refreshOrb();
    renderTimerTile();
  }
  function timerTick() {
    if (timerEnd && Date.now() >= timerEnd) { clearTimer(); ring(); }
    const cd = $("timer-count");
    if (cd) cd.textContent = timerEnd ? fmt(timerEnd - Date.now()) : "0:00";
    renderTimerTile();
    $("home-clock").textContent = clockText();
    const day = dateText(true);
    if ($("home-date").textContent !== day) $("home-date").textContent = day;
  }
  async function pTimer(body) {
    fill(body);
    const count = el("div", "count", timerEnd ? fmt(timerEnd - Date.now()) : "0:00");
    count.id = "timer-count";
    body.appendChild(count);
    const presets = el("div", "presets");
    [1, 5, 10, 15].forEach((m) => presets.appendChild(button(m + " " + t("minutes"), "", () => startTimer(m))));
    body.appendChild(presets);
    const form = el("form");
    const inp = el("input");
    inp.type = "number"; inp.min = "1"; inp.max = "600"; inp.inputMode = "numeric";
    inp.placeholder = t("custom");
    inp.dataset.kb = "start";
    inp.setAttribute("aria-label", t("custom"));
    const go = el("button", "", t("start"));
    go.type = "submit";
    form.append(inp, go);
    form.addEventListener("submit", (ev) => { ev.preventDefault(); startTimer(parseFloat(inp.value)); });
    body.appendChild(form);
    if (timerEnd) body.appendChild(button(t("stopTimer"), "", clearTimer));
  }

  // ---------- idle clock
  let lastTouch = Date.now();
  function clockText() {
    return new Date().toLocaleTimeString(lang === "de" ? "de-DE" : "en-GB", { hour: "2-digit", minute: "2-digit" });
  }
  function renderIdle() {
    $("idle-time").textContent = clockText();
    $("idle-date").textContent = new Date().toLocaleDateString(lang === "de" ? "de-DE" : "en-GB", { weekday: "long", day: "numeric", month: "long" });
    const extras = idleExtras();
    const line = window.JarvisIdle.pickLine({ // one line at most: what matters now, else the weather by day
      now: new Date(), t, kindOf: skyKind, timerLeft: timerEnd ? timerEnd - Date.now() : 0, timerText: timerEnd ? fmt(timerEnd - Date.now()) : "",
      deps: extras ? [] : visibleDeps(), lights: litNames(),
      hourly: glance && glance.hourly, days: glance && glance.weather && glance.weather.days,
    });
    $("idle-line").textContent = line ? line.text : "";
    $("idle-line").hidden = !line;
    $("idle-weather").textContent = !line && glance ? weatherLine(glance.weather) : "";
    $("idle-weather").hidden = !$("idle-weather").textContent;
    fillLines($("idle-deps"), extras ? visibleDeps().slice(0, 3).map((d) => depText(d, true)) : []);
    fillLines($("idle-todos"), extras && todoInfo.today ? [t("todosToday").replace("%s", todoInfo.today)] : []);
    shiftIdle();
  }
  let shiftAt = -1;
  function shiftIdle() { // move the block a few pixels every few minutes (burn-in)
    const n = Math.floor(Date.now() / SHIFT_MS);
    if (n === shiftAt) return;
    shiftAt = n;
    const [x, y] = SHIFTS[n % SHIFTS.length];
    $("idle-block").style.setProperty("--sx", x + "px");
    $("idle-block").style.setProperty("--sy", y + "px");
  }
  // wake = "clock to corner": the idle clock flies to the header clock while home fades in (the touch that wakes
  // never reaches a button: the idle layer takes it and stays on top until the flight is over)
  let waking = 0;
  function wake() {
    lastTouch = Date.now();
    const idle = $("idle");
    if (idle.hidden || waking) return;
    const a = $("idle-time").getBoundingClientRect();
    $("home-clock").textContent = clockText();
    const b = $("home-clock").getBoundingClientRect();
    if (calm() || $("home").hidden || !a.height || !b.height) { idle.hidden = true; pauseOrb(); loadTiles(); return; }
    const it = $("idle-time");
    it.style.setProperty("--wx", Math.round(b.left + b.width / 2 - (a.left + a.width / 2)) + "px");
    it.style.setProperty("--wy", Math.round(b.top + b.height / 2 - (a.top + a.height / 2)) + "px");
    it.style.setProperty("--wk", (b.height / a.height).toFixed(3));
    document.body.classList.add("waking");
    idle.classList.add("waking");
    waking = setTimeout(() => {
      waking = 0;
      idle.hidden = true;
      idle.classList.remove("waking");
      document.body.classList.remove("waking");
      loadTiles();
    }, WAKE_MS);
    pauseOrb();
  }
  // night: calmer motion (body.night in style.css); the idle-screen job sets it by the sun
  function setNight(on) { document.body.classList.toggle("night", !!on); }
  // wake on voice (idle.js): a recording like a hold; idle.js ends it (send after silence, discard without speech)
  function autoRecord() {
    if (gesture || rec || !token || (busy && orbState !== "speaking") || ptt.down(Date.now(), false) !== "start") return null;
    const g = { id: -1, x: 0, y: 0, el: null };
    gesture = g;
    pttStart = Date.now();
    refreshOrb();
    startRecording(g);
    return { stop: (send) => { if (gesture === g) { if (send) gestureUp(); else gestureAbort(); } } };
  }
  const IDLE = window.JarvisIdle.create({ t, store, calm, setNight, wake, autoRecord, postScreen: (p) => postScreen(p), getGlance: () => glance, weatherNow, lookChanged: () => ROOM.paint() });
  // "Hey Jarvis" (wakehook.js): the server's kiosk.wake event wakes the screen and records until silence
  const WAKEHOOK = window.JarvisWake.create({
    wake, autoRecord, voiceLevel: VOICE_LEVEL,
    state: () => ({ token: !!token, recording: !!rec, gesture: !!gesture, busy: busy && orbState !== "speaking", speaking: !!(audioEl && !audioEl.paused) || orbState === "speaking" }),
  });
  const PHONES = window.JarvisPhones.create({ api, t, el, button, wake });
  function idleNow() { return !$("idle").hidden && !rec && !busy && !ringing() && !(audioEl && !audioEl.paused); }
  function idleTick() {
    IDLE.tick(); // day / night, scene, wake on voice
    if (!$("idle").hidden) { renderIdle(); lateLights(); }
    if (reloadWanted && idleNow()) location.reload(); // new page code; only while nothing is going on
    const active = rec || busy || ringing() || (audioEl && !audioEl.paused) || $("home").hidden || !$("settings").hidden || !$("phones").hidden;
    if ($("idle").hidden && !active && token && Date.now() - lastTouch > dimMin * 60000) {
      KB.hide();
      closePanel();
      TILES.onIdle();
      renderIdle();
      $("idle").hidden = false;
    }
    pauseOrb();
  }
  ["pointerdown", "keydown", "touchstart"].forEach((ev) => document.addEventListener(ev, (e) => {
    // a touch on the idle clock may be the start of the exit long-press: wake on release instead
    if (!$("idle").hidden && e.target === $("idle-time") && ev !== "keydown") return;
    if (!$("idle").hidden) { wake(); return; }
    lastTouch = Date.now();
  }, true));

  // ---------- leave kiosk (long-press 3 s, then confirm; never navigates, only window.close())
  const HOLD_MS = 3000;
  const LEAVE_MS = 10000;
  let holdTimer = null;
  let holdStart = 0;
  let holdOnClock = false;
  let leaveTimer = null;
  function holdEnd(fired) {
    clearInterval(holdTimer);
    holdTimer = null;
    $("exit-ring").hidden = true;
    if (holdOnClock && !fired && !$("idle").hidden) wake();
    holdOnClock = false;
  }
  function holdBegin(ev, onClock) {
    if (holdTimer) return;
    holdOnClock = onClock;
    holdStart = Date.now();
    const ring = $("exit-ring");
    ring.style.setProperty("--p", "0");
    ring.style.left = ev.clientX + "px";
    ring.style.top = ev.clientY + "px";
    ring.hidden = false;
    holdTimer = setInterval(() => {
      const p = Math.min(1, (Date.now() - holdStart) / HOLD_MS);
      ring.style.setProperty("--p", String(p));
      if (p >= 1) { holdEnd(true); wake(); openLeave(); }
    }, 50);
  }
  function openLeave() {
    $("leave-msg").textContent = "";
    $("leave").hidden = false;
    clearTimeout(leaveTimer);
    leaveTimer = setTimeout(closeLeave, LEAVE_MS);
  }
  function closeLeave() {
    clearTimeout(leaveTimer);
    $("leave").hidden = true;
  }
  function leaveNow() {
    clearTimeout(leaveTimer);
    leaveTimer = setTimeout(closeLeave, LEAVE_MS);
    const done = () => {
      window.close();
      // still here after 500 ms: the browser refused (e.g. not an --app/--kiosk window)
      setTimeout(() => {
        if (!$("leave").hidden) $("leave-msg").textContent = t("leave_fail");
        $("exit-msg").textContent = t("leave_fail");
      }, 500);
    };
    if (document.fullscreenElement && document.exitFullscreen) {
      Promise.resolve(document.exitFullscreen()).catch(() => {}).then(done);
    } else done();
  }
  [["idle-time", true], ["exit-corner", false]].forEach(([id, onClock]) => {
    const n = $(id);
    n.addEventListener("pointerdown", (ev) => holdBegin(ev, onClock));
    ["pointerup", "pointercancel", "pointerleave"].forEach((e) => n.addEventListener(e, () => holdEnd(false)));
    n.addEventListener("contextmenu", (ev) => ev.preventDefault());
  });
  $("leave-yes").addEventListener("click", leaveNow);
  $("leave-no").addEventListener("click", closeLeave);

  // ---------- settings panel (visible entry to every kiosk option, Exit at the bottom)
  let forgetArmed = null;
  function renderSettings() {
    $("set-lang").textContent = lang === "de" ? "Deutsch / English" : "English / Deutsch";
    $("set-sound").textContent = speakerOn ? t("sound_on") : t("sound_off");
    $("set-sound").setAttribute("aria-pressed", speakerOn ? "true" : "false");
    $("set-idle-extras").textContent = idleExtras() ? t("on") : t("off");
    $("set-idle-extras").setAttribute("aria-pressed", idleExtras() ? "true" : "false");
    $("set-deps").textContent = showDeps() ? t("on") : t("off");
    $("set-deps").setAttribute("aria-pressed", showDeps() ? "true" : "false");
    const lines = Array.from(readSet(LINES_KEY)).sort((x, y) => x.localeCompare(y, undefined, { numeric: true }));
    const hidden = readSet(LINES_HIDDEN_KEY);
    const box = $("set-lines");
    box.textContent = "";
    lines.forEach((ln) => {
      const b = button(ln, "seg" + (hidden.has(ln) ? "" : " on"), () => {
        const hs = readSet(LINES_HIDDEN_KEY);
        if (hs.has(ln)) hs.delete(ln); else hs.add(ln);
        writeSet(LINES_HIDDEN_KEY, hs);
        renderSettings(); renderTiles(); renderIdle();
      });
      b.setAttribute("aria-pressed", hidden.has(ln) ? "false" : "true");
      box.appendChild(b);
    });
    $("set-nolines").hidden = lines.length > 0;
    $("set-lines-reset").hidden = !hidden.size;
    $("set-lines-row").classList.toggle("dis", !showDeps());
    const dim = $("set-dim");
    dim.textContent = "";
    DIM_CHOICES.forEach((m) => {
      const b = button(m + " " + t("minutes"), "seg" + (m === dimMin ? " on" : ""), () => {
        dimMin = m;
        store.set(DIM_KEY, String(m));
        renderSettings();
      });
      b.setAttribute("aria-pressed", m === dimMin ? "true" : "false");
      dim.appendChild(b);
    });
    const canFs = !!(document.documentElement.requestFullscreen && document.fullscreenEnabled !== false);
    $("set-fs").disabled = !canFs;
    $("set-fs").textContent = !canFs ? t("fs_na") : document.fullscreenElement ? t("fs_on") : t("fs_off");
    $("set-forget").textContent = forgetArmed ? t("forget_sure") : t("forget");
    $("set-about").textContent = serverOk == null ? "..." : serverOk ? t("srv_ok") : t("srv_bad");
    $("gear").setAttribute("aria-label", t("gear"));
    $("idle-gear").setAttribute("aria-label", t("gear"));
    $("sun").setAttribute("aria-label", t("screen_title"));
    $("idle-sun").setAttribute("aria-label", t("screen_title"));
    IDLE.renderSettings();
  }
  function openSettings() {
    wake();
    closePanel();
    $("exit-msg").textContent = "";
    renderSettings();
    $("settings").hidden = false;
    TILES.checkWifi(); // the Guest Wi-Fi row shows only when the server offers it
    PHONES.check(); // and so does "Find a phone"
  }
  function closeSettings() {
    TILES.closeWifi();
    clearTimeout(forgetArmed);
    forgetArmed = null;
    $("settings").hidden = true;
  }
  $("set-idle-extras").addEventListener("click", () => { store.set(IDLE_EXTRAS_KEY, idleExtras() ? "0" : "1"); renderSettings(); renderIdle(); });
  $("set-deps").addEventListener("click", () => { store.set(DEPS_KEY, showDeps() ? "0" : "1"); renderSettings(); renderTiles(); renderIdle(); });
  $("set-lines-reset").addEventListener("click", () => { store.set(LINES_HIDDEN_KEY, "[]"); renderSettings(); renderTiles(); renderIdle(); });
  $("gear").addEventListener("click", openSettings);
  $("idle-gear").addEventListener("click", openSettings);
  $("settings-close").addEventListener("click", closeSettings);
  $("set-lang").addEventListener("click", setLang);
  $("set-sound").addEventListener("click", () => $("speaker").click());
  $("speaker").addEventListener("click", renderSettings);
  document.addEventListener("fullscreenchange", renderSettings);
  $("set-fs").addEventListener("click", () => {
    const p = document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen();
    Promise.resolve(p).catch(() => {}).then(renderSettings);
  });
  $("set-forget").addEventListener("click", () => {
    if (!forgetArmed) {
      forgetArmed = setTimeout(() => { forgetArmed = null; renderSettings(); }, 5000);
      renderSettings();
      return;
    }
    closeSettings();
    unpair();
  });
  $("set-exit").addEventListener("click", () => { $("exit-msg").textContent = ""; openLeave(); });

  // ---------- screen brightness (host display, only when the server offers it)
  const SCREEN_LEVELS = [10, 25, 50, 75, 100];
  const SCREEN_KEY = "jarvis.kiosk.screen";
  let screenPct = null;
  let screenTimer = null;
  function nearestLevel(p) {
    return SCREEN_LEVELS.reduce((a, b) => (Math.abs(b - p) < Math.abs(a - p) ? b : a));
  }
  async function postScreen(p) {
    try {
      const r = await post("/kiosk/display", { percent: p });
      if (!r.ok) return false;
      screenPct = (await r.json()).percent;
      return true;
    } catch (e) { return false; }
  }
  async function loadScreen() {
    if (!token) return;
    let info = null;
    try {
      const r = await api("/kiosk/display");
      info = r.ok ? await r.json() : null;
    } catch (e) { return; }
    const on = !!(info && info.available);
    $("sun").hidden = !on;
    $("idle-sun").hidden = !on;
    IDLE.display(on); // night mode applies its day / night level from here
    if (!on) return;
    screenPct = info.percent;
    const saved = parseInt(store.get(SCREEN_KEY) || "", 10); // the level resets at boot: re-apply once
    if (!screenApplied && !IDLE.ownsScreen() && SCREEN_LEVELS.indexOf(saved) >= 0) await postScreen(saved);
    screenApplied = true;
  }
  let screenApplied = false;
  function renderScreen() {
    const box = $("screen-levels");
    box.textContent = "";
    const cur = screenPct == null ? null : nearestLevel(screenPct);
    SCREEN_LEVELS.forEach((p) => {
      const b = button(p + " %", "seg" + (p === cur ? " on" : ""), async () => {
        clearTimeout(screenTimer);
        if (await postScreen(p)) store.set(SCREEN_KEY, String(p));
        closeScreen();
      });
      b.setAttribute("aria-pressed", p === cur ? "true" : "false");
      box.appendChild(b);
    });
  }
  function openScreen() {
    wake();
    renderScreen();
    $("screen").hidden = false;
    clearTimeout(screenTimer);
    screenTimer = setTimeout(closeScreen, 10000);
  }
  function closeScreen() {
    clearTimeout(screenTimer);
    $("screen").hidden = true;
  }
  $("sun").addEventListener("click", openScreen);
  $("idle-sun").addEventListener("click", openScreen);
  $("screen-close").addEventListener("click", closeScreen);

  // ---------- status + offline handling
  let failing = false;
  async function poll() {
    if (!token) return;
    try {
      const r = await api("/status");
      const s = r.ok ? await r.json() : null;
      serverOk = !!(s && s.ready);
      if (r.ok) markUp();
      if (serverOk) setState(t("ready"), "ok"); else setState(t("notready"), "bad");
      renderSettings();
      if (failing) { failing = false; markUp(); refreshOrb(); }
    } catch (e) {
      if (token && !(e && e.message === "unauthorized")) { failing = true; serverOk = false; gestureAbort(); renderSettings(); setState(t("unreach"), "bad"); markDown(); refreshOrb(); }
    }
  }
  function nextPoll() { setTimeout(() => { poll().finally(nextPoll); }, failing ? 4000 : 15000); }

  // ---------- wiring
  $("pair-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const code = $("pair-code").value.trim();
    if (!code) return;
    $("pair-error").textContent = "";
    try {
      const r = await fetch(API + "/pair", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code: code, device_name: "kiosk" }),
      });
      if (!r.ok) { $("pair-error").textContent = r.status === 401 ? t("badcode") : t("unreach"); return; }
      token = (await r.json()).token;
      store.set(KEY, token);
      $("pair-code").value = "";
      start();
    } catch (e) {
      $("pair-error").textContent = t("unreach");
    }
  });
  $("chat-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const text = $("chat-text").value.trim();
    if (!text) return;
    $("chat-text").value = "";
    KB.hide();
    sendText(text);
  });
  $("kbd-toggle").addEventListener("click", () => {
    const f = $("chat-form");
    if (!f.hidden && KB.isOpen()) { f.hidden = true; KB.hide(); fitOrb(); return; }
    f.hidden = false;
    fitOrb();
    $("chat-text").focus();
    KB.show($("chat-text"));
  });
  // the on-screen keyboard follows a pointer focusing a text box (not Tab or code), and closes on a tap elsewhere
  let lastPointerAt = 0;
  // the button of the form being typed in (Send, Pair, Add, Start): closing on pointerdown would move it away under the
  // finger and the click would miss it, so that tap closes the keyboard with its click
  function isKbSubmit(n) { return n.type === "submit" && !!n.form && n.form === KB.active().form; }
  document.addEventListener("click", (ev) => { if (KB.isOpen() && isKbSubmit(ev.target)) KB.hide(); });
  document.addEventListener("pointerdown", (ev) => {
    lastPointerAt = Date.now();
    if (!KB.isOpen()) return;
    const n = ev.target;
    if (isKbSubmit(n)) return;
    if (KB.owns(n) || n === $("kbd-toggle") || window.JarvisKeyboard.isTextInput(n)) return;
    KB.hide();
  }, true);
  document.addEventListener("focusin", (ev) => {
    if (Date.now() - lastPointerAt < 700 && window.JarvisKeyboard.isTextInput(ev.target)) KB.show(ev.target);
  });
  // hold-to-talk on the orb and the Talk button (Pointer Events, mouse and touch alike; a second finger is ignored)
  function applyPtt(res) {
    const g = gesture;
    gesture = null;
    if (res.action === "none") return;
    if (res.hint) say(t("hold"));
    if (rec) stopRecording(res.action === "discard"); // else the mic is still opening: startRecording sees gesture !== g
    else refreshOrb();
    if (g && g.el && g.el.releasePointerCapture) { try { g.el.releasePointerCapture(g.id); } catch (e) { /* gone */ } }
    renderTalk();
  }
  function gestureUp() { applyPtt(ptt.up(Date.now())); }
  function gestureAbort() { applyPtt(ptt.abort()); }
  function pttDown(ev) {
    if (ev.pointerType === "mouse" && ev.button !== 0) return;
    ev.preventDefault();
    if (gesture) return; // second finger
    if (busy && orbState !== "speaking") return;
    if (ptt.down(Date.now(), !!rec) !== "start") return;
    const el = ev.currentTarget;
    gesture = { id: ev.pointerId, x: ev.clientX, y: ev.clientY, el: el };
    pttStart = Date.now();
    try { el.setPointerCapture(ev.pointerId); } catch (e) { /* moves outside may be lost */ }
    refreshOrb();
    startRecording(gesture);
  }
  function pttMove(ev) {
    if (!gesture || ev.pointerId !== gesture.id) return;
    if (ptt.move(Math.hypot(ev.clientX - gesture.x, ev.clientY - gesture.y), PTT.CANCEL_PX)) refreshOrb();
  }
  function pttEnd(ev) {
    if (!gesture || ev.pointerId !== gesture.id) return;
    if (ev.type === "pointerup") gestureUp(); else gestureAbort();
  }
  [$("orb"), $("talk")].forEach((el) => {
    el.addEventListener("pointerdown", pttDown);
    el.addEventListener("pointermove", pttMove);
    el.addEventListener("pointerup", pttEnd);
    el.addEventListener("pointercancel", pttEnd);
    el.addEventListener("lostpointercapture", pttEnd);
    el.addEventListener("contextmenu", (ev) => ev.preventDefault());
    el.addEventListener("selectstart", (ev) => ev.preventDefault());
    el.addEventListener("dragstart", (ev) => ev.preventDefault());
  });
  document.addEventListener("visibilitychange", () => { if (document.hidden) gestureAbort(); });
  window.addEventListener("pagehide", gestureAbort);
  $("lang").addEventListener("click", setLang);
  $("pair-lang").addEventListener("click", setLang);
  $("timer-done").addEventListener("click", dismissRing);
  $("drawer-close").addEventListener("click", () => closePanel(true));
  document.querySelectorAll(".tile[data-panel]").forEach((b) => b.addEventListener("click", () => {
    const name = b.getAttribute("data-panel");
    if (panel === name) closePanel(true); else openPanel(name);
  }));
  window.addEventListener("resize", () => { fitOrb(); renderTiles(); });
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => { fitOrb(); renderTiles(); }); // texts are fitted to the real font

  function start() {
    show("home");
    setState("...", "");
    setOrb("idle");
    lastTouch = Date.now();
    poll();
    loadGlance();
    loadTodos();
    loadScreen();
    loadTiles();
    ROOM.load();
    PHONES.check(); // known before Settings opens: the row must not push the others down under a finger
    loadHistory().catch(() => {}).then(() => stream(++streamRun));
  }
  loadTimer();
  setNight(false);
  applyLang();
  if (token) start();
  else {
    show("pair");
    autoPair().then((ok) => { if (ok) { toast(t("reconnected")); start(); } });
  }
  nextPoll();
  // ---------- auto-update: reload (while idle) when the served page code differs from the loaded one
  const sigOf = (txt) => txt.length + ":" + Array.from(txt).reduce((h, c) => (h * 31 + c.charCodeAt(0)) | 0, 7);
  // every file of the page counts (script, orb script, stylesheet, html), not only app.js
  const PAGE_FILES = [SCRIPT_URL, "/kiosk/orb.js", "/kiosk/orbgl.js", "/kiosk/keyboard.js", "/kiosk/skydata.js", "/kiosk/sky.js", "/kiosk/scene.js", "/kiosk/idle.js", "/kiosk/wakehook.js", "/kiosk/tiles.js", "/kiosk/room.js", "/kiosk/phones.js", "/kiosk/glide.js", "/kiosk/idle.css", "/kiosk/style.css", "/kiosk/index.html"];
  async function pageSig() {
    const parts = [];
    for (const u of PAGE_FILES) {
      const r = await fetch(u, { cache: "no-store" });
      if (!r.ok) return null;
      parts.push(sigOf(await r.text()));
    }
    return parts.join("|");
  }
  let loadedSig = null;
  pageSig().then((x) => { if (x) loadedSig = x; }).catch(() => {});
  async function checkUpdate() {
    try {
      const now = await pageSig();
      if (!now) return;
      if (loadedSig === null) loadedSig = now;
      else if (now !== loadedSig) reloadWanted = true;
    } catch (e) { /* server away: try again later */ }
  }
  setInterval(checkUpdate, UPDATE_MS);
  setInterval(() => { timerTick(); idleTick(); }, 1000);
  setInterval(loadGlance, 300000);
  setInterval(loadTodos, 45000); // also without the event above, a done to-do is gone within a minute
  setInterval(() => { if (token) ROOM.load(); }, 600000);
  setInterval(loadTiles, TILE_MS);
})();
