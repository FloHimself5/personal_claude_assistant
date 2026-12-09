/* PWA glue: service worker, offline banner, install button, push toggle. */
(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };

  // ---- relative times: refreshed in place, never via a panel swap
  function ago(ts) {
    var s = Math.max(0, Math.floor(Date.now() / 1000 - ts));
    if (s < 90) return "just now";
    if (s < 5400) return Math.round(s / 60) + " min ago";
    if (s < 172800) return Math.round(s / 3600) + " h ago";
    return Math.round(s / 86400) + " d ago";
  }
  function refreshTimes() {
    var els = document.querySelectorAll("time[data-ago][data-ts]");
    for (var i = 0; i < els.length; i++) {
      var t = ago(Number(els[i].getAttribute("data-ts")));
      if (els[i].textContent !== t) els[i].textContent = t;
    }
  }
  setInterval(refreshTimes, 30000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) refreshTimes(); });

  // ---- scroll stability: hold a live panel refresh while the page is scrolling, keep panel height
  var lastScroll = 0, deferred = {}, flushTimer = null;
  window.addEventListener("scroll", function () {
    lastScroll = Date.now();
    clearTimeout(flushTimer);
    flushTimer = setTimeout(function () {
      var ids = Object.keys(deferred); deferred = {};
      ids.forEach(function (id) { var el = $(id); if (el && window.htmx) window.htmx.trigger(el, "sse:" + id.slice(2)); });
    }, 400);
  }, { passive: true });
  document.addEventListener("htmx:beforeRequest", function (e) {
    var el = e.detail && e.detail.elt;
    if (el && /^p-/.test(el.id || "") && e.detail.requestConfig.verb === "get" && Date.now() - lastScroll < 400) {
      deferred[el.id] = true;
      e.preventDefault();
    }
  });
  document.addEventListener("htmx:beforeSwap", function (e) {
    var el = e.detail && e.detail.target;
    if (el && /^p-/.test(el.id || "")) el.style.minHeight = el.offsetHeight + "px";
  });
  document.addEventListener("htmx:afterSwap", function (e) {
    var el = e.detail && e.detail.target;
    if (el && /^p-/.test(el.id || "")) { el.style.minHeight = ""; refreshTimes(); }
  });

  // ---- service worker
  var swReg = null;
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).then(function (r) { swReg = r; }).catch(function () {});
  }

  // ---- offline banner: browser offline, or SSE errors that persist
  var sseDown = false, sseTimer = null;
  function renderOffline() {
    var off = !navigator.onLine || sseDown;
    var b = $("offline-banner");
    if (b) b.hidden = !off;
    var s = $("live-state");
    if (s) s.textContent = off ? "offline" : "live";
  }
  window.addEventListener("online", renderOffline);
  window.addEventListener("offline", renderOffline);
  document.addEventListener("htmx:sseError", function () {
    if (!sseTimer) sseTimer = setTimeout(function () { sseDown = true; renderOffline(); }, 15000);
  });
  document.addEventListener("htmx:sseOpen", function () {
    clearTimeout(sseTimer); sseTimer = null; sseDown = false; renderOffline();
  });
  renderOffline();

  // ---- install button
  var standalone = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
  var deferred = null;
  window.addEventListener("beforeinstallprompt", function (e) {
    e.preventDefault();
    deferred = e;
    if (!standalone && $("install-btn")) $("install-btn").hidden = false;
  });
  window.addEventListener("appinstalled", function () {
    deferred = null;
    if ($("install-btn")) $("install-btn").hidden = true;
  });
  if ($("install-btn")) {
    $("install-btn").addEventListener("click", function () {
      if (!deferred) return;
      deferred.prompt();
      deferred.userChoice.finally(function () { deferred = null; $("install-btn").hidden = true; });
    });
  }

  // ---- push notifications
  var status = $("push-status"), toggle = $("push-toggle"), test = $("push-test");
  function say(t) { if (status) status.textContent = t; }
  function b64ToBytes(s) {
    var pad = "=".repeat((4 - (s.length % 4)) % 4);
    var raw = atob((s + pad).replace(/-/g, "+").replace(/_/g, "/"));
    return Uint8Array.from(raw, function (c) { return c.charCodeAt(0); });
  }
  function post(url, body) {
    return fetch(url, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  }
  function ready() { return navigator.serviceWorker.ready; }

  async function refresh() {
    if (!toggle) return;
    if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
      say("Not supported in this browser (needs HTTPS)."); return;
    }
    if (Notification.permission === "denied") { say("Blocked in browser settings."); return; }
    var sub = await (await ready()).pushManager.getSubscription();
    toggle.disabled = false;
    toggle.textContent = sub ? "Disable" : "Enable";
    toggle.classList.toggle("on", !!sub);
    test.disabled = !sub;
    say(sub ? "On for this device." : "Off.");
  }

  async function enable() {
    var perm = await Notification.requestPermission(); // only on click
    if (perm !== "granted") { say("Permission not granted."); return refresh(); }
    var key = (await (await fetch("/api/push/key", { credentials: "same-origin" })).json()).key;
    var reg = await ready();
    var sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(key) });
    var r = await post("/api/push/subscribe", { subscription: sub.toJSON(), label: navigator.userAgent.slice(0, 80) });
    if (!r.ok) { await sub.unsubscribe(); say("Server rejected the subscription."); }
  }

  async function disable() {
    var sub = await (await ready()).pushManager.getSubscription();
    if (sub) { await post("/api/push/unsubscribe", { endpoint: sub.endpoint }); await sub.unsubscribe(); }
  }

  if (toggle) {
    toggle.addEventListener("click", async function () {
      toggle.disabled = true;
      try {
        var sub = await (await ready()).pushManager.getSubscription();
        if (sub) await disable(); else await enable();
      } catch (e) { say("Failed: " + (e && e.message ? e.message : e)); }
      refresh();
    });
    test.addEventListener("click", async function () {
      test.disabled = true;
      try {
        var r = await post("/api/push/test");
        var j = r.ok ? await r.json() : { sent: 0 };
        say(j.sent ? "Test sent." : "Nothing delivered.");
      } catch (e) { say("Failed to send test."); }
      setTimeout(refresh, 2000);
    });
    refresh();
  }
})();
