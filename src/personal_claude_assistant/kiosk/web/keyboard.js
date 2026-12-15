/* Jarvis kiosk on-screen keyboard. Why in the page: the kiosk window is full screen, so the system keyboard
   (e.g. Steam's) opens behind it; an in-page keyboard is always on top, follows the page language and works on
   any touch device. Pure logic (layouts, shift state machine, text edits) is separate from the DOM part so it
   can be tested under node (tests/js/keyboard_test.js). No inline code or styles; no navigation. */
(function (root) {
  "use strict";

  // ---------- layouts. Special keys are written {name}; everything else is the character itself.
  const BOTTOM = ["{layer}", "{left}", "{space}", "{right}", "{enter}", "{close}"];
  const LAYOUTS = {
    de: [
      ["q", "w", "e", "r", "t", "z", "u", "i", "o", "p", "ü"],
      ["a", "s", "d", "f", "g", "h", "j", "k", "l", "ö", "ä"],
      ["{shift}", "y", "x", "c", "v", "b", "n", "m", "ß", "{bs}"],
      BOTTOM,
    ],
    en: [
      ["q", "w", "e", "r", "t", "y", "u", "i", "o", "p"],
      ["a", "s", "d", "f", "g", "h", "j", "k", "l"],
      ["{shift}", "z", "x", "c", "v", "b", "n", "m", "{bs}"],
      BOTTOM,
    ],
    sym: [
      ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"],
      ["@", "-", "_", "/", ":", ";", "(", ")", "&"],
      [".", ",", "!", "?", "'", "\"", "€", "+", "=", "{bs}"],
      BOTTOM,
    ],
    num: [
      ["1", "2", "3", "{bs}"],
      ["4", "5", "6", "{enter}"],
      ["7", "8", "9", "{close}"],
      ["0"],
    ],
  };
  const SPECIAL = ["shift", "bs", "layer", "left", "right", "space", "enter", "close"];

  /** The rows for a language ("de"/"en"), a layer ("alpha"/"sym") and the input kind ("text"/"num"). */
  function layoutFor(lang, layer, kind) {
    if (kind === "num") return LAYOUTS.num;
    if (layer === "sym") return LAYOUTS.sym;
    return LAYOUTS[lang === "de" ? "de" : "en"];
  }
  /** "{bs}" -> "bs", "q" -> null. */
  function specialOf(key) {
    const m = /^\{([a-z]+)\}$/.exec(key);
    return m && SPECIAL.includes(m[1]) ? m[1] : null;
  }

  // ---------- shift state machine: off -> once (one capital) -> off; a second tap within DOUBLE_MS = caps lock
  const DOUBLE_MS = 450;
  const SHIFT_OFF = { mode: "off", at: 0 };
  function shiftTap(sh, now) {
    if (sh.mode === "off") return { mode: "once", at: now };
    if (sh.mode === "once" && now - sh.at <= DOUBLE_MS) return { mode: "caps", at: now };
    return { mode: "off", at: now };
  }
  /** After a character was typed: a single shift is used up, caps stays. */
  function shiftAfterKey(sh) { return sh.mode === "once" ? SHIFT_OFF : sh; }
  /** The character a key produces in a shift mode (ß stays ß). */
  function applyShift(ch, mode) {
    if (mode === "off") return ch;
    const up = ch.toUpperCase();
    return up.length === 1 ? up : ch;
  }

  // ---------- text edits on {value, start, end} (selection range; start === end is a caret). Pure.
  function clamp(st) {
    const n = st.value.length;
    const a = Math.max(0, Math.min(n, Math.min(st.start, st.end)));
    const b = Math.max(0, Math.min(n, Math.max(st.start, st.end)));
    return { value: st.value, start: a, end: b };
  }
  function insertText(st, text, maxLen) {
    const s = clamp(st);
    let ins = text;
    if (maxLen != null && maxLen >= 0) ins = ins.slice(0, Math.max(0, maxLen - (s.value.length - (s.end - s.start))));
    const value = s.value.slice(0, s.start) + ins + s.value.slice(s.end);
    const at = s.start + ins.length;
    return { value: value, start: at, end: at };
  }
  function backspace(st) {
    const s = clamp(st);
    if (s.start !== s.end) return insertText(s, "");
    if (s.start === 0) return s;
    let from = s.start - 1;
    const c = s.value.charCodeAt(from);
    if (c >= 0xdc00 && c <= 0xdfff && from > 0) from -= 1; // a surrogate pair is one character
    return { value: s.value.slice(0, from) + s.value.slice(s.start), start: from, end: from };
  }
  /** dir -1 / +1; a selection collapses to its edge first. */
  function moveCaret(st, dir) {
    const s = clamp(st);
    if (s.start !== s.end) { const at = dir < 0 ? s.start : s.end; return { value: s.value, start: at, end: at }; }
    const at = Math.max(0, Math.min(s.value.length, s.start + dir));
    return { value: s.value, start: at, end: at };
  }

  // ---------- which inputs get the keyboard, and what the Enter key says
  const TEXT_TYPES = ["", "text", "search", "number", "tel", "email", "url", "password"];
  function isTextInput(el) {
    if (!el || !el.tagName) return false;
    const tag = el.tagName.toLowerCase();
    if (el.disabled || el.readOnly) return false;
    if (tag === "textarea") return true;
    return tag === "input" && TEXT_TYPES.includes((el.getAttribute("type") || "").toLowerCase());
  }
  /** "num" for number inputs and inputmode numeric/decimal/tel, else "text". */
  function kindOf(el) {
    const type = (el.getAttribute("type") || "").toLowerCase();
    const mode = (el.getAttribute("inputmode") || "").toLowerCase();
    return type === "number" || mode === "numeric" || mode === "decimal" ? "num" : "text";
  }
  const ENTER_KEYS = { send: "send", add: "add", start: "start", pair: "pair" };
  /** The string-table key for the Enter label of an input (data-kb="send|add|start|pair"; textarea: newline). */
  function enterKeyFor(purpose, tag) {
    if (ENTER_KEYS[purpose]) return ENTER_KEYS[purpose];
    return tag === "textarea" ? "kbNewline" : "kbOk";
  }

  const logic = { LAYOUTS, layoutFor, specialOf, DOUBLE_MS, SHIFT_OFF, shiftTap, shiftAfterKey, applyShift,
    insertText, backspace, moveCaret, isTextInput, kindOf, enterKeyFor };

  // ---------- DOM part
  const ICONS = {
    bs: "M21 5H9L2 12l7 7h12a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1zm-3.3 9.3-1.4 1.4-2.3-2.3-2.3 2.3-1.4-1.4 2.3-2.3-2.3-2.3 1.4-1.4 2.3 2.3 2.3-2.3 1.4 1.4-2.3 2.3z",
    shift: "M12 3 3 13h5.5v6h7v-6H21z",
    left: "M15.5 4.5 8 12l7.5 7.5 1.5-1.5-6-6 6-6z",
    right: "M8.5 4.5 7 6l6 6-6 6 1.5 1.5L16 12z",
    close: "M4.5 8.5 3 10l9 9 9-9-1.5-1.5L12 16z",
  };
  const SVG_NS = "http" + String.fromCharCode(58) + ["", "", "www.w3.org", "2000", "svg"].join("/"); // the SVG namespace id, not a request
  function icon(name, extra) {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", "ki");
    const add = (d) => { const p = document.createElementNS(SVG_NS, "path"); p.setAttribute("d", d); p.setAttribute("fill", "currentColor"); svg.appendChild(p); };
    add(ICONS[name]);
    if (extra) add(extra);
    return svg;
  }
  const WIDTH = { shift: "w15", bs: "w15", layer: "w2", left: "w1", right: "w1", space: "w5", enter: "w2", close: "w1" };

  /** opts: root (the #kb element), t(key), getLang(), onLayout(), isCalm(). Returns {show, hide, relabel, isOpen, owns, active}. */
  function create(opts) {
    const rootEl = opts.root;
    const t = opts.t;
    const echo = document.createElement("div");
    const echoLab = document.createElement("span");
    const echoTxt = document.createElement("div");
    const keysEl = document.createElement("div");
    echo.className = "kb-echo";
    echoLab.className = "kb-lab";
    echoTxt.className = "kb-txt";
    keysEl.className = "kb-keys";
    echo.append(echoLab, echoTxt);
    rootEl.append(echo, keysEl);
    rootEl.setAttribute("role", "group");

    let input = null;
    let layer = "alpha";
    let kind = "text";
    let shift = SHIFT_OFF;
    let open = false;
    let hideTimer = null;
    let repeatTimer = null;
    let repeatStart = null;
    let built = "";
    let keyEls = []; // {el, key, sp}
    let pressed = null;

    function snapshot() {
      const v = input.value || "";
      let s = null;
      let e = null;
      try { s = input.selectionStart; e = input.selectionEnd; } catch (x) { /* number inputs have no selection */ }
      if (s == null || e == null) { s = v.length; e = v.length; }
      return { value: v, start: s, end: e };
    }
    function commit(st) {
      input.value = st.value;
      try { input.setSelectionRange(st.start, st.end); } catch (x) { /* number input: no caret */ }
      input.dispatchEvent(new Event("input", { bubbles: true }));
      renderEcho();
    }
    function maxLen() { return input.maxLength > -1 ? input.maxLength : null; }

    function renderEcho() {
      echoTxt.textContent = "";
      if (!input) return;
      const st = snapshot();
      const mask = (input.getAttribute("type") || "") === "password";
      const part = (s) => (mask ? "•".repeat(s.length) : s);
      const mk = (cls, text) => { const n = document.createElement("span"); n.className = cls; n.textContent = text; return n; };
      const caret = mk("kb-caret", "");
      if (st.start === st.end) echoTxt.append(mk("kb-b", part(st.value.slice(0, st.start))), caret, mk("kb-a", part(st.value.slice(st.end))));
      else echoTxt.append(mk("kb-b", part(st.value.slice(0, st.start))), mk("kb-sel", part(st.value.slice(st.start, st.end))), caret, mk("kb-a", part(st.value.slice(st.end))));
      if (!st.value) echoTxt.append(mk("kb-ph", input.getAttribute("placeholder") || ""));
      echoTxt.scrollLeft = Math.max(0, caret.offsetLeft - echoTxt.clientWidth + 60);
    }

    function labelFor(key, sp) {
      if (!sp) return applyShift(key, shift.mode);
      if (sp === "layer") return layer === "sym" ? "ABC" : "123";
      if (sp === "space") return t("kbSpace");
      if (sp === "enter") return t(enterKeyFor(input ? input.getAttribute("data-kb") : "", input ? input.tagName.toLowerCase() : ""));
      return "";
    }
    function ariaFor(sp, label) {
      const names = { shift: shift.mode === "caps" ? "kbCaps" : "kbShift", bs: "kbBack", left: "kbLeft", right: "kbRight",
        close: "kbClose", layer: layer === "sym" ? "kbAbc" : "kbSym", space: "kbSpace" };
      return sp === "enter" ? label : sp ? t(names[sp]) : label;
    }
    function refreshLabels() {
      keyEls.forEach((k) => {
        const label = labelFor(k.key, k.sp);
        if (k.sp === "shift") {
          k.el.classList.toggle("once", shift.mode === "once");
          k.el.classList.toggle("caps", shift.mode === "caps");
          k.el.setAttribute("aria-pressed", shift.mode === "off" ? "false" : "true");
          k.el.setAttribute("aria-label", ariaFor("shift", label));
          return;
        }
        if (k.sp && k.sp !== "layer" && k.sp !== "space" && k.sp !== "enter") { k.el.setAttribute("aria-label", ariaFor(k.sp, label)); return; }
        k.el.textContent = label;
        k.el.setAttribute("aria-label", ariaFor(k.sp, label));
      });
      echoLab.textContent = input ? input.getAttribute("aria-label") || "" : "";
      rootEl.setAttribute("aria-label", t("kbLabel"));
    }

    function build() {
      const sig = [layer, kind, opts.getLang()].join("/");
      if (sig === built) { refreshLabels(); return; }
      built = sig;
      keysEl.textContent = "";
      keyEls = [];
      rootEl.classList.toggle("num", kind === "num");
      layoutFor(opts.getLang(), layer, kind).forEach((row) => {
        const r = document.createElement("div");
        r.className = "kb-row";
        row.forEach((key) => {
          const sp = specialOf(key);
          const b = document.createElement("button");
          b.type = "button";
          b.tabIndex = -1;
          b.className = "k " + (sp ? "sp " + sp + " " + WIDTH[sp] : "ch");
          if (sp && ICONS[sp]) b.appendChild(icon(sp, sp === "shift" ? "M8 21h8v1.5H8z" : ""));
          b.dataset.key = key;
          r.appendChild(b);
          keyEls.push({ el: b, key: key, sp: sp });
        });
        keysEl.appendChild(r);
      });
      if (kind === "num") keysEl.querySelectorAll(".kb-row:last-child .k").forEach((b) => b.classList.add("w3"));
      refreshLabels();
    }

    // ---------- key actions
    function typeChar(ch) {
      commit(insertText(snapshot(), ch, maxLen()));
      const after = shiftAfterKey(shift);
      if (after !== shift) { shift = after; refreshLabels(); }
    }
    function doEnter() {
      if (input.tagName.toLowerCase() === "textarea") { typeChar("\n"); return; }
      const form = input.form;
      if (form && typeof form.requestSubmit === "function") form.requestSubmit();
      hide();
    }
    function act(key, sp) {
      if (!input) return;
      if (!sp) { typeChar(applyShift(key, layer === "sym" || kind === "num" ? "off" : shift.mode)); return; }
      if (sp === "shift") { shift = shiftTap(shift, Date.now()); refreshLabels(); }
      else if (sp === "bs") commit(backspace(snapshot()));
      else if (sp === "space") typeChar(" ");
      else if (sp === "left" || sp === "right") commit(moveCaret(snapshot(), sp === "left" ? -1 : 1));
      else if (sp === "layer") { layer = layer === "sym" ? "alpha" : "sym"; build(); }
      else if (sp === "enter") doEnter();
      else if (sp === "close") hide();
    }
    function stopRepeat() {
      clearTimeout(repeatStart);
      clearInterval(repeatTimer);
      repeatStart = repeatTimer = null;
      if (pressed) { pressed.classList.remove("p"); pressed = null; }
    }
    keysEl.addEventListener("pointerdown", (ev) => {
      const b = ev.target.closest && ev.target.closest("button.k");
      if (!b) return;
      ev.preventDefault(); // the real input keeps focus and its caret
      stopRepeat();
      pressed = b;
      b.classList.add("p");
      const key = b.dataset.key;
      const sp = specialOf(key);
      act(key, sp);
      if (sp === "bs" || sp === "left" || sp === "right") {
        repeatStart = setTimeout(() => { repeatTimer = setInterval(() => act(key, sp), 65); }, 420);
      }
    });
    keysEl.addEventListener("mousedown", (ev) => ev.preventDefault());
    keysEl.addEventListener("contextmenu", (ev) => ev.preventDefault());
    ["pointerup", "pointercancel"].forEach((n) => window.addEventListener(n, stopRepeat, true));
    window.addEventListener("blur", stopRepeat);

    // ---------- show / hide
    function setOpenClass(on) { document.body.classList.toggle("kb-open", on); if (opts.onLayout) opts.onLayout(); }
    function show(el) {
      if (!isTextInput(el)) return;
      clearTimeout(hideTimer);
      hideTimer = null;
      const wasOpen = open;
      input = el;
      kind = kindOf(el);
      if (!wasOpen || kind === "num") layer = "alpha";
      if (!wasOpen) {
        const caps = el.getAttribute("autocapitalize") === "characters";
        shift = (el.value || "").length || kind !== "text" ? SHIFT_OFF : { mode: caps ? "caps" : "once", at: 0 };
      }
      build();
      refreshLabels();
      open = true;
      rootEl.hidden = false;
      setOpenClass(true);
      void rootEl.offsetWidth; // so the slide-up transition starts from the hidden state
      rootEl.classList.add("up");
      renderEcho();
      try { el.scrollIntoView({ block: "nearest" }); } catch (x) { /* ignore */ }
    }
    function hide() {
      if (!open) return;
      open = false;
      stopRepeat();
      rootEl.classList.remove("up");
      setOpenClass(false);
      input = null;
      const done = () => { if (!open) rootEl.hidden = true; };
      if (opts.isCalm && opts.isCalm()) done();
      else hideTimer = setTimeout(done, 300);
    }
    function relabel() { if (open || built) { built = ""; if (open) build(); } }

    // typing on a physical keyboard or a programmatic change keeps the echo in step
    document.addEventListener("input", (ev) => { if (open && ev.target === input) renderEcho(); }, true);
    document.addEventListener("selectionchange", () => { if (open) renderEcho(); });

    return { show: show, hide: hide, relabel: relabel, isOpen: () => open, owns: (n) => rootEl.contains(n), active: () => input };
  }

  const api = Object.assign({ create: create }, logic);
  root.JarvisKeyboard = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
