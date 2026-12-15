"use strict";
// Jarvis kiosk, layout "Orb first". Vanilla JS, same-origin requests only, token only in localStorage.
// Sections: i18n, helpers, api, orb, voice, chat/events, audio, panels, timer, glance, idle, boot.
(function () {
  const API = "/api/v1";
  const KEY = "jarvis.kiosk.token";
  const LANG_KEY = "jarvis.kiosk.lang";
  const SPEAK_KEY = "jarvis.kiosk.speaker";
  const TIMER_KEY = "jarvis.kiosk.timer";
  const MAX_REC_MS = 30000;
  const VOICE_LEVEL = 0.06; // mic level (0..1, as drawn by the orb) that counts as speech
  const MIN_VOICED_FRAMES = 8; // about 0.13 s of speech; less means nothing was said: do not upload
  const DIM_KEY = "jarvis.kiosk.dim";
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
  const TRANSCRIBE_GUARD_MS = 45000; // still "Transcribing..." this long after sending: say it was not understood
  const LONG_DOWN_MS = 180000; // back after this long: page code may have changed, reload when idle
  const UPDATE_MS = 600000; // look for new page code every 10 minutes
  const SCRIPT_URL = "/kiosk/app.js";
  const SHIFTS = [[0, 0], [14, 9], [-11, 15], [9, -13], [-15, -7], [6, 12]];

  // ---------- i18n: one table, DE/EN
  const T = {
    en: {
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
      departures: "Departures", weather: "Weather", scenes: "Scenes", todosTitle: "To-dos", overdue: "overdue", rain: "rain", noData: "Nothing configured.", cancelled: "cancelled",
      speaking: "Speaking", loading: "Loading ...",
      iheard: "I heard", transcribing: "Transcribing...", nounderstand: "I could not understand that, please try again", silent: "I could not hear anything. Hold the orb and speak.",
      sendfail: "Could not send, please try again", history: "History", histheard: "I heard: ", histjarvis: "Jarvis: ",
      histempty: "No messages yet.",
      leave_title: "Leave kiosk?", leave_yes: "Leave", leave_no: "Stay",
      leave_fail: "This window cannot close itself. Press Alt+F4, or Steam button + X for the keyboard, then Alt+F4",
      settings: "Settings", set_lang: "Language", set_sound: "Sound", set_dim: "Dim to clock after", set_screen: "Screen",
      fs_on: "Full screen: on", fs_off: "Full screen: off", fs_na: "Full screen not available",
      forget: "Forget this kiosk", forget_sure: "Really forget? Tap again", set_about: "About", srv_ok: "Server: ok", srv_bad: "Server: not reachable",
      exit_kiosk: "Exit kiosk", gear: "Settings", screen_title: "Screen brightness",
    },
    de: {
      title: "Jarvis Kiosk", hint: "Einmal-Code des Kiosks eingeben.", pair: "Koppeln", send: "Senden", msg: "Nachricht",
      ready: "bereit", notready: "Server nicht bereit", unreach: "Jarvis nicht erreichbar - neuer Versuch", reconnecting: "Verbinde neu...", reconnected: "Wieder verbunden", notpaired: "nicht gekoppelt",
      badcode: "Code ungueltig oder abgelaufen.", other: "EN", talk: "Halten zum Sprechen", hold: "Orb halten zum Sprechen", recording: "AUFNAHME %s · zum Abbrechen wegwischen", release: "Loslassen zum Abbrechen", sending: "WIRD GESENDET…", offlinehold: "Verbindet · halten zum Sprechen",
      st_idle: "Orb halten zum Sprechen", st_listening: "Ich hoere zu ...", st_thinking: "Jarvis arbeitet", st_speaking: "Ich spreche ...",
      shopping: "Einkauf", lights: "Licht", plugs: "Steckdosen", timer: "Timer", today: "Heute", type: "Tippen", close: "Schliessen",
      enablesound: "Zum Aktivieren des Tons tippen", sound_on: "Ton an", sound_off: "Ton aus",
      micblocked: "Mikrofon gesperrt. In den Browser-Einstellungen fuer diese Seite erlauben, oder Tippen nutzen.",
      nomic: "Hier ist kein Mikrofon verfuegbar (braucht https oder localhost).",
      toolong: "Nach 30 s beendet.", uploadfail: "Aufnahme konnte nicht gesendet werden.", add: "Hinzufuegen", item: "Artikel hinzufuegen ...",
      empty: "Nichts vorhanden.", clearDone: "Erledigte loeschen", remove: "Entfernen", done: "Erledigt", off: "Aus", on: "An",
      unavailable: "Nicht verfuegbar.", allLights: "Alle Lichter", confirmOff: "Aus bestaetigen", unreachDev: "nicht erreichbar",
      minutes: "Min", custom: "Minuten frei", start: "Start", stopTimer: "Timer stoppen", timerDone: "Timer fertig - tippen zum Beenden",
      departures: "Abfahrten", weather: "Wetter", scenes: "Szenen", todosTitle: "Aufgaben", overdue: "ueberfaellig", rain: "Regen", noData: "Nichts eingerichtet.", cancelled: "faellt aus",
      speaking: "Ich spreche", loading: "Laedt ...",
      iheard: "Ich habe verstanden", transcribing: "Ich höre nach...", nounderstand: "Das habe ich nicht verstanden, bitte noch einmal versuchen", silent: "Ich habe nichts gehört. Orb halten und sprechen.",
      sendfail: "Senden fehlgeschlagen, bitte noch einmal versuchen", history: "Verlauf", histheard: "Ich habe verstanden: ", histjarvis: "Jarvis: ",
      histempty: "Noch keine Nachrichten.",
      leave_title: "Kiosk verlassen?", leave_yes: "Verlassen", leave_no: "Bleiben",
      leave_fail: "Dieses Fenster kann sich nicht selbst schliessen. Alt+F4 druecken, oder Steam-Taste + X fuer die Tastatur, dann Alt+F4",
      settings: "Einstellungen", set_lang: "Sprache", set_sound: "Ton", set_dim: "Uhr anzeigen nach", set_screen: "Bildschirm",
      fs_on: "Vollbild: an", fs_off: "Vollbild: aus", fs_na: "Vollbild nicht verfuegbar",
      forget: "Diesen Kiosk vergessen", forget_sure: "Wirklich vergessen? Nochmal tippen", set_about: "Info", srv_ok: "Server: ok", srv_bad: "Server: nicht erreichbar",
      exit_kiosk: "Kiosk beenden", gear: "Einstellungen", screen_title: "Bildschirmhelligkeit",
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
  }
  function banner(text) {
    $("banner").hidden = !text;
    $("banner").textContent = text || "";
  }
  function say(text, isErr) {
    $("say").textContent = text || "";
    $("say").className = "say" + (isErr ? " err" : "");
  }

  // the "I heard" block: what Jarvis understood, kept until the next recording or typed message
  let transcribeGuard = 0; // id of the newest "Transcribing..." wait; older timers do nothing
  let heard = { mode: "none", text: "" };
  function setHeard(mode, text) {
    heard = { mode: mode, text: text || "" };
    renderHeard();
  }
  function renderHeard() {
    const box = $("heard");
    const m = heard.mode;
    box.hidden = m === "none";
    box.className = "heard " + m;
    $("heard-label").textContent = m === "transcribing" ? t("transcribing") : m === "text" ? t("iheard") : "";
    $("you").textContent = m === "text" ? "\u201C" + heard.text + "\u201D" : m === "fail" ? t("nounderstand") : m === "silent" ? t("silent") : m === "sendfail" ? t("sendfail") : "";
  }
  function hasWords(s) { return /[\p{L}\p{N}]/u.test(s || ""); }
  // The server echoes the transcript of a voice message as an assistant message: 🎙️ "text" (core/router.py)
  const VOICE_ECHO = /^\s*\u{1F399}️?\s*"([\s\S]*)"\s*$/u;
  function echoText(m) {
    if (!m || m.role === "user") return null;
    const x = VOICE_ECHO.exec(m.text || "");
    return x ? x[1] : null;
  }

  function applyLang() {
    document.documentElement.lang = lang;
    document.querySelectorAll("[data-i18n]").forEach((n) => { n.textContent = t(n.getAttribute("data-i18n")); });
    $("chat-text").setAttribute("aria-label", t("msg"));
    $("lang").textContent = t("other");
    $("pair-lang").textContent = t("other");
    applySpeaker();
    renderTalk();
    renderSettings();
    renderLabel();
    renderHeard();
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
    show("pair");
    $("pair-error").textContent = t("notpaired");
  }

  // ---------- orb
  // the canvas orb is the app's orb (orb.js, a port of Orb.kt); kiosk states map to the app's via KIOSK_STATES
  let orb = null;
  const orbPx = () => (window.innerHeight <= 700 ? 290 : 400);
  function orbShow(kioskState) {
    if (!orb && window.JarvisOrb) {
      orb = window.JarvisOrb.create($("orb"), { diameter: orbPx(), dark: true });
      window.addEventListener("resize", () => orb.setDiameter(orbPx()));
    }
    if (!orb) return;
    orb.setState(window.JarvisOrb.KIOSK_STATES[kioskState] || "idle");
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
      b.textContent = PTT.clock(Date.now() - pttStart);
      b.className = "talk rec";
    } else {
      b.textContent = t("talk");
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
  function render(m) {
    if (!m || m.id == null) return;
    const had = seen.get(m.id);
    seen.set(m.id, true);
    const echo = echoText(m);
    if (m.role === "user") {
      if (!had) say("");
      // a voice note arrives with empty text: its transcript follows as a 🎙️ echo message, so empty is not a failure
      if (hasWords(m.text)) setHeard("text", m.text);
    } else if (echo !== null) { // the transcript of a voice message: "I heard", not Jarvis's answer
      if (hasWords(echo)) setHeard("text", echo);
      else if (!had) { setHeard("fail"); busy = false; sending = false; }
    } else if (!had || m.text) {
      if (!had) {
        if (heard.mode === "transcribing") setHeard("fail"); // the server said why it could not transcribe
        busy = false; sending = false;
        if (m.text) say(m.text);
        wake();
      }
    }
    if (m.role !== "user" && m.audio && m.audio.url) playReply(m.audio.url);
    if (!had) refreshOrb();
    if (!had && panel === "history") refreshHistory();
  }
  async function loadHistory() {
    const r = await api("/messages?limit=10");
    if (!r.ok) return;
    const msgs = (await r.json()).messages || [];
    msgs.forEach((m) => seen.set(m.id, true)); // history is not replayed or spoken
    const lastHeard = exchanges(msgs)[0]; // newest first; voice transcripts come from the 🎙️ echo
    const lastBot = msgs.filter((m) => m.role !== "user" && echoText(m) === null).pop();
    if (lastHeard && hasWords(lastHeard.heard)) setHeard("text", lastHeard.heard);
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
    if (type === "message.created" || type === "message.edited") {
      try { render(JSON.parse(data)); } catch (e) { /* ignore a broken frame */ }
    }
  }
  async function sendText(text) {
    busy = true;
    audioWindow = Date.now() + 120000;
    setHeard("text", text);
    say("");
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

  // ---------- panels
  function closePanel() {
    panel = null;
    $("drawer").hidden = true;
    $("scrim").hidden = true;
    clearInterval(timerView);
  }
  function openPanel(name) {
    clearInterval(timerView);
    panel = name;
    $("drawer").hidden = false;
    $("scrim").hidden = false;
    $("drawer-title").textContent = t(name);
    const body = $("drawer-body");
    body.textContent = "";
    body.appendChild(el("p", "muted", t("loading")));
    const fn = { shopping: pShopping, lights: pLights, plugs: pPlugs, timer: pTimer, today: pToday, history: pHistory }[name];
    fn(body).catch((e) => { if (panel === name && token) { body.textContent = ""; body.appendChild(el("p", "err", t("unavailable"))); } });
  }
  function fill(body) { body.textContent = ""; return body; }
  function unavailable(body) { fill(body).appendChild(el("p", "muted", t("unavailable"))); }

  // history: the last 10 exchanges (what Jarvis heard, what it answered), newest first
  const HIST_CUT = 200;
  function pad2(n) { return (n < 10 ? "0" : "") + n; }
  function histTime(sec) {
    const d = new Date(sec * 1000);
    const hm = pad2(d.getHours()) + ":" + pad2(d.getMinutes());
    return d.toDateString() === new Date().toDateString() ? hm : pad2(d.getDate()) + "." + pad2(d.getMonth() + 1) + ". " + hm;
  }
  function exchanges(msgs) {
    const out = [];
    msgs.forEach((m) => {
      const echo = echoText(m);
      if (m.role === "user") out.push({ at: m.created, heard: m.text || "", reply: "" });
      else if (echo !== null) { // the transcript of the voice note just before it
        if (out.length && !out[out.length - 1].heard) out[out.length - 1].heard = echo;
      } else if (out.length && !out[out.length - 1].reply && m.text) out[out.length - 1].reply = m.text;
    });
    return out.slice(-10).reverse();
  }
  function histRow(x) {
    const row = el("div", "row hist");
    const box = el("div", "grow");
    box.appendChild(el("span", "sub", histTime(x.at)));
    box.appendChild(el("span", "hq", t("histheard") + x.heard));
    if (x.reply) {
      const long = x.reply.length > HIST_CUT;
      const a = el("span", "ha", t("histjarvis") + (long ? x.reply.slice(0, HIST_CUT) + "\u2026" : x.reply));
      box.appendChild(a);
      if (long) {
        let open = false;
        row.classList.add("more");
        row.addEventListener("click", () => {
          open = !open;
          a.textContent = t("histjarvis") + (open ? x.reply : x.reply.slice(0, HIST_CUT) + "\u2026");
        });
      }
    }
    row.appendChild(box);
    return row;
  }
  async function pHistory(body) {
    const r = await api("/messages?limit=40");
    if (!r.ok) return unavailable(body);
    const list = exchanges((await r.json()).messages || []);
    const top = body.scrollTop;
    fill(body);
    if (!list.length) body.appendChild(el("p", "muted", t("histempty")));
    list.forEach((x) => body.appendChild(histRow(x)));
    body.scrollTop = top;
  }
  function refreshHistory() { pHistory($("drawer-body")).catch(() => { /* keep what is shown */ }); }

  // shopping
  async function pShopping(body) {
    const r = await api("/kitchen/shopping");
    if (!r.ok) return unavailable(body);
    drawShopping(body, (await r.json()).items || []);
  }
  function drawShopping(body, items) {
    fill(body);
    const form = el("form");
    const inp = el("input");
    inp.placeholder = t("item");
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
      if (!it.checked) row.append(button(t("done"), "", () => shopAct(body, { action: "check", id: it.id })));
      row.append(button(t("remove"), "", () => shopAct(body, { action: "remove", id: it.id })));
      body.appendChild(row);
    });
    if (items.some((i) => i.checked)) body.appendChild(button(t("clearDone"), "", () => shopAct(body, { action: "clear" })));
  }
  async function shopAct(body, payload) {
    try {
      const r = await post("/kitchen/shopping", payload);
      if (!r.ok) return banner(t("unavailable"));
      banner("");
      drawShopping(body, (await r.json()).items || []);
    } catch (e) { if (token) banner(t("unreach")); }
  }

  // lights
  let plugLights = []; // plugs flagged light:true (GET /plugs); empty hides the block
  let lastHome = {};
  async function loadPlugLights() {
    try {
      const r = await api("/plugs", { quiet: true }); // a refusal here must not unpair the kiosk
      plugLights = r.ok ? ((await r.json()).plugs || []).filter((p) => p && p.light === true) : [];
    } catch (e) { if (e && e.message === "unauthorized") throw e; plugLights = []; }
  }
  async function pLights(body) {
    const r = await api("/home");
    await loadPlugLights();
    if (!r.ok && !plugLights.length) return unavailable(body);
    lastHome = r.ok ? await r.json() : {};
    drawLights(body, lastHome);
    timerView = setInterval(async () => { // reconcile with the bridge and the plugs while the panel is open
      try {
        const q = await api("/home");
        await loadPlugLights();
        if (panel === "lights") drawLights(body, q.ok ? await q.json() : {});
      } catch (e) { /* keep what is shown */ }
    }, 30000);
  }
  async function plugPost(p, on) { // quiet: a refused plug call must not unpair the kiosk
    const r = await api("/plugs/" + encodeURIComponent(p.name), {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ on: on }), quiet: true,
    });
    if (!r.ok) throw new Error("plug " + r.status);
  }
  async function plugLightsAll(body, on) { // "All lights" Off / 100 also switch the plug lights
    const todo = plugLights.filter((p) => p.reachable !== false && (on || !p.critical) && !!p.on !== on);
    todo.forEach((p) => { p.on = on; });
    try { await Promise.all(todo.map((p) => plugPost(p, on))); } catch (e) { /* the next refresh shows the truth */ }
    if (panel === "lights") { await loadPlugLights(); drawLights(body, lastHome); }
  }
  function plugLightRow(body, p) {
    const row = el("div", "row light");
    row.appendChild(el("span", "grow", p.name));
    const bar = el("div", "lp");
    const btns = [];
    const mark = () => {
      row.className = "row light" + (p.on ? " on" : "");
      btns.forEach((b) => b.classList.toggle("on", (b.dataset.p === "1") === !!p.on));
    };
    [false, true].forEach((on) => {
      const label = on ? t("on") : t("off");
      const b = button(label, "", async () => {
        if (!on && p.critical && !b.dataset.sure) { b.dataset.sure = "1"; b.textContent = t("confirmOff"); return; }
        const prev = p.on;
        p.on = on;
        mark();
        try { await plugPost(p, on); } catch (e) { p.on = prev; mark(); if (token) banner(t("unavailable")); }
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
  }
  function drawLights(body, home) {
    fill(body);
    const groups = (home.groups || []).filter((g) => g.grouped_light);
    const rooms = groups.slice();
    if (home.all && home.all.grouped_light) rooms.unshift({ name: t("allLights"), grouped_light: home.all.grouped_light, on: home.all.on, brightness: null, all: true });
    if (!rooms.length && !plugLights.length) body.appendChild(el("p", "muted", t("empty")));
    rooms.forEach((g) => {
      const row = el("div", "row light");
      row.appendChild(el("span", "grow", g.name));
      const bar = el("div", "lp");
      const dimmable = g.all || g.brightness != null;
      const btns = [];
      const choices = dimmable ? LIGHT_PRESETS : [0, -1]; // not dimmable: Off / On only
      choices.forEach((p) => {
        const label = p === 0 ? t("off") : p < 0 ? t("on") : p + "%";
        const b = button(label, "", () => {
          g.on = p !== 0;
          if (p > 0 && dimmable) g.brightness = p;
          markPresets(row, btns, g);
          if (g.all && plugLights.length && (p === 0 || p === 100)) plugLightsAll(body, p === 100);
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
      body.appendChild(el("div", "lab", t("scenes")));
      const wrap = el("div", "lp scenes");
      scenes.slice(0, MAX_SCENES).forEach((sc) => wrap.appendChild(button(sc.name, sc.active ? "on" : "", () => lightAct(body, { action: "scene", id: sc.id }))));
      body.appendChild(wrap);
    }
  }
  async function lightAct(body, payload) {
    try {
      const r = await post("/home", payload);
      if (!r.ok) return banner(t("unavailable"));
      banner("");
      const j = await r.json();
      if (panel !== "lights") return;
      if (j.home) { lastHome = j.home; drawLights(body, j.home); } else pLights(body);
    } catch (e) { if (token) banner(t("unreach")); }
  }

  // plugs
  async function pPlugs(body) {
    const r = await api("/plugs");
    if (!r.ok) return unavailable(body);
    drawPlugs(body, (await r.json()).plugs || []);
  }
  function drawPlugs(body, plugs) {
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
      if (r.ok) glance = await r.json();
    } catch (e) { /* keep the last one */ }
    renderIdle();
    return glance;
  }
  function weatherLine(w) {
    if (!w) return "";
    return [w.summary || w.sky, w.min != null && w.max != null ? Math.round(w.min) + " / " + Math.round(w.max) + " C" : "",
      w.rain_pct != null ? w.rain_pct + "% " + t("rain") : ""].filter(Boolean).join("  ·  ");
  }
  // open todos (read-only feed; 403/404/empty = no block)
  let todos = [];
  async function loadTodos() {
    if (!token) return;
    try {
      const r = await api("/todos", { quiet: true });
      todos = r.ok ? pickTodos(((await r.json()).items || []), 10) : [];
    } catch (e) { /* keep the last list */ }
    renderIdle();
  }
  function pickTodos(items, max) {
    const rank = (x) => (x.overdue ? 0 : x.today ? 1 : 2);
    return items.filter((x) => x && !x.done && x.text).sort((x, y) => rank(x) - rank(y)).slice(0, max);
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
  async function pToday(body) {
    const g = await loadGlance();
    await loadTodos();
    if (panel !== "today") return;
    fill(body);
    if (!g) return unavailable(body);
    const c = el("div", "count", clockText());
    body.appendChild(c);
    body.appendChild(el("div", "lab", t("weather")));
    body.appendChild(el("div", "row", weatherLine(g.weather) || t("noData")));
    body.appendChild(el("div", "lab", t("departures") + (g.departures && g.departures.stop ? " - " + g.departures.stop : "")));
    const items = (g.departures && g.departures.items) || [];
    if (!items.length) body.appendChild(el("div", "row", t("noData")));
    items.slice(0, 6).forEach((d) => {
      const row = el("div", "row" + (d.cancelled ? " done" : ""));
      row.appendChild(el("span", "grow", d.time + "  " + d.line + "  " + d.direction));
      if (d.cancelled) row.appendChild(el("span", "muted", t("cancelled")));
      else if (d.delay_min) row.appendChild(el("span", "muted", "+" + d.delay_min));
      body.appendChild(row);
    });
    if (todos.length) {
      body.appendChild(el("div", "lab", t("todosTitle")));
      todos.slice(0, 10).forEach((x) => body.appendChild(el("div", "row" + (x.overdue ? " late" : ""), x.text)));
    }
    timerView = setInterval(() => { c.textContent = clockText(); }, 1000);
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
    try { const AC = window.AudioContext || window.webkitAudioContext; timerCtx = timerCtx || new AC(); timerCtx.resume(); } catch (e) { /* chime may stay silent */ }
    if (panel === "timer") openPanel("timer");
  }
  function clearTimer() {
    timerEnd = 0;
    store.del(TIMER_KEY);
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
  }
  function dismissRing() {
    clearInterval(chimeLoop);
    $("timer-done").hidden = true;
    refreshOrb();
  }
  function timerTick() {
    if (timerEnd && Date.now() >= timerEnd) { clearTimer(); ring(); }
    const cd = $("timer-count");
    if (cd) cd.textContent = timerEnd ? fmt(timerEnd - Date.now()) : "0:00";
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
    $("idle-weather").textContent = glance ? weatherLine(glance.weather) : "";
    $("idle-weather").hidden = !$("idle-weather").textContent;
    const deps = glance && glance.departures && glance.departures.items ? glance.departures.items : [];
    fillLines($("idle-deps"), deps.slice(0, 3).map((d) => depText(d, true)));
    fillLines($("idle-todos"), pickTodos(todos, 5).map(todoLine));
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
  function wake() {
    lastTouch = Date.now();
    if (!$("idle").hidden) { $("idle").hidden = true; }
  }
  function idleNow() { return !$("idle").hidden && !rec && !busy && !ringing() && !(audioEl && !audioEl.paused); }
  function idleTick() {
    if (!$("idle").hidden) renderIdle();
    if (reloadWanted && idleNow()) location.reload(); // new page code; only while nothing is going on
    const active = rec || busy || ringing() || (audioEl && !audioEl.paused) || $("home").hidden || !$("settings").hidden;
    if ($("idle").hidden && !active && token && Date.now() - lastTouch > dimMin * 60000) {
      closePanel();
      renderIdle();
      $("idle").hidden = false;
    }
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
  }
  function openSettings() {
    wake();
    closePanel();
    $("exit-msg").textContent = "";
    renderSettings();
    $("settings").hidden = false;
  }
  function closeSettings() {
    clearTimeout(forgetArmed);
    forgetArmed = null;
    $("settings").hidden = true;
  }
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
    if (!on) return;
    screenPct = info.percent;
    const saved = parseInt(store.get(SCREEN_KEY) || "", 10); // the level resets at boot: re-apply once
    if (!screenApplied && SCREEN_LEVELS.indexOf(saved) >= 0) await postScreen(saved);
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
    sendText(text);
  });
  $("kbd-toggle").addEventListener("click", () => {
    const f = $("chat-form");
    f.hidden = !f.hidden;
    if (!f.hidden) $("chat-text").focus();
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
  $("drawer-close").addEventListener("click", closePanel);
  $("scrim").addEventListener("click", closePanel);
  document.querySelectorAll(".chip[data-panel]").forEach((b) => b.addEventListener("click", () => openPanel(b.getAttribute("data-panel"))));

  function start() {
    show("home");
    setState("...", "");
    setOrb("idle");
    lastTouch = Date.now();
    poll();
    loadGlance();
    loadTodos();
    loadScreen();
    loadHistory().catch(() => {}).then(() => stream(++streamRun));
  }
  loadTimer();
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
  const PAGE_FILES = [SCRIPT_URL, "/kiosk/orb.js", "/kiosk/style.css", "/kiosk/index.html"];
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
  setInterval(loadTodos, 120000);
})();
