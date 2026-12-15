/* Jarvis dashboard service worker; the server fills in the version hash and the precache list. */
const VERSION = "__VERSION__";
const CACHE = "jarvis-shell-" + VERSION;
const PANELS = "jarvis-panels-" + VERSION;
const SHELL = __SHELL__;
const NEVER = ["/events", "/api/", "/actions/", "/login", "/files"]; // live, API, mutations, auth, files: never cached

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE && k !== PANELS).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

async function networkFirst(request, cacheName, key, keep = true) {
  const cache = await caches.open(cacheName);
  try {
    const res = await fetch(request);
    if (res.ok && keep) cache.put(key || request, res.clone());
    return res;
  } catch (err) {
    const hit = await cache.match(key || request);
    if (hit) return hit;
    throw err;
  }
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (NEVER.some((p) => url.pathname === p || url.pathname.startsWith(p.endsWith("/") ? p : p + "/"))) return;
  if (url.pathname === "/sw.js") return;

  if (req.mode === "navigate") {
    // Only the start page is kept for offline use. Other pages (expenses, health data, task reports, the
    // vault page) are never written to the cache; offline they fall back to the kept start page.
    const page = url.pathname === "/" ? networkFirst(req, CACHE, "/") : fetch(req).catch(async (err) => {
      const hit = await caches.match("/");
      if (hit) return hit;
      throw err;
    });
    event.respondWith(page.catch(async () => (await caches.match("/offline")) || Response.error()));
    return;
  }
  if (url.pathname.startsWith("/panel/")) {
    event.respondWith(networkFirst(req, PANELS));
    return;
  }
  if (url.pathname.startsWith("/static/") || url.pathname === "/offline") {
    event.respondWith(caches.match(req).then((hit) => hit || fetch(req)));
  }
});

self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (e) { data = { body: event.data && event.data.text() }; }
  event.waitUntil(
    self.registration.showNotification(data.title || "Jarvis", {
      body: data.body || "",
      icon: "/static/icons/icon-192.png",
      badge: "/static/icons/icon-192.png",
      tag: data.tag || undefined,
      data: { url: data.url || "/" },
    })
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = new URL((event.notification.data && event.notification.data.url) || "/", self.location.origin).href;
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((list) => {
      for (const c of list) {
        if (new URL(c.url).origin === self.location.origin && "focus" in c) {
          return c.focus().then((f) => (f && "navigate" in f ? f.navigate(target) : f));
        }
      }
      return self.clients.openWindow(target);
    })
  );
});
