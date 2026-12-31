/* KOBRA S1 Control Center – Kamera-Ansicht (Welle 3)
 * Live-Kamera über WebRTC (Anycubic Cloud, Agora oder Kinesis Video).
 * Der Server vermittelt nur die Signalisierung; der Videostrom läuft direkt
 * vom Anbieter zum Browser. Start nur per Klick, ein aktiver Betrachter,
 * keine Snapshots oder Aufnahmen, kein Auto-Start.
 */
(function () {
  "use strict";
  var KOBRA = window.KOBRA;

  var PUSH_LABEL = {
    pushStarted: "Stream startet",
    initSuccess: "Initialisiert",
    initFailed: "Fehlgeschlagen",
    pushFailed: "Fehlgeschlagen"
  };

  var LOST_TEXT = "Verbindung verloren. Möglicherweise hat der Slicer oder die Anycubic-App " +
    "die Kamera übernommen. Bitte erneut starten.";

  var HTTPS_WARN = "WebRTC braucht im Browser normalerweise HTTPS. Im Heimnetz ist dafür " +
    "HTTPS nötig (z. B. Reverse-Proxy mit Zertifikat); ohne HTTPS kann das Bild leer bleiben.";

  var STEPS_LOST = 5000;

  /* ---------------- Modulzustand (wird bei mount/unmount gesetzt) ---------------- */
  var mounted = false;
  var rootEl = null;
  var ctxRef = null;
  var els = null;

  var status = normalizeStatus(null);
  var statusLoaded = false;
  var statusError = "";
  var statusBusy = false;
  var statusQueued = false;
  var statusStamp = null;

  var session = null;      // eigene aktive Sitzung {id, pc, serverStarted, active, ...}
  var starting = false;
  var startSeq = 0;
  var uiError = "";
  var notice = "";
  var lostNotice = "";
  var lastModeKey = "";

  /* ---------------- Hilfsfunktionen ---------------- */
  function normalizeStatus(data) {
    var d = data && typeof data === "object" ? data : {};
    var s = d.session && typeof d.session === "object" ? d.session : {};
    return {
      available: d.available === true ? true : d.available === false ? false : null,
      streaming: d.streaming === true ? true : d.streaming === false ? false : null,
      push_state: typeof d.push_state === "string" && d.push_state ? d.push_state : null,
      session: {
        active: s.active === true,
        session_id: typeof s.session_id === "string" ? s.session_id : null,
        transport: s.transport === "agora" || s.transport === "kvs" ? s.transport : null,
        started_at: typeof s.started_at === "string" ? s.started_at : null,
        viewer: typeof s.viewer === "string" ? s.viewer : null
      }
    };
  }

  function modeInfo() {
    var st = ctxRef ? ctxRef.state : {};
    var printer = st ? st.printer : null;
    var setup = st ? st.setup : null;
    var demo = !!((setup && setup.demo_mode === true) || (printer && printer.source === "demo"));
    var source = printer ? printer.source : null;
    var liveConnected = !!(printer && printer.source === "live" && printer.connection &&
      printer.connection.cloud === "connected" && printer.connection.mqtt === "connected");
    return { demo: demo, source: source, liveConnected: liveConnected };
  }

  function modeKey() {
    var m = modeInfo();
    return (m.demo ? "demo" : "real") + "|" + (m.source || "") + "|" + (m.liveConnected ? "1" : "0");
  }

  function isSecure() {
    try {
      if (typeof window.isSecureContext === "boolean") return window.isSecureContext;
      return location.protocol === "https:" || location.hostname === "localhost" ||
        location.hostname === "127.0.0.1" || location.hostname === "[::1]";
    } catch (e) {
      return false;
    }
  }

  function transportLabel(t) {
    if (t === "agora") return "Agora (Shengwang)";
    if (t === "kvs") return "Kinesis Video";
    return "—";
  }

  function makeSessionId() {
    var bytes = new Uint8Array(8);
    try {
      if (window.crypto && typeof window.crypto.getRandomValues === "function") {
        window.crypto.getRandomValues(bytes);
      } else {
        for (var i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
      }
    } catch (e) {
      for (var j = 0; j < bytes.length; j++) bytes[j] = Math.floor(Math.random() * 256);
    }
    var out = "";
    for (var k = 0; k < bytes.length; k++) out += ("0" + bytes[k].toString(16)).slice(-2);
    // 3 + 16 = 19 Zeichen, nur [a-z0-9] → passt zu ^[A-Za-z0-9_-]{8,64}$
    return "cam" + out;
  }

  function setText(node, text) {
    if (node) node.textContent = text == null ? "—" : String(text);
  }

  function setPill(node, cls, label) {
    if (!node) return;
    node.className = "status-pill " + cls;
    node.textContent = label;
  }

  function kvRow(label, id) {
    return '<div class="kv"><span>' + label + '</span><b id="' + id + '">—</b></div>';
  }

  /* ---------------- Skelett ---------------- */
  function skeleton() {
    return [
      '<div class="page-head">',
        '<div><h1>Kamera</h1>',
        '<p>Live-Kamera über WebRTC. Start und Stopp nur per Klick, ein aktiver Betrachter.</p></div>',
        '<div class="stamp">Kobra S1 Control Center<br>Welle 3 · Gerät</div>',
      '</div>',
      '<div id="cam-banners" class="cam-banners"></div>',
      '<div class="grid">',
        '<article class="card c8 cam-video-card">',
          '<div class="card-head"><h2>Live-Bild</h2>',
            '<span class="status-pill muted" id="cam-pill">Nicht gestartet</span></div>',
          '<div class="cam-stage" id="cam-stage">',
            '<video id="cam-video" class="cam-video" autoplay playsinline muted ',
              'aria-label="Live-Kamerabild"></video>',
            '<div class="cam-placeholder" id="cam-placeholder" aria-live="polite">',
              '<div class="cam-ph-icon" aria-hidden="true">',
                '<svg viewBox="0 0 24 24"><path d="M3 8.5A2.5 2.5 0 0 1 5.5 6h8A2.5 2.5 0 0 1 16 8.5v7a2.5 2.5 0 0 1-2.5 2.5h-8A2.5 2.5 0 0 1 3 15.5z"/>',
                '<path d="M16 10.5l5-3v9l-5-3"/></svg>',
              '</div>',
              '<div class="cam-ph-title" id="cam-ph-title">Kamera ist aus</div>',
              '<div class="cam-ph-text" id="cam-ph-text"></div>',
            '</div>',
          '</div>',
          '<p class="form-error cam-error" id="cam-error" role="alert" hidden></p>',
          '<p class="alert warn cam-notice" id="cam-notice" role="status" hidden></p>',
          '<div class="cam-controls">',
            '<button class="btn primary" type="button" id="cam-start">Kamera starten</button>',
            '<button class="btn" type="button" id="cam-stop" disabled>Kamera stoppen</button>',
            '<button class="btn" type="button" id="cam-full" disabled>Vollbild</button>',
          '</div>',
          '<p class="hint cam-note">Nur ein Betrachter gleichzeitig; die neueste Sitzung bei ' +
            'Anycubic gewinnt. Snapshots und Aufnahmen sind über die Anycubic Cloud nicht möglich. ' +
            'Das Bild läuft direkt vom Anbieter zum Browser, nie über den Server.</p>',
        '</article>',
        '<div class="c4 stack">',
          '<article class="card">',
            '<div class="card-head"><h2>Kamerastatus</h2><span class="hint" id="cam-stamp">—</span></div>',
            kvRow("Kamera laut Drucker", "cam-st-available"),
            kvRow("Streaming laut Drucker", "cam-st-streaming"),
            kvRow("Push-Status", "cam-st-push"),
            kvRow("Sitzung", "cam-st-session"),
            kvRow("Transport", "cam-st-transport"),
            kvRow("Betrachter", "cam-st-viewer"),
            kvRow("Gestartet", "cam-st-started"),
            kvRow("Eigene Verbindung", "cam-st-own"),
            kvRow("HTTPS", "cam-st-https"),
            '<p class="form-error cam-st-error" id="cam-st-error" role="alert" hidden></p>',
            '<div class="cam-status-actions">',
              '<button class="btn small" type="button" id="cam-refresh">Status aktualisieren</button>',
            '</div>',
          '</article>',
          '<article class="card cam-help">',
            '<div class="card-head"><h2>Hinweise</h2></div>',
            '<ul class="cam-hints">',
              '<li>Die Kamera startet nur per Klick, nie automatisch im Hintergrund.</li>',
              '<li>Nur ein Betrachter gleichzeitig; die neueste Sitzung bei Anycubic gewinnt.</li>',
              '<li>Slicer oder Handy-App können die Kamera übernehmen. Dann dort schließen und hier erneut starten.</li>',
              '<li>Snapshots und Aufnahmen sind über die Anycubic Cloud nicht möglich.</li>',
              '<li>Für WebRTC im Heimnetz ist meist HTTPS nötig (Reverse-Proxy mit Zertifikat).</li>',
            '</ul>',
          '</article>',
        '</div>',
      '</div>'
    ].join("");
  }

  function collectEls() {
    var q = function (sel) { return rootEl.querySelector(sel); };
    return {
      banners: q("#cam-banners"),
      stage: q("#cam-stage"),
      video: q("#cam-video"),
      placeholder: q("#cam-placeholder"),
      phTitle: q("#cam-ph-title"),
      phText: q("#cam-ph-text"),
      pill: q("#cam-pill"),
      error: q("#cam-error"),
      notice: q("#cam-notice"),
      start: q("#cam-start"),
      stop: q("#cam-stop"),
      full: q("#cam-full"),
      refresh: q("#cam-refresh"),
      stamp: q("#cam-stamp"),
      stAvailable: q("#cam-st-available"),
      stStreaming: q("#cam-st-streaming"),
      stPush: q("#cam-st-push"),
      stSession: q("#cam-st-session"),
      stTransport: q("#cam-st-transport"),
      stViewer: q("#cam-st-viewer"),
      stStarted: q("#cam-st-started"),
      stOwn: q("#cam-st-own"),
      stHttps: q("#cam-st-https"),
      stError: q("#cam-st-error")
    };
  }

  /* ---------------- Anzeige ---------------- */
  function renderBanners() {
    if (!els) return;
    var m = modeInfo();
    var st = ctxRef ? ctxRef.state : {};
    var printer = st ? st.printer : null;
    var html = "";

    if (!isSecure()) {
      html += '<div class="alert warn cam-banner"><b>HTTPS-Hinweis.</b> ' + HTTPS_WARN + '</div>';
    }

    if (m.demo) {
      html += '<div class="alert warn cam-banner"><b>Demo-Modus.</b> Es gibt keine echte Kamera. ' +
        'Starten ist nur mit Live-Verbindung möglich.</div>';
    } else if (printer && printer.source === "none") {
      html += '<div class="alert cam-banner"><b>Keine Datenquelle.</b> Richte zuerst unter ' +
        'Einstellungen einen Slicer-Token ein; die Kamera braucht eine Live-Verbindung. ' +
        '<button class="btn small cam-inline-btn" type="button" data-cam-goto="settings">' +
        'Zur Einrichtung</button></div>';
    } else if (printer && printer.source === "live" && !m.liveConnected) {
      html += '<div class="alert warn cam-banner"><b>Nicht verbunden.</b> Keine Verbindung zur ' +
        'Anycubic Cloud. Die Kamera ist erst nach erfolgreicher Verbindung verfügbar.</div>';
    } else if (m.source === "live" && m.liveConnected && statusLoaded && status.available === false) {
      html += '<div class="alert cam-banner"><b>Keine Kamera.</b> Der Drucker meldet, dass keine ' +
        'Kamera vorhanden ist.</div>';
    }

    els.banners.innerHTML = html;
  }

  function ownConnectionState() {
    if (!session || !session.pc) return null;
    try {
      return session.pc.connectionState || "new";
    } catch (e) {
      return null;
    }
  }

  function ownLabel() {
    if (starting) return "Startet …";
    if (!session) return "—";
    var c = ownConnectionState();
    if (c === "connected") return "Verbunden";
    if (c === "failed") return "Fehlgeschlagen";
    if (c === "disconnected") return "Getrennt";
    if (c === "closed") return "Beendet";
    return "Verbinde …";
  }

  function placeholderContent() {
    var m = modeInfo();
    var st = ctxRef ? ctxRef.state : {};
    var printer = st ? st.printer : null;

    if (starting) {
      return { title: "Kamera wird gestartet …", text: "Zugangsdaten werden geholt und die Signalisierung aufgebaut." };
    }
    if (session) {
      var c = ownConnectionState();
      if (session.gotTrack && c === "connected") return null; // Bild sichtbar, Hinweis ausblenden
      if (c === "disconnected") {
        return { title: "Verbindung unterbrochen", text: "Die Verbindung ist getrennt. Warten auf Wiederverbindung …" };
      }
      if (c === "failed") {
        return { title: "Verbindung fehlgeschlagen", text: LOST_TEXT };
      }
      return { title: "Verbinde …", text: "Signalisierung läuft. Das Bild erscheint, sobald die Verbindung steht." };
    }
    if (m.demo) {
      return { title: "Demo-Modus", text: "Es gibt keine echte Kamera. Starten ist nur mit Live-Verbindung möglich." };
    }
    if (!printer) {
      return { title: "Lade Status …", text: "Verbindung zum Server wird hergestellt." };
    }
    if (printer.source === "none") {
      return { title: "Keine Datenquelle", text: "Richte zuerst einen Slicer-Token ein. Die Kamera braucht eine Live-Verbindung." };
    }
    if (printer.source === "live" && !m.liveConnected) {
      return { title: "Nicht verbunden", text: "Keine Verbindung zur Anycubic Cloud. Die Kamera ist erst nach erfolgreicher Verbindung verfügbar." };
    }
    if (statusError) {
      return { title: "Status nicht verfügbar", text: "Der Kamerastatus konnte nicht geladen werden." };
    }
    if (!statusLoaded) {
      return { title: "Lade Status …", text: "Kamerastatus wird geladen." };
    }
    if (status.available === false) {
      return { title: "Keine Kamera", text: "Der Drucker meldet keine Kamera." };
    }
    if (status.session.active) {
      return { title: "Sitzung aktiv", text: "Es ist bereits eine Kamera-Sitzung aktiv. Bitte zuerst stoppen." };
    }
    if (lostNotice) {
      return { title: "Verbindung verloren", text: lostNotice };
    }
    return { title: "Kamera ist aus", text: "Klick auf „Kamera starten“, um die Sitzung zu öffnen. Die Kamera startet nie automatisch." };
  }

  function renderPlaceholder() {
    if (!els) return;
    var ph = placeholderContent();
    if (!ph) {
      els.placeholder.hidden = true;
      els.video.classList.add("cam-video-live");
      return;
    }
    els.placeholder.hidden = false;
    els.video.classList.remove("cam-video-live");
    setText(els.phTitle, ph.title);
    setText(els.phText, ph.text);
  }

  function renderConnection() {
    if (!els) return;
    var cls = "muted";
    var label = "Nicht gestartet";
    if (starting) {
      cls = "warn"; label = "Startet …";
    } else if (session) {
      var c = ownConnectionState();
      if (c === "connected") { cls = "ok"; label = "Verbunden"; }
      else if (c === "failed") { cls = "bad"; label = "Fehlgeschlagen"; }
      else if (c === "disconnected") { cls = "warn"; label = "Getrennt"; }
      else { cls = "warn"; label = "Verbinde …"; }
    } else if (status.session.active) {
      cls = "warn"; label = "Sitzung aktiv";
    }
    setPill(els.pill, cls, label);
    setText(els.stOwn, ownLabel());
  }

  function renderStatus() {
    if (!els) return;
    setText(els.stAvailable, status.available === true ? "Vorhanden" : status.available === false ? "Nicht vorhanden" : "Unbekannt");
    setText(els.stStreaming, status.streaming === true ? "Ja" : status.streaming === false ? "Nein" : "Unbekannt");
    setText(els.stPush, status.push_state ? (PUSH_LABEL[status.push_state] || status.push_state) : "—");

    if (status.session.active) {
      var sess = "Aktiv";
      if (session && status.session.session_id && status.session.session_id === session.id) sess = "Aktiv (eigene)";
      else if (status.session.viewer) sess = "Aktiv · " + status.session.viewer;
      setText(els.stSession, sess);
    } else {
      setText(els.stSession, "Keine");
    }
    setText(els.stTransport, transportLabel(status.session.transport));
    setText(els.stViewer, status.session.viewer || "—");
    setText(els.stStarted, status.session.started_at ? ctxRef.fmt.timeSec(status.session.started_at) : "—");
    setText(els.stHttps, isSecure() ? "Sicherer Kontext" : "Nicht sicher (HTTP)");
    setText(els.stamp, statusStamp ? "Stand " + ctxRef.fmt.timeSec(statusStamp) : "—");

    if (statusError) {
      els.stError.textContent = statusError;
      els.stError.hidden = false;
    } else {
      els.stError.textContent = "";
      els.stError.hidden = true;
    }
  }

  function startBlockReason() {
    var m = modeInfo();
    var st = ctxRef ? ctxRef.state : {};
    var printer = st ? st.printer : null;
    if (statusError) return statusError;
    if (starting) return "Die Kamera wird bereits gestartet.";
    if (session) return "Die Kamera-Sitzung läuft bereits.";
    if (m.demo) return "Demo-Modus: Es gibt keine echte Kamera.";
    if (!printer) return "Der Status wird noch geladen.";
    if (printer.source === "none") return "Keine Datenquelle eingerichtet.";
    if (printer.source !== "live") return "Keine Live-Verbindung.";
    if (!m.liveConnected) return "Keine Verbindung zur Anycubic Cloud.";
    if (!statusLoaded) return "Der Kamerastatus wird noch geladen.";
    if (status.available === false) return "Der Drucker meldet keine Kamera.";
    if (status.session.active) return "Es ist bereits eine Kamera-Sitzung aktiv. Bitte zuerst stoppen.";
    if (typeof window.RTCPeerConnection !== "function") return "Dieser Browser unterstützt kein WebRTC.";
    return "";
  }

  function renderButtons() {
    if (!els) return;
    var reason = startBlockReason();
    els.start.disabled = !!reason;
    els.start.title = reason || "Kamera-Sitzung starten (nur per Klick).";

    var canStop = !!(session || starting || status.session.active);
    els.stop.disabled = !canStop;
    els.stop.title = canStop ? "Kamera-Sitzung beenden." : "Es läuft keine Kamera-Sitzung.";

    var canFull = !!(session && session.gotTrack && document.fullscreenEnabled !== false &&
      els.stage && typeof els.stage.requestFullscreen === "function");
    els.full.disabled = !canFull;
    els.full.title = canFull ? "Live-Bild im Vollbild anzeigen." : "Vollbild ist erst mit laufendem Bild verfügbar.";
    els.full.textContent = document.fullscreenElement ? "Vollbild beenden" : "Vollbild";
  }

  function renderMessages() {
    if (!els) return;
    if (uiError) {
      els.error.textContent = uiError;
      els.error.hidden = false;
    } else {
      els.error.textContent = "";
      els.error.hidden = true;
    }
    var text = notice || "";
    if (text) {
      els.notice.textContent = text;
      els.notice.hidden = false;
    } else {
      els.notice.textContent = "";
      els.notice.hidden = true;
    }
  }

  function render() {
    if (!mounted || !els) return;
    renderBanners();
    renderPlaceholder();
    renderConnection();
    renderStatus();
    renderButtons();
    renderMessages();
  }

  /* ---------------- Status laden ---------------- */
  async function loadStatus() {
    if (!mounted || !ctxRef) return;
    if (statusBusy) {
      // Während einer laufenden Abfrage angefragt: danach sicher einmal neu laden.
      statusQueued = true;
      return;
    }
    statusBusy = true;
    try {
      var data = await ctxRef.api.get("/api/camera/status");
      if (!mounted) return;
      status = normalizeStatus(data);
      statusLoaded = true;
      statusError = "";
      statusStamp = new Date().toISOString();
    } catch (e) {
      if (!mounted) return;
      statusError = (e && e.message) ? e.message : "Kamerastatus konnte nicht geladen werden.";
    } finally {
      statusBusy = false;
    }
    if (!mounted) return;
    render();
    if (statusQueued) {
      statusQueued = false;
      loadStatus();
    }
  }

  /* ---------------- Video ---------------- */
  function clearVideo() {
    if (!els || !els.video) return;
    try { els.video.pause(); } catch (e) { /* egal */ }
    try { els.video.srcObject = null; } catch (e2) { /* egal */ }
    try { els.video.removeAttribute("src"); } catch (e3) { /* egal */ }
    if (els.video.classList) els.video.classList.remove("cam-video-live");
  }

  function postCandidate(s, cand) {
    if (!s || !cand || !cand.candidate) return;
    var api = (ctxRef && ctxRef.api) || s.api || null;
    if (!api) return;
    var body = {
      session_id: s.id,
      candidate: {
        candidate: cand.candidate,
        sdpMid: cand.sdpMid == null ? null : cand.sdpMid,
        sdpMLineIndex: cand.sdpMLineIndex == null ? null : cand.sdpMLineIndex
      }
    };
    return api.post("/api/camera/candidates", body).catch(function () {
      /* Ein einzelner Kandidat darf die Sitzung nicht abbrechen. */
    });
  }

  function addRemoteCandidate(s, cand) {
    if (!s || !s.pc || !cand) return;
    try {
      var pr = s.pc.addIceCandidate(cand);
      if (pr && typeof pr.catch === "function") pr.catch(function () { /* egal */ });
    } catch (e) { /* einzelner Kandidat */ }
  }

  function waitIceGathering(pc, maxMs) {
    return new Promise(function (resolve) {
      var done = false;
      var timer = null;
      function finish() {
        if (done) return;
        done = true;
        if (timer) clearTimeout(timer);
        try { pc.removeEventListener("icegatheringstatechange", onChange); } catch (e) { /* egal */ }
        resolve();
      }
      function onChange() {
        try {
          if (pc.iceGatheringState === "complete") finish();
        } catch (e) { finish(); }
      }
      try {
        if (pc.iceGatheringState === "complete") { finish(); return; }
        pc.addEventListener("icegatheringstatechange", onChange);
      } catch (e2) {
        finish();
        return;
      }
      timer = setTimeout(finish, maxMs);
    });
  }

  function detachSession(s, deleteOnServer) {
    if (!s) return;
    if (s.disconnectTimer) {
      clearTimeout(s.disconnectTimer);
      s.disconnectTimer = null;
    }
    if (s.pc) {
      try { s.pc.onicecandidate = null; } catch (e) { /* egal */ }
      try { s.pc.ontrack = null; } catch (e2) { /* egal */ }
      try { s.pc.onconnectionstatechange = null; } catch (e3) { /* egal */ }
      try { s.pc.close(); } catch (e4) { /* egal */ }
      s.pc = null;
    }
    clearVideo();
    var api = (ctxRef && ctxRef.api) || s.api || null;
    if (deleteOnServer && s.serverStarted && api) {
      api.del("/api/camera/session").catch(function () { /* egal */ });
    }
    if (typeof document !== "undefined" && document.fullscreenElement && els && els.stage &&
        els.stage.contains && els.stage.contains(document.fullscreenElement)) {
      try { document.exitFullscreen(); } catch (e5) { /* egal */ }
    }
  }

  function handleLost(s) {
    if (session !== s) return;
    startSeq++;
    session = null;
    starting = false;
    detachSession(s, true);
    lostNotice = LOST_TEXT;
    notice = LOST_TEXT;
    uiError = "";
    render();
    loadStatus();
  }

  async function startCamera() {
    if (startBlockReason()) return;
    if (!ctxRef) return;

    var seq = ++startSeq;
    var api = ctxRef.api;
    starting = true;
    lostNotice = "";
    notice = "";
    uiError = "";
    var pc = null;
    try {
      pc = new window.RTCPeerConnection({ iceServers: [] });
    } catch (e) {
      starting = false;
      uiError = "WebRTC konnte in diesem Browser nicht gestartet werden.";
      render();
      return;
    }
    if (typeof pc.addTransceiver === "function") {
      try { pc.addTransceiver("video", { direction: "recvonly" }); } catch (e2) { /* egal */ }
    }

    var s = {
      id: makeSessionId(),
      pc: pc,
      api: api,
      serverStarted: false,
      active: false,
      remoteSet: false,
      gotTrack: false,
      transport: null,
      disconnectTimer: null,
      pending: [],
      remoteCandidates: [],
      seq: seq
    };
    session = s;

    pc.ontrack = function (ev) {
      if (session !== s || !els || !els.video) return;
      var stream = null;
      if (ev && ev.streams && ev.streams[0]) {
        stream = ev.streams[0];
      } else if (ev && ev.track && typeof window.MediaStream === "function") {
        try { stream = new window.MediaStream([ev.track]); } catch (e) { stream = null; }
      }
      if (stream) {
        try { els.video.srcObject = stream; } catch (e2) { /* egal */ }
        try {
          var pr = els.video.play();
          if (pr && typeof pr.catch === "function") pr.catch(function () { /* Autoplay-Hinweis egal */ });
        } catch (e3) { /* egal */ }
      }
      s.gotTrack = true;
      render();
    };

    pc.onicecandidate = function (ev) {
      if (session !== s) return;
      if (!ev || !ev.candidate || !ev.candidate.candidate) return;
      var c = {
        candidate: ev.candidate.candidate,
        sdpMid: ev.candidate.sdpMid == null ? null : ev.candidate.sdpMid,
        sdpMLineIndex: ev.candidate.sdpMLineIndex == null ? null : ev.candidate.sdpMLineIndex
      };
      if (s.active) postCandidate(s, c);
      else s.pending.push(c);
    };

    pc.onconnectionstatechange = function () {
      if (session !== s) return;
      var c = "new";
      try { c = pc.connectionState || "new"; } catch (e) { /* egal */ }
      if (c === "connected") {
        if (s.disconnectTimer) { clearTimeout(s.disconnectTimer); s.disconnectTimer = null; }
      } else if (c === "failed") {
        handleLost(s);
        return;
      } else if (c === "disconnected") {
        if (!s.disconnectTimer) {
          s.disconnectTimer = setTimeout(function () {
            s.disconnectTimer = null;
            if (session !== s) return;
            var now = "";
            try { now = pc.connectionState || ""; } catch (e2) { /* egal */ }
            if (now === "disconnected" || now === "failed") handleLost(s);
          }, STEPS_LOST);
        }
      }
      render();
    };

    render();

    try {
      var offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      await waitIceGathering(pc, 2000);
      if (startSeq !== seq || session !== s) return;
      var offerSdp = (pc.localDescription && pc.localDescription.sdp) || (offer && offer.sdp) || "";
      if (!offerSdp) throw new Error("Das SDP-Angebot konnte nicht erzeugt werden.");

      var res = await api.post("/api/camera/session", {
        offer_sdp: offerSdp,
        session_id: s.id
      });
      if (startSeq !== seq || session !== s) {
        // Während des Starts abgebrochen: falls der Server gestartet hat, Sitzung beenden.
        api.del("/api/camera/session").catch(function () { /* egal */ });
        return;
      }
      s.serverStarted = true;
      s.transport = res && res.transport ? res.transport : null;
      if (!res || typeof res.answer_sdp !== "string" || !res.answer_sdp) {
        throw new Error("Der Server hat keine Antwort-SDP geliefert.");
      }
      await pc.setRemoteDescription({ type: "answer", sdp: res.answer_sdp });
      if (startSeq !== seq || session !== s) {
        api.del("/api/camera/session").catch(function () { /* egal */ });
        return;
      }
      s.remoteSet = true;
      s.active = true;
      starting = false;
      var queued = s.pending.slice();
      s.pending = [];
      queued.forEach(function (c) { postCandidate(s, c); });
      var remoteQueued = s.remoteCandidates.slice();
      s.remoteCandidates = [];
      remoteQueued.forEach(function (ch) { addRemoteCandidate(s, ch); });
      render();
      loadStatus();
    } catch (err) {
      if (session === s) {
        startSeq++;
        session = null;
        starting = false;
        detachSession(s, s.serverStarted);
        uiError = (err && err.message) ? err.message : "Die Kamera-Sitzung konnte nicht geöffnet werden.";
        render();
        loadStatus();
      }
    }
  }

  function stopCamera(deleteOnServer, message) {
    startSeq++;
    var s = session;
    session = null;
    starting = false;
    lostNotice = "";
    uiError = "";
    notice = message || "";
    if (s) {
      detachSession(s, deleteOnServer !== false);
    } else if (deleteOnServer !== false && ctxRef) {
      ctxRef.api.del("/api/camera/session").catch(function () { /* egal */ });
    }
    render();
    if (deleteOnServer !== false) loadStatus();
  }

  function toggleFullscreen() {
    if (!els || !els.stage) return;
    try {
      if (document.fullscreenElement) {
        var ex = document.exitFullscreen();
        if (ex && typeof ex.catch === "function") ex.catch(function () { /* egal */ });
        return;
      }
      if (typeof els.stage.requestFullscreen !== "function") {
        uiError = "Vollbild ist in diesem Browser nicht verfügbar.";
        render();
        return;
      }
      var req = els.stage.requestFullscreen();
      if (req && typeof req.catch === "function") {
        req.catch(function () {
          uiError = "Vollbild konnte nicht geöffnet werden.";
          render();
        });
      }
    } catch (e) {
      uiError = "Vollbild ist in diesem Browser nicht verfügbar.";
      render();
    }
  }

  /* ---------------- Ereignisse ---------------- */
  function onFullscreenChange() {
    if (els) {
      els.full.textContent = document.fullscreenElement ? "Vollbild beenden" : "Vollbild";
    }
    renderButtons();
  }

  function onStateChange() {
    if (!mounted) return;
    var m = modeInfo();
    if (session && session.serverStarted) {
      if (m.demo || m.source === "none" || (m.source === "live" && !m.liveConnected)) {
        stopCamera(true, "Die Kamera-Sitzung wurde beendet, weil die Live-Verbindung nicht mehr aktiv ist.");
        return;
      }
    }
    var key = modeKey();
    if (key !== lastModeKey) {
      lastModeKey = key;
      render();
      loadStatus();
      return;
    }
    render();
  }

  function onWsEvent(msg) {
    if (!mounted || !msg || msg.type !== "camera" || !msg.data) return;
    var d = msg.data;

    if (d.kind === "candidate") {
      if (session && d.session_id === session.id && d.candidate) {
        var ch = {
          candidate: d.candidate.candidate,
          sdpMid: d.candidate.sdpMid == null ? null : d.candidate.sdpMid,
          sdpMLineIndex: d.candidate.sdpMLineIndex == null ? null : d.candidate.sdpMLineIndex
        };
        if (session.remoteSet) addRemoteCandidate(session, ch);
        else session.remoteCandidates.push(ch);
      }
      return;
    }

    if (d.kind === "state") {
      status = normalizeStatus({
        available: d.available,
        streaming: d.streaming,
        push_state: d.push_state,
        session: d.session
      });
      statusLoaded = true;
      statusError = "";
      statusStamp = new Date().toISOString();

      var ended = !!(session && session.serverStarted && !starting && d.session &&
        d.session.active !== true && (!d.session.session_id || d.session.session_id === session.id));
      if (ended) {
        startSeq++;
        var s = session;
        session = null;
        detachSession(s, false); // Server hat die Sitzung bereits beendet.
        if (d.reason === "connection_lost") {
          lostNotice = LOST_TEXT;
          notice = LOST_TEXT;
        } else if (d.reason === "quelle") {
          notice = "Die Kamera-Sitzung wurde beendet, weil sich die Datenquelle geändert hat.";
        } else if (d.reason === "shutdown") {
          notice = "Die Kamera-Sitzung wurde beendet, weil der Server heruntergefahren wird.";
        } else if (d.reason === "user") {
          notice = "Die Kamera-Sitzung wurde von einem anderen Gerät beendet.";
        } else {
          notice = "Die Kamera-Sitzung wurde beendet.";
        }
        uiError = "";
      }
      render();
      return;
    }
  }

  /* ---------------- Ansicht ---------------- */
  var view = {
    id: "camera",
    title: "Kamera",
    group: "Betrieb",
    stage: 1,

    mount: function (el, ctx) {
      mounted = true;
      ctxRef = ctx;
      rootEl = el;

      status = normalizeStatus(null);
      statusLoaded = false;
      statusError = "";
      statusBusy = false;
      statusQueued = false;
      statusStamp = null;
      session = null;
      starting = false;
      startSeq = 0;
      uiError = "";
      notice = "";
      lostNotice = "";
      lastModeKey = modeKey();

      el.innerHTML = '<div class="cam-root">' + skeleton() + '</div>';
      els = collectEls();

      this._onStart = function () { startCamera(); };
      this._onStop = function () {
        // Keine Erfolgsmeldung vortäuschen; der neue Status kommt über die API bzw. das WS-Ereignis.
        stopCamera(true, "");
      };
      this._onFull = function () { toggleFullscreen(); };
      this._onRefresh = function () { loadStatus(); };
      this._onClick = function (ev) {
        var target = ev.target;
        while (target && target !== rootEl) {
          if (target.getAttribute && target.getAttribute("data-cam-goto")) {
            ctx.navigate(target.getAttribute("data-cam-goto"));
            return;
          }
          target = target.parentNode;
        }
      };
      this._onState = function () { onStateChange(); };
      this._onWs = function (msg) { onWsEvent(msg); };
      this._onFs = function () { onFullscreenChange(); };

      if (els.start) els.start.addEventListener("click", this._onStart);
      if (els.stop) els.stop.addEventListener("click", this._onStop);
      if (els.full) els.full.addEventListener("click", this._onFull);
      if (els.refresh) els.refresh.addEventListener("click", this._onRefresh);
      rootEl.addEventListener("click", this._onClick);
      ctx.onState(this._onState);
      ctx.onSetup(this._onState);
      ctx.onEvent(this._onWs);
      document.addEventListener("fullscreenchange", this._onFs);

      render();
      loadStatus();
    },

    unmount: function () {
      var el = rootEl;
      var ctx = ctxRef;
      mounted = false;
      startSeq++;
      var s = session;
      session = null;
      starting = false;
      if (s) {
        // Eigene Sitzung beenden; fremde Sitzungen werden beim Verlassen nicht gestoppt.
        detachSession(s, true);
      }
      if (ctx) {
        ctx.offState(this._onState);
        ctx.offSetup(this._onState);
        ctx.offEvent(this._onWs);
      }
      document.removeEventListener("fullscreenchange", this._onFs);
      if (document.fullscreenElement && els && els.stage && els.stage.contains &&
          els.stage.contains(document.fullscreenElement)) {
        try { document.exitFullscreen(); } catch (e) { /* egal */ }
      }
      if (el) {
        if (els && els.start && this._onStart) els.start.removeEventListener("click", this._onStart);
        if (els && els.stop && this._onStop) els.stop.removeEventListener("click", this._onStop);
        if (els && els.full && this._onFull) els.full.removeEventListener("click", this._onFull);
        if (els && els.refresh && this._onRefresh) els.refresh.removeEventListener("click", this._onRefresh);
        if (this._onClick) el.removeEventListener("click", this._onClick);
        el.innerHTML = "";
      }
      els = null;
      rootEl = null;
      ctxRef = null;
      uiError = "";
      notice = "";
      lostNotice = "";
    }
  };

  KOBRA.registerView(view);
})();
