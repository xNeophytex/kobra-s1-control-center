/* KOBRA S1 Control Center – Frontend-Kern (Welle 2)
 * Router, Navigation, WebSocket-Client, Statusleiste, gemeinsamer Zustand.
 * Klassisches Skript, kein Build, keine externen Abhängigkeiten.
 */
(function () {
  "use strict";
  var KOBRA = window.KOBRA = window.KOBRA || {};
  var manifest = window.KOBRA_MANIFEST || { groups: [], views: [] };
  var api = window.KOBRA_API;

  /* ---------------- Icons (24x24, Stroke) ---------------- */
  var ICONS = {
    dashboard: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    control: '<path d="M4 6h10M18 6h2M4 12h2M10 12h10M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="8" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',
    camera: '<path d="M3 8.5A2.5 2.5 0 0 1 5.5 6h8A2.5 2.5 0 0 1 16 8.5v7a2.5 2.5 0 0 1-2.5 2.5h-8A2.5 2.5 0 0 1 3 15.5z"/><path d="M16 10.5l5-3v9l-5-3"/>',
    ace: '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="3"/><path d="M12 3.5v5M12 15.5v5M3.5 12h5M15.5 12h5"/>',
    filament: '<path d="M4 7.5 12 3l8 4.5v9L12 21l-8-4.5z"/><path d="M4 7.5 12 12l8-4.5M12 12v9"/>',
    files: '<path d="M3.5 7A2 2 0 0 1 5.5 5h4l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>',
    queue: '<path d="M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01"/>',
    history: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    stats: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    maintenance: '<path d="M14.5 6.5a4 4 0 0 0-5.3 5.3L3 18v3h3l6.2-6.2a4 4 0 0 0 5.3-5.3l-2.4 2.4-2-2z"/>',
    settings: '<circle cx="12" cy="12" r="3"/><path d="M19 12a7 7 0 0 0-.1-1.2l2-1.5-2-3.4-2.3 1a7 7 0 0 0-2-1.2L14.2 3h-4.4l-.4 2.7a7 7 0 0 0-2 1.2l-2.3-1-2 3.4 2 1.5A7 7 0 0 0 5 12c0 .4 0 .8.1 1.2l-2 1.5 2 3.4 2.3-1a7 7 0 0 0 2 1.2l.4 2.7h4.4l.4-2.7a7 7 0 0 0 2-1.2l2.3 1 2-3.4-2-1.5c.1-.4.1-.8.1-1.2z"/>',
    diagnostics: '<path d="M3 12h4l2.5-6 4 12 2.5-6h5"/>',
    templates: '<path d="M5 4h11l3 3v13H5z"/><path d="M9 10h6M9 14h6M9 18h4"/>',
    profiles: '<path d="M12 3 3 7.5 12 12l9-4.5z"/><path d="M3 12l9 4.5 9-4.5M3 16.5 12 21l9-4.5"/>',
    notifications: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>'
  };

  /* ---------------- Formatierung (de-DE) ---------------- */
  function isNil(v) {
    return v === null || v === undefined || (typeof v === "number" && isNaN(v));
  }

  var fmt = {
    num: function (v, digits) {
      if (isNil(v)) return "—";
      var d = digits === undefined ? 1 : digits;
      try {
        return new Intl.NumberFormat("de-DE", { minimumFractionDigits: d, maximumFractionDigits: d }).format(Number(v));
      } catch (e) {
        return String(v);
      }
    },
    int: function (v) {
      return fmt.num(v, 0);
    },
    temp: function (v) {
      return isNil(v) ? "—" : fmt.num(v, 1) + " °C";
    },
    time: function (iso) {
      var d = iso ? new Date(iso) : null;
      if (!d || isNaN(d.getTime())) return "—";
      return d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
    },
    timeSec: function (iso) {
      var d = iso ? new Date(iso) : null;
      if (!d || isNaN(d.getTime())) return "—";
      return d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    },
    dateTime: function (iso) {
      var d = iso ? new Date(iso) : null;
      if (!d || isNaN(d.getTime())) return "—";
      return d.toLocaleString("de-DE", {
        day: "2-digit", month: "2-digit", year: "numeric",
        hour: "2-digit", minute: "2-digit"
      });
    },
    durationMin: function (min) {
      if (isNil(min)) return "—";
      var m = Math.max(0, Math.round(Number(min)));
      if (m < 60) return m + " Min.";
      var h = Math.floor(m / 60);
      var r = m % 60;
      return h + " Std. " + r + " Min.";
    },
    bytes: function (n) {
      if (isNil(n)) return "—";
      n = Number(n);
      if (n < 1024) return n + " B";
      if (n < 1024 * 1024) return fmt.num(n / 1024, 1) + " KB";
      if (n < 1024 * 1024 * 1024) return fmt.num(n / (1024 * 1024), 2) + " MB";
      return fmt.num(n / (1024 * 1024 * 1024), 2) + " GB";
    },
    uptime: function (sec) {
      if (isNil(sec)) return "—";
      var s = Math.max(0, Math.round(Number(sec)));
      if (s < 60) return s + " s";
      var d = Math.floor(s / 86400);
      var h = Math.floor((s % 86400) / 3600);
      var m = Math.floor((s % 3600) / 60);
      var parts = [];
      if (d > 0) parts.push(d + " T");
      if (d > 0 || h > 0) parts.push(h + " Std.");
      parts.push(m + " Min.");
      return parts.join(" ");
    }
  };
  KOBRA.fmt = fmt;

  /* ---------------- Zustand ---------------- */
  var state = KOBRA.state = {
    setup: null,
    printer: null,
    wsConnected: false,
    hadConnection: false,
    cached: false,
    unread: 0,
    lastStateAt: 0,
    error: null,
    auth: { enabled: false, authenticated: true, mode: null, corrupt: false }
  };

  var stateSubs = [];
  var setupSubs = [];
  var eventSubs = [];
  function onState(cb) { if (typeof cb === "function" && stateSubs.indexOf(cb) === -1) stateSubs.push(cb); }
  function offState(cb) { stateSubs = stateSubs.filter(function (f) { return f !== cb; }); }
  function onSetup(cb) { if (typeof cb === "function" && setupSubs.indexOf(cb) === -1) setupSubs.push(cb); }
  function offSetup(cb) { setupSubs = setupSubs.filter(function (f) { return f !== cb; }); }
  function onEvent(cb) { if (typeof cb === "function" && eventSubs.indexOf(cb) === -1) eventSubs.push(cb); }
  function offEvent(cb) { eventSubs = eventSubs.filter(function (f) { return f !== cb; }); }
  function notifyState() { stateSubs.slice().forEach(function (cb) { try { cb(state); } catch (e) { logErr(e); } }); }
  function notifySetup() { setupSubs.slice().forEach(function (cb) { try { cb(state); } catch (e) { logErr(e); } }); }
  function notifyEvent(msg) { eventSubs.slice().forEach(function (cb) { try { cb(msg); } catch (e) { logErr(e); } }); }
  function logErr(e) { if (window.console && console.error) console.error("[Kobra]", e); }

  /* ---------------- DOM Hilfsfunktionen ---------------- */
  function $(id) { return document.getElementById(id); }

  function metaById(id) {
    for (var i = 0; i < manifest.views.length; i++) {
      if (manifest.views[i].id === id) return manifest.views[i];
    }
    return null;
  }

  function setPill(el, cls, dotClass, label) {
    if (!el) return;
    el.className = "status-pill " + cls;
    el.innerHTML = "";
    if (dotClass) {
      var dot = document.createElement("span");
      dot.className = "dot " + dotClass;
      el.appendChild(dot);
    }
    el.appendChild(document.createTextNode(label));
  }

  function setChip(el, dotClass, label) {
    if (!el) return;
    el.className = "chip";
    el.innerHTML = "";
    var dot = document.createElement("span");
    dot.className = "dot " + (dotClass || "");
    el.appendChild(dot);
    el.appendChild(document.createTextNode(label));
  }

  /* ---------------- Toast ---------------- */
  var toastTimer = null;
  function toast(msg) {
    var el = $("toast");
    if (!el) return;
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.classList.remove("show"); }, 3200);
  }

  /* ---------------- Navigation ---------------- */
  var navBuilt = false;
  function buildNav() {
    var nav = $("nav");
    if (!nav || navBuilt) return;
    navBuilt = true;
    var registered = KOBRA.views || {};
    manifest.groups.forEach(function (group) {
      var label = document.createElement("div");
      label.className = "nav-label";
      label.textContent = group;
      nav.appendChild(label);
      manifest.views.filter(function (v) { return v.group === group; }).forEach(function (v) {
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = "nav-item";
        btn.setAttribute("data-route", v.id);
        var ic = document.createElement("span");
        ic.className = "nav-ic";
        ic.setAttribute("aria-hidden", "true");
        ic.innerHTML = '<svg viewBox="0 0 24 24">' + (ICONS[v.id] || "") + '</svg>';
        btn.appendChild(ic);
        var txt = document.createElement("span");
        txt.className = "nav-txt";
        txt.textContent = v.title;
        btn.appendChild(txt);
        if (!registered[v.id]) {
          var tag = document.createElement("span");
          tag.className = "nav-tag";
          tag.textContent = "Stufe " + v.stage;
          btn.appendChild(tag);
        }
        btn.addEventListener("click", function () { navigate(v.id); });
        nav.appendChild(btn);
      });
    });
  }

  function markActiveNav(id) {
    var nodes = document.querySelectorAll(".nav-item");
    Array.prototype.forEach.call(nodes, function (b) {
      var on = b.getAttribute("data-route") === id;
      b.classList.toggle("active", on);
      if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    var active = document.querySelector(".nav-item.active");
    if (active && active.scrollIntoView && window.innerWidth <= 980) {
      try { active.scrollIntoView({ block: "nearest", inline: "nearest" }); } catch (e) { /* alt */ }
    }
  }

  var activeView = null;

  function currentRouteId() {
    var h = (location.hash || "").replace(/^#\/?/, "").split("?")[0];
    return metaById(h) ? h : "dashboard";
  }

  function navigate(id) {
    if (!metaById(id)) id = "dashboard";
    if (currentRouteId() === id && activeView) {
      onRoute();
    } else {
      location.hash = "#/" + id;
    }
  }

  function onRoute() {
    var root = $("view-root");
    if (!root) return;
    if (document.body.classList.contains("auth-locked")) return;
    var id = currentRouteId();
    var meta = metaById(id);
    if (activeView && typeof activeView.unmount === "function") {
      try { activeView.unmount(); } catch (e) { logErr(e); }
    }
    activeView = null;
    root.innerHTML = "";
    root.scrollTop = 0;
    var view = KOBRA.views[id];
    try {
      if (view && typeof view.mount === "function") {
        activeView = view;
        view.mount(root, ctx);
      } else if (KOBRA.placeholder) {
        activeView = KOBRA.placeholder;
        KOBRA.placeholder.mount(root, ctx, meta);
      }
    } catch (e) {
      logErr(e);
      root.innerHTML = '<article class="card"><span class="status-pill bad">Fehler</span>' +
        '<p class="na-text">Diese Ansicht konnte nicht geladen werden.</p></article>';
    }
    markActiveNav(id);
    document.title = meta.title + " – Kobra S1 Control Center";
  }

  /* ---------------- Zugriffsschutz ---------------- */
  var loginBusy = false;

  function clearLocalData() {
    try { localStorage.removeItem(STATE_CACHE_KEY); } catch (e) { /* egal */ }
  }

  function setAuthLocked(locked) {
    var gate = $("login-gate");
    if (gate) gate.hidden = !locked;
    document.body.classList.toggle("auth-locked", !!locked);
    if (!locked) {
      var err = $("login-error");
      if (err) { err.hidden = true; err.textContent = ""; }
    }
  }

  function updateLoginGate() {
    var a = state.auth || { enabled: false, authenticated: true, mode: null, corrupt: false };
    var text = $("login-text");
    var hint = $("login-hint");
    var submit = $("login-submit");
    var input = $("login-secret");
    if (a.corrupt) {
      if (text) text.textContent = "Der Zugriffsschutz ist beschädigt. Bitte lokal auf dem Server mit scripts/auth-reset.sh zurücksetzen.";
      if (hint) hint.textContent = "Eine Anmeldung ist erst nach dem Zurücksetzen wieder möglich.";
      if (submit) submit.disabled = true;
      if (input) input.disabled = true;
    } else {
      if (text) text.textContent = "Der Zugriffsschutz ist aktiv. Bitte Passwort oder Zugangstoken eingeben.";
      if (hint) hint.textContent = "Die Anmeldung bleibt auf diesem Gerät gespeichert, bis du dich abmeldest oder die Sitzung abläuft.";
      if (submit) submit.disabled = false;
      if (input) input.disabled = false;
    }
  }

  function stopWebSocket() {
    clearTimeout(wsTimer);
    wsTimer = null;
    var sock = ws;
    ws = null;
    if (sock) {
      sock.onopen = null;
      sock.onmessage = null;
      sock.onclose = null;
      sock.onerror = null;
      try { sock.close(); } catch (e) { /* egal */ }
    }
    state.wsConnected = false;
  }

  function showLogin() {
    stopWebSocket();
    if (activeView && typeof activeView.unmount === "function") {
      try { activeView.unmount(); } catch (e) { logErr(e); }
    }
    activeView = null;
    var root = $("view-root");
    if (root) root.innerHTML = "";
    clearLocalData();
    state.setup = null;
    state.printer = null;
    state.cached = false;
    state.hadConnection = false;
    state.unread = 0;
    document.title = "Kobra S1 Control Center";
    updateBell();
    updateHeader();
    setAuthLocked(true);
    updateLoginGate();
    var input = $("login-secret");
    if (input && !input.disabled) {
      input.value = "";
      try { input.focus(); } catch (e) { /* egal */ }
    }
  }

  function startApp() {
    setAuthLocked(false);
    restoreCachedState();
    updateHeader();
    onRoute();
    connectWs();
    refreshSetup().catch(function () { /* Fehler wird über notifySetup angezeigt */ });
    refreshStatus();
    refreshUnread();
  }

  async function refreshAuthStatus() {
    try {
      var st = await api.get("/api/auth/status");
      if (st && typeof st === "object") {
        state.auth = st;
        return st;
      }
    } catch (e) { /* Server nicht erreichbar */ }
    return null;
  }

  async function bootAuth() {
    var st = await refreshAuthStatus();
    if (!st) {
      // Server nicht erreichbar: letzten bekannten Stand wie bisher offline zeigen.
      state.auth = { enabled: false, authenticated: true, mode: null, corrupt: false };
      startApp();
      return;
    }
    if (st.enabled && !st.authenticated) {
      showLogin();
      return;
    }
    startApp();
  }

  function handleUnauthorized() {
    if (document.body.classList.contains("auth-locked")) {
      clearLocalData();
      return;
    }
    state.auth = {
      enabled: true,
      authenticated: false,
      mode: state.auth && state.auth.mode ? state.auth.mode : null,
      corrupt: false
    };
    showLogin();
  }

  async function logout() {
    var res = await api.post("/api/auth/logout");
    state.auth = res || { enabled: false, authenticated: true, mode: null, corrupt: false };
    stopWebSocket();
    clearLocalData();
    try { history.replaceState(null, "", location.pathname + location.search); } catch (e) { location.hash = ""; }
    window.location.reload();
  }

  function bindLoginForm() {
    var form = $("login-form");
    if (!form) return;
    form.addEventListener("submit", async function (ev) {
      ev.preventDefault();
      if (loginBusy) return;
      var input = $("login-secret");
      var errEl = $("login-error");
      var btn = $("login-submit");
      var secret = input ? input.value : "";
      if (!secret) {
        if (errEl) { errEl.textContent = "Bitte Passwort oder Zugangstoken eingeben."; errEl.hidden = false; }
        if (input) input.focus();
        return;
      }
      loginBusy = true;
      if (btn) btn.disabled = true;
      if (errEl) { errEl.hidden = true; errEl.textContent = ""; }
      try {
        var res = await api.post("/api/auth/login", { secret: secret });
        state.auth = {
          enabled: res.enabled !== false,
          authenticated: res.authenticated === true,
          mode: res.mode || null,
          corrupt: res.corrupt === true
        };
        if (input) input.value = "";
        loginBusy = false;
        if (btn) btn.disabled = false;
        startApp();
      } catch (err) {
        loginBusy = false;
        if (btn) btn.disabled = false;
        if (errEl) {
          errEl.textContent = err.message || "Anmeldung fehlgeschlagen.";
          errEl.hidden = false;
        }
        if (input) input.focus();
      }
    });
  }

  /* ---------------- Header ---------------- */
  var SOURCE_LABEL = { demo: "Demo (simuliert)", live: "Live", none: "Keine" };

  function statusFor(p) {
    if (!p) return { cls: "muted", dot: "", label: "Verbinde …" };
    if (p.source === "none") return { cls: "muted", dot: "", label: "Nicht verbunden" };
    if (p.source === "live" && (!p.status || p.status === "unknown")) {
      // Ohne Telemetrie zählt nur der echte Verbindungszustand:
      // Grün nur, wenn die Cloud-Verbindung wirklich steht.
      var cc = p.connection ? p.connection.cloud : null;
      if (cc === "connected") return { cls: "ok", dot: "ok", label: "Live verbunden" };
      if (cc === "connecting") return { cls: "warn", dot: "warn live", label: "Cloud prüft" };
      if (cc === "disconnected") return { cls: "bad", dot: "bad", label: "Cloud getrennt" };
      return { cls: "muted", dot: "", label: "Nicht verbunden" };
    }
    switch (p.status) {
      case "printing": return { cls: "hot", dot: "hot live", label: "Druckt" };
      case "paused":   return { cls: "warn", dot: "warn", label: "Pausiert" };
      case "finished": return { cls: "ok", dot: "ok", label: "Fertig" };
      case "error":    return { cls: "bad", dot: "bad", label: "Fehler" };
      case "idle":     return { cls: "ok", dot: "ok", label: "Bereit" };
      case "offline":  return { cls: "muted", dot: "", label: "Offline" };
      default:         return { cls: "muted", dot: "", label: "Unbekannt" };
    }
  }

  KOBRA.statusFor = statusFor;

  function updateClock() {
    var el = $("hdr-clock");
    if (!el) return;
    var now = new Date();
    el.textContent = now.toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit", year: "numeric" }) +
      " · " + now.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
  }

  function updateHeader() {
    var p = state.printer;
    var setup = state.setup;

    var ribbon = $("demo-ribbon");
    if (ribbon) ribbon.hidden = !(setup && setup.demo_mode === true);

    var sub = $("hdr-sub");
    if (sub) {
      var model = p && p.ace && p.ace.model ? p.ace.model : "Control Center";
      sub.textContent = "· " + model;
    }

    var st = statusFor(p);
    setPill($("hdr-status"), st.cls, st.dot, st.label);
    var hdrDot = $("hdr-dot");
    if (hdrDot) hdrDot.className = "dot " + st.dot.replace(" live", "");

    var isDemo = !!(p && p.source === "demo");

    // Cloud-Chip (im Demo-Modus klar als simuliert kennzeichnen)
    var cloudEl = $("hdr-cloud");
    if (cloudEl) {
      var c = setup && setup.cloud ? setup.cloud.state : "none";
      var pc = p && p.connection ? p.connection.cloud : null;
      if (isDemo) setChip(cloudEl, "", "Cloud (Demo)");
      else if (pc === "connected" || c === "ok") setChip(cloudEl, "ok", "Cloud ok");
      else if (c === "checking" || pc === "connecting") setChip(cloudEl, "warn live", "Cloud prüft");
      else if (c === "rejected") setChip(cloudEl, "bad", "Cloud: Token abgelehnt");
      else if (c === "error") setChip(cloudEl, "bad", "Cloud-Fehler");
      else setChip(cloudEl, "", "Cloud –");
    }

    // MQTT-Chip (im Demo-Modus klar als simuliert kennzeichnen)
    var mqttEl = $("hdr-mqtt");
    if (mqttEl) {
      var m = p && p.connection ? p.connection.mqtt : "off";
      if (isDemo) setChip(mqttEl, "", "MQTT (Demo)");
      else if (m === "connected") setChip(mqttEl, "ok live", "MQTT live");
      else if (m === "connecting") setChip(mqttEl, "warn live", "MQTT verbindet");
      else if (m === "disconnected") setChip(mqttEl, "bad", "MQTT getrennt");
      else setChip(mqttEl, "", "MQTT –");
    }

    var offline = $("hdr-offline");
    if (offline) offline.hidden = !(state.hadConnection && !state.wsConnected);

    // Fuß der Seitenleiste: Quelle und Token
    var fs = $("foot-source");
    if (fs) fs.textContent = "Quelle: " + (p ? (SOURCE_LABEL[p.source] || "Unbekannt") : "—");
    var fdot = $("foot-dot");
    if (fdot) fdot.className = "dot " + (p && p.source === "demo" ? "warn" : p && p.source === "live" ? "ok" : "");

    var ft = $("foot-token");
    var tdot = $("foot-tdot");
    var t = setup && setup.token ? setup.token.state : "missing";
    if (ft) {
      if (t === "valid") ft.textContent = "Token: gültig" + (setup.token.days_left != null ? " (" + setup.token.days_left + " Tage)" : "");
      else if (t === "expiring") ft.textContent = "Token: läuft bald ab" + (setup.token.days_left != null ? " (" + setup.token.days_left + " Tage)" : "");
      else if (t === "expired") ft.textContent = "Token: abgelaufen";
      else if (t === "invalid") ft.textContent = "Token: ungültig";
      else if (t === "unknown") ft.textContent = "Token: unbekannt";
      else ft.textContent = "Token: fehlt";
    }
    if (tdot) {
      tdot.className = "dot " + (t === "valid" ? "ok" : t === "expiring" ? "warn" : (t === "expired" || t === "invalid") ? "bad" : "");
    }
  }

  /* ---------------- Letzter Stand (Offline-Anzeige) ---------------- */
  var STATE_CACHE_KEY = "kobra.lastState";

  function saveCachedState() {
    try {
      if (state.printer || state.setup) {
        localStorage.setItem(STATE_CACHE_KEY, JSON.stringify({
          printer: state.printer, setup: state.setup, at: Date.now()
        }));
      }
    } catch (e) { /* Speicher nicht verfügbar */ }
  }

  function restoreCachedState() {
    try {
      var raw = localStorage.getItem(STATE_CACHE_KEY);
      if (!raw) return;
      var c = JSON.parse(raw);
      if (!c || typeof c !== "object") return;
      if (c.printer && typeof c.printer === "object") state.printer = c.printer;
      if (c.setup && typeof c.setup === "object") state.setup = c.setup;
      state.cached = true;
      state.hadConnection = true;
      state.lastStateAt = typeof c.at === "number" ? c.at : 0;
    } catch (e) { /* ungültigen Cache ignorieren */ }
  }

  /* ---------------- Glocke / ungelesene Meldungen ---------------- */
  function updateBell() {
    var btn = $("hdr-bell");
    var cnt = $("hdr-bell-count");
    var n = typeof state.unread === "number" && state.unread > 0 ? state.unread : 0;
    if (btn) btn.classList.toggle("has-unread", n > 0);
    if (cnt) {
      cnt.hidden = !(n > 0);
      cnt.textContent = n > 99 ? "99+" : String(n);
    }
  }

  async function refreshUnread() {
    try {
      var res = await api.get("/api/notifications?limit=1");
      if (res && typeof res.unread === "number") {
        state.unread = res.unread;
        updateBell();
      }
    } catch (e) { /* Meldungsdienst eventuell nicht erreichbar */ }
  }

  /* ---------------- Daten laden ---------------- */
  async function refreshSetup() {
    try {
      var setup = await api.get("/api/setup");
      state.setup = setup;
      state.error = null;
      state.cached = false;
      saveCachedState();
      updateHeader();
      notifySetup();
      return setup;
    } catch (e) {
      state.error = e.message || "Server nicht erreichbar.";
      updateHeader();
      notifySetup();
      throw e;
    }
  }

  async function refreshStatus() {
    try {
      var st = await api.get("/api/status");
      if (st && typeof st === "object") {
        state.printer = st;
        state.lastStateAt = Date.now();
        state.error = null;
        state.cached = false;
        saveCachedState();
        updateHeader();
        notifyState();
      }
      return st;
    } catch (e) {
      if (!state.wsConnected) state.error = e.message || "Server nicht erreichbar.";
      updateHeader();
      notifyState();
      return null;
    }
  }

  function reload() {
    state.error = null;
    refreshSetup().catch(function () { notifySetup(); });
    refreshStatus();
    if (!wsConnectedNow()) connectWs();
    if (activeView && activeView.id === "dashboard") onRoute();
  }

  /* ---------------- WebSocket ---------------- */
  var ws = null;
  var wsTimer = null;
  var wsBackoff = 1000;

  function wsConnectedNow() {
    return !!(ws && ws.readyState === 1);
  }

  function scheduleWs() {
    clearTimeout(wsTimer);
    wsTimer = setTimeout(connectWs, wsBackoff);
    wsBackoff = Math.min(Math.round(wsBackoff * 1.6), 15000);
  }

  function handleEvent(msg) {
    if (!msg || typeof msg !== "object" || !msg.type) return;
    if (msg.type === "hello") {
      state.wsConnected = true;
      state.hadConnection = true;
      state.cached = false;
      updateHeader();
      updateBell();
      refreshUnread();
    } else if (msg.type === "state" && msg.data && msg.data.printer) {
      state.printer = msg.data.printer;
      state.lastStateAt = Date.now();
      state.error = null;
      state.cached = false;
      saveCachedState();
      updateHeader();
      notifyState();
    } else if (msg.type === "setup" && msg.data) {
      state.setup = msg.data;
      state.cached = false;
      saveCachedState();
      updateHeader();
      notifySetup();
    } else if (msg.type === "notification" && msg.data) {
      if (msg.data.notification) {
        try {
          if (localStorage.getItem("kobra.browserNotify") === "1" &&
              typeof window.Notification !== "undefined" &&
              window.Notification.permission === "granted") {
            var n = msg.data.notification;
            var bodyText = String(n.message || "");
            if (n.data && n.data.demo === true) bodyText += "\n(Demo-Modus: simuliert)";
            new window.Notification(String(n.title || "Kobra S1 Control Center"), {
              body: bodyText,
              tag: "kobra-" + String(n.id != null ? n.id : Date.now())
            });
          }
        } catch (e) { /* optionale Browser-Meldung */ }
      }
      if (typeof msg.data.unread === "number") {
        state.unread = msg.data.unread;
        updateBell();
      } else {
        refreshUnread();
      }
    }
    // Alle Ereignisse (auch künftige, z. B. Kamera) an interessierte Ansichten.
    notifyEvent(msg);
  }

  function connectWs() {
    if (document.body.classList.contains("auth-locked")) return;
    if (ws && (ws.readyState === 0 || ws.readyState === 1)) return;
    var proto = location.protocol === "https:" ? "wss:" : "ws:";
    var url = proto + "//" + location.host + "/ws";
    try {
      ws = new WebSocket(url);
    } catch (e) {
      scheduleWs();
      return;
    }
    ws.onopen = function () {
      state.wsConnected = true;
      state.hadConnection = true;
      wsBackoff = 1000;
      updateHeader();
    };
    ws.onmessage = function (ev) {
      var msg;
      try { msg = JSON.parse(ev.data); } catch (e) { return; }
      handleEvent(msg);
    };
    ws.onclose = function () {
      state.wsConnected = false;
      if (state.setup || state.printer) state.hadConnection = true;
      updateHeader();
      notifyState();
      // Immer den aktuellen Schutzstatus prüfen: Der Schutz kann inzwischen
      // eingeschaltet oder die Sitzung abgelaufen sein (auch bei 4401).
      refreshAuthStatus().then(function (st) {
        if (st) {
          state.auth = st;
          if (st.enabled && !st.authenticated) {
            handleUnauthorized();
            return;
          }
        }
        if (!document.body.classList.contains("auth-locked")) {
          scheduleWs();
        }
      });
    };
    ws.onerror = function () {
      try { ws.close(); } catch (e) { /* egal */ }
    };
  }

  /* ---------------- ctx für Ansichten ---------------- */
  var ctx = {
    api: api,
    state: state,
    fmt: fmt,
    onState: onState,
    offState: offState,
    onSetup: onSetup,
    offSetup: offSetup,
    onEvent: onEvent,
    offEvent: offEvent,
    toast: toast,
    navigate: navigate,
    refreshSetup: refreshSetup,
    refreshUnread: refreshUnread,
    refreshAuthStatus: refreshAuthStatus,
    logout: logout,
    reload: reload
  };

  /* ---------------- Start ---------------- */
  function init() {
    buildNav();
    updateClock();
    updateBell();
    try {
      if (new URLSearchParams(location.search).get("kiosk") === "1") {
        document.body.classList.add("kiosk");
      }
    } catch (e) { /* alte Browser */ }
    var bell = $("hdr-bell");
    if (bell) bell.addEventListener("click", function () { navigate("notifications"); });
    if ("serviceWorker" in navigator && (location.protocol === "https:" ||
        location.hostname === "localhost" || location.hostname === "127.0.0.1" || location.hostname === "[::1]")) {
      navigator.serviceWorker.register("/sw.js").catch(function (e) { logErr(e); });
    }
    setInterval(updateClock, 1000);
    // Demo-Ribbon: Text einmal setzen
    var ribbon = $("demo-ribbon");
    if (ribbon) {
      ribbon.innerHTML = "";
      ribbon.appendChild(document.createTextNode("Demo-Modus · simulierte Daten · kein Gerät verbunden"));
    }
    window.addEventListener("hashchange", onRoute);
    window.addEventListener("kobra:unauthorized", handleUnauthorized);
    updateHeader();
    bindLoginForm();
    bootAuth();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
