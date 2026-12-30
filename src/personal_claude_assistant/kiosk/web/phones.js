"use strict";
// "Find a phone" on the household's kiosk (findphone/kiosk_feature.py): the row in Settings, whose phone, and how the
// call stands. The page only asks; that person's own Jarvis decides and rings. Pure parts (agoText, viewOf) run under
// node: tests/js/phones_test.js. The browser part is create(hooks); app.js passes its helpers.
(function (root) {
  const CHOOSE_MS = 60000; // nobody chose: close
  const DONE_MS = 20000; // how it ended stays this long (a pause: until one can ring again)
  const POLL_MS = 2000; // while a call runs, also without the live event
  const ACTIVE = ["asked", "ringing"];

  const STRINGS = {
    en: {
      ph_find: "Find a phone", ph_open: "Choose", ph_whose: "Whose phone?", ph_of: "%s's phone", ph_none: "No phone can be rung from here.",
      ph_asked: "Calling ...", ph_ringing: "Ringing", ph_left: "It stops by itself in %s s.", ph_stopped: "Quiet again", ph_unreachable: "Not reachable",
      ph_unreachable_note: "It is not ringing.", ph_seen: "Last seen %s.", ph_off: "Cannot be rung from here", ph_pause: "It rang a moment ago", ph_limit: "It rang very often in the last hour",
      ph_wait: "Again in %s.", ph_stop: "Stop", ph_again: "Ring again", ph_retry: "Try again", ph_other: "Other phone", ph_fail: "That did not work.",
      ph_sec: "%s s", ph_min: "%s min", ph_now: "a moment ago", ph_ago_min: "%s min ago", ph_ago_h: "%s h ago", ph_ago_d: "%s days ago",
    },
    de: {
      ph_find: "Handy finden", ph_open: "Auswählen", ph_whose: "Wessen Handy?", ph_of: "Handy von %s", ph_none: "Von hier aus kann kein Handy klingeln.",
      ph_asked: "Ich rufe ...", ph_ringing: "Es klingelt", ph_left: "Hört in %s s von selbst auf.", ph_stopped: "Wieder still", ph_unreachable: "Nicht erreichbar",
      ph_unreachable_note: "Es klingelt nicht.", ph_seen: "Zuletzt gesehen %s.", ph_off: "Kann von hier aus nicht klingeln", ph_pause: "Wurde gerade erst gerufen", ph_limit: "Hat in der letzten Stunde sehr oft geklingelt",
      ph_wait: "Wieder in %s.", ph_stop: "Stopp", ph_again: "Noch einmal", ph_retry: "Noch einmal", ph_other: "Anderes Handy", ph_fail: "Das hat nicht geklappt.",
      ph_sec: "%s s", ph_min: "%s Min", ph_now: "gerade eben", ph_ago_min: "vor %s Min", ph_ago_h: "vor %s Std", ph_ago_d: "vor %s Tagen",
    },
  };

  /** Seconds since a phone was last seen, in words (the same steps as kiosk_texts.ago). */
  function agoText(seconds, t) {
    const m = Math.floor(Math.max(0, seconds) / 60);
    if (m < 2) return t("ph_now");
    if (m < 120) return t("ph_ago_min").replace("%s", m);
    if (m < 48 * 60) return t("ph_ago_h").replace("%s", Math.floor(m / 60));
    return t("ph_ago_d").replace("%s", Math.floor(m / 1440));
  }
  /** What the dialog shows for a person: {head, note, button: "stop" | "again" | "retry" | ""}. `p.left` and `p.wait` in seconds from now. */
  function viewOf(p, now, t) {
    const wait = () => t("ph_wait").replace("%s", p.wait < 100 ? t("ph_sec").replace("%s", Math.max(1, p.wait)) : t("ph_min").replace("%s", Math.ceil(p.wait / 60)));
    switch (p.state) {
      case "asked": return { head: t("ph_asked"), note: "", button: "stop" };
      case "ringing": return { head: t("ph_ringing"), note: t("ph_left").replace("%s", Math.max(0, p.left)), button: "stop" };
      case "stopped": return { head: t("ph_stopped"), note: "", button: "again" };
      case "unreachable": return { head: t("ph_unreachable"), note: t("ph_unreachable_note") + (p.seen ? " " + t("ph_seen").replace("%s", agoText(now - p.seen, t)) : ""), button: "retry" };
      case "off": return { head: t("ph_off"), note: "", button: "" };
      case "pause": case "limit":
        if (p.wait <= 0) return { head: t("ph_" + p.state), note: "", button: "again" };
        return { head: t("ph_" + p.state), note: wait(), button: "" };
      default: return { head: "", note: "", button: "again" };
    }
  }

  // hooks: api(path, opts), t(key), el(tag, cls, text), button(label, cls, onclick), wake()
  function create(h) {
    const $ = (id) => document.getElementById(id);
    const t = h.t;
    let people = [];
    let skew = 0; // the server's clock minus ours, seconds
    let at = 0; // when `people` came (ms), for the seconds in between
    let who = ""; // the person whose call is shown; "" = choose
    let last = ""; // what is drawn: a redraw under a finger would swallow the tap
    let failed = false;
    let closeTimer = 0;
    let pollTimer = 0;
    let tick = 0;
    let seq = 0;

    const isOpen = () => !$("phones").hidden;
    const shown = () => people.find((p) => p.id === who);
    const active = () => people.some((p) => ACTIVE.indexOf(p.state) >= 0);

    async function ask(opts) {
      const n = ++seq;
      const r = await h.api("/kiosk/phones", Object.assign({ quiet: true, cache: "no-store" }, opts));
      if (!r.ok) throw new Error("phones " + r.status);
      const j = await r.json();
      if (n !== seq) return; // an older answer
      people = Array.isArray(j.people) ? j.people : [];
      skew = Number(j.now) - Date.now() / 1000 || 0;
      at = Date.now();
    }
    async function check() { // the row shows only where the server offers it (household instance, share point "ring")
      try { await ask(); } catch (e) { people = []; }
      $("set-phones-row").hidden = !people.length;
    }
    async function refresh() {
      if (!isOpen()) return;
      try { await ask(); } catch (e) { /* the last state stays */ }
      draw();
    }
    function later(ms) {
      clearTimeout(closeTimer);
      closeTimer = setTimeout(close, ms);
    }
    function badge(p) {
      const b = h.el("i", "who", p.badge);
      b.style.setProperty("--who", p.color);
      b.style.setProperty("--whot", p.ink);
      b.setAttribute("aria-hidden", "true");
      return b;
    }
    async function act(id, action) {
      failed = false;
      who = id;
      const p = shown();
      if (p && action === "ring") p.state = "asked";
      draw();
      try {
        await ask({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ who: id, action: action }) });
      } catch (e) {
        failed = true;
        if (p && action === "ring") p.state = "";
      }
      draw();
    }
    function draw() {
      if (!isOpen()) return;
      const box = $("phones-body");
      const p = shown();
      const gone = Math.round((Date.now() - at) / 1000);
      const v = p && viewOf(Object.assign({}, p, { left: p.left - gone, wait: p.wait - gone }), Date.now() / 1000 + skew, t);
      clearInterval(pollTimer);
      if (active()) pollTimer = setInterval(refresh, POLL_MS);
      const state = JSON.stringify([t("close"), failed, p ? [p.id, p.state, v.button] : people.map((x) => [x.id, x.name, x.badge, x.state])]);
      if (state === last) { // only the seconds go on
        if (p && !failed) box.querySelector(".ph-note").textContent = v.note;
        return;
      }
      last = state; // the time to close starts when something new is shown
      clearTimeout(closeTimer);
      if (!p || ACTIVE.indexOf(p.state) < 0) later(p && p.state && p.state !== "pause" ? DONE_MS : CHOOSE_MS);
      box.textContent = "";
      const row = $("phones-btns");
      row.textContent = "";
      $("phones-title").textContent = p ? t("ph_of").replace("%s", p.name) : t("ph_whose");
      if (!p) {
        const list = h.el("div", "ph-people");
        people.forEach((x) => {
          const b = h.button("", "ph-one", () => (ACTIVE.indexOf(x.state) >= 0 ? open(x.id) : act(x.id, "ring")));
          b.append(badge(x), h.el("span", "", x.name));
          if (ACTIVE.indexOf(x.state) >= 0) b.appendChild(h.el("small", "", viewOf(x, 0, t).head));
          list.appendChild(b);
        });
        if (!people.length) list.appendChild(h.el("p", "muted", t("ph_none")));
        box.appendChild(list);
      } else {
        const line = h.el("div", "ph-state " + (p.state || "none"));
        const words = h.el("div", "ph-words");
        words.append(h.el("p", "ph-head", failed ? t("ph_fail") : v.head), h.el("p", "ph-note", failed ? "" : v.note));
        line.append(badge(p), words);
        box.appendChild(line);
        if (v.button === "stop") row.appendChild(h.button(t("ph_stop"), "ph-stop", () => act(p.id, "stop")));
        else if (v.button) row.appendChild(h.button(t("ph_" + v.button), "", () => act(p.id, "ring")));
        if (v.button !== "stop" && people.length > 1) row.appendChild(h.button(t("ph_other"), "", () => { who = ""; draw(); }));
      }
      row.appendChild(h.button(t("close"), "", close));
    }
    /** Open for one person ("" = choose). */
    function open(id) {
      h.wake();
      who = id || "";
      failed = false;
      last = "";
      $("phones").hidden = false;
      clearInterval(tick);
      tick = setInterval(() => { const p = shown(); if (p && (p.state === "ringing" || p.state === "pause")) draw(); }, 1000);
      draw();
      refresh();
    }
    function close() {
      clearTimeout(closeTimer);
      clearInterval(pollTimer);
      clearInterval(tick);
      $("phones").hidden = true;
    }
    $("set-phones").addEventListener("click", () => open(""));
    return { check, open, close, refresh, relabel: draw, busy: () => isOpen() && active() };
  }

  const api = { STRINGS, agoText, viewOf, create };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.JarvisPhones = api;
})(typeof window !== "undefined" ? window : globalThis);
