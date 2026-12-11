/* Jarvis Admin page script (~100 lines, no libraries): restart follow-up, typed-confirmation sheet, live refresh,
   list filter, narrow-window sidebar. Every form also works without it (full-page fallback). */
(function(){
  /* ---- after a restart asked here: Restarting... -> back (start check ok | issue) | failed ---- */
  var KEY = "jarvis_restart", box = document.getElementById("restart-status"), name = null, since = "";
  try {
    var q = new URLSearchParams(location.search).get("restart");
    if(q){ sessionStorage.setItem(KEY, q); sessionStorage.setItem(KEY + "_since", String(Date.now()/1000)); }
    name = sessionStorage.getItem(KEY); since = sessionStorage.getItem(KEY + "_since");
  } catch(e) { name = new URLSearchParams(location.search).get("restart"); }
  function show(t){ box.textContent = t; box.style.display = "block"; }
  function stop(){ try { sessionStorage.removeItem(KEY); sessionStorage.removeItem(KEY + "_since"); } catch(e) {} setTimeout(function(){ box.style.display = "none"; }, 12000); }
  function poll(){
    fetch("/admin/restart-status?name=" + encodeURIComponent(name) + (since ? "&since=" + since : ""), {credentials:"same-origin", cache:"no-store"}).then(function(r){
      if(r.status === 401 || r.status === 403 || r.status === 404){ stop(); return null; }
      if(!r.ok) throw new Error(r.status); return r.json();
    }).then(function(d){
      if(!d) return;
      if(d.state === "idle"){ stop(); return; }
      show(d.line || ("Restarting " + name + "..."));
      if(d.state === "restarting") setTimeout(poll, 2000);
      else { stop(); if(d.state === "back") setTimeout(function(){ location.replace(location.pathname); }, 1500); }
    }).catch(function(){ show("Restarting " + name + "..."); setTimeout(poll, 2000); });
  }
  if(name && box){ show("Restarting " + name + "..."); poll(); }

  /* ---- typed confirmation as a sheet over the current screen ---- */
  var dlg = document.getElementById("sheet");
  function arm(root){
    var input = root.querySelector("input[name=typed]"), ok = root.querySelector("button[data-ok]");
    if(!input || !ok) return;
    var phrase = input.getAttribute("data-phrase");
    function check(){ ok.disabled = input.value.trim() !== phrase; }
    input.addEventListener("input", check); check(); input.focus();
    var cancel = root.querySelector("[data-cancel]");
    if(cancel && dlg && root.closest("dialog") === dlg) cancel.addEventListener("click", function(ev){ ev.preventDefault(); dlg.close(); });
  }
  document.querySelectorAll("dialog.sheet[open]").forEach(arm);
  document.addEventListener("submit", function(ev){
    var f = ev.target;
    if(!f.hasAttribute || !f.hasAttribute("data-sheet") || !dlg || !dlg.showModal || !window.fetch) return;
    ev.preventDefault();
    fetch(f.action, {method:"POST", body:new FormData(f), credentials:"same-origin", headers:{"X-Jarvis-Sheet":"1"}}).then(function(r){
      if(r.headers.get("X-Sheet") === "1") return r.text().then(function(html){ dlg.innerHTML = html; dlg.showModal(); arm(dlg); });
      location.href = r.url;
    }).catch(function(){ f.removeAttribute("data-sheet"); f.submit(); });
  });

  /* ---- list filter: <input data-filter="#list"> hides rows whose text does not match ---- */
  document.addEventListener("input", function(ev){
    var inp = ev.target;
    if(!inp.hasAttribute || !inp.hasAttribute("data-filter")) return;
    var q = inp.value.trim().toLowerCase(), scope = inp.getAttribute("data-filter");
    document.querySelectorAll(scope + " [data-text]").forEach(function(el){
      el.hidden = !!q && el.getAttribute("data-text").toLowerCase().indexOf(q) < 0;
    });
    document.querySelectorAll(scope + " [data-group]").forEach(function(g){
      g.hidden = !!q && !g.querySelector("[data-text]:not([hidden])");
    });
  });

  /* ---- narrow window: the sidebar slides in ---- */
  document.addEventListener("click", function(ev){
    if(ev.target.closest("[data-nav]")){ document.body.classList.toggle("nav-open"); return; }
    if(document.body.classList.contains("nav-open") && !ev.target.closest(".sidebar")) document.body.classList.remove("nav-open");
  });

  /* ---- live refresh: the console's SSE stream says what changed; swap in a fresh <main> ---- */
  var live = document.body.getAttribute("data-live");
  if(!live || !window.EventSource) return;
  var es = new EventSource("/admin/events"), busy = false;
  function refresh(){
    if(busy || document.hidden || (dlg && dlg.open)) return; busy = true;
    fetch(location.href, {credentials:"same-origin", cache:"no-store"}).then(function(r){
      if(!r.ok) throw new Error(r.status); return r.text();
    }).then(function(html){
      var doc = new DOMParser().parseFromString(html, "text/html");
      var a = document.activeElement, busyForm = a && /INPUT|SELECT|TEXTAREA/.test(a.tagName);
      ["main", ".sidebar nav"].forEach(function(sel){
        var fresh = doc.querySelector(sel), cur = document.querySelector(sel);
        if(fresh && cur && !(busyForm && cur.contains(a))) cur.innerHTML = fresh.innerHTML;
      });
    }).catch(function(){}).then(function(){ busy = false; });
  }
  live.split(",").forEach(function(n){ es.addEventListener(n.trim(), refresh); });
  document.addEventListener("visibilitychange", function(){ if(!document.hidden) refresh(); });
})();
