"use strict";
// The light mode "Colour glide" in the lights panel (smarthome/glide.py; GET /home has the choices and what glides,
// POST /home {action: "glide"} sets it). A button beside each group with colour lamps and on the room picture opens the
// choices inside the panel. Any other colour, a scene or "off" ends the mode on the server. Pure parts (roomTargets,
// groupTargets, running, payload, nameOf) run under node: tests/js/glide_test.js; create(hooks) is the browser part.
(function (root) {
  const PENDING_MS = 6000; // the choice shows at once and holds until the server has answered, at most this long
  const POLL_MS = 10000; // somebody may end it elsewhere while the choices are open
  const STRINGS = {
    en: { glide: "Colour glide", glide_now: "Glide: %s", glide_speed: "Speed", glide_back: "Back", glide_none: "No colour lamps here." },
    de: { glide: "Farbverlauf", glide_now: "Verlauf: %s", glide_speed: "Tempo", glide_back: "Zurück", glide_none: "Hier gibt es keine Farblampen." },
  };
  const norm = (s) => String(s == null ? "" : s).trim().toLowerCase().replace(/\s+/g, " ");
  const groupsOf = (home) => ((home && home.groups) || []).filter((g) => g && g.grouped_light);
  const lightsOf = (home) => groupsOf(home).reduce((all, g) => all.concat(g.lights || []), []).concat((home && home.other_lights) || []);

  /** What a group's button is about: [] without colour lamps or from a server without the mode. */
  function groupTargets(home, g) {
    return home && home.glide && g && g.grouped_light && (g.lights || []).some((l) => l.color) ? [{ type: "grouped_light", id: g.grouped_light }] : [];
  }
  /** The same for the lamps of a room picture (their names as in Jarvis): all that can show colours, as one. */
  function roomTargets(home, names) {
    if (!home || !home.glide) return [];
    const out = [];
    (names || []).forEach((name) => {
      const g = groupsOf(home).find((x) => norm(x.name) === norm(name)); // a group before a lamp, as in room.js
      const l = g ? null : lightsOf(home).find((x) => norm(x.name) === norm(name));
      const target = g ? groupTargets(home, g)[0] : l && l.color ? { type: "light", id: l.id } : null;
      if (target && !out.some((x) => x.id === target.id)) out.push(target);
    });
    return out;
  }
  /** {palette, speed} of the first of these that glides, else null. */
  function running(home, targets) {
    const all = groupsOf(home).map((g) => [g.grouped_light, g.glide]).concat(lightsOf(home).map((l) => [l.id, l.glide]));
    const hit = all.find(([id, glide]) => glide && targets.some((x) => x.id === id));
    return hit ? hit[1] : null;
  }
  /** Whatever glides at home (the lights tile). */
  function anywhere(home) { const l = lightsOf(home).find((x) => x.glide); return l ? l.glide : null; }
  function payload(targets, choice) { // choice null = end it
    const out = { action: "glide", type: targets[0].type, id: targets[0].id, on: !!choice };
    if (targets.length > 1) out.with = targets.slice(1);
    return choice ? Object.assign(out, { palette: choice.palette, speed: choice.speed }) : out;
  }
  function nameOf(list, id, lang) { const x = (list || []).find((y) => y.id === id); return x ? (x.name && x.name[lang]) || x.id : String(id || ""); }

  // hooks: t, el, button, lang(), home(), post(payload) -> the new home or throws, refresh() -> Promise, changed(), fail()
  function create(h) {
    let view = null; // {name, targets, body, speed, palette}
    let want = null; // {choice, until}: what was tapped last
    let timer = 0;
    let seq = 0;
    let drawn = "";

    function now(targets) {
      if (want && view && want.targets === targets && Date.now() < want.until) return want.choice;
      return running(h.home(), targets);
    }
    function strip(p) {
      const s = h.el("span", "gl-strip");
      ((p && p.colors) || []).filter((c) => /^#[0-9a-f]{6}$/i.test(c)).forEach((c) => { const i = h.el("i"); i.style.background = c; s.appendChild(i); });
      s.setAttribute("aria-hidden", "true");
      return s;
    }
    const paletteOf = (id) => h.home().glide.palettes.find((p) => p.id === id);
    /** The button that opens the choices: the mode's name, or the palette while it runs. */
    function pill(name, targets) {
      const g = running(h.home(), targets);
      const b = h.button("", "gl-pill" + (g ? " on" : ""), () => open(name, targets));
      b.append(strip(paletteOf(g ? g.palette : h.home().glide.default.palette)), h.el("span", "", label(g)));
      b.setAttribute("aria-label", name + ": " + label(g));
      return b;
    }
    function label(g) { return g ? h.t("glide_now").replace("%s", nameOf(h.home().glide.palettes, g.palette, h.lang())) : h.t("glide"); }
    /** For the lights tile: the running palette in words and its colours. */
    function badge() {
      const home = h.home();
      const g = home && home.glide && anywhere(home);
      return g ? { text: label(g), strip: strip(paletteOf(g.palette)) } : null;
    }
    async function choose(choice) {
      const v = view;
      if (!v) return;
      const n = ++seq;
      want = { targets: v.targets, choice, until: Date.now() + PENDING_MS };
      draw();
      try {
        await h.post(payload(v.targets, choice));
      } catch (e) { if (n === seq) h.fail(e); }
      if (n !== seq) return; // tapped again meanwhile: that answer counts
      want = null;
      draw();
      h.changed();
    }
    function show(body) { // into the panel's body; drawn again only when something is new
      if (!view) return;
      view.body = body;
      drawn = "";
      draw();
      clearInterval(timer);
      timer = setInterval(async () => { if (view) { await h.refresh(); draw(); } }, POLL_MS);
    }
    function draw() {
      if (!view || !view.body) return;
      const all = h.home() && h.home().glide;
      const g = all ? now(view.targets) : null;
      if (g) { view.palette = g.palette; view.speed = g.speed; }
      const key = JSON.stringify([h.lang(), !!all, g, view.palette, view.speed]);
      if (key === drawn) return;
      drawn = key;
      const body = view.body;
      const at = document.activeElement && body.contains(document.activeElement) ? document.activeElement.dataset.gl : null;
      body.textContent = "";
      if (!all) { body.appendChild(h.el("p", "muted", h.t("glide_none"))); return; }
      const choice = (more) => Object.assign({ palette: view.palette || all.default.palette, speed: view.speed || all.default.speed }, more);
      const add = (box, text, cls, on, id, act) => {
        const b = h.button(text, cls + (on ? " on" : ""), act);
        b.dataset.gl = id;
        b.setAttribute("aria-pressed", String(!!on));
        box.appendChild(b);
        return b;
      };
      const power = h.el("div", "lp gl-power");
      add(power, h.t("off"), "gl-off", !g, "off", () => { if (now(view.targets)) choose(null); });
      add(power, h.t("on"), "", !!g, "on", () => { if (!now(view.targets)) choose(choice()); });
      const grid = h.el("div", "gl-palettes");
      all.palettes.forEach((p) => {
        const b = add(grid, "", "gl-one", g && g.palette === p.id, p.id, () => choose(choice({ palette: p.id })));
        b.append(h.el("span", "", nameOf(all.palettes, p.id, h.lang())), strip(p));
      });
      const speeds = h.el("div", "gl-speeds");
      speeds.appendChild(h.el("span", "lab", h.t("glide_speed")));
      const segs = h.el("div", "segs");
      all.speeds.forEach((s) => add(segs, nameOf(all.speeds, s.id, h.lang()), "seg", choice().speed === s.id, s.id, () => {
        view.speed = s.id;
        if (now(view.targets)) choose(choice()); else draw(); // chosen first, then On or a palette
      }));
      speeds.appendChild(segs);
      body.append(power, grid, speeds);
      if (at) { const b = body.querySelector('[data-gl="' + at + '"]'); if (b) b.focus({ preventScroll: true }); }
    }
    function open(name, targets) {
      const g = running(h.home(), targets) || h.home().glide.default;
      view = { name, targets, body: null, palette: g.palette, speed: g.speed };
      want = null;
      h.opened();
    }
    function close() {
      view = null;
      want = null;
      clearInterval(timer);
    }
    return { pill, badge, show, draw, close, title: () => (view ? h.t("glide") + " · " + view.name : ""), isOpen: () => !!view };
  }

  const api = { STRINGS, groupTargets, roomTargets, running, anywhere, payload, nameOf, create };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.JarvisGlide = api;
})(typeof window !== "undefined" ? window : globalThis);
