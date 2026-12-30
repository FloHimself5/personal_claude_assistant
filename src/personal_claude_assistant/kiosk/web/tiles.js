"use strict";
// Kiosk home tiles, round two of the Bento review: rearrange the tiles (long-press, then drag; the order is kept in
// localStorage), the Weather panel's day pager (swipe / arrows / keys), the guest Wi-Fi QR overlay (Settings) and the
// instant tile refresh after a reply. Pure logic (order merge and moves, press / swipe classification, day stepping,
// the QR SVG whitelist, the refresh planner) runs under node: tests/js/tiles_test.js. The browser part is
// create(hooks); app.js passes its helpers (api, renderTiles, calm, ...), nothing is duplicated.
(function (root) {
  const ORDER_KEY = "jarvis.kiosk.tiles.order"; // JSON array of tile ids (data-panel), hidden tiles included
  const LONG_MS = 600; // a press this long without moving enters edit mode and lifts the tile
  const SLOP_PX = 10; // a finger that moves this far is not a long-press (or, in edit mode, starts a drag)
  const EDIT_IDLE_MS = 60000; // edit mode ends after this long without a touch on the grid
  const FLIP_MS = 240;
  const SWIPE_PX = 60; // a horizontal swipe longer than this changes the weather day
  const MAX_DAYS = 7;
  const MAX_HOURS = 8; // hour columns that fit the panel
  const REFRESH_GAP_MS = 800; // replies in a burst: one refresh now, one at the end of the gap
  const REFRESH_LATE_MS = 2500; // and one more when devices have reported their new state
  const PASS_MS = 20000; // the Wi-Fi password shows this long
  const WIFI_MS = 60000; // the Wi-Fi overlay closes by itself
  const MAX_SVG = 400000;

  const STRINGS = {
    en: {
      tiles_done: "Done", set_tiles: "Tile layout", set_tiles_reset: "Reset tile layout",
      wx_today: "Today", wx_tomorrow: "Tomorrow", wx_prev: "Previous day", wx_next: "Next day", wx_hours_day: "Through the day",
      wifi: "Guest Wi-Fi", wifi_show: "Show QR", wifi_title: "Guest Wi-Fi", wifi_scan: "Scan with the phone camera to join.",
      wifi_net: "Network", wifi_pass: "Password", wifi_pass_show: "Show password", wifi_pass_hide: "Hide password",
      wifi_open: "Open network, no password.", wifi_err: "The QR code cannot be shown right now.",
    },
    de: {
      tiles_done: "Fertig", set_tiles: "Kachel-Anordnung", set_tiles_reset: "Anordnung zurücksetzen",
      wx_today: "Heute", wx_tomorrow: "Morgen", wx_prev: "Vorheriger Tag", wx_next: "Nächster Tag", wx_hours_day: "Im Tagesverlauf",
      wifi: "Gäste-WLAN", wifi_show: "QR zeigen", wifi_title: "Gäste-WLAN", wifi_scan: "Mit der Handykamera scannen und verbinden.",
      wifi_net: "Netzwerk", wifi_pass: "Passwort", wifi_pass_show: "Passwort zeigen", wifi_pass_hide: "Passwort verbergen",
      wifi_open: "Offenes Netz, kein Passwort.", wifi_err: "Der QR-Code kann gerade nicht gezeigt werden.",
    },
  };

  // ---------- tile order (pure)
  /** The saved order from localStorage text: an array of strings, else []. */
  function parseOrder(raw) {
    try {
      const v = JSON.parse(raw || "[]");
      return Array.isArray(v) ? v.filter((x) => typeof x === "string") : [];
    } catch (e) { return []; }
  }
  /** Saved order applied to the tiles the page has: unknown ids dropped, duplicates once, new tiles at the end. */
  function mergeOrder(saved, ids) {
    const known = new Set(ids);
    const out = [];
    (saved || []).forEach((id) => { if (known.has(id) && out.indexOf(id) < 0) out.push(id); });
    ids.forEach((id) => { if (out.indexOf(id) < 0) out.push(id); });
    return out;
  }
  /** Move tile `id` to position `to` among the VISIBLE tiles; hidden tiles keep their place in the order. */
  function moveTile(order, visible, id, to) {
    const vis = new Set(visible);
    if (!vis.has(id) || order.indexOf(id) < 0) return order.slice();
    const shown = order.filter((x) => vis.has(x) && x !== id);
    shown.splice(Math.max(0, Math.min(shown.length, to | 0)), 0, id);
    let i = 0;
    return order.map((x) => (vis.has(x) ? shown[i++] : x));
  }
  /** At most `max` to-dos in their order: first an equal share for everybody (`who`), then the rest as it comes
   * (the same rule as the server's `fair` in todos/wall.py, here for the few lines of a tile). */
  function fairPick(items, max) {
    if (items.length <= max) return items.slice();
    const share = Math.floor(max / new Set(items.map((x) => x.who)).size);
    const taken = new Map();
    const keep = new Set();
    items.forEach((x, i) => {
      const n = taken.get(x.who) || 0;
      if (n < share) { taken.set(x.who, n + 1); keep.add(i); }
    });
    for (let i = 0; i < items.length && keep.size < max; i++) keep.add(i);
    return items.filter((x, i) => keep.has(i));
  }
  /** How many due to-dos are not listed: number at the top = listed + this, on the tile and in the panel. The slipped
   * ones are never in either; they are named on their own. */
  function todoRest(total, listed) { return Math.max(0, (total || 0) - listed); }
  /** Sizes by place for n visible tiles: one wide, then rows of two halves and three small ones, no hole for any n.
   * heights = the share of each row. Because the size belongs to the place, a tile dragged elsewhere takes it over. */
  function tileSizes(n) {
    const plans = { 0: [], 1: [1], 2: [1, 1], 3: [1, 2], 4: [1, 3], 5: [1, 2, 2], 6: [1, 2, 3] };
    const rows = plans[n] || [1, 2].concat(Array(Math.floor((n - 3) / 3)).fill(3), (n - 3) % 3 ? [(n - 3) % 3] : []);
    const name = { 1: "wide", 2: "half", 3: "small" };
    const high = { 1: 1.12, 2: 1, 3: 0.72 };
    return { sizes: rows.reduce((all, k) => all.concat(Array(k).fill(name[k])), []), heights: rows.map((k) => high[k]) };
  }
  /** The slot under a point: the rect that contains it, else the one with the nearest centre. */
  function slotAt(rects, x, y) {
    let best = -1;
    let bestD = Infinity;
    rects.forEach((r, i) => {
      if (x >= r.left && x < r.left + r.width && y >= r.top && y < r.top + r.height) { best = i; bestD = -1; return; }
      if (bestD < 0) return;
      const d = Math.hypot(x - (r.left + r.width / 2), y - (r.top + r.height / 2));
      if (d < bestD) { bestD = d; best = i; }
    });
    return best;
  }

  /**
   * One finger on a tile: "press" (still deciding), "long" (held LONG_MS without moving: lift it), "moved" (moved
   * before that: not ours, the browser's tap / nothing), "drag" (moving after the lift, or at once in edit mode).
   * up() gives the outcome: "tap", "long", "drop" or "moved".
   */
  class Press {
    constructor(editing, longMs, slop) {
      this.editing = !!editing;
      this.longMs = longMs == null ? LONG_MS : longMs;
      this.slop = slop == null ? SLOP_PX : slop;
      this.state = "idle";
    }
    down(t, x, y) { this.t0 = t; this.x0 = x; this.y0 = y; this.state = "press"; return this.state; }
    move(t, x, y) {
      const far = Math.hypot(x - this.x0, y - this.y0) >= this.slop;
      if (this.state === "press") {
        this.tick(t);
        if (this.state === "press" && far) this.state = this.editing ? "drag" : "moved";
      }
      if (this.state === "long" && far) this.state = "drag";
      return this.state;
    }
    tick(t) {
      if (this.state === "press" && t - this.t0 >= this.longMs) this.state = "long";
      return this.state;
    }
    up(t) {
      this.tick(t);
      const s = this.state;
      this.state = "idle";
      return s === "press" ? "tap" : s === "drag" ? "drop" : s;
    }
  }

  // ---------- weather days (pure)
  /** Horizontal swipe: "next" (to the left), "prev" (to the right) or "none" (short, or more vertical than not). */
  function classifySwipe(dx, dy, min) {
    const lim = min == null ? SWIPE_PX : min;
    if (!(Math.abs(dx) > lim) || Math.abs(dx) <= Math.abs(dy) * 1.2) return "none";
    return dx < 0 ? "next" : "prev";
  }
  function clampDay(i, count) { return Math.max(0, Math.min(Math.max(0, (count | 0) - 1), i | 0)); }
  /** One step; `bounce` when the step would leave the range (no days before today, none after the last). */
  function stepDay(index, dir, count) {
    const i = clampDay(index, count);
    if (dir !== "next" && dir !== "prev") return { index: i, bounce: false };
    const want = i + (dir === "next" ? 1 : -1);
    if (want < 0 || want >= count) return { index: i, bounce: true };
    return { index: want, bounce: false };
  }
  /** The usable forecast days: objects with a YYYY-MM-DD date, at most 7, in the order sent (index 0 = today). */
  function usableDays(days) {
    if (!Array.isArray(days)) return [];
    return days.filter((d) => d && typeof d === "object" && /^\d{4}-\d{2}-\d{2}$/.test(String(d.date || ""))).slice(0, MAX_DAYS);
  }
  /** At most `max` hour columns, evenly spread over the day. */
  function sampleHours(hours, max) {
    const list = Array.isArray(hours) ? hours.filter((h) => h && typeof h === "object") : [];
    const m = max || MAX_HOURS;
    if (list.length <= m) return list;
    const step = Math.ceil(list.length / m);
    return list.filter((_, i) => i % step === 0).slice(0, m);
  }
  /** "Today", "Tomorrow", then the weekday and the date in the page language. */
  function dayLabel(day, index, lang) {
    const S = STRINGS[lang === "de" ? "de" : "en"];
    if (index === 0) return S.wx_today;
    if (index === 1) return S.wx_tomorrow;
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String((day && day.date) || ""));
    if (!m) return "";
    const d = new Date(+m[1], +m[2] - 1, +m[3]);
    return d.toLocaleDateString(lang === "de" ? "de-DE" : "en-GB", { weekday: "long", day: "numeric", month: "short" });
  }

  // ---------- the guest Wi-Fi QR: a whitelist for the server's SVG (pure; works on any DOM-like tree)
  const SVG_TAGS = new Set(["svg", "rect", "path"]);
  const NUM = /^\d+(\.\d+)?(px|%)?$/;
  const SVG_ATTRS = {
    xmlns: (v) => /\/2000\/svg$/.test(v),
    viewBox: (v) => /^[\d.\s,-]+$/.test(v),
    width: (v) => NUM.test(v),
    height: (v) => NUM.test(v),
    x: (v) => NUM.test(v),
    y: (v) => NUM.test(v),
    d: (v) => /^[MmHhVvLlZz\d.,\s-]*$/.test(v),
    fill: (v) => /^(#[\da-f]{3,8}|none|black|white)$/i.test(v),
    "shape-rendering": (v) => /^[a-z-]+$/i.test(v),
    transform: (v) => /^(translate|scale)\([\d.,\s-]+\)$/.test(v),
    role: (v) => v === "img",
    "aria-label": (v) => /^[\w\s.,-]{0,80}$/.test(v),
  };
  /** True when the tree is <svg> with only <rect>/<path> below it and only whitelisted attributes and values. */
  function checkSvg(node) {
    if (!node || node.nodeType !== 1 || node.localName !== "svg") return false;
    return svgOk(node, 0);
  }
  function svgOk(n, depth) {
    if (n.nodeType === 3) return !/\S/.test(n.nodeValue || ""); // whitespace between elements only
    if (n.nodeType !== 1 || depth > 3) return false; // comments, CDATA, processing instructions: no
    if (!SVG_TAGS.has(n.localName) || (depth === 0) !== (n.localName === "svg")) return false;
    for (const a of Array.from(n.attributes || [])) {
      const ok = Object.prototype.hasOwnProperty.call(SVG_ATTRS, a.name) && SVG_ATTRS[a.name](String(a.value));
      if (!ok) return false;
    }
    for (const c of Array.from(n.childNodes || [])) if (!svgOk(c, depth + 1)) return false;
    return true;
  }

  // ---------- instant refresh after a reply (pure planner; the timers live in create())
  /** trigger(now) -> {runNow, trailingAt, lateAt}: the first reply refreshes at once, more replies within the gap
   * fold into one refresh at the end of it, and one late refresh follows the LAST reply. done(now, kind) books a run. */
  class RefreshPlanner {
    constructor(gap, late) {
      this.gap = gap == null ? REFRESH_GAP_MS : gap;
      this.late = late == null ? REFRESH_LATE_MS : late;
      this.lastRun = -Infinity;
      this.trailingAt = null;
      this.lateAt = null;
    }
    trigger(now) {
      let runNow = false;
      if (this.trailingAt === null) {
        if (now - this.lastRun >= this.gap) { runNow = true; this.lastRun = now; } else this.trailingAt = this.lastRun + this.gap;
      }
      this.lateAt = now + this.late;
      return { runNow, trailingAt: this.trailingAt, lateAt: this.lateAt };
    }
    done(now, kind) {
      if (kind === "trailing") this.trailingAt = null;
      if (kind === "late") this.lateAt = null;
      this.lastRun = now;
    }
  }

  // ---------- browser part
  function create(h) {
    const $ = h.$;
    const grid = $("tiles");
    const tiles = () => Array.from(grid.querySelectorAll(".tile[data-panel]"));
    const idOf = (n) => n.getAttribute("data-panel");
    const DEFAULT = tiles().map(idOf);
    const now = () => Date.now();
    function applyOrder(order) {
      const byId = new Map(tiles().map((n) => [idOf(n), n]));
      order.forEach((id) => { const n = byId.get(id); if (n) grid.appendChild(n); });
    }
    applyOrder(mergeOrder(parseOrder(h.store.get(ORDER_KEY)), DEFAULT));

    // ----- rearrange: long-press lifts a tile, it follows the finger, the others make room (FLIP), drop settles it
    let editing = false;
    let editTimer = 0;
    let press = null; // {id, tile, p: Press, x, y, timer}
    let drag = null; // {id, tile, sx, sy, lx, ly, x, y}
    let swallowUntil = 0;
    function setEditing(on) {
      editing = on;
      grid.classList.toggle("editing", on);
      $("tiles-done").hidden = !on;
      clearTimeout(editTimer);
      if (on) editTimer = setTimeout(endEdit, EDIT_IDLE_MS);
    }
    function endEdit() {
      if (drag) drop();
      cancelPress();
      if (editing) setEditing(false);
    }
    function cancelPress() { if (press) clearTimeout(press.timer); press = null; }
    const visible = () => tiles().filter((n) => !n.hidden);
    function slots() {
      return visible().map((n) => ({ left: n.offsetLeft - grid.offsetLeft, top: n.offsetTop - grid.offsetTop, width: n.offsetWidth, height: n.offsetHeight }));
    }
    function follow() { // the lifted tile sits under the finger, wherever its slot is now
      const n = drag.tile;
      n.style.setProperty("--dx", Math.round(drag.x - drag.sx + drag.lx - n.offsetLeft) + "px");
      n.style.setProperty("--dy", Math.round(drag.y - drag.sy + drag.ly - n.offsetTop) + "px");
    }
    function flip(nodes, first) { // the moved tiles glide from where they were to their new slot
      const moved = [];
      nodes.forEach((n) => { n.classList.remove("flip", "flipfrom"); });
      nodes.forEach((n) => {
        const a = first.get(n);
        const b = n.getBoundingClientRect();
        const dx = Math.round(a.left - b.left);
        const dy = Math.round(a.top - b.top);
        if (!dx && !dy) return;
        n.style.setProperty("--fx", dx + "px");
        n.style.setProperty("--fy", dy + "px");
        n.classList.add("flipfrom");
        moved.push(n);
      });
      if (!moved.length || h.calm()) { moved.forEach((n) => n.classList.remove("flipfrom")); return; }
      void grid.offsetWidth; // commit the inverted positions before the transition starts
      moved.forEach((n) => {
        n.classList.remove("flipfrom");
        n.classList.add("flip");
        clearTimeout(n.flipTimer);
        n.flipTimer = setTimeout(() => n.classList.remove("flip"), FLIP_MS + 40);
      });
    }
    function moveTo(target) {
      const vis = visible();
      const n = drag.tile;
      if (target < 0 || vis.indexOf(n) === target) return;
      const others = vis.filter((x) => x !== n);
      const first = new Map(others.map((x) => [x, x.getBoundingClientRect()]));
      applyOrder(moveTile(tiles().map(idOf), vis.map(idOf), idOf(n), target));
      h.onReorder(); // renderTiles: sizes follow the new order
      follow();
      flip(others, first);
    }
    function lift() {
      const n = press.tile;
      try { grid.setPointerCapture(press.id); } catch (e) { /* moves outside the grid may be lost */ }
      drag = { id: press.id, tile: n, sx: press.x, sy: press.y, x: press.x, y: press.y, lx: n.offsetLeft, ly: n.offsetTop };
      n.style.setProperty("--dx", "0px");
      n.style.setProperty("--dy", "0px");
      n.classList.add("lift");
      grid.classList.add("dragging");
    }
    function drop() {
      const d = drag;
      drag = null;
      press = null;
      grid.classList.remove("dragging");
      try { grid.releasePointerCapture(d.id); } catch (e) { /* already released */ }
      const n = d.tile;
      const first = new Map([[n, n.getBoundingClientRect()]]);
      n.classList.remove("lift");
      n.style.removeProperty("--dx");
      n.style.removeProperty("--dy");
      flip([n], first);
      h.store.set(ORDER_KEY, JSON.stringify(tiles().map(idOf)));
      swallowUntil = now() + 400; // the click that follows the release must not open the panel
      if (editing) setEditing(true); // restart the inactivity clock
    }
    grid.addEventListener("pointerdown", (ev) => {
      if (press || drag) return; // a second finger is ignored
      const tile = ev.target && ev.target.closest ? ev.target.closest(".tile[data-panel]") : null;
      if (!tile || tile.hidden || (ev.pointerType === "mouse" && ev.button !== 0)) return;
      const p = new Press(editing);
      p.down(now(), ev.clientX, ev.clientY);
      press = { id: ev.pointerId, tile, p, x: ev.clientX, y: ev.clientY };
      press.timer = setTimeout(() => {
        if (!press || press.p.tick(now() + 5) !== "long") return; // + 5: a timer may fire a hair early
        if (!editing) setEditing(true);
        lift();
      }, LONG_MS);
      if (editing) setEditing(true);
    });
    grid.addEventListener("pointermove", (ev) => {
      if (drag && ev.pointerId === drag.id) {
        drag.x = ev.clientX;
        drag.y = ev.clientY;
        follow();
        const g = grid.getBoundingClientRect();
        moveTo(slotAt(slots(), ev.clientX - g.left, ev.clientY - g.top));
        return;
      }
      if (!press || ev.pointerId !== press.id) return;
      const s = press.p.move(now(), ev.clientX, ev.clientY);
      if (s === "moved") cancelPress();
      else if (s === "drag") { clearTimeout(press.timer); lift(); }
    });
    function release(ev) {
      if (ev.type === "lostpointercapture" && ev.target !== grid) return; // the tile handing its capture to the grid
      if (drag && ev.pointerId === drag.id) { drop(); return; }
      if (press && ev.pointerId === press.id) cancelPress();
    }
    ["pointerup", "pointercancel", "lostpointercapture"].forEach((k) => grid.addEventListener(k, release));
    grid.addEventListener("click", (ev) => { // in edit mode (and right after a drop) a tap does not open the panel
      if (editing || now() < swallowUntil) { ev.preventDefault(); ev.stopPropagation(); }
    }, true);
    ["contextmenu", "selectstart", "dragstart"].forEach((k) => grid.addEventListener(k, (ev) => ev.preventDefault()));
    document.addEventListener("pointerdown", (ev) => { // a tap outside the grid ends edit mode
      if (editing && !grid.contains(ev.target) && ev.target !== $("tiles-done")) endEdit();
    }, true);
    $("tiles-done").addEventListener("click", endEdit);
    $("set-tiles-reset").addEventListener("click", () => {
      endEdit();
      h.store.del(ORDER_KEY);
      applyOrder(DEFAULT);
      h.onReorder();
    });

    // ----- weather days: a pager over the forecast; swipe, arrows, keys; index 0 = today, nothing before it
    let wxIndex = 0;
    let pager = null; // {box, count, go}
    function weatherPager(body, days, draw) {
      const count = Math.max(1, days.length);
      wxIndex = clampDay(wxIndex, count);
      const page = document.createElement("div");
      page.className = "wxpage";
      const slide = document.createElement("div");
      slide.className = "wxslide";
      page.appendChild(slide);
      if (count < 2) { // only today: no arrows, no dots
        pager = null;
        draw(0, slide);
        body.appendChild(page);
        return;
      }
      const nav = document.createElement("div");
      nav.className = "wxnav";
      const prev = arrow("prev", "‹", "wx_prev");
      const next = arrow("next", "›", "wx_next");
      const mid = document.createElement("div");
      mid.className = "wxdaybox";
      const lab = document.createElement("span");
      lab.className = "wxday";
      const dots = document.createElement("span");
      dots.className = "wxdots";
      dots.setAttribute("aria-hidden", "true");
      for (let i = 0; i < count; i++) dots.appendChild(document.createElement("i"));
      mid.appendChild(lab);
      mid.appendChild(dots);
      nav.appendChild(prev);
      nav.appendChild(mid);
      nav.appendChild(next);
      body.appendChild(nav);
      body.appendChild(page);
      function arrow(dir, glyph, key) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "wxarrow " + dir;
        b.textContent = glyph;
        b.setAttribute("aria-label", h.t(key));
        b.addEventListener("click", () => go(dir));
        return b;
      }
      function show(from) {
        lab.textContent = dayLabel(days[wxIndex], wxIndex, h.lang());
        Array.from(dots.children).forEach((d, i) => d.classList.toggle("on", i === wxIndex));
        prev.disabled = wxIndex === 0;
        next.disabled = wxIndex === count - 1;
        slide.textContent = "";
        draw(wxIndex, slide);
        slide.classList.remove("in-l", "in-r", "bounce-l", "bounce-r", "settle");
        slide.style.removeProperty("--sx");
        if (from && !h.calm()) { void slide.offsetWidth; slide.classList.add(from === "next" ? "in-r" : "in-l"); }
      }
      function go(dir, from) { // from: where a released swipe left the page (px), else 0
        const r = stepDay(wxIndex, dir, count);
        slide.style.removeProperty("--sx");
        slide.classList.remove("drag", "in-l", "in-r", "bounce-l", "bounce-r", "settle");
        if (r.bounce) { // nothing before today (or after the last day): spring back with a small overshoot
          if (h.calm()) return;
          slide.style.setProperty("--bx", Math.round(from || 0) + "px");
          void slide.offsetWidth;
          slide.classList.add(from ? "settle" : dir === "prev" ? "bounce-r" : "bounce-l");
          return;
        }
        wxIndex = r.index;
        show(dir);
      }
      // swipe: the page follows the finger horizontally (damped at the ends), vertical moves stay a scroll
      let sw = null;
      page.addEventListener("pointerdown", (ev) => {
        if (sw || (ev.pointerType === "mouse" && ev.button !== 0)) return;
        sw = { id: ev.pointerId, x: ev.clientX, y: ev.clientY, dx: 0, dy: 0, live: false };
      });
      page.addEventListener("pointermove", (ev) => {
        if (!sw || ev.pointerId !== sw.id) return;
        sw.dx = ev.clientX - sw.x;
        sw.dy = ev.clientY - sw.y;
        if (!sw.live && Math.abs(sw.dx) > SLOP_PX && Math.abs(sw.dx) > Math.abs(sw.dy)) {
          sw.live = true;
          try { page.setPointerCapture(sw.id); } catch (e) { /* ok */ }
        }
        if (!sw.live || h.calm()) return;
        const edge = (sw.dx > 0 && wxIndex === 0) || (sw.dx < 0 && wxIndex === count - 1);
        slide.classList.add("drag");
        slide.style.setProperty("--sx", Math.round(sw.dx * (edge ? 0.3 : 0.6)) + "px");
      });
      function swEnd(ev) {
        if (!sw || ev.pointerId !== sw.id || (ev.type === "lostpointercapture" && ev.target !== page)) return;
        const s = sw;
        sw = null;
        slide.classList.remove("drag");
        const dir = ev.type === "pointerup" ? classifySwipe(s.dx, s.dy) : "none";
        if (dir !== "none") go(dir, s.live && !h.calm() ? s.dx * 0.3 : 0);
        else slide.style.removeProperty("--sx"); // back to rest
      }
      ["pointerup", "pointercancel", "lostpointercapture"].forEach((k) => page.addEventListener(k, swEnd));
      pager = { box: body, go };
      show(null);
    }
    document.addEventListener("keydown", (ev) => {
      if (!pager || !pager.box.isConnected || h.panel() !== "weather") return;
      const tag = ev.target && ev.target.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA") return;
      if (ev.key === "ArrowLeft") { ev.preventDefault(); pager.go("prev"); }
      if (ev.key === "ArrowRight") { ev.preventDefault(); pager.go("next"); }
    });
    function panelClosed() { // closing the panel resets the weather to today; panels end edit mode
      wxIndex = 0;
      pager = null;
      endEdit();
    }

    // ----- guest Wi-Fi: the Settings row only when the server offers it; the QR fresh on every open
    let wifiTimer = 0;
    let passTimer = 0;
    let secret = null; // the password, only while the overlay is open
    async function wifiGet() { return h.api("/kiosk/wifi", { quiet: true, cache: "no-store" }); }
    async function checkWifi() {
      let ok = false;
      try { const r = await wifiGet(); ok = r.ok; if (r.body && r.body.cancel) r.body.cancel().catch(() => {}); } catch (e) { ok = false; }
      $("set-wifi-row").hidden = !ok;
    }
    function safeSvg(text) { // parse, check against the whitelist, rebuild clean nodes; null on anything else
      if (typeof text !== "string" || !text || text.length > MAX_SVG) return null;
      let doc;
      try { doc = new DOMParser().parseFromString(text, "image/svg+xml"); } catch (e) { return null; }
      const svg = doc && doc.documentElement;
      if (!checkSvg(svg) || !/\/2000\/svg$/.test(svg.namespaceURI || "")) return null;
      const copy = (n) => {
        const e = document.createElementNS(svg.namespaceURI, n.localName);
        Array.from(n.attributes).forEach((a) => { if (a.name !== "xmlns" && a.name !== "role" && a.name !== "aria-label") e.setAttribute(a.name, a.value); });
        Array.from(n.children).forEach((c) => e.appendChild(copy(c)));
        return e;
      };
      const out = copy(svg);
      out.setAttribute("role", "img");
      out.setAttribute("aria-label", h.t("wifi_title"));
      return out;
    }
    function hidePass() {
      clearTimeout(passTimer);
      $("wifi-pass").textContent = "";
      $("wifi-pass").hidden = true;
      $("wifi-show").textContent = h.t("wifi_pass_show");
      $("wifi-show").setAttribute("aria-pressed", "false");
    }
    function closeWifi() {
      clearTimeout(wifiTimer);
      hidePass();
      secret = null;
      $("wifi-qr").textContent = "";
      $("wifi-ssid").textContent = "";
      $("wifi").hidden = true;
    }
    async function openWifi() {
      closeWifi();
      $("wifi").hidden = false;
      $("wifi-err").hidden = true;
      $("wifi-show").hidden = true;
      $("wifi-open").hidden = true;
      $("wifi-net").hidden = true;
      wifiTimer = setTimeout(closeWifi, WIFI_MS);
      let j = null;
      try { const r = await wifiGet(); j = r.ok ? await r.json() : null; } catch (e) { j = null; }
      if ($("wifi").hidden) return; // closed meanwhile
      const svg = j && safeSvg(j.qr_svg);
      if (!svg) { $("wifi-err").hidden = false; return; }
      $("wifi-qr").appendChild(svg);
      $("wifi-ssid").textContent = String(j.ssid || "");
      $("wifi-net").hidden = !j.ssid;
      const open = j.security === "nopass" || !j.password;
      secret = open ? null : String(j.password);
      $("wifi-show").hidden = open;
      $("wifi-open").hidden = !open;
    }
    $("set-wifi").addEventListener("click", openWifi);
    $("wifi-close").addEventListener("click", closeWifi);
    $("wifi-show").addEventListener("click", () => {
      if (!$("wifi-pass").hidden || !secret) { hidePass(); return; }
      $("wifi-pass").textContent = secret;
      $("wifi-pass").hidden = false;
      $("wifi-show").textContent = h.t("wifi_pass_hide");
      $("wifi-show").setAttribute("aria-pressed", "true");
      passTimer = setTimeout(hidePass, PASS_MS);
    });

    // ----- instant refresh after a reply: now, folded for bursts, and once more when devices report late
    const planner = new RefreshPlanner();
    let trailTimer = 0;
    let lateTimer = 0;
    let running = false;
    let again = false;
    async function run() {
      if (running) { again = true; return; }
      running = true;
      try { await h.refresh(); } catch (e) { /* keep what is shown */ }
      running = false;
      if (again) { again = false; run(); }
    }
    function replyArrived() {
      const t0 = now();
      const p = planner.trigger(t0);
      if (p.runNow) run();
      if (p.trailingAt !== null && !trailTimer) {
        trailTimer = setTimeout(() => { trailTimer = 0; planner.done(now(), "trailing"); run(); }, Math.max(0, p.trailingAt - t0));
      }
      clearTimeout(lateTimer);
      lateTimer = setTimeout(() => { planner.done(now(), "late"); run(); }, Math.max(0, p.lateAt - t0));
    }

    return {
      endEdit,
      panelClosed,
      onIdle() { endEdit(); closeWifi(); },
      weatherPager,
      checkWifi,
      closeWifi,
      replyArrived,
      get editing() { return editing; },
    };
  }

  const api = {
    parseOrder, mergeOrder, moveTile, fairPick, todoRest, tileSizes, slotAt, Press, classifySwipe, clampDay, stepDay, usableDays, sampleHours,
    dayLabel, checkSvg, RefreshPlanner, STRINGS, ORDER_KEY, LONG_MS, SLOP_PX, SWIPE_PX, REFRESH_GAP_MS, REFRESH_LATE_MS, create,
  };
  root.JarvisTiles = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
