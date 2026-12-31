/* KOBRA S1 Control Center – Dashboard (Welle 3/5)
 * Zeigt den PrinterState aus WebSocket/REST. Keine Steuerelemente.
 * Neu in Welle 3: Druckvorschau, Auftragsdetails, ACE-Trocknung/Auto-Refill,
 * kleine Kamera-Karte (ohne Streamstart).
 * Neu in Welle 5: Offline-Hinweis, wenn nur der letzte bekannte Stand vorliegt.
 */
(function () {
  "use strict";
  var KOBRA = window.KOBRA;

  function esc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function safeColor(hex) {
    return /^#[0-9a-fA-F]{3,8}$/.test(String(hex || "")) ? hex : "#7d776d";
  }

  function clampPct(n) {
    if (n == null || isNaN(n)) return 0;
    return Math.max(0, Math.min(100, Number(n)));
  }

  function httpUrl(u) {
    return (typeof u === "string" && /^https?:\/\//i.test(u)) ? u : null;
  }

  function trimNum(v, fmt) {
    if (v == null || isNaN(Number(v))) return "—";
    var n = Number(v);
    if (Math.abs(n - Math.round(n)) < 0.001) return fmt.int(n);
    return fmt.num(n, 1);
  }

  var SOURCE_LABEL = {
    demo: "Demo (simuliert)",
    live: "Live (Anycubic Cloud)",
    none: "Keine Quelle"
  };

  function connLabel(v) {
    switch (v) {
      case "connected": return "Verbunden";
      case "connecting": return "Verbinde …";
      case "disconnected": return "Getrennt";
      case "off": return "Aus";
      default: return "—";
    }
  }

  function meterValue(actual, scale) {
    if (actual == null || isNaN(actual) || !scale) return 0;
    return clampPct((Number(actual) / scale) * 100);
  }

  function tempRow(name, actual, target, scale, tone, fmt) {
    var cls = tone ? "trow " + tone : "trow";
    var val = actual == null
      ? '<span class="na-val">nicht verfügbar</span>'
      : esc(fmt.temp(actual));
    var sub = target == null ? "kein Ziel" : "Ziel " + esc(fmt.temp(target));
    var w = meterValue(actual, scale);
    var marker = target == null ? "" : '<b style="left:' + clampPct((Number(target) / scale) * 100).toFixed(1) + '%"></b>';
    return (
      '<div class="' + cls + '">' +
        '<div class="trow-head">' +
          '<div class="trow-name">' + esc(name) + '<small>' + sub + '</small></div>' +
          '<div class="trow-val' + (actual == null ? " missing" : "") + '">' + val + '</div>' +
        '</div>' +
        '<div class="meter"><i style="width:' + w.toFixed(1) + '%"></i>' + marker + '</div>' +
      '</div>'
    );
  }

  function fansCard(p, fmt) {
    var f = p.fans || {};
    function row(label, value) {
      var v = value == null ? null : clampPct(value);
      return (
        '<div class="fan-row"><span>' + esc(label) + '</span>' +
        '<div class="fan-bar"><i style="width:' + (v == null ? 0 : v) + '%"></i></div>' +
        '<b>' + (v == null ? "—" : esc(fmt.num(v, 0)) + " %") + '</b></div>'
      );
    }
    var speed = p.speed
      ? (p.speed.mode != null ? esc(p.speed.mode) : "—") +
        (p.speed.pct != null ? " · " + esc(fmt.num(p.speed.pct, 0)) + " %" : "")
      : "—";
    return (
      '<article class="card c4">' +
        '<div class="card-head"><h2>Lüfter &amp; Tempo</h2><span class="hint">%</span></div>' +
        row("Bauteil", f.part) +
        row("Aux", f.aux) +
        row("ACE", f.ace) +
        '<div class="kv" style="margin-top:8px"><span>Tempo</span><b>' + speed + '</b></div>' +
        '<div class="kv"><span>Licht</span><b>' + (p.light === true ? "An" : p.light === false ? "Aus" : "—") + '</b></div>' +
      '</article>'
    );
  }

  function dryingText(d, fmt) {
    if (!d) return "keine Daten";
    if (!d.active) return "aus";
    var parts = ["aktiv"];
    if (d.target_temp != null) parts.push(fmt.num(d.target_temp, 0) + " °C");
    if (d.remaining_min != null) parts.push("noch " + fmt.durationMin(d.remaining_min));
    return parts.join(" · ");
  }

  function aceExtra(ace, fmt) {
    var extra = "";
    if (ace && ace.drying) {
      extra += '<div class="kv"><span>Trocknung</span><b>' + esc(dryingText(ace.drying, fmt)) + '</b></div>';
    }
    if (ace && ace.auto_feed !== null && ace.auto_feed !== undefined) {
      extra += '<div class="kv"><span>Auto-Refill</span><b>' + (ace.auto_feed ? "An" : "Aus") + ' (ungetestet)</b></div>';
    }
    return extra;
  }

  function aceCard(p, fmt) {
    var ace = p.ace;
    var head = '<div class="card-head"><h2>ACE</h2>' +
      (ace && ace.model ? '<span class="status-pill muted">' + esc(ace.model) + '</span>' : "") +
      '</div>';
    if (!ace || !Array.isArray(ace.slots) || !ace.slots.length) {
      return '<article class="card c12 ace-wide">' + head +
        '<p class="na-text">ACE-Daten sind nicht verfügbar.</p>' +
        '<p class="hint">Es werden keine Slots erfunden.</p>' + aceExtra(ace, fmt) + '</article>';
    }
    var anyRemaining = false;
    var slots = ace.slots.map(function (s) {
      var present = s.present === true;
      var loaded = present && s.loaded === true && p.status === "printing";
      var color = safeColor(s.color_hex);
      var mat = present
        ? esc(s.material || "Unbekannt") + (s.color_name ? " · " + esc(s.color_name) : "")
        : "Leer";
      var grams = present && s.remaining_g != null ? esc(fmt.num(s.remaining_g, 0)) + " g" : "—";
      var pct = present && s.remaining_pct != null ? esc(fmt.num(s.remaining_pct, 0)) + " %" : "—";
      var amount;
      if (!present) {
        amount = "kein Filament";
      } else if (s.remaining_g != null || s.remaining_pct != null) {
        anyRemaining = true;
        amount = grams + " · " + pct;
      } else if (s.percent_from_device != null) {
        amount = esc(fmt.num(s.percent_from_device, 0)) + " % (Gerät)";
      } else {
        amount = "Restmenge unbekannt";
      }
      var src = "";
      if (present) {
        if (s.remaining_source === "calculated") src = '<span class="slot-src">berechnet</span>';
        else if (s.remaining_source === "manual") src = '<span class="slot-src">manuell</span>';
      }
      return (
        '<div class="slot' + (loaded ? " active" : "") + '">' +
          '<div class="slot-top"><span class="slot-no">SLOT ' + esc(s.index) + '</span>' +
            (loaded ? '<span class="slot-active-tag">aktiv</span>' : "") +
          '</div>' +
          '<div class="slot-main">' +
            '<span class="swatch" style="background:' + color + '"></span>' +
            '<div class="slot-text"><b>' + mat + '</b>' +
            '<span>' + amount + '</span></div>' +
          '</div>' +
          src +
        '</div>'
      );
    }).join("");
    var hint = anyRemaining
      ? '<p class="hint" style="margin-top:10px">Restmengen aus dem Verbrauch berechnet, keine Waage. Prozent bezieht sich auf eine volle Rolle.</p>'
      : '<p class="hint" style="margin-top:10px">Restmengen folgen mit dem Spulenlager (berechnet, keine Waage).</p>';
    return (
      '<article class="card c12 ace-wide">' + head +
        '<div class="slots">' + slots + '</div>' +
        aceExtra(ace, fmt) +
        hint +
      '</article>'
    );
  }

  function errorCard(p, fmt) {
    var err = p.error;
    var text;
    if (err && (err.code != null || err.message)) {
      var parts = [];
      if (err.code != null) parts.push(esc(err.code));
      if (err.message) parts.push(esc(err.message));
      text = parts.join(" · ");
      if (err.active === false) text += " (letzter Fehler)";
    } else {
      text = "keiner";
    }
    return '<div class="kv' + (err && err.active !== false && (err.code != null || err.message) ? " kv-bad" : "") +
      '"><span>Fehler</span><b>' + text + '</b></div>';
  }

  function jobMetaLine(job, fmt) {
    var parts = [];
    if (job.material) parts.push('<span>Material <b>' + esc(job.material) + '</b></span>');
    if (job.layer_height_mm != null) parts.push('<span>Schichthöhe <b>' + esc(fmt.num(job.layer_height_mm, 2)) + ' mm</b></span>');
    if (Array.isArray(job.dimensions_mm) && job.dimensions_mm.length === 3) {
      var dims = job.dimensions_mm.map(function (v) { return trimNum(v, fmt); }).join(" × ");
      parts.push('<span>Maße <b>' + esc(dims) + ' mm</b></span>');
    }
    if (job.estimated_total_min != null) parts.push('<span>Gesamtzeit <b>' + esc(fmt.durationMin(job.estimated_total_min)) + '</b></span>');
    if (!parts.length) return "";
    return '<div class="job-meta">' + parts.join("") + '</div>';
  }

  function renderJob(p, fmt) {
    var badge = KOBRA.statusFor(p);
    var job = p.job;
    var inner;
    if (!job) {
      if (p.source === "live") {
        inner =
          '<p class="na-text">Kein Auftrag gemeldet.</p>' +
          '<p class="hint">Sobald der Drucker einen Druckauftrag meldet, erscheinen hier Datei, Fortschritt, Schichten und Zeiten.</p>';
      } else {
        inner =
          '<p class="na-text">Kein aktiver Druckauftrag.</p>' +
          '<p class="hint">Sobald der Drucker druckt, erscheinen hier Datei, Fortschritt, Schichten und Zeiten.</p>';
      }
    } else {
      var pct = job.progress_pct == null ? null : clampPct(job.progress_pct);
      var layers = (job.layer_current != null || job.layer_total != null)
        ? (job.layer_current != null ? esc(job.layer_current) : "—") + " / " +
          (job.layer_total != null ? esc(job.layer_total) : "—")
        : "—";
      var preview = httpUrl(job.preview_url);
      var previewHtml = preview
        ? '<div class="job-preview">' +
            '<img class="job-thumb" data-preview src="' + esc(preview) + '" alt="Druckvorschau: ' + esc(job.filename || "Auftrag") + '" loading="lazy" referrerpolicy="no-referrer">' +
            '<span class="hint">Vorschau aus der Anycubic Cloud</span>' +
          '</div>'
        : "";
      inner =
        '<div class="job-name">' + esc(job.filename || "Unbekannte Datei") + '</div>' +
        jobMetaLine(job, fmt) +
        previewHtml +
        '<div class="progress-row">' +
          '<div class="progress" role="img" aria-label="Fortschritt ' + (pct == null ? "unbekannt" : esc(fmt.num(pct, 1)) + " Prozent") + '">' +
            '<i style="width:' + (pct == null ? 0 : pct) + '%"></i>' +
          '</div>' +
          '<b>' + (pct == null ? "—" : esc(fmt.num(pct, 1)) + " %") + '</b>' +
        '</div>' +
        '<div class="stat-grid">' +
          '<div><span>Schicht</span><b>' + layers + '</b></div>' +
          '<div><span>Z-Höhe</span><b>' + (job.z_height_mm != null ? esc(fmt.num(job.z_height_mm, 1)) + " mm" : "—") + '</b></div>' +
          '<div><span>Verstrichen</span><b>' + esc(fmt.durationMin(job.time_elapsed_min)) + '</b></div>' +
          '<div><span>Restzeit</span><b>' + esc(fmt.durationMin(job.time_remaining_min)) + '</b></div>' +
          '<div><span>Fertig ca.</span><b>' + (job.eta ? esc(fmt.time(job.eta)) : "—") + '</b></div>' +
        '</div>';
    }
    return (
      '<article class="card c8">' +
        '<div class="card-head"><h2>Aktueller Auftrag</h2>' +
          '<span class="status-pill ' + badge.cls + '"><span class="dot ' + badge.dot + '"></span>' + badge.label + '</span>' +
        '</div>' + inner +
      '</article>'
    );
  }

  /* ---------- Kleine Kamera-Karte (nie Auto-Start, kein Video) ---------- */
  var camCache = { key: null, data: null };
  var camPendingKey = null;
  var CAM_PUSH_LABEL = {
    pushStarted: "Stream startet",
    initSuccess: "initialisiert",
    pushFailed: "fehlgeschlagen",
    initFailed: "fehlgeschlagen"
  };

  function camKey(p) {
    var c = p.connection || {};
    return p.source + "|" + (p.status || "") + "|" + (c.cloud || "") + "|" + (c.mqtt || "");
  }

  function camTransport(t) {
    if (t === "agora") return "Agora";
    if (t === "kvs") return "Kinesis Video";
    return t || "—";
  }

  function camBodyHtml(d) {
    var avail = d && d.available === true ? "vorhanden" : d && d.available === false ? "nicht vorhanden" : "unbekannt";
    var stream = d && d.streaming === true ? "läuft" : d && d.streaming === false ? "aus" : "—";
    var push = d && d.push_state ? (CAM_PUSH_LABEL[d.push_state] || d.push_state) : "—";
    var sess = (d && d.session && d.session.active)
      ? "aktiv (" + esc(camTransport(d.session.transport)) + ")"
      : "keine";
    return (
      '<div class="kv"><span>Kamera</span><b>' + esc(avail) + '</b></div>' +
      '<div class="kv"><span>Stream</span><b>' + esc(stream) + '</b></div>' +
      '<div class="kv"><span>Push-Status</span><b>' + esc(push) + '</b></div>' +
      '<div class="kv"><span>Sitzung</span><b>' + sess + '</b></div>'
    );
  }

  function camCard(p) {
    var body;
    if (p.source === "demo") {
      body = '<p class="na-text">Demo-Modus: keine echte Kamera.</p>';
    } else if (p.source !== "live") {
      body = '<p class="na-text">Keine Datenquelle verbunden.</p>';
    } else if (camCache.key === camKey(p) && camCache.data) {
      body = camBodyHtml(camCache.data);
    } else {
      body = '<p class="na-text" data-cam-loading>Kamera-Status wird geladen …</p>';
    }
    return (
      '<article class="card c4 dash-cam">' +
        '<div class="card-head"><h2>Kamera</h2></div>' +
        '<div id="dash-cam-body">' + body + '</div>' +
        '<div class="btn-row" style="margin-top:10px">' +
          '<button class="btn small" type="button" data-goto="camera">Kamera öffnen</button>' +
        '</div>' +
      '</article>'
    );
  }

  function refreshCamCard(el, ctx, p) {
    if (p.source !== "live") return;
    var key = camKey(p);
    if (camCache.key === key && camCache.data) return;
    if (camPendingKey === key) return;
    camPendingKey = key;
    ctx.api.get("/api/camera/status").then(function (d) {
      camPendingKey = null;
      camCache = { key: key, data: d };
      var cur = ctx.state.printer;
      var body = el.querySelector("#dash-cam-body");
      if (body && cur && cur.source === "live" && camKey(cur) === key) {
        body.innerHTML = camBodyHtml(d);
      }
    }).catch(function () {
      camPendingKey = null;
      var body = el.querySelector("#dash-cam-body");
      if (body && camKey(ctx.state.printer || {}) === key) {
        body.innerHTML = '<p class="na-text">Kamera-Status nicht abrufbar.</p>';
      }
    });
  }

  function bindPreviewFallback(el) {
    var imgs = el.querySelectorAll("img[data-preview]");
    Array.prototype.forEach.call(imgs, function (img) {
      if (img._kobraPreviewBound) return;
      img._kobraPreviewBound = true;
      img.addEventListener("error", function () {
        var box = img.closest ? img.closest(".job-preview") : null;
        if (box) box.hidden = true;
        else img.hidden = true;
      });
    });
  }

  function renderStatus(p, fmt) {
    var fw = p.firmware || {};
    var fwParts = [];
    if (fw.printer) fwParts.push("Drucker " + esc(fw.printer));
    if (fw.ace) fwParts.push("ACE " + esc(fw.ace));
    var fwText = fwParts.length ? fwParts.join(" · ") : "—";
    return (
      '<article class="card c4">' +
        '<div class="card-head"><h2>Drucker &amp; Verbindung</h2></div>' +
        '<div class="kv"><span>Quelle</span><b>' + esc(SOURCE_LABEL[p.source] || "Unbekannt") + '</b></div>' +
        '<div class="kv"><span>Online</span><b>' + (p.online === true ? "Ja" : p.online === false ? "Nein" : "—") + '</b></div>' +
        '<div class="kv"><span>Cloud</span><b>' + esc(p.source === "demo" ? "Simuliert (Demo)" : connLabel(p.connection && p.connection.cloud)) + '</b></div>' +
        '<div class="kv"><span>MQTT</span><b>' + esc(p.source === "demo" ? "Simuliert (Demo)" : connLabel(p.connection && p.connection.mqtt)) + '</b></div>' +
        '<div class="kv"><span>Firmware</span><b>' + fwText + '</b></div>' +
        errorCard(p, fmt) +
        '<div class="kv"><span>Letzte Aktualisierung</span><b>' +
          (p.connection && p.connection.last_update ? esc(fmt.timeSec(p.connection.last_update)) : "—") + '</b></div>' +
      '</article>'
    );
  }

  function renderTemps(p, fmt) {
    var t = p.temps || {};
    var nozzle = t.nozzle || {};
    var bed = t.bed || {};
    var ace = t.ace || {};
    return (
      '<article class="card c4">' +
        '<div class="card-head"><h2>Temperaturen</h2><span class="hint">°C</span></div>' +
        tempRow("Düse", nozzle.actual, nozzle.target, 260, "hot", fmt) +
        tempRow("Druckbett", bed.actual, bed.target, 110, "cool", fmt) +
        tempRow("ACE", ace.actual, ace.target, 60, "", fmt) +
        '<div class="kv" style="margin-top:4px"><span>Luftfeuchte ACE</span><b>' +
          (t.humidity != null ? esc(fmt.num(t.humidity, 0)) + " %" : "nicht verfügbar") + '</b></div>' +
        '<p class="hint">Fehlende Sensorwerte bleiben leer statt 0.</p>' +
      '</article>'
    );
  }

  function renderSetup(el, ctx) {
    var s = ctx.state;
    var err = s.error;
    if (!s.setup && err) {
      el.innerHTML =
        '<div class="page-head"><div><h1>Dashboard</h1><p>Keine Verbindung zum Server.</p></div></div>' +
        '<article class="card empty-card">' +
          '<span class="status-pill bad">Server nicht erreichbar</span>' +
          '<h2>Das Backend antwortet nicht</h2>' +
          '<p>' + esc(err) + '. Läuft der Server? Prüfe die Adresse und versuche es erneut.</p>' +
          '<div class="btn-row"><button class="btn primary" type="button" data-retry>Erneut versuchen</button></div>' +
        '</article>';
    } else if (!s.printer) {
      el.innerHTML =
        '<div class="page-head"><div><h1>Dashboard</h1><p>Verbinde mit dem Server …</p></div></div>' +
        '<article class="card empty-card"><p class="na-text">Lade Status …</p></article>';
    } else {
      el.innerHTML =
        '<div class="page-head"><div><h1>Dashboard</h1>' +
          '<p>Druckstatus, Temperaturen und ACE auf einen Blick. Alle Werte kommen aus der aktuellen Quelle.</p></div>' +
          '<div class="stamp">Kobra S1 Control Center · Welle 3</div></div>' +
        '<article class="card empty-card">' +
          '<span class="status-pill muted">Nicht verbunden</span>' +
          '<h2>Noch keine Datenquelle eingerichtet</h2>' +
          '<p>Hinterlege in den Einstellungen einen Anycubic-Slicer-Token für den Cloud-Modus. ' +
          'Zum Ausprobieren ohne Drucker kannst du den Demo-Modus einschalten. Demo-Daten sind immer klar gekennzeichnet.</p>' +
          '<div class="btn-row">' +
            '<button class="btn primary" type="button" data-goto="settings">Zur Einrichtung</button>' +
            '<button class="btn" type="button" data-goto="diagnostics">Zur Diagnose</button>' +
          '</div>' +
        '</article>';
    }
    var retry = el.querySelector("[data-retry]");
    if (retry) retry.addEventListener("click", function () { ctx.reload(); });
    bindGoto(el, ctx);
  }

  function bindGoto(el, ctx) {
    var nodes = el.querySelectorAll("[data-goto]");
    Array.prototype.forEach.call(nodes, function (b) {
      b.addEventListener("click", function () {
        ctx.navigate(b.getAttribute("data-goto"));
      });
    });
  }

  function renderData(el, ctx) {
    var p = ctx.state.printer;
    var fmt = ctx.fmt;
    // Geladenes Vorschaubild übernehmen, damit es bei Status-Ticks nicht neu lädt.
    var oldImg = el.querySelector("img[data-preview]");
    var oldBox = oldImg && oldImg.closest ? oldImg.closest(".job-preview") : null;
    var keepPreview = oldImg && oldBox
      ? { img: oldImg, src: oldImg.getAttribute("src"), hidden: oldBox.hidden }
      : null;
    var head =
      '<div class="page-head"><div><h1>Dashboard</h1>' +
        '<p>Druckstatus, Temperaturen und ACE auf einen Blick.</p></div>' +
        '<div class="stamp">Quelle: ' + esc(SOURCE_LABEL[p.source] || "Unbekannt") +
          '<br>Stand ' + (p.connection && p.connection.last_update ? esc(fmt.timeSec(p.connection.last_update)) : "—") +
        '</div></div>';
    var banner = "";
    if (p.source === "demo") {
      banner = '<div class="alert warn" role="status"><b>Demo-Daten – simuliert.</b> Es ist kein Drucker verbunden. ' +
        'Diese Werte dienen nur zur Ansicht.</div>';
    } else if (p.source === "live") {
      var cc = p.connection ? p.connection.cloud : null;
      if (cc === "connected") {
        banner = '<div class="alert info" role="status"><b>Live verbunden.</b> Cloud-Verbindung steht. ' +
          'Die Werte kommen live über MQTT; unbekannte Werte bleiben leer.</div>';
      } else if (cc === "connecting") {
        banner = '<div class="alert info" role="status"><b>Cloud wird geprüft.</b> Der Token wird gerade bei Anycubic geprüft. Noch keine Druckerdaten.</div>';
      } else if (cc === "disconnected") {
        banner = '<div class="alert warn" role="status"><b>Nicht verbunden.</b> Der Token wurde abgelehnt oder die Anycubic Cloud ist nicht erreichbar. Bitte Token in den Einstellungen prüfen.</div>';
      } else {
        banner = '<div class="alert warn" role="status"><b>Noch nicht verbunden.</b> Keine aktive Verbindung zur Anycubic Cloud.</div>';
      }
    }
    var offlineBanner = "";
    var st = ctx.state;
    if (st && st.wsConnected !== true && (st.hadConnection || st.cached === true)) {
      offlineBanner = '<div class="alert warn dash-offline" role="status"><b>Offline – angezeigt wird der letzte bekannte Stand.</b> ' +
        'Keine Live-Daten. Sobald die Verbindung zum Server wieder steht, aktualisiert sich die Anzeige.</div>';
    }
    el.innerHTML = head + offlineBanner + banner +
      '<div class="grid">' +
        renderJob(p, fmt) +
        renderStatus(p, fmt) +
        renderTemps(p, fmt) +
        fansCard(p, fmt) +
        camCard(p) +
        aceCard(p, fmt) +
      '</div>';
    if (keepPreview) {
      var newImg = el.querySelector("img[data-preview]");
      var newBox = newImg && newImg.closest ? newImg.closest(".job-preview") : null;
      if (newImg && newBox && newImg.getAttribute("src") === keepPreview.src) {
        newImg.parentNode.replaceChild(keepPreview.img, newImg);
        if (keepPreview.hidden) newBox.hidden = true;
      }
    }
  }

  var view = {
    id: "dashboard",
    title: "Dashboard",
    group: "Betrieb",
    stage: 1,
    mount: function (el, ctx) {
      var self = this;
      this._el = el;
      this._ctx = ctx;
      camCache = { key: null, data: null };
      camPendingKey = null;
      this._onState = function () { self._render(); };
      this._onSetup = function () { self._render(); };
      this._onEvent = function (msg) {
        // Nach "hello" ist der WebSocket wieder da: Offline-Hinweis verschwindet.
        if (msg && msg.type === "hello") self._render();
      };
      ctx.onState(this._onState);
      ctx.onSetup(this._onSetup);
      ctx.onEvent(this._onEvent);
      this._render();
    },
    unmount: function () {
      if (this._ctx) {
        this._ctx.offState(this._onState);
        this._ctx.offSetup(this._onSetup);
        this._ctx.offEvent(this._onEvent);
      }
      this._el = null;
      this._ctx = null;
    },
    _render: function () {
      if (!this._el || !this._ctx) return;
      var s = this._ctx.state;
      if (!s.printer || (s.printer && s.printer.source === "none")) {
        renderSetup(this._el, this._ctx);
        return;
      }
      renderData(this._el, this._ctx);
      bindGoto(this._el, this._ctx);
      bindPreviewFallback(this._el);
      refreshCamCard(this._el, this._ctx, s.printer);
    }
  };

  KOBRA.registerView(view);
})();
