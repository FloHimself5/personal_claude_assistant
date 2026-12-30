"use strict";
// The room picture in the lights panel (optional; kiosk/rooms.py serves it from the instance's private data folder).
// A room = one base picture by day, one by night, and one picture per lamp that holds only that lamp's light. The page
// adds the pictures of the lamps that are on, so any mix works. A lamp is a light or a plug named as in Jarvis; it is
// switched through the same calls as the lists, with the same confirmation for critical plugs, and always shows the
// state the devices report. Pure logic (state lookup, opacity, day or night) runs under node: tests/js/room_test.js.
(function (root) {
  const PENDING_MS = 6000; // after a tap the wanted state shows until the device reports it, at most this long
  const RESTART_MS = 3000; // a device in standby is started by cutting its plug for this long
  const START_MS = 25000; // and may take this long until it draws power
  const FRESH_MS = 15000; // an older state is not shown when the room opens again
  const STRINGS = {
    en: { room_alt: "Picture of the room: %s", room_alloff: "All off", room_allon: "All on", room_lights: "Lights", room_plugs: "Plugs", room_wait: "Loading the picture ...", room_nopic: "The picture cannot be shown right now." },
    de: { room_alt: "Bild des Raums: %s", room_alloff: "Alles aus", room_allon: "Alles an", room_lights: "Licht", room_plugs: "Steckdosen", room_wait: "Das Bild lädt ...", room_nopic: "Das Bild kann gerade nicht gezeigt werden." },
  };
  const norm = (s) => String(s == null ? "" : s).trim().toLowerCase().replace(/\s+/g, " ");

  /** The light a name means: a room, zone, group or alias first, then a single lamp. null when there is none. */
  function findLight(home, name) {
    const want = norm(name);
    const groups = (home && home.groups) || [];
    const g = groups.find((x) => x && x.grouped_light && norm(x.name) === want);
    if (g) return { type: "grouped_light", id: g.grouped_light, on: !!g.on, brightness: g.brightness };
    const single = groups.reduce((all, x) => all.concat((x && x.lights) || []), []).concat((home && home.other_lights) || []);
    const l = single.find((x) => x && x.id && norm(x.name) === want);
    return l ? { type: "light", id: l.id, on: !!l.on, brightness: l.brightness } : null;
  }
  /** The state of a lamp {known, reachable, on, level 0..1, critical, light?}. home / plugs null = that feed failed. */
  function lampState(lamp, home, plugs) {
    const none = { known: false, reachable: false, on: false, level: 0, critical: false };
    if (lamp.kind === "plug") {
      const p = (plugs || []).find((x) => x && norm(x.name) === norm(lamp.target));
      if (!p) return none;
      const ok = p.reachable !== false;
      if (ok && p.on && lamp.standby_w > 0 && p.power_w != null && p.power_w < lamp.standby_w) {
        return { known: true, reachable: true, on: false, level: 0, critical: !!p.critical, plug: p.name, standby: true };
      }
      return { known: true, reachable: ok, on: ok && !!p.on, level: ok && p.on ? 1 : 0, critical: !!p.critical, plug: p.name };
    }
    const l = findLight(home, lamp.target);
    if (!l) return none;
    const part = l.brightness == null ? 1 : 0.4 + 0.6 * Math.max(0, Math.min(100, l.brightness)) / 100;
    return { known: true, reachable: true, on: l.on, level: l.on ? part : 0, critical: false, light: l };
  }
  /** By the sun when the glance knows it, else by the clock (7 to 19). */
  function isDay(sun, hour) {
    if (sun && typeof sun.is_day === "boolean") return sun.is_day;
    return hour >= 7 && hour < 19;
  }
  function layerOpacity(layer, level, day) { return Math.round(level * (day ? layer.day_opacity : 1) * 1000) / 1000; }
  /** The state to draw: the wanted one while the device has not caught up yet. */
  function withPending(st, want, now) {
    if (!want || now > want.until || st.on === want.on) return st;
    return Object.assign({}, st, { on: want.on, level: want.on ? st.level || 1 : 0 });
  }

  // h: {api, t, sun(), plugSet(name, on, confirm), lightSet(payload), fail(), refresh()}
  function create(h) {
    let rooms = [];
    let feeds = { home: undefined, plugs: undefined };
    let fedAt = 0; // when the devices last answered
    const starting = new Set(); // plugs being restarted right now
    let view = null; // {id, box, layers, switches, day, dusk}
    const wants = new Map(); // "room/index" -> {on, until}
    const pictures = new Map(); // "room/file" -> Promise<object URL>
    const el = (tag, cls, text) => {
      const e = document.createElement(tag);
      if (cls) e.className = cls;
      if (text != null) e.textContent = text;
      return e;
    };
    async function load() {
      try {
        const r = await h.api("/kiosk/rooms", { quiet: true });
        if (!r.ok) return;
        const list = (await r.json()).rooms;
        const next = Array.isArray(list) ? list.filter((x) => x && x.id && x.dusk && Array.isArray(x.lamps)) : [];
        if (JSON.stringify(next) === JSON.stringify(rooms)) return;
        rooms = next;
        pictures.forEach((p) => p.then((u) => URL.revokeObjectURL(u), () => {}));
        pictures.clear();
        view = null;
      } catch (e) { /* offline: keep what is known */ }
    }
    function picture(room, file) {
      const key = room.id + "/" + file;
      if (!pictures.has(key)) {
        const p = h.api("/kiosk/rooms/" + encodeURIComponent(room.id) + "/" + encodeURIComponent(file), { quiet: true })
          .then((r) => { if (!r.ok) throw new Error("picture " + r.status); return r.blob(); })
          .then((b) => URL.createObjectURL(b));
        p.catch(() => pictures.delete(key)); // try again next time
        pictures.set(key, p);
      }
      return pictures.get(key);
    }
    const isWaiting = () => feeds.home === undefined && feeds.plugs === undefined;
    const stateOf = (room, i) => withPending(lampState(room.lamps[i], feeds.home, feeds.plugs), wants.get(room.id + "/" + i), Date.now());

    function paint() {
      if (!view) return;
      const { room, layers, switches } = view;
      const day = !!room.day && isDay(h.sun(), new Date().getHours());
      if (view.day) view.day.style.opacity = day ? "1" : "0";
      view.dusk.style.opacity = day ? "0" : "1";
      view.always.forEach((x) => { x.img.style.opacity = String(layerOpacity(x.layer, 1, day)); });
      const waiting = isWaiting();
      room.lamps.forEach((lamp, i) => {
        const st = stateOf(room, i);
        const s = switches[i];
        layers[i].style.opacity = String(layerOpacity(lamp, st.level, day));
        s.b.classList.toggle("on", st.on);
        s.b.classList.toggle("gone", !st.reachable && !waiting);
        s.b.disabled = !st.reachable;
        s.b.setAttribute("aria-pressed", String(st.on));
        if (!st.on || !st.critical) delete s.b.dataset.sure;
        s.sub.textContent = waiting ? "" : !st.reachable ? h.t("unreachDev") : s.b.dataset.sure ? h.t("confirmOff") : st.on ? h.t("on") : h.t("off");
      });
      if (h.painted) h.painted(); // the "All off / All on" label says at once what the next press does
    }
    async function set(room, i, on, sure) {
      const st = stateOf(room, i);
      if (!st.reachable || st.on === on || (st.plug && starting.has(st.plug))) return;
      const restart = on && st.standby;
      if (restart && st.critical) return; // never cut a critical plug on the way
      const key = room.id + "/" + i;
      const slow = on && st.plug && room.lamps[i].standby_w > 0; // it draws power only some seconds later
      wants.set(key, { on, until: Date.now() + (slow ? START_MS : PENDING_MS) });
      paint();
      try {
        if (restart) {
          starting.add(st.plug);
          try {
            await h.plugSet(st.plug, false, false);
            await new Promise((done) => setTimeout(done, RESTART_MS));
            await h.plugSet(st.plug, true, false);
          } finally { starting.delete(st.plug); }
        } else if (st.plug) await h.plugSet(st.plug, on, !!sure);
        else await h.lightSet({ action: "light", type: st.light.type, id: st.light.id, on });
      } catch (e) {
        wants.delete(key);
        paint();
        h.fail(e);
      }
    }
    async function flip(room, i) {
      const st = stateOf(room, i);
      const b = view && view.switches[i].b;
      if (st.on && st.critical && b && !b.dataset.sure) { b.dataset.sure = "1"; paint(); return; }
      await set(room, i, !st.on, st.critical);
      h.refresh();
    }
    function anyOn(room) { return room.lamps.some((_, i) => { const s = stateOf(room, i); return s.on && !s.critical; }); }
    async function all(id) { // everything in the picture off, or on when nothing is; critical plugs keep their state
      const room = rooms.find((x) => x.id === id);
      if (!room) return;
      const on = !anyOn(room);
      await Promise.all(room.lamps.map((_, i) => (stateOf(room, i).critical ? null : set(room, i, on))));
      h.refresh();
    }
    /** Draw the room into `body` (kept and only repainted while it is already there). */
    function show(body, id) {
      const room = rooms.find((x) => x.id === id);
      if (!room) return false;
      if (view && view.room === room && view.box.parentNode === body) { paint(); return true; }
      body.textContent = "";
      const box = el("div", "roompic");
      box.setAttribute("role", "img");
      box.setAttribute("aria-label", h.t("room_alt").replace("%s", room.name));
      const note = el("p", "muted roomnote", h.t("room_wait"));
      box.appendChild(note);
      const img = (cls) => { const n = el("img", cls); n.alt = ""; n.draggable = false; n.style.opacity = "0"; box.appendChild(n); return n; };
      const v = { room, box, day: room.day ? img("base") : null, dusk: img("base"), always: room.always.map((layer) => ({ layer, img: img("glow") })) };
      v.layers = room.lamps.map(() => img("glow"));
      const row = el("div", "roomsw");
      row.style.setProperty("--n", String(Math.max(1, Math.min(4, room.lamps.length))));
      v.switches = room.lamps.map((lamp, i) => {
        const b = el("button", "rsw");
        b.type = "button";
        const sub = el("span", "sub");
        b.append(el("span", "nm", lamp.name), sub);
        b.addEventListener("click", () => flip(room, i));
        row.appendChild(b);
        return { b, sub };
      });
      body.append(box, row);
      view = v;
      paint();
      const jobs = [[v.dusk, room.dusk]].concat(v.day ? [[v.day, room.day]] : [], v.always.map((x) => [x.img, x.layer.image]), room.lamps.map((l, i) => [v.layers[i], l.image]));
      Promise.all(jobs.map(([n, file]) => picture(room, file).then((u) => { n.src = u; return n.decode ? n.decode() : null; })))
        .then(() => { note.remove(); box.classList.add("ready"); }, () => { note.textContent = h.t("room_nopic"); });
      return true;
    }
    return {
      load, show, paint, all,
      list: () => rooms.map((r) => ({ id: r.id, name: r.name })),
      anyOn(id) { const r = rooms.find((x) => x.id === id); return !!r && anyOn(r); },
      waiting: isWaiting,
      /** Names of the lamps in the picture that are lights, not plugs. */
      lights(id) { const r = rooms.find((x) => x.id === id); return r ? r.lamps.filter((l) => l.kind !== "plug").map((l) => l.target) : []; },
      /** The room is opened: forget a state from an earlier visit, so a button never acts on it. */
      open() { if (Date.now() - fedAt > FRESH_MS) feeds = { home: undefined, plugs: undefined }; },
      feed(home, plugs) { if (home !== undefined || plugs !== undefined) fedAt = Date.now(); if (home !== undefined) feeds.home = home; if (plugs !== undefined) feeds.plugs = plugs; paint(); },
      close() { view = null; },
    };
  }

  const api = { findLight, lampState, isDay, layerOpacity, withPending, create, STRINGS, PENDING_MS };
  root.JarvisRoom = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
