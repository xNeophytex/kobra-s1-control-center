/* KOBRA S1 Control Center – Diagnose (Welle 5)
 * Systemstatus, Verbindungen, Kamera, letzte Fehler, Log-Ansicht sowie
 * Backup und Export. Hier stehen keine Tokens und keine Passwörter.
 * Unbekannte Werte bleiben „—“ bzw. „nicht verfügbar“ (nie 0 als Ersatz).
 */
(function () {
  "use strict";
  var KOBRA = window.KOBRA;
  var CSS_HREF = "/assets/diag.css";

  function ensureCss() {
    if (document.querySelector('link[data-kobra-css="diag"], link[href="/assets/diag.css"]')) return;
    var l = document.createElement("link");
    l.rel = "stylesheet";
    l.href = CSS_HREF;
    l.setAttribute("data-kobra-css", "diag");
    document.head.appendChild(l);
  }

  function esc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function errMsg(err, fallback) {
    return (err && err.message) ? err.message : fallback;
  }

  function safeNum(v) {
    return (typeof v === "number" && isFinite(v)) ? v : null;
  }

  function boolText(v, yes, no) {
    if (v === true) return yes;
    if (v === false) return no;
    return "—";
  }

  function connLabel(v) {
    switch (v) {
      case "connected": return "Verbunden";
      case "connecting": return "Verbinde …";
      case "disconnected": return "Getrennt";
      case "off": return "Aus";
      case "ok": return "OK";
      case "rejected": return "Abgelehnt";
      case "error": return "Fehler";
      case "none": return "Keine";
      default: return "—";
    }
  }

  var SOURCE_LABEL = { demo: "Demo (simuliert)", live: "Live", none: "Keine Quelle" };

  function sourceLabel(v) {
    if (!v) return "Unbekannt";
    return SOURCE_LABEL[v] || String(v);
  }

  var PRINTER_STATUS = {
    printing: "Druckt",
    paused: "Pausiert",
    finished: "Fertig",
    error: "Fehler",
    idle: "Bereit",
    offline: "Offline",
    unknown: "Unbekannt"
  };

  function printerStatusLabel(v) {
    if (!v) return "Unbekannt";
    return PRINTER_STATUS[v] || String(v);
  }

  var CAM_STATE = {
    active: "Aktiv (Stream läuft)",
    idle: "Bereit",
    demo: "Demo – keine echte Kamera",
    unavailable: "Nicht verfügbar",
    error: "Fehler"
  };

  function camStateLabel(v) {
    if (!v) return "Unbekannt";
    return CAM_STATE[v] || String(v);
  }

  var PUSH_LABEL = {
    pushStarted: "Stream startet",
    initSuccess: "initialisiert",
    pushFailed: "fehlgeschlagen",
    initFailed: "fehlgeschlagen"
  };

  function pushLabel(v) {
    if (!v) return "—";
    return PUSH_LABEL[v] || String(v);
  }

  function levelClass(lvl) {
    var u = String(lvl || "").toUpperCase();
    if (u === "ERROR" || u === "CRITICAL") return "bad";
    if (u === "WARNING") return "warn";
    return "muted";
  }

  function fmtLogTime(iso) {
    if (!iso) return "—";
    var d = new Date(iso);
    if (isNaN(d.getTime())) return "—";
    try {
      return d.toLocaleString("de-DE", {
        day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit"
      });
    } catch (e) {
      return String(iso);
    }
  }

  function backupKindLabel(kind) {
    switch (kind) {
      case "auto": return "Automatisch";
      case "manual": return "Manuell";
      case "pre_restore": return "Vor Wiederherstellung";
      default: return kind ? String(kind) : "Unbekannt";
    }
  }

  function kv(label, valueHtml, cls) {
    return '<div class="kv' + (cls ? " " + cls : "") + '"><span>' + esc(label) + '</span><b>' + valueHtml + '</b></div>';
  }

  var view = {
    id: "diagnostics",
    title: "Diagnose",
    group: "System",
    stage: 1,

    mount: function (el, ctx) {
      var self = this;
      ensureCss();
      this._el = el;
      this._ctx = ctx;
      this._diag = null;
      this._logs = null;
      this._backup = null;
      this._logLevel = "warning";
      this._busy = false;
      this._reloadTimer = null;
      this._modalEl = null;
      this._modalKey = null;
      this._lastFocus = null;

      this._onClick = function (ev) { self._handleClick(ev); };
      this._onChange = function (ev) { self._handleChange(ev); };
      el.addEventListener("click", this._onClick);
      el.addEventListener("change", this._onChange);
      this._buildSkeleton();
      this._loadDiag();
      this._loadLogs();
      this._loadBackup();
    },

    unmount: function () {
      this._closeModal();
      if (this._reloadTimer) { clearTimeout(this._reloadTimer); this._reloadTimer = null; }
      if (this._el) {
        this._el.removeEventListener("click", this._onClick);
        this._el.removeEventListener("change", this._onChange);
      }
      this._el = null;
      this._ctx = null;
      this._diag = null;
      this._logs = null;
      this._backup = null;
      this._busy = false;
    },

    /* ------------------------------------------------------------ Skeleton */
    _buildSkeleton: function () {
      this._el.innerHTML =
        '<div class="page-head"><div><h1>Diagnose</h1>' +
          '<p>Systemstatus, Verbindungen, Kamera, Logs sowie Backup und Export. Hier stehen keine Tokens und keine Passwörter.</p></div>' +
          '<div class="stamp">Kobra S1 Control Center · Welle 5</div></div>' +
        '<div class="toolbar"><button class="btn" type="button" data-diag="refresh-all">Alles aktualisieren</button>' +
          '<span class="hint" id="diag-stamp"></span></div>' +
        '<div id="diag-body"><article class="card"><p class="na-text">Lade Diagnose …</p></article></div>' +
        '<article class="card diag-section" id="diag-log-card">' +
          '<div class="card-head"><h2>Log-Ansicht</h2><span class="hint" id="diag-log-meta"></span></div>' +
          '<div class="diag-log-toolbar">' +
            '<label class="diag-field diag-field-inline" for="diag-log-level"><span>Stufe</span>' +
              '<select id="diag-log-level" class="diag-select">' +
                '<option value="warning">Warnungen und Fehler</option>' +
                '<option value="error">Nur Fehler</option>' +
                '<option value="info">Info und höher</option>' +
                '<option value="all">Alle</option>' +
              '</select></label>' +
            '<button class="btn small" type="button" data-diag="logs-refresh">Log aktualisieren</button>' +
            '<span class="hint diag-log-note" id="diag-log-note"></span>' +
          '</div>' +
          '<div id="diag-log-body"><p class="na-text">Lade Log …</p></div>' +
        '</article>' +
        '<article class="card diag-section" id="diag-backup-card">' +
          '<div class="card-head"><h2>Backup &amp; Export</h2>' +
            '<button class="btn small" type="button" data-diag="backup-refresh">Aktualisieren</button></div>' +
          '<div id="diag-backup-body"><p class="na-text">Lade Backups …</p></div>' +
        '</article>' +
        '<div id="diag-modal-root"></div>';
    },

    /* ------------------------------------------------------------- Ereignisse */
    _handleClick: function (ev) {
      var t = ev.target && ev.target.closest ? ev.target.closest("[data-diag]") : null;
      if (!t || !this._el || !this._el.contains(t)) return;
      if (t.disabled) return;
      var act = t.getAttribute("data-diag");
      if (act === "refresh-all") {
        this._refreshAll();
      } else if (act === "logs-refresh") {
        this._loadLogs();
      } else if (act === "backup-refresh") {
        this._loadBackup();
      } else if (act === "backup-create") {
        this._createBackup(t);
      } else if (act === "backup-save-settings") {
        this._saveBackupSettings(t);
      } else if (act === "backup-restore") {
        this._openRestore(t.getAttribute("data-name") || "");
      } else if (act === "backup-delete") {
        this._openDelete(t.getAttribute("data-name") || "");
      }
    },

    _handleChange: function (ev) {
      var t = ev.target;
      if (t && t.id === "diag-log-level" && this._el) {
        this._logLevel = t.value || "warning";
        this._loadLogs();
      }
    },

    _refreshAll: async function () {
      if (!this._el) return;
      var btn = this._el.querySelector('[data-diag="refresh-all"]');
      if (btn) btn.disabled = true;
      try {
        await Promise.all([this._loadDiag(), this._loadLogs(), this._loadBackup()]);
      } finally {
        if (this._el && btn && this._el.contains(btn)) btn.disabled = false;
      }
    },

    /* -------------------------------------------------------------- Diagnose */
    _loadDiag: async function () {
      if (!this._el || !this._ctx) return;
      try {
        var d = await this._ctx.api.get("/api/diagnostics");
        if (!this._el) return;
        this._diag = d;
        this._renderDiag(d);
        var stamp = this._el.querySelector("#diag-stamp");
        if (stamp) stamp.textContent = "Stand " + this._ctx.fmt.timeSec(new Date().toISOString());
      } catch (err) {
        if (!this._el) return;
        var body = this._el.querySelector("#diag-body");
        if (body) {
          body.innerHTML =
            '<article class="card"><span class="status-pill bad">Fehler</span>' +
            '<p class="na-text">' + esc(errMsg(err, "Diagnose konnte nicht geladen werden.")) + '</p></article>';
        }
      }
    },

    _renderDiag: function (d) {
      var body = this._el ? this._el.querySelector("#diag-body") : null;
      if (!body) return;
      var fmt = this._ctx.fmt;
      var conn = d.connection || {};
      var token = d.token || {};
      var tokenState = token.present
        ? (token.state === "valid" ? "Token vorhanden" : "Token vorhanden (" + token.state + ")")
        : "kein Token";

      var cpu = d.cpu || {};
      var mem = d.memory || {};
      var disk = d.disk || {};
      var uploads = d.uploads || {};
      var cam = d.camera || {};
      var printer = d.printer || {};

      /* System: CPU */
      var loads = [safeNum(cpu.load_1m), safeNum(cpu.load_5m), safeNum(cpu.load_15m)];
      var loadHtml;
      if (loads[0] === null && loads[1] === null && loads[2] === null) {
        loadHtml = "nicht verfügbar";
      } else {
        loadHtml = esc(loads.map(function (v) { return v === null ? "—" : fmt.num(v, 2); }).join(" / "));
      }
      var coresHtml = cpu.cores != null && isFinite(Number(cpu.cores)) ? esc(fmt.int(cpu.cores)) : "—";

      /* System: RAM */
      var memTotal = safeNum(mem.total_bytes);
      var memAvail = safeNum(mem.available_bytes);
      var memHtml = (memTotal === null && memAvail === null)
        ? "nicht verfügbar"
        : esc(memAvail !== null ? fmt.bytes(memAvail) : "—") + " frei von " +
          esc(memTotal !== null ? fmt.bytes(memTotal) : "—");

      /* System: Speicher */
      var dTotal = safeNum(disk.total_bytes);
      var dUsed = safeNum(disk.used_bytes);
      var dFree = safeNum(disk.free_bytes);
      var diskHtml = (dTotal === null && dUsed === null && dFree === null)
        ? "nicht verfügbar"
        : esc(dUsed !== null ? fmt.bytes(dUsed) : "—") + " belegt von " +
          esc(dTotal !== null ? fmt.bytes(dTotal) : "—") + " · " +
          esc(dFree !== null ? fmt.bytes(dFree) : "—") + " frei";

      /* System: Uploads */
      var upCount = safeNum(uploads.file_count);
      var upSize = safeNum(uploads.size_bytes);
      var uploadsHtml = (upCount === null && upSize === null)
        ? "nicht verfügbar"
        : esc(upCount !== null ? fmt.int(upCount) : "—") + " Dateien · " +
          esc(upSize !== null ? fmt.bytes(upSize) : "—");

      /* Kamera */
      var camRows = "";
      camRows += kv("Status", esc(camStateLabel(cam.state)));
      camRows += kv("Verfügbar", boolText(cam.available, "Ja", "Nein"));
      camRows += kv("Stream", boolText(cam.streaming, "läuft", "aus"));
      camRows += kv("Push-Status", esc(pushLabel(cam.push_state)));
      camRows += kv("Sitzung", cam.session_active === true ? "aktiv" : "keine");
      camRows += kv("Transport", cam.transport ? esc(String(cam.transport)) : "—");
      if (cam.state === "error" && cam.error) {
        camRows += kv("Fehler", esc(String(cam.error)), "kv-bad");
      } else if (cam.session_active === true && cam.started_at) {
        camRows += kv("Gestartet", esc(fmt.dateTime(cam.started_at)));
      }

      /* Drucker */
      var printerRows = "";
      printerRows += kv("Quelle", esc(sourceLabel(printer.source)));
      printerRows += kv("Status", esc(printerStatusLabel(printer.status)));
      printerRows += kv("Online", boolText(printer.online, "Ja", "Nein"));
      printerRows += kv("Letzter Datenabruf", d.last_data_update ? esc(fmt.dateTime(d.last_data_update)) : "—");

      /* Letzte Fehler */
      var errors = Array.isArray(d.last_errors) ? d.last_errors : [];
      var errorsHtml;
      if (errors.length) {
        errorsHtml = '<div class="diag-errors">' + errors.map(function (e) {
          return '<div class="diag-error-row">' +
            '<span class="diag-log-time">' + esc(fmtLogTime(e && e.time)) + '</span>' +
            '<span class="status-pill ' + levelClass(e && e.level) + '">' + esc(String((e && e.level) || "?")) + '</span>' +
            '<span class="diag-error-logger">' + esc((e && e.logger) || "") + '</span>' +
            '<span class="diag-error-msg">' + esc((e && e.message) || "") + '</span>' +
          '</div>';
        }).join("") + '</div>';
      } else {
        errorsHtml = '<p class="na-text">Keine Warnungen oder Fehler seit Serverstart.</p>';
      }

      body.innerHTML =
        '<div class="grid">' +
          '<article class="card c4">' +
            '<div class="card-head"><h2>Anwendung</h2></div>' +
            kv("Version", esc(d.version || "—")) +
            kv("Python", esc(d.python || "—")) +
            kv("Plattform", esc(d.platform || "—")) +
            kv("OpenSSL", esc(d.openssl || "—")) +
            kv("Laufzeit", esc(fmt.uptime(d.uptime_s))) +
          '</article>' +
          '<article class="card c4">' +
            '<div class="card-head"><h2>Daten</h2></div>' +
            kv("Datenverzeichnis", esc(d.data_dir || "—")) +
            kv("Datenbankgröße", esc(fmt.bytes(d.db_size_bytes))) +
            kv("Demo-Modus", d.demo_mode === true ? "An (simuliert)" : "Aus") +
            kv("Token", esc(tokenState)) +
          '</article>' +
          '<article class="card c4">' +
            '<div class="card-head"><h2>Verbindungen</h2></div>' +
            kv("Cloud", esc(connLabel(conn.cloud))) +
            kv("MQTT", esc(connLabel(conn.mqtt))) +
            kv("Letzte Aktualisierung", conn.last_update ? esc(fmt.dateTime(conn.last_update)) : "—") +
            kv("Quelle", esc(d.demo_mode === true ? "Demo (simuliert)" : ((conn.cloud && conn.cloud !== "unknown") || (conn.mqtt && conn.mqtt !== "off") ? "Live" : "Keine"))) +
          '</article>' +
          '<article class="card c4">' +
            '<div class="card-head"><h2>System</h2><span class="hint">Last 1 / 5 / 15 Min.</span></div>' +
            kv("CPU-Last", loadHtml) +
            kv("CPU-Kerne", coresHtml) +
            kv("Arbeitsspeicher", memHtml) +
            kv("Speicher", diskHtml) +
            kv("Uploads", uploadsHtml) +
          '</article>' +
          '<article class="card c4">' +
            '<div class="card-head"><h2>Kamera</h2></div>' +
            camRows +
          '</article>' +
          '<article class="card c4">' +
            '<div class="card-head"><h2>Drucker</h2></div>' +
            printerRows +
          '</article>' +
          '<article class="card c12">' +
            '<div class="card-head"><h2>Letzte Fehler</h2><span class="hint">max. 5, seit Serverstart</span></div>' +
            errorsHtml +
          '</article>' +
        '</div>';
    },

    /* ------------------------------------------------------------------ Logs */
    _loadLogs: async function () {
      if (!this._el || !this._ctx) return;
      var body = this._el.querySelector("#diag-log-body");
      var meta = this._el.querySelector("#diag-log-meta");
      var noteEl = this._el.querySelector("#diag-log-note");
      var btn = this._el.querySelector('[data-diag="logs-refresh"]');
      var level = this._logLevel || "warning";
      if (btn) btn.disabled = true;
      try {
        var res = await this._ctx.api.get("/api/diagnostics/logs?level=" + encodeURIComponent(level) + "&limit=100");
        if (!this._el || !body) return;
        this._logs = res;
        var entries = (res && Array.isArray(res.entries)) ? res.entries : [];
        var buf = res ? safeNum(res.buffer_size) : null;
        if (meta) {
          meta.textContent = entries.length + (entries.length === 1 ? " Eintrag" : " Einträge") +
            (buf !== null ? " · Puffer " + buf : "");
        }
        if (noteEl) noteEl.textContent = (res && res.note) ? res.note : "";
        if (!entries.length) {
          body.innerHTML = '<p class="na-text">Keine Log-Meldungen für diese Stufe seit Serverstart.</p>';
          return;
        }
        var rows = entries.map(function (e) {
          return '<tr>' +
            '<td class="diag-log-time">' + esc(fmtLogTime(e && e.time)) + '</td>' +
            '<td><span class="status-pill ' + levelClass(e && e.level) + '">' + esc(String((e && e.level) || "?")) + '</span></td>' +
            '<td class="diag-log-logger">' + esc((e && e.logger) || "") + '</td>' +
            '<td class="diag-log-msg">' + esc((e && e.message) || "") + '</td>' +
          '</tr>';
        }).join("");
        body.innerHTML =
          '<div class="diag-table-wrap"><table class="diag-table diag-log-table">' +
            '<thead><tr><th>Zeit</th><th>Stufe</th><th>Logger</th><th>Meldung</th></tr></thead>' +
            '<tbody>' + rows + '</tbody>' +
          '</table></div>';
      } catch (err) {
        if (!this._el || !body) return;
        if (meta) meta.textContent = "";
        if (noteEl) noteEl.textContent = "";
        body.innerHTML = '<p class="diag-error-text" role="alert">' +
          esc(errMsg(err, "Log konnte nicht geladen werden.")) + '</p>';
      } finally {
        if (this._el && btn && this._el.contains(btn)) btn.disabled = false;
      }
    },

    /* ---------------------------------------------------------------- Backups */
    _loadBackup: async function () {
      if (!this._el || !this._ctx) return;
      var body = this._el.querySelector("#diag-backup-body");
      if (!this._backup && body) body.innerHTML = '<p class="na-text">Lade Backups …</p>';
      var btn = this._el.querySelector('[data-diag="backup-refresh"]');
      if (btn) btn.disabled = true;
      try {
        var ov = await this._ctx.api.get("/api/backup");
        if (!this._el) return;
        this._backup = ov;
        this._renderBackup(ov);
      } catch (err) {
        if (!this._el || !body) return;
        body.innerHTML = '<p class="diag-error-text" role="alert">' +
          esc(errMsg(err, "Backups konnten nicht geladen werden.")) + '</p>';
      } finally {
        if (this._el && btn && this._el.contains(btn)) btn.disabled = false;
      }
    },

    _renderBackup: function (ov) {
      var body = this._el ? this._el.querySelector("#diag-backup-body") : null;
      if (!body) return;
      if (!ov || typeof ov !== "object") {
        body.innerHTML = '<p class="na-text">Keine Backup-Daten verfügbar.</p>';
        return;
      }
      var fmt = this._ctx.fmt;
      var backups = Array.isArray(ov.backups) ? ov.backups : [];
      var s = ov.settings || {};
      var busy = this._busy === true;

      var lastText = ov.last_backup_at ? fmt.dateTime(ov.last_backup_at) : "noch keines";
      var nextText;
      if (s.auto_enabled === true) {
        nextText = ov.next_auto_at ? fmt.dateTime(ov.next_auto_at) : "wird beim nächsten Prüflauf erstellt";
      } else {
        nextText = "automatische Backups sind aus";
      }

      var listHtml;
      if (!backups.length) {
        listHtml = '<p class="na-text">Noch keine Backups vorhanden.</p>';
      } else {
        listHtml =
          '<div class="diag-table-wrap"><table class="diag-table diag-backup-table">' +
            '<thead><tr><th>Name</th><th>Art</th><th>Erstellt</th><th class="diag-num">Größe</th><th>Aktionen</th></tr></thead>' +
            '<tbody>' +
              backups.map(function (b) {
                b = b || {};
                var name = String(b.name || "");
                var enc = encodeURIComponent(name);
                var dis = busy ? " disabled" : "";
                return '<tr>' +
                  '<td class="diag-bk-name">' + esc(name) + '</td>' +
                  '<td><span class="status-pill ' + (b.kind === "pre_restore" ? "warn" : "muted") + '">' + esc(backupKindLabel(b.kind)) + '</span></td>' +
                  '<td>' + esc(b.created_at ? fmt.dateTime(b.created_at) : "—") + '</td>' +
                  '<td class="diag-num">' + esc(b.size_bytes != null ? fmt.bytes(b.size_bytes) : "—") + '</td>' +
                  '<td><div class="diag-actions">' +
                    '<a class="btn small" href="/api/backup/' + enc + '/download" download title="Backup herunterladen">Download</a>' +
                    '<button class="btn small" type="button" data-diag="backup-restore" data-name="' + esc(name) + '"' + dis + '>Wiederherstellen</button>' +
                    '<button class="btn small danger" type="button" data-diag="backup-delete" data-name="' + esc(name) + '"' + dis + '>Löschen</button>' +
                  '</div></td>' +
                '</tr>';
              }).join("") +
            '</tbody>' +
          '</table></div>';
      }

      var autoChecked = s.auto_enabled === true ? " checked" : "";
      var intervalVal = s.interval_hours != null ? esc(String(s.interval_hours)) : "24";
      var keepVal = s.keep != null ? esc(String(s.keep)) : "14";
      var dis = busy ? " disabled" : "";

      body.innerHTML =
        '<p class="hint diag-bk-note">' + esc(ov.note || "Backups enthalten Datenbank und Uploads, aber keine Tokens oder Passwörter.") + '</p>' +
        '<div class="diag-bk-overview">' +
          kv("Letztes Backup", esc(lastText)) +
          kv("Nächstes automatisches Backup", esc(nextText)) +
        '</div>' +
        '<div class="diag-bk-toolbar">' +
          '<button class="btn primary small" type="button" data-diag="backup-create"' + dis + '>Backup jetzt erstellen</button>' +
          '<span class="hint">Sicherung aus Datenbank und Uploads, ohne Tokens und Passwörter.</span>' +
        '</div>' +
        listHtml +
        '<div class="diag-sub">Automatische Backups</div>' +
        '<div class="diag-bk-settings">' +
          '<label class="diag-check"><input type="checkbox" id="dg-bk-auto"' + autoChecked + '> Automatisch sichern</label>' +
          '<label class="diag-field" for="dg-bk-interval"><span>Intervall (Stunden)</span>' +
            '<input type="number" id="dg-bk-interval" min="1" max="8760" step="1" value="' + intervalVal + '"></label>' +
          '<label class="diag-field" for="dg-bk-keep"><span>Anzahl behalten</span>' +
            '<input type="number" id="dg-bk-keep" min="1" max="100" step="1" value="' + keepVal + '"></label>' +
          '<button class="btn small" type="button" data-diag="backup-save-settings"' + dis + '>Einstellungen speichern</button>' +
        '</div>' +
        '<p class="diag-error-text" id="dg-backup-err" role="alert" hidden></p>' +
        '<div class="diag-sub">Export</div>' +
        '<div class="btn-row">' +
          '<a class="btn small" href="/api/export/spools.csv" download>Spulenlager als CSV</a>' +
          '<a class="btn small" href="/api/export/history.csv" download>Druckhistorie als CSV</a>' +
          '<a class="btn small" href="/api/export/json" download>Alle Daten als JSON</a>' +
        '</div>' +
        '<p class="hint diag-export-hint">CSV mit Semikolon, Dezimalkomma und UTF-8-BOM. Exporte enthalten keine Tokens oder Passwörter.</p>';
    },

    _createBackup: async function (btn) {
      if (!this._el || !this._ctx || this._busy) return;
      this._busy = true;
      if (btn) btn.disabled = true;
      try {
        var res = await this._ctx.api.post("/api/backup", {});
        if (!this._el) return;
        var ov = (res && res.overview) ? res.overview : null;
        this._busy = false;
        if (ov) {
          this._backup = ov;
          this._renderBackup(ov);
        } else {
          await this._loadBackup();
        }
        var name = (res && res.backup && res.backup.name) ? res.backup.name : "";
        if (this._ctx) this._ctx.toast(name ? ("Backup erstellt: " + name) : "Backup erstellt.");
      } catch (err) {
        this._busy = false;
        if (this._ctx) this._ctx.toast(errMsg(err, "Backup konnte nicht erstellt werden."));
        if (this._el && this._backup) this._renderBackup(this._backup);
        else if (this._el && btn && this._el.contains(btn)) btn.disabled = false;
      } finally {
        this._busy = false;
        this._enableBackupButtons();
      }
    },

    _enableBackupButtons: function () {
      if (!this._el) return;
      var nodes = this._el.querySelectorAll(
        '#diag-backup-body [data-diag="backup-create"], #diag-backup-body [data-diag="backup-restore"], ' +
        '#diag-backup-body [data-diag="backup-delete"], #diag-backup-body [data-diag="backup-save-settings"]'
      );
      for (var i = 0; i < nodes.length; i++) nodes[i].disabled = false;
    },

    _saveBackupSettings: async function (btn) {
      if (!this._el || !this._ctx || this._busy) return;
      var self = this;
      var autoEl = this._el.querySelector("#dg-bk-auto");
      var intEl = this._el.querySelector("#dg-bk-interval");
      var keepEl = this._el.querySelector("#dg-bk-keep");
      var errEl = this._el.querySelector("#dg-backup-err");
      if (errEl) { errEl.hidden = true; errEl.textContent = ""; }

      function showError(msg) {
        if (errEl) {
          errEl.textContent = msg;
          errEl.hidden = false;
        } else if (self._ctx) {
          self._ctx.toast(msg);
        }
      }

      var interval = Number(intEl ? intEl.value : "");
      var keep = Number(keepEl ? keepEl.value : "");
      if (!isFinite(interval) || Math.floor(interval) !== interval || interval < 1 || interval > 8760) {
        showError("Backup-Intervall muss zwischen 1 und 8760 Stunden liegen.");
        return;
      }
      if (!isFinite(keep) || Math.floor(keep) !== keep || keep < 1 || keep > 100) {
        showError("Anzahl aufzubewahrender Backups muss zwischen 1 und 100 liegen.");
        return;
      }

      this._busy = true;
      if (btn) btn.disabled = true;
      try {
        var ov = await this._ctx.api.put("/api/backup/settings", {
          auto_enabled: !!(autoEl && autoEl.checked),
          interval_hours: interval,
          keep: keep
        });
        if (!this._el) return;
        this._busy = false;
        if (ov) {
          this._backup = ov;
          this._renderBackup(ov);
        } else {
          await this._loadBackup();
        }
        if (this._ctx) this._ctx.toast("Backup-Einstellungen gespeichert.");
      } catch (err) {
        this._busy = false;
        showError(errMsg(err, "Einstellungen konnten nicht gespeichert werden."));
      } finally {
        this._busy = false;
        this._enableBackupButtons();
      }
    },

    _openRestore: function (name) {
      if (!this._el || !name) return;
      var self = this;
      this._modal({
        title: "Backup wiederherstellen?",
        bodyHtml:
          '<p>Das Backup <b>' + esc(name) + '</b> wird eingespielt.</p>' +
          '<p>Alle aktuellen Daten (Datenbank und Uploads) werden durch dieses Backup ersetzt. Ein Sicherheitsbackup wird vorher angelegt. ' +
          'Tokens und Passwörter sind nicht im Backup und müssen ggf. neu eingegeben werden.</p>',
        okLabel: "Wiederherstellen",
        danger: true,
        onOk: async function () {
          var res = await self._ctx.api.post(
            "/api/backup/" + encodeURIComponent(name) + "/restore",
            { confirm: true }
          );
          var message = (res && res.message) ? res.message : "Backup wiederhergestellt.";
          if (res && res.safety_backup) message += " Sicherheitsbackup: " + res.safety_backup + ".";
          if (self._ctx) self._ctx.toast(message);
          self._reloadTimer = setTimeout(function () {
            self._reloadTimer = null;
            location.reload();
          }, 900);
          return true;
        }
      });
    },

    _openDelete: function (name) {
      if (!this._el || !name) return;
      var self = this;
      this._modal({
        title: "Backup löschen?",
        bodyHtml:
          '<p>Das Backup <b>' + esc(name) + '</b> wird aus dem Backup-Ordner gelöscht. ' +
          'Das lässt sich nicht rückgängig machen.</p>',
        okLabel: "Endgültig löschen",
        danger: true,
        onOk: async function () {
          var res = await self._ctx.api.del("/api/backup/" + encodeURIComponent(name));
          if (!self._el) return true;
          if (res && res.overview) {
            self._busy = false;
            self._backup = res.overview;
            self._renderBackup(res.overview);
          } else {
            await self._loadBackup();
          }
          if (self._ctx) self._ctx.toast((res && res.message) ? res.message : "Backup gelöscht.");
          return true;
        }
      });
    },

    /* ----------------------------------------------------------------- Modal */
    _modal: function (opts) {
      var self = this;
      this._removeModalNode();
      var root = this._el ? this._el.querySelector("#diag-modal-root") : null;
      if (!root) return null;
      var m = document.createElement("div");
      m.className = "dg-modal";
      m.innerHTML =
        '<div class="dg-modal-back" data-dg-cancel></div>' +
        '<div class="dg-modal-box" role="dialog" aria-modal="true" aria-labelledby="dg-modal-title">' +
          '<div class="dg-modal-head"><h3 id="dg-modal-title">' + esc(opts.title || "Bestätigung") + '</h3>' +
            '<button class="btn ghost small" type="button" data-dg-cancel aria-label="Schließen">✕</button></div>' +
          '<div class="dg-modal-body">' + (opts.bodyHtml || "") +
            '<p class="dg-form-error" role="alert" hidden></p></div>' +
          '<div class="dg-modal-actions"></div>' +
        '</div>';
      var box = m.querySelector(".dg-modal-box");
      var actions = m.querySelector(".dg-modal-actions");
      var errBox = box.querySelector(".dg-form-error");
      var okBtn = null;

      function close() {
        if (self._modalEl === m) self._closeModal();
        else if (m.parentNode) m.parentNode.removeChild(m);
        if (self._lastFocus && self._lastFocus.focus) {
          try { self._lastFocus.focus(); } catch (e) { /* egal */ }
        }
      }

      var cancelLabel = opts.cancelLabel === undefined ? "Abbrechen" : opts.cancelLabel;
      if (cancelLabel !== null) {
        var cb = document.createElement("button");
        cb.type = "button";
        cb.className = "btn";
        cb.textContent = cancelLabel;
        cb.addEventListener("click", close);
        actions.appendChild(cb);
      }
      if (opts.okLabel) {
        okBtn = document.createElement("button");
        okBtn.type = "button";
        okBtn.className = "btn " + (opts.danger ? "danger" : "primary");
        okBtn.textContent = opts.okLabel;
        okBtn.addEventListener("click", async function () {
          if (!opts.onOk || okBtn.disabled) return;
          okBtn.disabled = true;
          if (errBox) { errBox.hidden = true; errBox.textContent = ""; }
          try {
            var res = await opts.onOk(box, close);
            if (res !== false) close();
          } catch (err) {
            var msg = errMsg(err, "Aktion fehlgeschlagen.");
            if (errBox) {
              errBox.textContent = msg;
              errBox.hidden = false;
            } else if (self._ctx) {
              self._ctx.toast(msg);
            }
          } finally {
            okBtn.disabled = false;
          }
        });
        actions.appendChild(okBtn);
      }

      m.addEventListener("click", function (ev) {
        var t = ev.target && ev.target.closest ? ev.target.closest("[data-dg-cancel]") : null;
        if (t) close();
      });
      this._modalKey = function (ev) {
        if (ev.key === "Escape") { ev.preventDefault(); close(); }
      };
      document.addEventListener("keydown", this._modalKey);
      this._lastFocus = document.activeElement;
      root.appendChild(m);
      this._modalEl = m;
      try {
        var focusBtn = actions.querySelector("button") || box.querySelector("button");
        if (focusBtn) focusBtn.focus();
      } catch (e) { /* egal */ }
      return { box: box, close: close, okBtn: okBtn };
    },

    _removeModalNode: function () {
      if (this._modalKey) {
        document.removeEventListener("keydown", this._modalKey);
        this._modalKey = null;
      }
      if (this._modalEl && this._modalEl.parentNode) this._modalEl.parentNode.removeChild(this._modalEl);
      this._modalEl = null;
    },

    _closeModal: function () {
      this._removeModalNode();
    }
  };

  KOBRA.registerView(view);
})();
