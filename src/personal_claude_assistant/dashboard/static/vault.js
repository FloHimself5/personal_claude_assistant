/* Jarvis vault: decrypts in the browser with WebCrypto (read-only). The server only ever sends ciphertext.
 * Format v1 (docs/vault.md): key = PBKDF2-HMAC-SHA256(passphrase UTF-8, salt, iterations) -> 32 bytes;
 * AES-256-GCM, 12-byte nonce, 128-bit tag appended; AAD "jarvis-vault/v1/item/<id>" (content),
 * "jarvis-vault/v1/name/<id>" (hidden name), "jarvis-vault/v1/check" (passphrase check value).
 * The same file runs under Node for the cross-check test (tests/test_vault.py). */
(function (root) {
  "use strict";
  const subtle = (root.crypto || {}).subtle;
  const enc = new TextEncoder();
  const dec = new TextDecoder();
  const CHECK_PLAIN = "jarvis-vault-check";

  function b64decode(s) {
    const bin = atob(s);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }
  function b64encode(bytes) {
    let bin = "";
    for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
    return btoa(bin);
  }
  const aad = {
    item: (id) => enc.encode("jarvis-vault/v1/item/" + id),
    name: (id) => enc.encode("jarvis-vault/v1/name/" + id),
    check: () => enc.encode("jarvis-vault/v1/check"),
  };

  async function deriveKey(passphrase, kdf) {
    if (kdf.kdf !== "pbkdf2-sha256") throw new Error("unsupported kdf " + kdf.kdf);
    const base = await subtle.importKey("raw", enc.encode(passphrase), "PBKDF2", false, ["deriveKey"]);
    return subtle.deriveKey(
      { name: "PBKDF2", hash: "SHA-256", salt: b64decode(kdf.salt), iterations: kdf.iterations },
      base, { name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
  }
  async function decrypt(key, nonceB64, ciphertext, additional) {
    const pt = await subtle.decrypt(
      { name: "AES-GCM", iv: b64decode(nonceB64), additionalData: additional, tagLength: 128 }, key, ciphertext);
    return new Uint8Array(pt);
  }
  async function encrypt(key, nonce, plaintext, additional) {
    const ct = await subtle.encrypt(
      { name: "AES-GCM", iv: nonce, additionalData: additional, tagLength: 128 }, key, plaintext);
    return new Uint8Array(ct);
  }
  async function checkPassphrase(key, config) {
    try {
      const pt = await decrypt(key, config.check_nonce, b64decode(config.check_ct), aad.check());
      return dec.decode(pt) === CHECK_PLAIN;
    } catch (e) {
      return false;
    }
  }
  async function itemName(key, item) {
    if (!item.hidden) return item.name;
    return dec.decode(await decrypt(key, item.name_nonce, b64decode(item.name_ct), aad.name(item.id)));
  }

  const api = { b64decode, b64encode, aad, deriveKey, decrypt, encrypt, checkPassphrase, itemName, CHECK_PLAIN };
  root.JarvisVault = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;

  // ---- page (browser only) -------------------------------------------------------------------
  if (typeof document === "undefined") return;
  const $ = (id) => document.getElementById(id);
  let state = null; // {config, items, keys: Map salt -> CryptoKey, passphrase}
  let urls = [];
  let idle = null;
  const IDLE_MS = 5 * 60 * 1000;

  function status(text) { $("vault-status").textContent = text; }
  function revoke() { urls.forEach((u) => URL.revokeObjectURL(u)); urls = []; }
  function lock() {
    state = null;
    revoke();
    $("vault-view").replaceChildren();
    $("vault-list").replaceChildren();
    $("vault-unlocked").hidden = true;
    $("vault-unlock").hidden = false;
    $("vault-pass").value = "";
    status("Locked.");
  }
  function touch() {
    clearTimeout(idle);
    if (state) idle = setTimeout(lock, IDLE_MS);
  }
  async function keyFor(kdf) {
    if (!state.keys.has(kdf.salt)) state.keys.set(kdf.salt, await deriveKey(state.passphrase, kdf));
    return state.keys.get(kdf.salt);
  }
  function human(n) {
    return n < 1024 ? n + " B" : n < 1 << 20 ? Math.round(n / 1024) + " KB" : (n / 1048576).toFixed(1) + " MB";
  }

  async function open(item, name) {
    touch();
    revoke();
    const view = $("vault-view");
    view.replaceChildren();
    status("Decrypting " + name + "…");
    try {
      const r = await fetch("/vault/items/" + item.id + "/blob", { credentials: "same-origin", cache: "no-store" });
      if (!r.ok) throw new Error("HTTP " + r.status);
      const pt = await decrypt(await keyFor(item.kdf), item.nonce, new Uint8Array(await r.arrayBuffer()), aad.item(item.id));
      const blob = new Blob([pt], { type: item.mime || "application/octet-stream" });
      const url = URL.createObjectURL(blob);
      urls.push(url);
      const h = document.createElement("h3");
      h.textContent = name;
      view.append(h);
      if ((item.mime || "").startsWith("text/") || item.mime === "application/json") {
        const pre = document.createElement("pre");
        pre.className = "vault-text";
        pre.textContent = dec.decode(pt);
        view.append(pre);
      } else if ((item.mime || "").startsWith("image/")) {
        const img = document.createElement("img");
        img.src = url;
        img.alt = name;
        img.style.maxWidth = "100%";
        view.append(img);
      }
      const a = document.createElement("a");
      a.href = url;
      a.download = name;
      a.className = "btn";
      a.textContent = "Save a copy";
      view.append(a);
      status("Opened. Plaintext stays in this tab's memory until you lock or leave.");
    } catch (e) {
      status("Could not open " + name + " (wrong passphrase for this item or damaged).");
    }
  }

  async function render() {
    const list = $("vault-list");
    list.replaceChildren();
    if (!state.items.length) {
      const p = document.createElement("p");
      p.textContent = "The vault is empty. Add files from the phone app.";
      list.append(p);
    }
    for (const item of state.items) {
      let name = item.name;
      try {
        if (item.hidden) name = await itemName(await keyFor(item.kdf), item);
      } catch (e) {
        name = "Hidden item";
      }
      const li = document.createElement("li");
      const b = document.createElement("button");
      b.type = "button";
      b.className = "btn";
      b.textContent = "Open";
      b.addEventListener("click", () => open(item, name));
      const span = document.createElement("span");
      span.textContent = " 🔒 " + name + " · " + human(item.size) + " · " + (item.created_at || "").slice(0, 10);
      li.append(b, span);
      list.append(li);
    }
  }

  async function unlock(ev) {
    ev.preventDefault();
    const passphrase = $("vault-pass").value;
    status("Deriving the key (takes a moment)…");
    try {
      const r = await fetch("/vault/index.json", { credentials: "same-origin", cache: "no-store" });
      if (!r.ok) throw new Error("HTTP " + r.status);
      const data = await r.json();
      if (!data.config) {
        status("The vault is not set up yet. Set it up in the phone app first.");
        return;
      }
      const key = await deriveKey(passphrase, data.config.kdf);
      if (!(await checkPassphrase(key, data.config))) {
        status("Wrong passphrase.");
        return;
      }
      state = { config: data.config, items: data.items, keys: new Map([[data.config.kdf.salt, key]]), passphrase };
      $("vault-pass").value = "";
      $("vault-unlock").hidden = true;
      $("vault-unlocked").hidden = false;
      await render();
      status("Unlocked (locks after 5 minutes idle).");
      touch();
    } catch (e) {
      status("Could not load the vault.");
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    if (!subtle) {
      status("This browser has no WebCrypto here (needs https or localhost).");
      return;
    }
    $("vault-unlock").addEventListener("submit", unlock);
    $("vault-lock").addEventListener("click", lock);
    document.addEventListener("visibilitychange", () => { if (document.hidden) touch(); });
    window.addEventListener("pagehide", lock);
  });
})(typeof globalThis !== "undefined" ? globalThis : this);
