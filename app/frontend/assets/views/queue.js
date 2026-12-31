/* KOBRA S1 Control Center – Warteschlange (Welle 4)
 * Aufträge nacheinander mit strenger Reihenfolge, Filament-Prüfung vor dem
 * Start und manueller Freigabe der Druckplatte. Kein automatischer Start des
 * nächsten Auftrags nach Druckende. Live-Aktualisierung über WS-Ereignis
 * „queue“, Fallback-Polling alle 5 Sekunden.
 */
(function () {
  "use strict";
  var KOBRA = window.KOBRA;
  var CSS_HREF = "/assets/library.css";

  var STATUS = {
    queued: { label: "wartet", cls: "muted" },
    printing: { label: "druckt", cls: "hot" },
    paused: { label: "pausiert", cls: "warn" },
    waiting_plate: { label: "wartet auf Druckplatte", cls: "warn" },
    done: { label: "erledigt", cls: "ok" },
    failed: { label: "fehlgeschlagen", cls: "bad" },
    cancelled: { label: "abgebrochen", cls: "muted" }
  };

  var PRINTER_STATUS = {
    idle: "Bereit",
    printing: "Druckt",
    paused: "Pausiert",
    finished: "Fertig",
    error: "Fehler",
    offline: "Offline",
    unknown: "Unbekannt"
  };

  function ensureCss() {
    if (document.querySelector('link[data-kobra-css="library"], link[href="/assets/library.css"]')) return;
    var l = document.createElement("link");
    l.rel = "stylesheet";
    l.href = CSS_HREF;
    l.setAttribute("data-kobra-css", "library");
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

  function gramsText(v, fmt) {
    if (v === null || v === undefined) return "unbekannt";
    return fmt.num(v, 1) + " g";
  }

  /* Spiegelt die Schlüsselvergabe des Backends (_req_keys in queue.py). */
  function reqKeys(required) {
    var list = Array.isArray(required) ? required : [];
    var noneCount = 0;
    list.forEach(function (r) {
      if (!r || typeof r !== "object" || r.paint_index === null || r.paint_index === undefined) noneCount += 1;
    });
    var keys = [];
    var noneSeen = 0;
    list.forEach(function (r) {
      if (!r || typeof r !== "object") {
        keys.push(String(noneSeen));
        noneSeen += 1;
        return;
      }
      var idx = r.paint_index;
      if (idx === null || idx === undefined) {
        keys.push(noneCount > 1 ? String(noneSeen) : "0");
        noneSeen += 1;
      } else {
        var n = parseInt(idx, 10);
        keys.push(isNaN(n) ? String(idx) : String(n));
      }
    });
    return keys;
  }

  function reqText(req, index, reqCount, fmt) {
    var bits = [];
    if (req && req.paint_index !== null && req.paint_index !== undefined) bits.push("Farbe " + req.paint_index);
    else if (reqCount > 1) bits.push("Material " + (index + 1));
    bits.push((req && req.material) ? String(req.material) : "Material unbekannt");
    if (req && req.grams !== null && req.grams !== undefined) bits.push(gramsText(req.grams, fmt));
    else if (req && req.mm !== null && req.mm !== undefined) bits.push("Menge: " + fmt.num(req.mm, 1) + " mm");
    else bits.push("Menge unbekannt");
    return bits.join(" · ");
  }

  var view = {
    id: "queue",
    title: "Warteschlange",
    group: "Material & Dateien",
    stage: 2,

    mount: function (el, ctx) {
      var self = this;
      ensureCss();
      this._el = el;
      this._ctx = ctx;
      this._q = null;
      this._loaded = false;
      this._loading = false;
      this._queuedLoad = false;
      this._busy = false;
      this._modalEl = null;
      this._modalKey = null;
      this._lastFocus = null;
      this._lastSync = 0;
      this._pendingRender = false;
      this._pendingAdd = this._readAddParam();
      this._pollTimer = null;

      this._onClick = function (ev) { self._handleClick(ev); };
      this._onChange = function (ev) { self._handleChange(ev); };
      this._onFocusOut = function () { self._flushPendingRender(); };
      this._onEvent = function (msg) { self._handleQueueEvent(msg); };

      el.addEventListener("click", this._onClick);
      el.addEventListener("change", this._onChange);
      el.addEventListener("focusout", this._onFocusOut);
      ctx.onEvent(this._onEvent);
      this._buildSkeleton();
      this._load(false).then(function () {
        self._handleDeepLink();
      }, function () {
        self._handleDeepLink();
      });
      this._pollTimer = setInterval(function () { self._poll(); }, 5000);
    },

    unmount: function () {
      this._closeModal();
      if (this._pollTimer) { clearInterval(this._pollTimer); this._pollTimer = null; }
      if (this._el) {
        this._el.removeEventListener("click", this._onClick);
        this._el.removeEventListener("change", this._onChange);
        this._el.removeEventListener("focusout", this._onFocusOut);
      }
      if (this._ctx) this._ctx.offEvent(this._onEvent);
      this._el = null;
      this._ctx = null;
      this._q = null;
      this._modalEl = null;
    },

    /* ------------------------------------------------------------ Skeleton */
    _buildSkeleton: function () {
      this._el.innerHTML =
        '<div class="page-head"><div><h1>Warteschlange</h1>' +
          '<p>Mehrere Druckaufträge nacheinander. Nach jedem Druck wartet die Warteschlange auf deine Freigabe der Druckplatte.</p></div>' +
          '<div class="stamp">Kobra S1 Control Center · Welle 4</div></div>' +
        '<div id="lbq-alert"></div>' +
        '<div id="lbq-banner"></div>' +
        '<div class="grid">' +
          '<article class="card c12">' +
            '<div class="card-head"><h2>Steuerung</h2><span class="status-pill muted" id="lbq-state-pill">—</span></div>' +
            '<div class="lbq-controls" id="lbq-controls"></div>' +
            '<div class="lbq-printer" id="lbq-printer"></div>' +
            '<p class="hint" style="margin:10px 0 0">Der nächste Auftrag startet nie automatisch nach Druckende – erst nach deiner Freigabe der Druckplatte. ' +
              '„Stoppen“ bricht keinen laufenden Druck ab, sondern verhindert nur den automatischen Start weiterer Aufträge.</p>' +
          '</article>' +
          '<article class="card c12">' +
            '<div class="card-head"><h2>Aufträge</h2><span class="hint" id="lbq-count"></span></div>' +
            '<div id="lbq-items"></div>' +
          '</article>' +
        '</div>' +
        '<div id="lbq-modal-root"></div>';
    },

    /* --------------------------------------------------------------- Laden */
    _load: async function (silent) {
      if (!this._el) return;
      if (this._loading) { this._queuedLoad = true; return; }
      this._loading = true;
      try {
        var res = await this._ctx.api.get("/api/queue");
        if (!this._el) return;
        this._q = (res && typeof res === "object" && Array.isArray(res.items)) ? res : null;
        this._loaded = !!this._q;
        this._lastSync = Date.now();
        this._renderAll();
      } catch (err) {
        if (!this._el) return;
        var msg = errMsg(err, "Warteschlange konnte nicht geladen werden.");
        if (!this._loaded) {
          this._renderError(msg);
        } else if (!silent && this._ctx) {
          this._ctx.toast(msg);
        }
      } finally {
        this._loading = false;
        if (this._queuedLoad && this._el) {
          this._queuedLoad = false;
          this._load(true);
        }
      }
    },

    _poll: function () {
      if (!this._el || !this._ctx) return;
      if (this._busy || this._loading) return;
      if (this._isSelectEditing()) return;
      if (Date.now() - this._lastSync < 4500) return;
      this._load(true);
    },

    _handleQueueEvent: function (msg) {
      if (!this._el || !msg || msg.type !== "queue") return;
      var q = msg.data && msg.data.queue ? msg.data.queue : null;
      if (!q || !Array.isArray(q.items)) return;
      this._lastSync = Date.now();
      this._applyQueue(q);
    },

    _applyQueue: function (q) {
      this._q = q;
      this._loaded = true;
      this._lastSync = Date.now();
      this._renderAll();
    },

    _renderError: function (msg) {
      if (!this._el) return;
      var alert = this._el.querySelector("#lbq-alert");
      if (alert) {
        alert.innerHTML =
          '<div class="alert warn" role="alert"><b>Warteschlange nicht verfügbar.</b> ' + esc(msg) +
          ' <button class="btn small" type="button" data-lbq="retry">Erneut versuchen</button></div>';
      }
      ["lbq-banner", "lbq-controls", "lbq-printer", "lbq-items"].forEach(function (id) {
        var box = this._el.querySelector("#" + id);
        if (box) box.innerHTML = "";
      }, this);
      var count = this._el.querySelector("#lbq-count");
      if (count) count.textContent = "";
    },

    _readAddParam: function () {
      var h = location.hash || "";
      var idx = h.indexOf("?");
      if (idx === -1) return null;
      var query = h.slice(idx + 1);
      var m = /(?:^|&)add=(local|cloud):(\d+)/.exec(query);
      if (!m) return null;
      return { kind: m[1], id: Number(m[2]) };
    },

    _clearAddParam: function () {
      try {
        history.replaceState(null, "", location.pathname + location.search + "#/queue");
      } catch (e) { /* egal */ }
    },

    _handleDeepLink: async function () {
      if (!this._pendingAdd || !this._el) return;
      var pending = this._pendingAdd;
      this._pendingAdd = null;
      this._clearAddParam();
      var body = pending.kind === "cloud" ? { cloud_file_id: pending.id } : { file_id: pending.id };
      try {
        var res = await this._ctx.api.post("/api/queue/items", body);
        if (!this._el) return;
        if (res && res.queue) this._applyQueue(res.queue);
        var it = res && res.item ? res.item : null;
        var name = it && it.filename ? it.filename : "Datei";
        if (it && it.slot_map_complete) this._ctx.toast("Auftrag hinzugefügt: " + name + ".");
        else this._ctx.toast("Auftrag hinzugefügt: " + name + ". Bitte Slot zuordnen.");
      } catch (err) {
        if (this._ctx && this._el) this._ctx.toast(errMsg(err, "Auftrag konnte nicht hinzugefügt werden."));
      }
    },

    /* ------------------------------------------------------------ Rendern */
    _isSelectEditing: function () {
      var a = document.activeElement;
      return !!(a && a.tagName === "SELECT" && this._el && this._el.contains(a));
    },

    _flushPendingRender: function () {
      var self = this;
      setTimeout(function () {
        if (!self._el) return;
        if (self._pendingRender && !self._isSelectEditing() && self._q) {
          self._pendingRender = false;
          self._renderItems();
        }
      }, 0);
    },

    _renderAll: function () {
      if (!this._el || !this._q) return;
      this._renderAlert();
      this._renderHead();
      this._renderBanner();
      this._renderControls();
      this._renderPrinter();
      if (this._isSelectEditing()) {
        this._pendingRender = true;
      } else {
        this._pendingRender = false;
        this._renderItems();
      }
    },

    _renderAlert: function () {
      var box = this._el.querySelector("#lbq-alert");
      if (!box) return;
      if (this._q && this._q.demo) {
        box.innerHTML = '<div class="alert warn" role="status"><b>Demo-Modus.</b> ' +
          'Die Warteschlange steuert nur die Simulation: Start, Druckende und Druckfehler sind simuliert. ' +
          'Es wird kein Gerät verändert und nichts an eine Cloud gesendet.</div>';
      } else {
        box.innerHTML = "";
      }
    },

    _statusInfo: function () {
      var q = this._q || {};
      var items = Array.isArray(q.items) ? q.items : [];
      var printing = null;
      var waiting = null;
      items.forEach(function (it) {
        if (!printing && (it.status === "printing" || it.status === "paused")) printing = it;
        if (!waiting && it.status === "waiting_plate") waiting = it;
      });
      var queuedCount = items.filter(function (it) { return it.status === "queued"; }).length;
      if (waiting) return { cls: "warn", label: "Wartet auf Druckplatte" };
      if (printing) {
        if (printing.status === "paused") return { cls: "warn", label: "Druck pausiert: " + printing.filename };
        if (q.paused) return { cls: "hot", label: "Läuft: " + printing.filename + " (Warteschlange pausiert)" };
        return { cls: "hot", label: "Läuft: " + printing.filename };
      }
      if (q.paused) return { cls: "warn", label: "Pausiert" };
      if (!q.armed) return { cls: "muted", label: queuedCount ? "Bereit – nicht gestartet" : "Leer" };
      if (!queuedCount) return { cls: "muted", label: "Aktiv – keine wartenden Aufträge" };
      return q.printer_ready
        ? { cls: "ok", label: "Startet nächsten Auftrag" }
        : { cls: "warn", label: "Wartet auf Drucker" };
    },

    _renderHead: function () {
      var pill = this._el.querySelector("#lbq-state-pill");
      if (!pill) return;
      var st = this._statusInfo();
      pill.className = "status-pill " + st.cls;
      pill.textContent = st.label;
    },

    _renderControls: function () {
      var box = this._el.querySelector("#lbq-controls");
      if (!box) return;
      var q = this._q;
      var items = Array.isArray(q.items) ? q.items : [];
      var queuedCount = items.filter(function (it) { return it.status === "queued"; }).length;
      var busy = this._busy;
      var startDisabled = busy || !!q.armed || queuedCount === 0;
      var startTitle = q.armed ? "Warteschlange ist bereits gestartet." : (queuedCount === 0 ? "Keine Aufträge in der Warteschlange." : "");
      box.innerHTML =
        '<div class="btn-row lbq-control-row">' +
          '<button class="btn primary" type="button" data-lbq="start"' +
            (startDisabled ? " disabled" : "") + (startTitle ? ' title="' + esc(startTitle) + '"' : "") + '>Warteschlange starten</button>' +
          '<button class="btn" type="button" data-lbq="stop"' + ((busy || !q.armed) ? " disabled" : "") + '>Stoppen</button>' +
          '<button class="btn" type="button" data-lbq="pause"' + ((busy || q.paused) ? " disabled" : "") +
            ' title="Verhindert nur den automatischen Start weiterer Aufträge; ein laufender Druck läuft weiter.">Pausieren</button>' +
          '<button class="btn" type="button" data-lbq="resume"' + ((busy || !q.paused) ? " disabled" : "") + '>Fortsetzen</button>' +
        '</div>' +
        '<div class="lbq-flags">' +
          '<span class="lbq-flag"><span class="dot ' + (q.armed ? "ok" : "") + '"></span>' + (q.armed ? "Warteschlange gestartet" : "Warteschlange nicht gestartet") + '</span>' +
          '<span class="lbq-flag"><span class="dot ' + (q.paused ? "warn" : "") + '"></span>' + (q.paused ? "Pausiert" : "Nicht pausiert") + '</span>' +
          '<span class="lbq-flag"><b>' + esc(String(queuedCount)) + '</b> wartend</span>' +
        '</div>';
    },

    _renderPrinter: function () {
      var box = this._el.querySelector("#lbq-printer");
      if (!box) return;
      var q = this._q;
      var p = q.printer || {};
      var fmt = this._ctx.fmt;
      var bits = [];
      bits.push("Druckerstatus: " + (PRINTER_STATUS[p.status] || p.status || "Unbekannt"));
      bits.push("Bett: " + (p.bed_actual == null ? "unbekannt" : fmt.temp(p.bed_actual)));
      if (p.bed_target != null) bits.push("Ziel " + fmt.temp(p.bed_target));
      bits.push("Bereit für Start: " + (q.printer_ready ? "ja" : "nein"));
      if (p.online === false) bits.push("offline");
      var html = '<div class="lbq-printer-line">' +
        (q.demo ? '<span class="status-pill warn">Demo</span> ' : "") +
        bits.map(function (b) { return '<span class="lbq-printer-bit">' + esc(b) + '</span>'; }).join("") +
        '</div>';
      if (p.error) {
        html += '<div class="lbq-item-err"><b>Druckermeldung:</b> ' + esc(p.error) + '</div>';
      }
      box.innerHTML = html;
    },

    _renderBanner: function () {
      var box = this._el.querySelector("#lbq-banner");
      if (!box) return;
      var q = this._q;
      if (!q.waiting_plate_id) {
        box.innerHTML = "";
        return;
      }
      var items = Array.isArray(q.items) ? q.items : [];
      var waiting = null;
      items.forEach(function (it) { if (!waiting && Number(it.id) === Number(q.waiting_plate_id)) waiting = it; });
      var p = q.printer || {};
      var fmt = this._ctx.fmt;
      var bed = p.bed_actual == null ? "unbekannt" : fmt.temp(p.bed_actual);
      var maxT = q.plate_max_bed_temp_c != null ? fmt.temp(q.plate_max_bed_temp_c) : "unbekannt";
      box.innerHTML =
        '<div class="alert lbq-plate" role="status">' +
          '<div class="lbq-plate-head"><b>Druckplatte freigeben.</b> <span class="status-pill warn">Wartet auf Druckplatte</span></div>' +
          '<p>Aufgabe <b>' + esc(waiting ? waiting.filename : "—") + '</b> ist fertig gedruckt. ' +
            'Der nächste Auftrag startet erst nach deiner Freigabe.</p>' +
          '<p class="hint">Bett-Temperatur: ' + esc(bed) + ' · für die Freigabe höchstens ' + esc(maxT) + '.</p>' +
          '<div class="btn-row">' +
            '<button class="btn primary" type="button" data-lbq="plate-done"' + (this._busy ? " disabled" : "") +
              '>Druckplatte gereinigt – nächsten Auftrag starten</button>' +
          '</div>' +
        '</div>';
    },

    _itemHtml: function (item, idx, queuedIndex, queuedTotal) {
      var self = this;
      var q = this._q;
      var fmt = this._ctx.fmt;
      var st = STATUS[item.status] || { label: item.status || "unbekannt", cls: "muted" };
      var required = Array.isArray(item.required) ? item.required : [];
      var keys = reqKeys(required);
      var slotMap = (item.slot_map && typeof item.slot_map === "object") ? item.slot_map : {};
      var canEdit = item.status === "queued";

      var subBits = [];
      subBits.push('<span class="status-pill ' + st.cls + '">' + esc(st.label) + '</span>');
      subBits.push('<span class="status-pill muted">' + esc(item.source === "cloud" ? "Cloud" : "Lokal") + '</span>');
      if (item.started_at) subBits.push('<span class="hint">gestartet: ' + esc(fmt.dateTime(item.started_at)) + '</span>');
      if (item.ended_at) subBits.push('<span class="hint">beendet: ' + esc(fmt.dateTime(item.ended_at)) + '</span>');
      if (item.attempts > 0) subBits.push('<span class="hint">Versuche: ' + esc(String(item.attempts)) + '</span>');

      var reqHtml = "";
      if (required.length) {
        reqHtml += '<div class="lbq-req-list">';
        required.forEach(function (req, k) {
          var key = keys[k];
          var selected = slotMap[key] !== null && slotMap[key] !== undefined ? Number(slotMap[key]) : 0;
          var options = '<option value="">— Slot wählen —</option>';
          for (var s = 1; s <= 4; s++) {
            options += '<option value="' + s + '"' + (selected === s ? " selected" : "") + '>Slot ' + s + '</option>';
          }
          var reqLabel = reqText(req, k, required.length, fmt);
          reqHtml +=
            '<div class="lbq-req">' +
              '<span class="lbq-req-text">' + esc(reqLabel) + '</span>' +
              '<select data-lbq-slot="' + esc(key) + '" data-item="' + item.id + '"' +
                ' aria-label="ACE-Slot für ' + esc((req && req.material) ? req.material : "Material") + '"' +
                ((canEdit && !self._busy) ? "" : " disabled") + '>' + options + '</select>' +
            '</div>';
        });
        reqHtml += '</div>';
        if (!item.slot_map_complete) {
          reqHtml += '<p class="hint lbq-slot-hint">Bitte jedem Material einen ACE-Slot zuordnen (jeder Slot nur einmal).</p>';
        }
      } else {
        reqHtml += '<p class="hint">Keine Materialangaben in der Datei – keine Slot-Zuordnung nötig.</p>';
      }

      var check = item.check;
      var checkHtml = "";
      if (check && typeof check === "object") {
        var lines = [];
        if (check.checked === false) {
          var warnList = Array.isArray(check.warnings) && check.warnings.length ? check.warnings : ["Materialprüfung derzeit nicht möglich."];
          warnList.forEach(function (w) {
            lines.push('<li class="lbq-check-info"><span class="lbq-check-tag">Hinweis</span> <span>' + esc(w) + '</span></li>');
          });
        } else if (Array.isArray(check.items)) {
          if (!check.items.length) {
            lines.push('<li class="lbq-check-info"><span class="lbq-check-tag">Hinweis</span> <span>Keine Anforderungen erkannt – keine Prüfung möglich.</span></li>');
          }
          check.items.forEach(function (ci) {
            var cls = ci.ok === true ? "lbq-check-ok" : (ci.ok === false ? "lbq-check-bad" : "lbq-check-warn");
            var tag = ci.ok === true ? "ok" : (ci.ok === false ? "Mangel" : "Hinweis");
            var parts = [];
            parts.push(ci.material ? String(ci.material) : "Material unbekannt");
            parts.push("nötig " + gramsText(ci.required_g, fmt));
            parts.push("vorhanden " + gramsText(ci.available_g, fmt));
            if (ci.slot_index !== null && ci.slot_index !== undefined) parts.push("Slot " + ci.slot_index);
            if (ci.spool_code) parts.push(ci.spool_code + (ci.spool_name ? " (" + ci.spool_name + ")" : ""));
            var reasonHtml = ci.reason ? ' <span class="lbq-check-reason">' + esc(ci.reason) + '</span>' : "";
            var altHtml = "";
            if (ci.ok !== true && Array.isArray(ci.alternatives) && ci.alternatives.length) {
              altHtml = '<div class="lbq-alt"><span class="hint">Alternativen:</span> ' +
                ci.alternatives.map(function (alt) {
                  var bits = [];
                  bits.push(alt.code || (alt.spool_id != null ? "#" + alt.spool_id : "Spool"));
                  if (alt.material) bits.push(String(alt.material));
                  if (alt.color_name) bits.push(String(alt.color_name));
                  bits.push(gramsText(alt.remaining_g, fmt));
                  if (alt.storage_location) bits.push("Lagerort: " + alt.storage_location);
                  return '<span class="lbq-alt-item">' + esc(bits.join(" · ")) + '</span>';
                }).join(" ") + '</div>';
            }
            lines.push('<li class="' + cls + '"><span class="lbq-check-tag">' + tag + '</span> ' +
              '<span>' + esc(parts.join(" · ")) + '</span>' + reasonHtml + altHtml + '</li>');
          });
        }
        if (lines.length) {
          checkHtml = '<div class="lbq-check"><span class="lbq-label">Filament-Prüfung</span>' +
            '<ul class="lbq-check-list">' + lines.join("") + '</ul></div>';
        }
      }

      var headBits = [];
      headBits.push('<span class="lbq-no">' + (idx + 1) + '</span>');
      headBits.push('<div class="lbq-title"><b class="lbq-file">' + esc(item.filename || "Unbenannt") + '</b>' +
        '<div class="lbq-sub">' + subBits.join(" ") + '</div></div>');
      if (q.next_id != null && Number(q.next_id) === Number(item.id)) {
        headBits.push('<span class="status-pill ok lbq-next">Als Nächstes</span>');
      }

      var bodyBits = [reqHtml, checkHtml];
      if (item.note) bodyBits.push('<p class="lbq-note">Notiz: ' + esc(item.note) + '</p>');
      if (item.error) bodyBits.push('<div class="lbq-item-err"><b>Grund:</b> ' + esc(item.error) + '</div>');

      var btns = [];
      function ab(act, label, disabled, title, extraCls) {
        btns.push('<button class="btn small' + (extraCls ? " " + extraCls : "") + '" type="button" data-lbq="' + act + '" data-id="' + item.id + '"' +
          (disabled ? " disabled" : "") + (title ? ' title="' + esc(title) + '"' : "") + '>' + esc(label) + '</button>');
      }
      if (item.status === "queued") {
        var qpos = queuedIndex.hasOwnProperty(item.id) ? queuedIndex[item.id] : -1;
        ab("up", "Nach oben", qpos <= 0, qpos <= 0 ? "Schon ganz oben." : "");
        ab("down", "Nach unten", qpos < 0 || qpos >= queuedTotal - 1, qpos >= queuedTotal - 1 ? "Schon ganz unten." : "");
        ab("skip", "Überspringen", false, "Ans Ende der wartenden Aufträge verschieben.");
        ab("remove", "Entfernen", false, "", "danger");
      } else if (item.status === "done" || item.status === "failed" || item.status === "cancelled") {
        ab("requeue", "Erneut einreihen", false, "Wieder ans Ende der Warteschlange stellen.");
        ab("remove", "Entfernen", false, "", "danger");
      } else if (item.status === "printing" || item.status === "paused") {
        if (q.demo) {
          ab("simulate-finished", "Demo: Druck beendet", false, "Nur im Demo-Modus: simuliert das Druckende.", "lbq-demo-btn");
          ab("simulate-failed", "Demo: Druckfehler", false, "Nur im Demo-Modus: simuliert einen Druckfehler.", "lbq-demo-btn");
        }
      }
      if (btns.length) bodyBits.push('<div class="btn-row lbq-actions">' + btns.join("") + '</div>');

      return '<article class="lbq-item lbq-st-' + esc(item.status || "queued") + '" data-card="' + item.id + '">' +
        '<div class="lbq-item-head">' + headBits.join("") + '</div>' +
        '<div class="lbq-item-body">' + bodyBits.join("") + '</div>' +
      '</article>';
    },

    _renderItems: function () {
      if (!this._el || !this._q) return;
      var self = this;
      var box = this._el.querySelector("#lbq-items");
      var count = this._el.querySelector("#lbq-count");
      if (!box) return;
      var items = Array.isArray(this._q.items) ? this._q.items.slice() : [];
      items.sort(function (a, b) {
        return (Number(a.position) - Number(b.position)) || (Number(a.id) - Number(b.id));
      });
      var queued = items.filter(function (it) { return it.status === "queued"; });
      var queuedIndex = {};
      queued.forEach(function (it, i) { queuedIndex[it.id] = i; });
      if (count) {
        count.textContent = items.length ? (items.length + (items.length === 1 ? " Auftrag" : " Aufträge") + " · " + queued.length + " wartend") : "";
      }
      if (!items.length) {
        box.innerHTML = '<div class="alert">Die Warteschlange ist leer. Füge in der ' +
          '<button class="lib-inline-link" type="button" data-lbq="goto-files">Dateibibliothek</button> einen Auftrag hinzu.</div>';
        return;
      }
      box.innerHTML = '<div class="lbq-items">' +
        items.map(function (it, i) { return self._itemHtml(it, i, queuedIndex, queued.length); }).join("") +
        '</div>';
    },

    /* --------------------------------------------------------------- Suche */
    _findItem: function (id) {
      var items = (this._q && Array.isArray(this._q.items)) ? this._q.items : [];
      for (var i = 0; i < items.length; i++) {
        if (Number(items[i].id) === Number(id)) return items[i];
      }
      return null;
    },

    /* ---------------------------------------------------------- Aktionen */
    _run: async function (fn) {
      var self = this;
      if (this._busy || !this._el) return;
      this._busy = true;
      try {
        await fn();
      } catch (err) {
        if (this._ctx && this._el) this._ctx.toast(errMsg(err, "Aktion fehlgeschlagen."));
        if (this._el) await this._load(true);
      } finally {
        this._busy = false;
        if (this._el && this._q) this._renderAll();
      }
    },

    _handleChange: function (ev) {
      var sel = ev.target && ev.target.closest ? ev.target.closest("select[data-lbq-slot]") : null;
      if (sel && this._el && this._el.contains(sel)) this._saveSlot(sel);
    },

    _saveSlot: async function (sel) {
      var self = this;
      var itemId = Number(sel.getAttribute("data-item"));
      var key = sel.getAttribute("data-lbq-slot");
      var item = this._findItem(itemId);
      if (!item || item.status !== "queued" || !this._el) return;
      if (this._busy) return;
      var previous = sel.value;
      // previous ist schon der neue Wert; alten Wert aus dem gespeicherten Zustand ableiten
      var oldMap = item.slot_map || {};
      var prevVal = oldMap[key] != null ? String(oldMap[key]) : "";
      var map = {};
      Object.keys(oldMap).forEach(function (k) { map[k] = oldMap[k]; });
      if (sel.value === "") delete map[key];
      else map[key] = Number(sel.value);
      this._busy = true;
      try {
        var res = await this._ctx.api.put("/api/queue/items/" + itemId, { slot_map: map });
        if (!this._el) return;
        if (res && res.queue) {
          this._q = res.queue;
          this._lastSync = Date.now();
        } else if (res && res.item) {
          this._q.items = this._q.items.map(function (it) { return Number(it.id) === itemId ? res.item : it; });
        }
        var complete = res && res.item ? !!res.item.slot_map_complete : true;
        this._ctx.toast(complete ? "Slot-Zuordnung gespeichert." : "Slot-Zuordnung gespeichert – bitte fehlende Slots wählen.");
      } catch (err) {
        sel.value = prevVal;
        if (this._ctx && this._el) this._ctx.toast(errMsg(err, "Slot-Zuordnung konnte nicht gespeichert werden."));
        await this._load(true);
      } finally {
        this._busy = false;
        if (this._el) this._renderAll();
      }
    },

    _moveItem: function (id, dir) {
      var self = this;
      if (this._busy || !this._q) return;
      var items = Array.isArray(this._q.items) ? this._q.items : [];
      var queued = items.filter(function (it) { return it.status === "queued"; }).sort(function (a, b) {
        return (Number(a.position) - Number(b.position)) || (Number(a.id) - Number(b.id));
      });
      var ids = queued.map(function (it) { return Number(it.id); });
      var i = ids.indexOf(Number(id));
      if (i < 0) return;
      var j = i + dir;
      if (j < 0 || j >= ids.length) return;
      var tmp = ids[i];
      ids[i] = ids[j];
      ids[j] = tmp;
      this._run(async function () {
        var res = await self._ctx.api.put("/api/queue/order", { ids: ids });
        if (res && res.queue) self._applyQueue(res.queue);
        if (self._el) self._ctx.toast("Reihenfolge gespeichert.");
      });
    },

    _handleClick: function (ev) {
      var t = ev.target && ev.target.closest ? ev.target.closest("[data-lbq]") : null;
      if (!t || !this._el || !this._el.contains(t) || t.disabled) return;
      var act = t.getAttribute("data-lbq");
      var self = this;
      var id = t.getAttribute("data-id") !== null ? Number(t.getAttribute("data-id")) : null;

      if (act === "retry") { this._load(false); return; }
      if (act === "goto-files") { this._ctx.navigate("files"); return; }
      if (act === "start") {
        this._run(async function () {
          var res = await self._ctx.api.post("/api/queue/start");
          if (res && res.queue) self._applyQueue(res.queue);
          if (self._el) self._ctx.toast("Warteschlange gestartet.");
        });
        return;
      }
      if (act === "stop") {
        this._run(async function () {
          var res = await self._ctx.api.post("/api/queue/stop");
          if (res && res.queue) self._applyQueue(res.queue);
          if (self._el) self._ctx.toast("Warteschlange gestoppt. Ein laufender Druck läuft weiter.");
        });
        return;
      }
      if (act === "pause") {
        this._run(async function () {
          var res = await self._ctx.api.post("/api/queue/pause");
          if (res && res.queue) self._applyQueue(res.queue);
          if (self._el) self._ctx.toast("Warteschlange pausiert. Ein laufender Druck läuft weiter.");
        });
        return;
      }
      if (act === "resume") {
        this._run(async function () {
          var res = await self._ctx.api.post("/api/queue/resume");
          if (res && res.queue) self._applyQueue(res.queue);
          if (self._el) self._ctx.toast("Warteschlange fortgesetzt.");
        });
        return;
      }
      if (act === "up") { this._moveItem(id, -1); return; }
      if (act === "down") { this._moveItem(id, 1); return; }
      if (act === "skip") {
        this._run(async function () {
          var res = await self._ctx.api.post("/api/queue/items/" + id + "/skip");
          if (res && res.queue) self._applyQueue(res.queue);
          if (self._el) self._ctx.toast("Auftrag ans Ende verschoben.");
        });
        return;
      }
      if (act === "requeue") {
        this._run(async function () {
          var res = await self._ctx.api.post("/api/queue/items/" + id + "/requeue");
          if (res && res.queue) self._applyQueue(res.queue);
          if (self._el) self._ctx.toast("Auftrag wieder eingereiht.");
        });
        return;
      }
      if (act === "remove") { this._openRemove(id); return; }
      if (act === "simulate-finished") {
        this._run(async function () {
          var res = await self._ctx.api.post("/api/queue/items/" + id + "/simulate-finished");
          if (res && res.queue) self._applyQueue(res.queue);
          if (self._el) self._ctx.toast("Demo: Druck beendet.");
        });
        return;
      }
      if (act === "simulate-failed") {
        this._run(async function () {
          var res = await self._ctx.api.post("/api/queue/items/" + id + "/simulate-failed");
          if (res && res.queue) self._applyQueue(res.queue);
          if (self._el) self._ctx.toast("Demo: Druckfehler simuliert.");
        });
        return;
      }
      if (act === "plate-done") { this._openPlateDone(); return; }
    },

    /* --------------------------------------------------------------- Dialog */
    _openRemove: function (id) {
      var self = this;
      var item = this._findItem(id);
      if (!item) return;
      this._modal({
        title: "Auftrag entfernen?",
        bodyHtml: '<p>Der Auftrag <b>' + esc(item.filename || "Unbenannt") + '</b> wird aus der Warteschlange entfernt.</p>' +
          (item.status === "done" || item.status === "failed" || item.status === "cancelled"
            ? '<p class="hint">Die Datei selbst bleibt in der Bibliothek erhalten.</p>'
            : '<p class="hint">Die Datei selbst bleibt in der Bibliothek erhalten. Ein laufender Druck ist hiervon nicht betroffen.</p>'),
        okLabel: "Entfernen",
        danger: true,
        onOk: async function () {
          var res = await self._ctx.api.del("/api/queue/items/" + item.id);
          if (!self._el) return true;
          if (res && res.queue) self._applyQueue(res.queue);
          self._ctx.toast((res && res.message) ? res.message : "Auftrag entfernt.");
          return true;
        }
      });
    },

    _openPlateDone: function () {
      var self = this;
      var q = this._q;
      if (!q) return;
      var fmt = this._ctx.fmt;
      var p = q.printer || {};
      var bed = p.bed_actual == null ? "unbekannt" : fmt.temp(p.bed_actual);
      var maxT = q.plate_max_bed_temp_c != null ? fmt.temp(q.plate_max_bed_temp_c) : "unbekannt";
      var items = Array.isArray(q.items) ? q.items : [];
      var waiting = null;
      items.forEach(function (it) { if (!waiting && Number(it.id) === Number(q.waiting_plate_id)) waiting = it; });
      this._modal({
        title: "Druckplatte gereinigt?",
        bodyHtml: '<p>Nur bestätigen, wenn die Druckplatte sauber und frei ist. Danach wird der Auftrag <b>' +
          esc(waiting ? waiting.filename : "—") + '</b> als erledigt markiert' +
          ((q.armed && !q.paused) ? ' und der nächste Auftrag gestartet, sobald der Drucker bereit ist.' : '.') + '</p>' +
          '<p class="hint">Bett-Temperatur: ' + esc(bed) + ' · für die Freigabe höchstens ' + esc(maxT) + '.</p>',
        okLabel: "Freigeben",
        onOk: async function () {
          var res = await self._ctx.api.post("/api/queue/plate-done", { confirm: true });
          if (!self._el) return true;
          var nq = res && res.queue ? res.queue : null;
          if (nq) self._applyQueue(nq);
          var msg = (res && res.message) ? res.message : "Druckplatte freigegeben.";
          if (res && res.started_item_id != null) msg += " Nächster Auftrag gestartet.";
          else if (nq) {
            if (!nq.armed) msg += " Warteschlange ist nicht gestartet.";
            else if (nq.paused) msg += " Warteschlange ist pausiert.";
            else if (nq.next_id != null) msg += " Nächster Auftrag startet, sobald der Drucker bereit ist.";
            else msg += " Keine weiteren wartenden Aufträge.";
          }
          self._ctx.toast(msg);
          return true;
        }
      });
    },

    _modal: function (opts) {
      var self = this;
      this._closeModal();
      var m = document.createElement("div");
      m.className = "lib-modal";
      m.innerHTML =
        '<div class="lib-modal-back" data-lbq-cancel></div>' +
        '<div class="lib-modal-box" role="dialog" aria-modal="true" aria-labelledby="lbq-modal-title">' +
          '<div class="lib-modal-head"><h3 id="lbq-modal-title">' + esc(opts.title || "Warteschlange") + '</h3>' +
            '<button class="btn ghost small" type="button" data-lbq-cancel aria-label="Schließen">✕</button></div>' +
          '<div class="lib-modal-body">' + (opts.bodyHtml || "") + '<p class="lib-form-error" id="lbq-form-err" role="alert" hidden></p></div>' +
          '<div class="lib-modal-actions"></div>' +
        '</div>';
      var box = m.querySelector(".lib-modal-box");
      var actions = m.querySelector(".lib-modal-actions");
      var okBtn = null;

      function close() {
        if (self._modalEl === m) self._closeModal();
        else if (m.parentNode) m.parentNode.removeChild(m);
        if (self._lastFocus && self._lastFocus.focus) {
          try { self._lastFocus.focus(); } catch (e) { /* egal */ }
        }
      }
      var cb = document.createElement("button");
      cb.type = "button";
      cb.className = "btn";
      cb.textContent = opts.cancelLabel || "Abbrechen";
      cb.addEventListener("click", close);
      actions.appendChild(cb);
      if (opts.okLabel) {
        okBtn = document.createElement("button");
        okBtn.type = "button";
        okBtn.className = "btn " + (opts.danger ? "danger" : "primary");
        okBtn.textContent = opts.okLabel;
        okBtn.addEventListener("click", async function () {
          if (!opts.onOk || okBtn.disabled) return;
          okBtn.disabled = true;
          var errBox = box.querySelector("#lbq-form-err");
          if (errBox) { errBox.hidden = true; errBox.textContent = ""; }
          try {
            var res = await opts.onOk(box, close);
            if (res !== false) close();
          } catch (err) {
            if (errBox) {
              errBox.textContent = errMsg(err, "Aktion fehlgeschlagen.");
              errBox.hidden = false;
            } else if (self._ctx) {
              self._ctx.toast(errMsg(err, "Aktion fehlgeschlagen."));
            }
          } finally {
            okBtn.disabled = false;
          }
        });
        actions.appendChild(okBtn);
      }
      m.addEventListener("click", function (ev) {
        var t = ev.target && ev.target.closest ? ev.target.closest("[data-lbq-cancel]") : null;
        if (t) close();
      });
      this._modalKey = function (ev) {
        if (ev.key === "Escape") { ev.preventDefault(); close(); }
      };
      document.addEventListener("keydown", this._modalKey);
      this._lastFocus = document.activeElement;
      document.getElementById("lbq-modal-root").appendChild(m);
      this._modalEl = m;
      try {
        var focusEl = okBtn || actions.querySelector("button");
        if (focusEl) focusEl.focus();
      } catch (e) { /* egal */ }
      return { box: box, close: close, okBtn: okBtn };
    },

    _closeModal: function () {
      if (this._modalKey) {
        document.removeEventListener("keydown", this._modalKey);
        this._modalKey = null;
      }
      if (this._modalEl && this._modalEl.parentNode) this._modalEl.parentNode.removeChild(this._modalEl);
      this._modalEl = null;
    }
  };

  KOBRA.registerView(view);
})();
