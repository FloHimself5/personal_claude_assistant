"use strict";
// Jarvis kiosk shell: pairing, status, plain-text chat. Same-origin requests only; the token lives in localStorage.
(function () {
  const API = "/api/v1";
  const KEY = "jarvis.kiosk.token";
  const LANG_KEY = "jarvis.kiosk.lang";
  const T = {
    en: {
      hint: "Enter the one-time kiosk code.", pair: "Pair", send: "Send", msg: "Message",
      ready: "ready", notready: "server not ready", unreach: "server not reachable", notpaired: "not paired",
      badcode: "Invalid or expired code.", other: "DE",
    },
    de: {
      hint: "Einmal-Code des Kiosks eingeben.", pair: "Koppeln", send: "Senden", msg: "Nachricht",
      ready: "bereit", notready: "Server nicht bereit", unreach: "Server nicht erreichbar", notpaired: "nicht gekoppelt",
      badcode: "Code ungueltig oder abgelaufen.", other: "EN",
    },
  };
  const $ = (id) => document.getElementById(id);
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode: stays unpaired after reload */ } },
    del(k) { try { localStorage.removeItem(k); } catch (e) { /* ignore */ } },
  };
  let lang = (new URLSearchParams(location.search).get("lang") || store.get(LANG_KEY) || "en").toLowerCase();
  if (lang !== "de") lang = "en";
  let token = store.get(KEY);
  let lastEvent = 0;
  let streamRun = 0;
  const seen = new Map();

  function t(k) { return T[lang][k]; }
  function applyLang() {
    document.documentElement.lang = lang;
    $("pair-hint").textContent = t("hint");
    $("pair-go").textContent = t("pair");
    $("chat-send").textContent = t("send");
    $("chat-text").setAttribute("aria-label", t("msg"));
    $("lang").textContent = t("other");
  }
  function show(which) {
    $("pair").hidden = which !== "pair";
    $("home").hidden = which !== "home";
  }
  function setState(text, cls) {
    const s = $("state");
    s.textContent = text;
    s.className = "state " + (cls || "");
  }
  function banner(text) {
    $("banner").hidden = !text;
    $("banner").textContent = text || "";
  }
  async function api(path, opts) {
    const o = Object.assign({}, opts);
    o.headers = Object.assign({}, o.headers, token ? { Authorization: "Bearer " + token } : {});
    const r = await fetch(API + path, o);
    if (r.status === 401) { unpair(); throw new Error("unauthorized"); }
    return r;
  }
  function unpair() {
    token = null;
    streamRun++;
    store.del(KEY);
    show("pair");
    $("pair-error").textContent = t("notpaired");
  }

  // ---- pairing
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

  // ---- chat
  function render(m) {
    if (!m || m.id == null) return;
    let li = seen.get(m.id);
    if (!li) {
      li = document.createElement("li");
      li.className = m.role === "user" ? "user" : "bot";
      seen.set(m.id, li);
      $("log").appendChild(li);
    }
    li.textContent = m.text || "";
    $("log").scrollTop = $("log").scrollHeight;
  }
  async function loadHistory() {
    const r = await api("/messages?limit=30");
    if (!r.ok) return;
    ((await r.json()).messages || []).forEach(render);
  }
  async function stream(run) {
    while (run === streamRun && token) {
      try {
        const r = await api("/events?last_event_id=" + lastEvent);
        if (!r.ok || !r.body) throw new Error("events " + r.status);
        banner("");
        const rd = r.body.getReader();
        const dec = new TextDecoder();
        let buf = "";
        while (run === streamRun) {
          const { value, done } = await rd.read();
          if (done) break;
          buf += dec.decode(value, { stream: true });
          let i;
          while ((i = buf.indexOf("\n\n")) >= 0) {
            handle(buf.slice(0, i));
            buf = buf.slice(i + 2);
          }
        }
      } catch (e) {
        if (run === streamRun) banner(t("unreach"));
      }
      await new Promise((res) => setTimeout(res, 2000));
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
  $("chat-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const text = $("chat-text").value.trim();
    if (!text) return;
    $("chat-text").value = "";
    try {
      const r = await api("/chat", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: text, lang: lang, client_msg_id: "k" + Date.now() }),
      });
      if (!r.ok) banner(t("notready"));
    } catch (e) {
      banner(t("unreach"));
    }
  });
  $("lang").addEventListener("click", () => {
    lang = lang === "de" ? "en" : "de";
    store.set(LANG_KEY, lang);
    applyLang();
  });

  // ---- status
  async function poll() {
    if (!token) return;
    try {
      const r = await api("/status");
      const s = r.ok ? await r.json() : null;
      if (s && s.ready) setState(t("ready"), "ok");
      else setState(t("notready"), "bad");
    } catch (e) {
      if (token) setState(t("unreach"), "bad");
    }
  }
  function start() {
    show("home");
    setState("...", "");
    poll();
    loadHistory().catch(() => {});
    stream(++streamRun);
  }
  applyLang();
  if (token) start(); else show("pair");
  setInterval(poll, 15000);
})();
