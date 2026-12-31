/* KOBRA S1 Control Center – Filamentlager (Welle 4)
 * Spulenlager mit IDs und QR-Codes, ACE-Zuordnung, Restmengen, Kosten,
 * Düsenverschleiß und Verbrauchsübersicht. Alle Daten kommen aus /api/filament.
 * Unbekannte Werte bleiben leer („unbekannt“), nie 0 als Ersatz.
 */
(function () {
  "use strict";
  var KOBRA = window.KOBRA;
  var CSS_HREF = "/assets/filament.css";

  var NOZZLE_TYPES = [
    { value: "brass", label: "Messing (Standard)" },
    { value: "hardened_steel", label: "Gehärteter Stahl" },
    { value: "ruby", label: "Rubin" },
    { value: "unknown", label: "Unbekannt" }
  ];
  var COLOR_STYLES = [
    { value: "", label: "Nicht angegeben" },
    { value: "normal", label: "Einfarbig" },
    { value: "gradient", label: "Verlauf" },
    { value: "silk", label: "Silk / Glanz" }
  ];
  var MATERIAL_SUGGESTIONS = ["PLA", "PLA+", "PETG", "ABS", "ASA", "TPU", "PC", "PA", "PAHT-CF", "HIPS"];
  var USAGE_SOURCE = { job: "Druck", manual: "Manuell", correction: "Korrektur" };
  var JOB_STATUS = {
    running: { label: "läuft", cls: "hot" },
    finished: { label: "fertig", cls: "ok" },
    failed: { label: "fehlgeschlagen", cls: "bad" },
    cancelled: { label: "abgebrochen", cls: "muted" },
    tracked: { label: "mitprotokolliert", cls: "muted" }
  };

  function ensureCss() {
    if (document.querySelector('link[data-kobra-css="filament"], link[href="/assets/filament.css"]')) return;
    var l = document.createElement("link");
    l.rel = "stylesheet";
    l.href = CSS_HREF;
    l.setAttribute("data-kobra-css", "filament");
    document.head.appendChild(l);
  }

  function esc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function safeColor(hex) {
    return /^#[0-9a-fA-F]{6}$/.test(String(hex || "")) ? hex : "#7d776d";
  }

  function strOrNull(v) {
    var s = v == null ? "" : String(v).trim();
    return s === "" ? null : s;
  }

  function sourceLabel(src) {
    if (src === "manual") return "manuell";
    if (src === "calculated") return "berechnet";
    return "unbekannt";
  }

  function nozzleTypeLabel(t) {
    for (var i = 0; i < NOZZLE_TYPES.length; i++) {
      if (NOZZLE_TYPES[i].value === t) return NOZZLE_TYPES[i].label;
    }
    return t ? String(t) : "Unbekannt";
  }

  function parseOptNumber(raw) {
    var s = String(raw == null ? "" : raw).trim().replace(",", ".");
    if (s === "") return { ok: true, value: null };
    if (!/^-?\d+(\.\d+)?$/.test(s)) return { ok: false, value: null };
    var n = Number(s);
    if (!isFinite(n)) return { ok: false, value: null };
    return { ok: true, value: n };
  }

  function gramsText(v, fmt) {
    if (v == null) return "unbekannt";
    return fmt.num(v, 1) + " g";
  }

  function eurText(v, fmt) {
    if (v == null) return "unbekannt";
    return fmt.num(v, 2) + " €";
  }

  function spoolShort(sp) {
    var parts = [sp.code || ("#" + sp.id), sp.material || "Material unbekannt"];
    if (sp.color_name) parts.push(sp.color_name);
    return parts.join(" · ");
  }

  var view = {
    id: "filament",
    title: "Filamentlager",
    group: "Material & Dateien",
    stage: 2,

    mount: function (el, ctx) {
      var self = this;
      ensureCss();
      this._el = el;
      this._ctx = ctx;
      this._overview = null;
      this._usage = [];
      this._jobs = [];
      this._loading = false;
      this._queuedLoad = false;
      this._busy = false;
      this._lastLoad = 0;
      this._filters = { q: "", activeOnly: false, lowOnly: false };
      this._modalEl = null;
      this._modalKey = null;
      this._lastFocus = null;
      this._pendingSpool = this._readSpoolParam();

      this._onClick = function (ev) { self._handleClick(ev); };
      this._onInput = function (ev) { self._handleInput(ev); };
      this._onChange = function (ev) { self._handleChange(ev); };
      this._onState = function () { self._scheduleRefresh(); };

      el.addEventListener("click", this._onClick);
      el.addEventListener("input", this._onInput);
      el.addEventListener("change", this._onChange);
      ctx.onState(this._onState);
      this._buildSkeleton();
      this._load(true);
    },

    unmount: function () {
      this._closeModal();
      if (this._timer) { clearTimeout(this._timer); this._timer = null; }
      if (this._el) {
        this._el.removeEventListener("click", this._onClick);
        this._el.removeEventListener("input", this._onInput);
        this._el.removeEventListener("change", this._onChange);
      }
      if (this._ctx) this._ctx.offState(this._onState);
      this._el = null;
      this._ctx = null;
      this._modalEl = null;
      this._overview = null;
    },

    _readSpoolParam: function () {
      var h = location.hash || "";
      var idx = h.indexOf("?");
      if (idx === -1) return null;
      var query = h.slice(idx + 1);
      var m = /(?:^|&)spool=([^&]+)/.exec(query);
      if (!m) return null;
      try { return decodeURIComponent(m[1].replace(/\+/g, " ")); } catch (e) { return m[1]; }
    },

    /* ------------------------------------------------------------ Skeleton */
    _buildSkeleton: function () {
      var el = this._el;
      el.innerHTML =
        '<div class="page-head"><div><h1>Filamentlager</h1>' +
          '<p>Spulen mit eindeutigen IDs, QR-Codes, ACE-Zuordnung, Restmengen, Kosten und Düsenverschleiß.</p></div>' +
          '<div class="stamp">Kobra S1 Control Center · Welle 4</div></div>' +
        '<div id="fl-alert"></div>' +
        '<div class="fl-stats" id="fl-stats"></div>' +
        '<div class="grid">' +
          '<article class="card c12">' +
            '<div class="card-head"><h2>ACE-Slots</h2>' +
              '<button class="btn small" type="button" data-fl="goto-ace">Slots im ACE verwalten</button></div>' +
            '<div class="fl-slots" id="fl-slots"></div>' +
            '<p class="hint" style="margin:10px 0 0">Restmengen laut ACE sind berechnet – der ACE Pro Gen 1 wiegt nicht. ' +
              'Zuordnungen gelten für die Verbrauchsbuchung.</p>' +
          '</article>' +
          '<article class="card c7">' +
            '<div class="card-head"><h2>Spulenlager</h2>' +
              '<button class="btn primary small" type="button" data-fl="new-spool">Neue Spule</button></div>' +
            '<div class="fl-toolbar">' +
              '<input class="fl-search" id="fl-q" type="search" placeholder="Suchen: Code, Material, Farbe, Hersteller, Lagerort" autocomplete="off" aria-label="Spulen durchsuchen">' +
              '<label class="fl-check"><input type="checkbox" id="fl-active-only"> nur aktive</label>' +
              '<label class="fl-check"><input type="checkbox" id="fl-low-only"> nur niedrige</label>' +
              '<span class="hint fl-count" id="fl-count"></span>' +
            '</div>' +
            '<div id="fl-spools"></div>' +
          '</article>' +
          '<div class="c5 stack">' +
            '<article class="card" id="fl-nozzle-card">' +
              '<div class="card-head"><h2>Düsenverschleiß</h2><span class="hint" id="fl-nozzle-type">—</span></div>' +
              '<div id="fl-nozzle"></div>' +
            '</article>' +
          '</div>' +
          '<article class="card c6">' +
            '<div class="card-head"><h2>Letzte Verbrauchsbuchungen</h2><span class="hint">neueste zuerst</span></div>' +
            '<div id="fl-usage"></div>' +
          '</article>' +
          '<article class="card c6">' +
            '<div class="card-head"><h2>Letzte Drucke</h2><span class="hint">mitprotokolliert</span></div>' +
            '<div id="fl-jobs"></div>' +
          '</article>' +
        '</div>' +
        '<datalist id="fl-materials">' +
          MATERIAL_SUGGESTIONS.map(function (m) { return '<option value="' + esc(m) + '"></option>'; }).join("") +
        '</datalist>';
    },

    /* --------------------------------------------------------------- Laden */
    _scheduleRefresh: function () {
      var self = this;
      if (!this._el || this._loading || this._busy || this._modalEl) return;
      if (Date.now() - this._lastLoad < 5000) return;
      if (this._timer) return;
      this._timer = setTimeout(function () {
        self._timer = null;
        if (!self._el || self._busy || self._modalEl) return;
        self._load(true);
      }, 1200);
    },

    _load: async function (silent) {
      var self = this;
      if (!this._el || !this._ctx) return;
      if (this._loading) { this._queuedLoad = true; return; }
      this._loading = true;
      try {
        var api = this._ctx.api;
        var res = await Promise.all([
          api.get("/api/filament/overview"),
          api.get("/api/filament/usage?limit=20"),
          api.get("/api/filament/jobs?limit=10")
        ]);
        if (!this._el) return;
        this._overview = res[0] || null;
        this._usage = (res[1] && Array.isArray(res[1].usage)) ? res[1].usage : [];
        this._jobs = (res[2] && Array.isArray(res[2].jobs)) ? res[2].jobs : [];
        this._lastLoad = Date.now();
        this._renderAll();
        this._handleDeepLink();
      } catch (err) {
        if (!this._el) return;
        var msg = (err && err.message) ? err.message : "Filamentdaten konnten nicht geladen werden.";
        if (!this._overview) {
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

    _reload: function () {
      return this._load(false);
    },

    _renderError: function (msg) {
      var el = this._el;
      if (!el) return;
      var alert = el.querySelector("#fl-alert");
      if (alert) {
        alert.innerHTML =
          '<div class="alert warn" role="alert"><b>Filamentdaten nicht verfügbar.</b> ' + esc(msg) +
          ' <button class="btn small" type="button" data-fl="retry">Erneut versuchen</button></div>';
      }
      ["fl-stats", "fl-slots", "fl-spools", "fl-usage", "fl-jobs", "fl-nozzle"].forEach(function (id) {
        var box = el.querySelector("#" + id);
        if (box) box.innerHTML = "";
      });
    },

    _handleDeepLink: function () {
      if (!this._pendingSpool || !this._overview || !this._el) return;
      var code = this._pendingSpool;
      this._pendingSpool = null;
      var spools = Array.isArray(this._overview.spools) ? this._overview.spools : [];
      var found = null;
      spools.forEach(function (s) {
        if (!found && String(s.code || "").toUpperCase() === String(code).toUpperCase()) found = s;
      });
      try {
        history.replaceState(null, "", location.pathname + location.search + "#/filament");
      } catch (e) { /* egal */ }
      if (!found) {
        if (this._ctx) this._ctx.toast("Spule " + code + " nicht gefunden.");
        return;
      }
      this._filters.q = found.code;
      var q = this._el.querySelector("#fl-q");
      if (q) q.value = found.code;
      this._renderSpools();
      this._openDetails(found);
    },

    /* ------------------------------------------------------------- Rendern */
    _renderAll: function () {
      if (!this._el || !this._overview) return;
      this._renderAlert();
      this._renderStats();
      this._renderSlots();
      this._renderNozzle();
      this._renderSpools();
      this._renderUsage();
      this._renderJobs();
    },

    _renderAlert: function () {
      var box = this._el.querySelector("#fl-alert");
      if (!box) return;
      var ov = this._overview;
      var demo = !!(ov && ov.demo) || !!(this._ctx.state.printer && this._ctx.state.printer.source === "demo");
      if (demo) {
        box.innerHTML = '<div class="alert warn" role="status"><b>Demo-Modus.</b> ' +
          'Spulenlager, Restmengen und Düsenzähler werden lokal gespeichert; Druckdaten sind simuliert. ' +
          'Es wird kein Gerät verändert.</div>';
      } else {
        box.innerHTML = "";
      }
    },

    _renderStats: function () {
      var box = this._el.querySelector("#fl-stats");
      if (!box) return;
      var ov = this._overview || {};
      var sum = ov.summary || {};
      var fmt = this._ctx.fmt;
      var total = sum.total_remaining_g;
      box.innerHTML =
        '<div class="fl-stat"><span>Spulen gesamt</span><b>' + esc(sum.spool_count != null ? fmt.int(sum.spool_count) : "—") + '</b><small>im Spulenlager</small></div>' +
        '<div class="fl-stat"><span>Aktive Spulen</span><b>' + esc(sum.active_count != null ? fmt.int(sum.active_count) : "—") + '</b><small>Status aktiv</small></div>' +
        '<div class="fl-stat"><span>Niedrige Restmengen</span><b>' + esc(sum.low_count != null ? fmt.int(sum.low_count) : "—") + '</b><small>≤ 15 % oder ≤ 30 g</small></div>' +
        '<div class="fl-stat"><span>Restmenge gesamt</span><b>' + esc(total == null ? "unbekannt" : fmt.num(total, 1) + " g") + '</b><small>nur bekannte Restmengen</small></div>';
    },

    _renderSlots: function () {
      var box = this._el.querySelector("#fl-slots");
      if (!box) return;
      var ov = this._overview || {};
      var slots = Array.isArray(ov.slots) ? ov.slots : [];
      var fmt = this._ctx.fmt;
      if (!slots.length) {
        box.innerHTML = '<p class="na-text">Kein ACE erkannt oder keine Slots gemeldet. ' +
          'Sobald der ACE Slots liefert, erscheinen sie hier mit ihrer Spulenzuordnung.</p>';
        return;
      }
      var html = slots.map(function (sl) {
        var idx = sl.index != null ? sl.index : "?";
        var present = sl.present === true;
        var sp = sl.spool || null;
        var liveName = present
          ? ((sl.material || "Material unbekannt") + (sl.color_name ? " · " + sl.color_name : (sl.color_hex ? " · " + sl.color_hex : "")))
          : "Slot leer gemeldet";
        var liveRest = present
          ? ("ACE-Restmenge: " + (sl.remaining_g == null ? "unbekannt" : fmt.num(sl.remaining_g, 1) + " g (berechnet)"))
          : "Kein Filament im Slot";
        var assigned;
        if (sp) {
          assigned = 'Zugewiesen: <b>' + esc(sp.code || ("#" + sp.id)) + '</b> · ' + esc(sp.material || "Material unbekannt") +
            (sp.color_name ? " " + esc(sp.color_name) : "") + ' · Rest ' + esc(gramsText(sp.remaining_g, fmt)) +
            " (" + esc(sourceLabel(sp.remaining_source)) + ")";
          if (sp.low) assigned += ' <span class="status-pill warn" style="margin-left:4px">niedrig</span>';
        } else {
          assigned = 'Kein Spool zugeordnet.';
        }
        var mismatch = sl.mismatch
          ? '<p class="fl-mismatch" role="note">' + esc(sl.mismatch_note || "Zuordnung weicht von der Slot-Meldung ab.") + '</p>'
          : "";
        return (
          '<div class="fl-slot' + (sl.loaded === true ? " loaded" : "") + (sl.mismatch ? " warn" : "") + '">' +
            '<div class="fl-slot-head"><span class="fl-slot-no">SLOT ' + esc(idx) + '</span>' +
              '<span class="fl-tags">' +
                (sl.loaded === true ? '<span class="status-pill hot">geladen</span>' : "") +
                (sl.mismatch ? '<span class="status-pill warn">Abweichung</span>' : "") +
              '</span></div>' +
            '<div class="fl-slot-live">' +
              '<span class="fl-swatch" style="background:' + safeColor(sl.color_hex || (sp && sp.color_hex)) + '"></span>' +
              '<div><b>' + esc(liveName) + '</b><span>' + esc(liveRest) + '</span></div>' +
            '</div>' +
            '<div class="fl-slot-sub">' + assigned + '</div>' +
            mismatch +
          '</div>'
        );
      }).join("");
      box.innerHTML = html;
    },

    _renderNozzle: function () {
      var box = this._el.querySelector("#fl-nozzle");
      var typeEl = this._el.querySelector("#fl-nozzle-type");
      if (!box) return;
      var fmt = this._ctx.fmt;
      var n = this._overview ? this._overview.nozzle : null;
      if (!n) {
        if (typeEl) typeEl.textContent = "—";
        box.innerHTML = '<p class="na-text">Keine Düsendaten verfügbar.</p>';
        return;
      }
      if (typeEl) typeEl.textContent = nozzleTypeLabel(n.nozzle_type) + " · Ø " + fmt.num(n.diameter_mm, 2) + " mm";
      var limit = n.soft_limit_g != null && n.soft_limit_g > 0 ? n.soft_limit_g : 1000;
      var abr = n.abrasive_g != null ? Number(n.abrasive_g) : 0;
      var pct = Math.max(0, Math.min(100, abr / limit * 100));
      var reached = n.soft_limit_reached === true || abr >= limit;
      var barCls = reached ? " bad" : (pct >= 75 ? " warn" : "");
      var html =
        '<div class="kv"><span>Düse</span><b>' + esc(nozzleTypeLabel(n.nozzle_type)) + ' · Ø ' + esc(fmt.num(n.diameter_mm, 2)) + ' mm</b></div>' +
        '<div class="kv"><span>Gesamt verbraucht</span><b>' + esc(gramsText(n.total_g, fmt)) + '</b></div>' +
        '<div class="kv"><span>Davon abrasiv</span><b>' + esc(gramsText(n.abrasive_g, fmt)) + '</b></div>' +
        '<div class="fl-bar' + barCls + '" role="img" aria-label="Abrasiver Verbrauch ' + esc(fmt.num(pct, 0)) + ' Prozent des Richtwerts"><i style="width:' + pct.toFixed(1) + '%"></i></div>' +
        '<div class="hint">' + esc(fmt.num(abr, 1)) + ' g von ' + esc(fmt.num(limit, 0)) + ' g weichem Richtwert (' + esc(fmt.num(pct, 0)) + ' %)</div>' +
        (reached ? '<p class="fl-inline-warn"><b>Weicher Richtwert erreicht – Düse prüfen.</b> Kein Hersteller-Grenzwert; verschleißarme Materialien schonen die Düse deutlich länger.</p>' : "") +
        '<div class="kv"><span>Eingebaut seit</span><b>' + esc(n.installed_at ? fmt.dateTime(n.installed_at) : "unbekannt") + '</b></div>' +
        '<div class="kv"><span>Letzter Wechsel</span><b>' + esc(n.last_changed_at ? fmt.dateTime(n.last_changed_at) : "unbekannt") + '</b></div>' +
        '<p class="hint" style="margin:8px 0 10px">' + esc(n.counters_note || "Zähler dieser App seit Einrichtung – keine Gerätewerte.") + '</p>' +
        '<div class="btn-row">' +
          '<button class="btn small" type="button" data-fl="nozzle-change">Düse wechseln</button>' +
          '<button class="btn small" type="button" data-fl="nozzle-reset">Zähler zurücksetzen</button>' +
        '</div>';
      var resets = Array.isArray(n.resets) ? n.resets : [];
      if (resets.length) {
        html += '<div class="fl-resets"><div class="fl-section-title" style="border-top:0;padding-top:0">Letzte Wechsel / Rücksetzungen</div>';
        resets.slice(0, 4).forEach(function (r) {
          html += '<div class="kv"><span>' + esc(fmt.dateTime(r.reset_at)) + (r.note ? " · " + esc(r.note) : "") + '</span><b>' +
            esc(gramsText(r.old_total_g, fmt)) + ' · abrasiv ' + esc(gramsText(r.old_abrasive_g, fmt)) + '</b></div>';
        });
        html += '</div>';
      }
      box.innerHTML = html;
    },

    _renderSpools: function () {
      var box = this._el.querySelector("#fl-spools");
      var countEl = this._el.querySelector("#fl-count");
      if (!box) return;
      var fmt = this._ctx.fmt;
      var all = (this._overview && Array.isArray(this._overview.spools)) ? this._overview.spools : [];
      var f = this._filters;
      var q = String(f.q || "").trim().toLowerCase();
      var list = all.filter(function (s) {
        if (f.activeOnly && s.status !== "active") return false;
        if (f.lowOnly && s.low !== true) return false;
        if (!q) return true;
        var hay = [s.code, s.material, s.color_name, s.manufacturer, s.storage_location, s.shelf, s.vendor, s.lot, s.notes]
          .map(function (x) { return x == null ? "" : String(x).toLowerCase(); }).join(" ");
        return hay.indexOf(q) !== -1;
      });
      if (countEl) countEl.textContent = list.length + " von " + all.length + " Spulen";
      if (!all.length) {
        box.innerHTML = '<p class="fl-empty">Noch keine Spulen angelegt. Lege die erste Spule an, um Restmengen, Kosten und Düseneinsatz zu erfassen.</p>' +
          '<div class="btn-row"><button class="btn primary small" type="button" data-fl="new-spool">Erste Spule anlegen</button></div>';
        return;
      }
      if (!list.length) {
        box.innerHTML = '<p class="fl-empty">Keine Spule passt zum Filter.</p>';
        return;
      }
      var rows = list.map(function (s) {
        var id = esc(s.id);
        var rem = gramsText(s.remaining_g, fmt);
        var pct = s.remaining_pct == null ? "" : " (" + fmt.num(s.remaining_pct, 0) + " %)";
        var price = s.price_per_kg_effective == null ? "Preis unbekannt" : fmt.num(s.price_per_kg_effective, 2) + " €/kg";
        var usedCost = s.used_cost_eur == null ? "" : " · bisher " + fmt.num(s.used_cost_eur, 2) + " €";
        var loc = [s.storage_location, s.shelf].filter(function (x) { return x; }).join(" · ");
        return (
          '<tr>' +
            '<td><div class="fl-cell-main"><span class="fl-swatch sm" style="background:' + safeColor(s.color_hex) + '"></span>' +
              '<div><b>' + esc(s.code || ("#" + s.id)) + '</b>' +
              '<span class="fl-cell-sub">' + esc([s.color_name, s.manufacturer].filter(function (x) { return x; }).join(" · ") || "Keine Angaben") + '</span></div></div></td>' +
            '<td>' + esc(s.material || "Unbekannt") + (s.color_style ? '<span class="fl-cell-sub">' + esc(s.color_style) + (s.multi_color ? " · mehrfarbig" : "") + '</span>' : (s.multi_color ? '<span class="fl-cell-sub">mehrfarbig</span>' : "")) + '</td>' +
            '<td><b>' + esc(rem) + '</b>' + (pct ? '<span class="fl-cell-sub">' + esc(pct.trim()) + '</span>' : "") +
              '<span class="fl-cell-sub">Quelle: ' + esc(sourceLabel(s.remaining_source)) + (s.low ? ' · <span style="color:var(--warn)">niedrig</span>' : "") + '</span>' +
              '<span class="fl-cell-sub">' + esc(price) + esc(usedCost) + '</span></td>' +
            '<td><span class="status-pill ' + (s.status === "active" ? "ok" : "muted") + '">' + (s.status === "active" ? "Aktiv" : "Leer") + '</span></td>' +
            '<td>' + esc(loc || "—") + '</td>' +
            '<td><div class="fl-actions">' +
              '<button class="btn small" type="button" data-fl="details" data-id="' + id + '">Details</button>' +
              '<button class="btn small" type="button" data-fl="edit" data-id="' + id + '">Bearbeiten</button>' +
              '<button class="btn small" type="button" data-fl="remaining" data-id="' + id + '">Rest</button>' +
              '<button class="btn small" type="button" data-fl="dry" data-id="' + id + '">Trocknen</button>' +
              '<button class="btn small" type="button" data-fl="usage" data-id="' + id + '">Verbrauch</button>' +
              '<button class="btn small" type="button" data-fl="qr" data-id="' + id + '">QR</button>' +
              '<button class="btn danger small" type="button" data-fl="delete" data-id="' + id + '">Löschen</button>' +
            '</div></td>' +
          '</tr>'
        );
      }).join("");
      box.innerHTML =
        '<div class="fl-table-wrap"><table class="fl-table">' +
          '<thead><tr><th>Spule</th><th>Material</th><th>Restmenge</th><th>Status</th><th>Lagerort</th><th>Aktionen</th></tr></thead>' +
          '<tbody>' + rows + '</tbody>' +
        '</table></div>';
    },

    _renderUsage: function () {
      var box = this._el.querySelector("#fl-usage");
      if (!box) return;
      var fmt = this._ctx.fmt;
      var list = this._usage || [];
      if (!list.length) {
        box.innerHTML = '<p class="fl-empty">Noch keine Verbrauchsbuchungen. Buchungen entstehen beim Druckende oder per manuellem Verbrauch.</p>';
        return;
      }
      var html = list.map(function (u) {
        var tail = [];
        if (u.slot_index != null) tail.push("Slot " + u.slot_index);
        if (u.cost_eur != null) tail.push(fmt.num(u.cost_eur, 2) + " €");
        else tail.push("Kosten unbekannt");
        tail.push(USAGE_SOURCE[u.source] || u.source || "Unbekannt");
        return (
          '<div class="fl-row"><div class="fl-row-head">' +
            '<b>' + esc(gramsText(u.grams, fmt)) + ' · ' + esc(u.spool_code || "Spule gelöscht") + '</b>' +
            '<span>' + esc(fmt.dateTime(u.created_at)) + '</span></div>' +
            '<div class="fl-row-sub">' + esc(tail.join(" · ")) +
              (u.spool_name ? " · " + esc(u.spool_name) : "") +
              (u.note ? " · " + esc(u.note) : "") + '</div></div>'
        );
      }).join("");
      box.innerHTML = '<div class="fl-list">' + html + '</div>';
    },

    _renderJobs: function () {
      var box = this._el.querySelector("#fl-jobs");
      if (!box) return;
      var fmt = this._ctx.fmt;
      var list = this._jobs || [];
      if (!list.length) {
        box.innerHTML = '<p class="fl-empty">Noch keine Drucke mitprotokolliert. Der Verbrauch wird während eines Drucks beobachtet und danach gebucht.</p>';
        return;
      }
      var html = list.map(function (j) {
        var st = JOB_STATUS[j.status] || { label: j.status || "unbekannt", cls: "muted" };
        var att = Array.isArray(j.attributed) ? j.attributed : [];
        var parts = att.map(function (a) {
          var t = "Slot " + (a.slot_index != null ? a.slot_index : "?") + ": " + gramsText(a.grams, fmt);
          if (a.booked) {
            t += " → " + (a.spool_code || "Spule") + " gebucht";
          } else {
            t += " → nicht gebucht" + (a.reason ? " (" + a.reason + ")" : "");
          }
          return esc(t);
        });
        var sub = parts.length ? parts.join("<br>") : esc(j.note || (j.status === "running" ? "Läuft – Verbrauch wird beobachtet, Buchung nach Druckende." : "Keine Slot-Zuordnung beobachtet – nicht gebucht."));
        var extra = "";
        if (j.supplies_usage_mm != null) extra += "Gesamt: " + esc(fmt.num(j.supplies_usage_mm, 1)) + " mm";
        if (j.status !== "running" && (j.charged === 0 || j.charged === false)) {
          extra += (extra ? " · " : "") + '<span style="color:var(--warn)">nicht gebucht</span>';
        }
        return (
          '<div class="fl-row"><div class="fl-row-head">' +
            '<b>' + esc(j.filename || "Unbekannte Datei") + ' <span class="status-pill ' + st.cls + '" style="margin-left:4px">' + esc(st.label) + '</span></b>' +
            '<span>' + esc(fmt.dateTime(j.ended_at || j.started_at)) + '</span></div>' +
            '<div class="fl-row-sub">' + sub + (extra ? '<br>' + extra : "") + '</div></div>'
        );
      }).join("");
      box.innerHTML = '<div class="fl-list">' + html + '</div>';
    },

    /* ------------------------------------------------------------- Eingaben */
    _handleInput: function (ev) {
      var t = ev.target;
      if (!t || !t.id) return;
      if (t.id === "fl-q") {
        this._filters.q = t.value || "";
        this._renderSpools();
      }
    },

    _handleChange: function (ev) {
      var t = ev.target;
      if (!t || !t.id) return;
      if (t.id === "fl-active-only") {
        this._filters.activeOnly = !!t.checked;
        this._renderSpools();
      } else if (t.id === "fl-low-only") {
        this._filters.lowOnly = !!t.checked;
        this._renderSpools();
      }
    },

    _findSpool: function (id) {
      var all = (this._overview && Array.isArray(this._overview.spools)) ? this._overview.spools : [];
      var numId = Number(id);
      for (var i = 0; i < all.length; i++) {
        if (Number(all[i].id) === numId) return all[i];
      }
      return null;
    },

    _handleClick: async function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest("[data-fl]") : null;
      if (!btn || btn.disabled || !this._el) return;
      if (this._busy) return;
      var act = btn.getAttribute("data-fl");
      var id = btn.getAttribute("data-id");
      var spool = id != null ? this._findSpool(id) : null;

      if (act === "retry") {
        this._overview = null;
        this._load(false);
        return;
      }
      if (act === "goto-ace") {
        this._ctx.navigate("ace");
        return;
      }
      if (act === "new-spool") {
        this._openSpoolForm(null);
        return;
      }
      if (act === "nozzle-change") {
        this._openNozzleChange();
        return;
      }
      if (act === "nozzle-reset") {
        this._openNozzleReset();
        return;
      }
      if (id != null && !spool) {
        this._ctx.toast("Spule nicht gefunden.");
        this._reload();
        return;
      }
      if (act === "details") { this._openDetails(spool); return; }
      if (act === "edit") { this._openSpoolForm(spool); return; }
      if (act === "remaining") { this._openRemaining(spool); return; }
      if (act === "dry") { this._openDry(spool); return; }
      if (act === "usage") { this._openUsage(spool); return; }
      if (act === "qr") { this._openQr(spool); return; }
      if (act === "delete") { this._openDelete(spool); return; }
    },

    /* -------------------------------------------------------------- Dialoge */
    _modal: function (opts) {
      var self = this;
      this._closeModal();
      var m = document.createElement("div");
      m.className = "fl-modal";
      m.innerHTML =
        '<div class="fl-modal-back" data-fl-cancel></div>' +
        '<div class="fl-modal-box' + (opts.wide ? " wide" : "") + '" role="dialog" aria-modal="true" aria-labelledby="fl-modal-title">' +
          '<div class="fl-modal-head"><h3 id="fl-modal-title">' + esc(opts.title || "Spule") + '</h3>' +
            '<button class="btn ghost small" type="button" data-fl-cancel aria-label="Schließen">✕</button></div>' +
          '<div class="fl-modal-body">' + (opts.bodyHtml || "") + '</div>' +
          '<div class="fl-modal-actions"></div>' +
        '</div>';
      var box = m.querySelector(".fl-modal-box");
      var actions = m.querySelector(".fl-modal-actions");
      var okBtn = null;

      function close() {
        if (self._modalEl === m) self._closeModal();
        else if (m.parentNode) m.parentNode.removeChild(m);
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
        okBtn.id = "fl-modal-ok";
        okBtn.textContent = opts.okLabel;
        okBtn.addEventListener("click", async function () {
          if (!opts.onOk || okBtn.disabled) return;
          okBtn.disabled = true;
          try {
            var res = await opts.onOk(box, close);
            if (res !== false) close();
          } catch (err) {
            self._modalError(box, (err && err.message) ? err.message : "Aktion fehlgeschlagen.");
          } finally {
            okBtn.disabled = false;
          }
        });
        actions.appendChild(okBtn);
      }

      m.addEventListener("click", function (ev) {
        var t = ev.target && ev.target.closest ? ev.target.closest("[data-fl-cancel]") : null;
        if (t) close();
      });
      this._modalKey = function (ev) {
        if (ev.key === "Escape") {
          ev.preventDefault();
          close();
        }
      };
      document.addEventListener("keydown", this._modalKey);
      document.body.appendChild(m);
      this._modalEl = m;
      if (opts.onOpen) {
        try { opts.onOpen(box, close); } catch (e) { /* egal */ }
      }
      try {
        var focusEl = box.querySelector("input:not([type=hidden]), select, textarea, #fl-modal-ok");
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
    },

    _modalError: function (box, msg) {
      var el = box ? box.querySelector("#fl-form-err") : null;
      if (el) {
        el.textContent = msg || "";
        el.hidden = !msg;
        if (msg && el.scrollIntoView) {
          try { el.scrollIntoView({ block: "nearest" }); } catch (e) { /* egal */ }
        }
      } else if (this._ctx) {
        this._ctx.toast(msg || "Aktion fehlgeschlagen.");
      }
    },

    /* ---------------------------------------------------------- Spulenformular */
    _field: function (id, label, ctrl, full) {
      return '<label class="fl-field' + (full ? " full" : "") + '" for="' + id + '"><span>' + label + '</span>' + ctrl + '</label>';
    },

    _openSpoolForm: function (spool) {
      var self = this;
      var editing = !!spool;
      var s = spool || {};
      var hex = s.color_hex ? safeColor(s.color_hex) : "";
      var pickHex = hex || "#7d776d";
      var status = s.status || "active";
      var styleOptions = COLOR_STYLES.map(function (o) {
        return '<option value="' + o.value + '"' + ((s.color_style || "") === o.value ? " selected" : "") + '>' + esc(o.label) + '</option>';
      }).join("");
      var body =
        '<form id="fl-form" novalidate class="fl-form-grid" autocomplete="off">' +
          this._field("fl-f-material", "Material *", '<input type="text" id="fl-f-material" list="fl-materials" value="' + esc(s.material || "") + '" placeholder="z. B. PLA" required>') +
          this._field("fl-f-manufacturer", "Hersteller", '<input type="text" id="fl-f-manufacturer" value="' + esc(s.manufacturer || "") + '" placeholder="z. B. Anycubic">') +
          this._field("fl-f-color-name", "Farbname", '<input type="text" id="fl-f-color-name" value="' + esc(s.color_name || "") + '" placeholder="z. B. Orange">') +
          this._field("fl-f-color", "Farbe (Hex)", '<div class="fl-color-row"><input type="color" id="fl-f-color-pick" value="' + esc(pickHex) + '" aria-label="Farbe wählen"><input type="text" id="fl-f-color" value="' + esc(hex) + '" placeholder="#ff7a2f" maxlength="7"></div>') +
          this._field("fl-f-style", "Farbeffekt", '<select id="fl-f-style">' + styleOptions + '</select>') +
          this._field("fl-f-net", "Netto-Gewicht (g)", '<input type="number" id="fl-f-net" min="0" step="any" inputmode="decimal" value="' + esc(s.net_weight_g == null ? "" : s.net_weight_g) + '" placeholder="z. B. 1000">') +
          this._field("fl-f-remaining", "Restmenge (g)", '<input type="number" id="fl-f-remaining" min="0" step="any" inputmode="decimal" value="' + esc(s.remaining_g == null ? "" : s.remaining_g) + '" placeholder="leer = unbekannt">') +
          this._field("fl-f-price-kg", "Preis pro kg (€)", '<input type="number" id="fl-f-price-kg" min="0" step="0.01" inputmode="decimal" value="' + esc(s.price_per_kg_eur == null ? "" : s.price_per_kg_eur) + '" placeholder="optional">') +
          this._field("fl-f-purchase", "Kaufpreis (€)", '<input type="number" id="fl-f-purchase" min="0" step="0.01" inputmode="decimal" value="' + esc(s.purchase_price_eur == null ? "" : s.purchase_price_eur) + '" placeholder="optional">') +
          this._field("fl-f-date", "Kaufdatum", '<input type="date" id="fl-f-date" value="' + esc(s.purchase_date || "") + '">') +
          this._field("fl-f-vendor", "Händler", '<input type="text" id="fl-f-vendor" value="' + esc(s.vendor || "") + '" placeholder="optional">') +
          this._field("fl-f-location", "Lagerort", '<input type="text" id="fl-f-location" value="' + esc(s.storage_location || "") + '" placeholder="z. B. Regal A">') +
          this._field("fl-f-shelf", "Fach", '<input type="text" id="fl-f-shelf" value="' + esc(s.shelf || "") + '" placeholder="optional">') +
          this._field("fl-f-lot", "Charge / Los", '<input type="text" id="fl-f-lot" value="' + esc(s.lot || "") + '" placeholder="optional">') +
          this._field("fl-f-status", "Status", '<select id="fl-f-status"><option value="active"' + (status === "active" ? " selected" : "") + '>Aktiv</option><option value="empty"' + (status === "empty" ? " selected" : "") + '>Leer</option></select>') +
          '<div class="fl-field full"><label class="fl-check" for="fl-f-multi"><input type="checkbox" id="fl-f-multi"' + (s.multi_color ? " checked" : "") + '> Mehrfarbige Spule</label></div>' +
          this._field("fl-f-notes", "Notizen", '<textarea id="fl-f-notes" placeholder="optional">' + esc(s.notes || "") + '</textarea>', true) +
        '</form>' +
        '<p class="fl-form-error" id="fl-form-err" role="alert" hidden></p>' +
        '<p class="fl-inline-hint">Restmenge leer lassen bedeutet „unbekannt“ (kein 0-Ersatz). Preisangaben sind optional; ohne Preis bleiben Kosten unbekannt.</p>';

      this._modal({
        title: editing ? ("Spule " + (s.code || "") + " bearbeiten") : "Neue Spule",
        bodyHtml: body,
        okLabel: editing ? "Speichern" : "Spule anlegen",
        cancelLabel: "Abbrechen",
        onOpen: function (box) {
          var pick = box.querySelector("#fl-f-color-pick");
          var txt = box.querySelector("#fl-f-color");
          if (pick && txt) {
            pick.addEventListener("input", function () { txt.value = pick.value; });
            txt.addEventListener("input", function () {
              if (/^#[0-9a-fA-F]{6}$/.test(txt.value.trim())) pick.value = txt.value.trim();
            });
          }
          var form = box.querySelector("#fl-form");
          if (form) {
            form.addEventListener("submit", function (ev) {
              ev.preventDefault();
              var ok = box.querySelector("#fl-modal-ok");
              if (ok && !ok.disabled) ok.click();
            });
          }
        },
        onOk: async function (box) {
          var built = self._buildSpoolPayload(box, editing, s);
          if (built.error) {
            self._modalError(box, built.error);
            var f = built.field ? box.querySelector("#" + built.field) : null;
            if (f && f.focus) f.focus();
            return false;
          }
          var api = self._ctx.api;
          self._busy = true;
          try {
            if (editing) await api.put("/api/filament/spools/" + encodeURIComponent(s.id), built.payload);
            else await api.post("/api/filament/spools", built.payload);
            if (self._ctx) self._ctx.toast(editing ? "Spule gespeichert." : "Spule angelegt.");
            self._closeModal();
            await self._reload();
            return true;
          } catch (err) {
            self._modalError(box, (err && err.message) ? err.message : "Spule konnte nicht gespeichert werden.");
            return false;
          } finally {
            self._busy = false;
          }
        }
      });
    },

    _buildSpoolPayload: function (box, editing, original) {
      function val(id) {
        var el = box.querySelector("#" + id);
        return el ? String(el.value == null ? "" : el.value).trim() : "";
      }
      var material = val("fl-f-material");
      if (!material) return { error: "Material fehlt.", field: "fl-f-material" };
      var hex = val("fl-f-color");
      if (hex !== "" && !/^#[0-9a-fA-F]{6}$/.test(hex)) {
        return { error: "Farbe muss ein Hex-Wert wie #ff7a2f sein.", field: "fl-f-color" };
      }
      var net = parseOptNumber(val("fl-f-net"));
      if (!net.ok) return { error: "Netto-Gewicht muss eine gültige Zahl sein.", field: "fl-f-net" };
      if (net.value != null && net.value <= 0) return { error: "Netto-Gewicht muss größer als 0 sein.", field: "fl-f-net" };
      var rem = parseOptNumber(val("fl-f-remaining"));
      if (!rem.ok) return { error: "Restmenge muss eine gültige Zahl sein.", field: "fl-f-remaining" };
      if (rem.value != null && rem.value < 0) return { error: "Restmenge darf nicht negativ sein.", field: "fl-f-remaining" };
      var pkg = parseOptNumber(val("fl-f-price-kg"));
      if (!pkg.ok) return { error: "Preis pro kg muss eine gültige Zahl sein.", field: "fl-f-price-kg" };
      if (pkg.value != null && pkg.value < 0) return { error: "Preis pro kg darf nicht negativ sein.", field: "fl-f-price-kg" };
      var buy = parseOptNumber(val("fl-f-purchase"));
      if (!buy.ok) return { error: "Kaufpreis muss eine gültige Zahl sein.", field: "fl-f-purchase" };
      if (buy.value != null && buy.value < 0) return { error: "Kaufpreis darf nicht negativ sein.", field: "fl-f-purchase" };
      var style = val("fl-f-style");
      var status = val("fl-f-status") === "empty" ? "empty" : "active";
      var multi = !!(box.querySelector("#fl-f-multi") && box.querySelector("#fl-f-multi").checked);
      var payload = {
        material: material,
        manufacturer: strOrNull(val("fl-f-manufacturer")),
        color_name: strOrNull(val("fl-f-color-name")),
        color_hex: hex === "" ? null : hex.toLowerCase(),
        multi_color: multi,
        color_style: style === "" ? null : style,
        net_weight_g: net.value,
        price_per_kg_eur: pkg.value,
        purchase_price_eur: buy.value,
        purchase_date: strOrNull(val("fl-f-date")),
        vendor: strOrNull(val("fl-f-vendor")),
        storage_location: strOrNull(val("fl-f-location")),
        shelf: strOrNull(val("fl-f-shelf")),
        lot: strOrNull(val("fl-f-lot")),
        notes: strOrNull(val("fl-f-notes")),
        status: status
      };
      if (!editing) {
        payload.remaining_g = rem.value;
      } else if (rem.value !== (original.remaining_g == null ? null : Number(original.remaining_g))) {
        payload.remaining_g = rem.value;
      }
      return { payload: payload };
    },

    /* -------------------------------------------------------------- Details */
    _openDetails: async function (spool) {
      var self = this;
      var detail;
      try {
        detail = await this._ctx.api.get("/api/filament/spools/" + encodeURIComponent(spool.id));
      } catch (err) {
        if (this._ctx) this._ctx.toast((err && err.message) ? err.message : "Details konnten nicht geladen werden.");
        return;
      }
      if (!this._el) return;
      var fmt = this._ctx.fmt;
      var s = detail || spool;
      var sug = s.suggested_drying;
      var usage = Array.isArray(s.usage) ? s.usage : [];
      var dryings = Array.isArray(s.dryings) ? s.dryings : [];
      var qrUrl = s.qr_url || ("/api/filament/spools/" + encodeURIComponent(s.id) + "/qr.svg");
      var qrAbs = location.origin + "/#/filament?spool=" + encodeURIComponent(s.code || "");
      var suggestedText = "";
      if (sug) {
        suggestedText = "Vorschlag: " + fmt.num(sug.temp_c, 0) + " °C, " + fmt.durationMin(sug.duration_min) +
          (sug.clamped ? " – auf " + fmt.num(sug.temp_c, 0) + " °C begrenzt (ACE Pro Gen 1)" : "");
      }
      var body =
        '<div class="fl-section-title">Spule</div>' +
        '<div class="fl-kv-grid">' +
          '<div class="kv"><span>Code</span><b>' + esc(s.code || ("#" + s.id)) + '</b></div>' +
          '<div class="kv"><span>Status</span><b>' + (s.status === "active" ? "Aktiv" : "Leer") + '</b></div>' +
          '<div class="kv"><span>Material</span><b>' + esc(s.material || "Unbekannt") + '</b></div>' +
          '<div class="kv"><span>Farbe</span><b>' + esc([s.color_name, s.color_hex].filter(function (x) { return x; }).join(" · ") || "Unbekannt") + '</b></div>' +
          '<div class="kv"><span>Hersteller</span><b>' + esc(s.manufacturer || "—") + '</b></div>' +
          '<div class="kv"><span>Mehrfarbig / Effekt</span><b>' + esc((s.multi_color ? "ja" : "nein") + (s.color_style ? " · " + s.color_style : "")) + '</b></div>' +
          '<div class="kv"><span>Restmenge</span><b>' + esc(gramsText(s.remaining_g, fmt)) + ' (' + esc(sourceLabel(s.remaining_source)) + ')</b></div>' +
          '<div class="kv"><span>Rest in Prozent</span><b>' + (s.remaining_pct == null ? "—" : esc(fmt.num(s.remaining_pct, 1)) + " %") + '</b></div>' +
          '<div class="kv"><span>Netto-Gewicht</span><b>' + esc(s.net_weight_g == null ? "—" : fmt.num(s.net_weight_g, 1) + " g") + '</b></div>' +
          '<div class="kv"><span>Tara-Gewicht</span><b>' + esc(s.tare_weight_g == null ? "—" : fmt.num(s.tare_weight_g, 1) + " g") + '</b></div>' +
          '<div class="kv"><span>Durchmesser</span><b>' + esc(fmt.num(s.diameter_mm, 2)) + ' mm</b></div>' +
          '<div class="kv"><span>Preis pro kg</span><b>' + esc(s.price_per_kg_effective == null ? "unbekannt" : fmt.num(s.price_per_kg_effective, 2) + " €/kg") + '</b></div>' +
          '<div class="kv"><span>Kaufpreis</span><b>' + esc(s.purchase_price_eur == null ? "—" : fmt.num(s.purchase_price_eur, 2) + " €") + '</b></div>' +
          '<div class="kv"><span>Kaufdatum</span><b>' + esc(s.purchase_date || "—") + '</b></div>' +
          '<div class="kv"><span>Händler</span><b>' + esc(s.vendor || "—") + '</b></div>' +
          '<div class="kv"><span>Lagerort</span><b>' + esc([s.storage_location, s.shelf].filter(function (x) { return x; }).join(" · ") || "—") + '</b></div>' +
          '<div class="kv"><span>Charge</span><b>' + esc(s.lot || "—") + '</b></div>' +
          '<div class="kv"><span>Verbraucht</span><b>' + esc(gramsText(s.used_g, fmt)) + '</b></div>' +
          '<div class="kv"><span>Kosten verbraucht</span><b>' + (s.used_cost_eur == null ? "unbekannt" : esc(fmt.num(s.used_cost_eur, 2)) + " €") + '</b></div>' +
          '<div class="kv"><span>Zuletzt getrocknet</span><b>' + esc(s.last_dried_at ? fmt.dateTime(s.last_dried_at) : "unbekannt") + '</b></div>' +
          '<div class="kv"><span>Angelegt</span><b>' + esc(fmt.dateTime(s.created_at)) + '</b></div>' +
          '<div class="kv"><span>Aktualisiert</span><b>' + esc(fmt.dateTime(s.updated_at)) + '</b></div>' +
        '</div>' +
        (s.notes ? '<div class="fl-section-title">Notizen</div><p class="na-text" style="margin:0">' + esc(s.notes) + '</p>' : "") +
        '<div class="fl-section-title">QR-Code</div>' +
        '<div class="fl-qr" style="align-items:flex-start;text-align:left">' +
          '<div class="fl-cell-main"><span class="fl-swatch lg" style="background:' + safeColor(s.color_hex) + '"></span>' +
            '<div><b>' + esc(s.code || "") + '</b><span class="fl-cell-sub">' + esc(spoolShort(s)) + '</span></div></div>' +
          '<img src="' + esc(qrUrl) + '" alt="QR-Code für ' + esc(s.code || "Spule") + '" loading="lazy">' +
          '<code>' + esc(qrAbs) + '</code>' +
          '<div class="btn-row"><a class="btn small" href="' + esc(qrUrl.replace(/\.svg(\?.*)?$/, ".png")) + '" target="_blank" rel="noopener">QR als PNG öffnen</a></div>' +
        '</div>' +
        '<div class="fl-section-title">Trocknung</div>' +
        '<p class="na-text" style="margin:0 0 8px">' + esc(suggestedText || "Kein Trocknungsvorschlag – Material unbekannt.") + '</p>' +
        (dryings.length
          ? '<div class="fl-list">' + dryings.map(function (d) {
              return '<div class="fl-row"><div class="fl-row-head"><b>' + esc(fmt.dateTime(d.dried_at)) + '</b><span>' +
                esc([d.temp_c != null ? fmt.num(d.temp_c, 0) + " °C" : null, d.duration_min != null ? fmt.durationMin(d.duration_min) : null].filter(function (x) { return x; }).join(" · ") || "ohne Angaben") +
                '</span></div>' + (d.note ? '<div class="fl-row-sub">' + esc(d.note) + '</div>' : "") + '</div>';
            }).join("") + '</div>'
          : '<p class="fl-empty">Noch keine Trocknung gebucht.</p>') +
        '<div class="fl-section-title">Verbrauchsverlauf (letzte ' + usage.length + ')</div>' +
        (usage.length
          ? '<div class="fl-list">' + usage.map(function (u) {
              var meta = [USAGE_SOURCE[u.source] || u.source || "Unbekannt"];
              if (u.slot_index != null) meta.push("Slot " + u.slot_index);
              meta.push(u.cost_eur == null ? "Kosten unbekannt" : fmt.num(u.cost_eur, 2) + " €");
              return '<div class="fl-row"><div class="fl-row-head"><b>' + esc(gramsText(u.grams, fmt)) + '</b><span>' + esc(fmt.dateTime(u.created_at)) + '</span></div>' +
                '<div class="fl-row-sub">' + esc(meta.join(" · ")) + (u.note ? " · " + esc(u.note) : "") + '</div></div>';
            }).join("") + '</div>'
          : '<p class="fl-empty">Noch kein Verbrauch gebucht.</p>') +
        '<p class="fl-form-error" id="fl-form-err" role="alert" hidden></p>';

      var modal = this._modal({
        title: "Spule " + (s.code || ("#" + s.id)),
        bodyHtml: body,
        cancelLabel: "Schließen",
        wide: true
      });
      modal.box.addEventListener("click", function (ev) {
        var b = ev.target && ev.target.closest ? ev.target.closest("[data-fl-detail-act]") : null;
        if (!b) return;
        var act = b.getAttribute("data-fl-detail-act");
        self._closeModal();
        var fresh = self._findSpool(s.id) || s;
        if (act === "edit") self._openSpoolForm(fresh);
        else if (act === "remaining") self._openRemaining(fresh);
        else if (act === "dry") self._openDry(fresh);
        else if (act === "usage") self._openUsage(fresh);
        else if (act === "qr") self._openQr(fresh);
        else if (act === "delete") self._openDelete(fresh);
      });
      // Aktionsleiste in den Dialogkopfbereich unter dem Inhalt einhängen
      var bar = document.createElement("div");
      bar.className = "btn-row";
      bar.style.marginTop = "14px";
      bar.innerHTML =
        '<button class="btn small" type="button" data-fl-detail-act="edit">Bearbeiten</button>' +
        '<button class="btn small" type="button" data-fl-detail-act="remaining">Rest setzen</button>' +
        '<button class="btn small" type="button" data-fl-detail-act="dry">Trocknen buchen</button>' +
        '<button class="btn small" type="button" data-fl-detail-act="usage">Verbrauch buchen</button>' +
        '<button class="btn small" type="button" data-fl-detail-act="qr">QR anzeigen</button>' +
        '<button class="btn danger small" type="button" data-fl-detail-act="delete">Löschen</button>';
      modal.box.querySelector(".fl-modal-body").appendChild(bar);
    },

    /* ------------------------------------------------------------ Rest setzen */
    _openRemaining: function (spool) {
      var self = this;
      var fmt = this._ctx.fmt;
      var known = spool.remaining_g != null;
      var body =
        '<p>Aktuell: <b>' + esc(gramsText(spool.remaining_g, fmt)) + '</b> (' + esc(sourceLabel(spool.remaining_source)) + '). ' +
        'Ein manuell gesetzter Wert ersetzt die berechnete Restmenge.</p>' +
        '<div class="fl-form-grid">' +
          this._field("fl-rem-val", "Restmenge (g)", '<input type="number" id="fl-rem-val" min="0" step="any" inputmode="decimal" value="' + esc(known ? spool.remaining_g : "") + '" placeholder="z. B. 480">', true) +
          '<div class="fl-field full"><label class="fl-check" for="fl-rem-unknown"><input type="checkbox" id="fl-rem-unknown"' + (known ? "" : " checked") + '> Restmenge unbekannt (leeren)</label></div>' +
        '</div>' +
        '<p class="fl-form-error" id="fl-form-err" role="alert" hidden></p>';
      this._modal({
        title: "Restmenge · " + (spool.code || ("#" + spool.id)),
        bodyHtml: body,
        okLabel: "Restmenge speichern",
        cancelLabel: "Abbrechen",
        onOpen: function (box) {
          var chk = box.querySelector("#fl-rem-unknown");
          var inp = box.querySelector("#fl-rem-val");
          if (chk && inp) {
            var sync = function () { inp.disabled = chk.checked; };
            chk.addEventListener("change", sync);
            sync();
          }
        },
        onOk: async function (box) {
          var unknown = !!(box.querySelector("#fl-rem-unknown") && box.querySelector("#fl-rem-unknown").checked);
          var value = null;
          if (!unknown) {
            var parsed = parseOptNumber(box.querySelector("#fl-rem-val") ? box.querySelector("#fl-rem-val").value : "");
            if (!parsed.ok || parsed.value == null) {
              self._modalError(box, "Bitte eine Restmenge in Gramm eingeben (0 oder mehr) oder „unbekannt“ wählen.");
              return false;
            }
            if (parsed.value < 0) {
              self._modalError(box, "Restmenge darf nicht negativ sein.");
              return false;
            }
            value = parsed.value;
          }
          self._busy = true;
          try {
            await self._ctx.api.post("/api/filament/spools/" + encodeURIComponent(spool.id) + "/remaining", { remaining_g: value });
            if (self._ctx) self._ctx.toast("Restmenge gespeichert.");
            self._closeModal();
            await self._reload();
            return true;
          } catch (err) {
            self._modalError(box, (err && err.message) ? err.message : "Restmenge konnte nicht gespeichert werden.");
            return false;
          } finally {
            self._busy = false;
          }
        }
      });
    },

    /* ------------------------------------------------------------ Trocknen */
    _openDry: async function (spool) {
      var self = this;
      var detail = null;
      try {
        detail = await this._ctx.api.get("/api/filament/spools/" + encodeURIComponent(spool.id));
      } catch (err) {
        detail = null;
      }
      if (!this._el) return;
      var s = detail || spool;
      var fmt = this._ctx.fmt;
      var sug = s.suggested_drying;
      var initTemp = sug && sug.temp_c != null ? sug.temp_c : 45;
      var initDur = sug && sug.duration_min != null ? sug.duration_min : 360;
      var hint = "";
      if (sug) {
        hint = "Vorschlag: " + fmt.num(sug.temp_c, 0) + " °C, " + fmt.durationMin(sug.duration_min) +
          (sug.clamped ? " – auf " + fmt.num(sug.temp_c, 0) + " °C begrenzt (ACE Pro Gen 1)" : "") + ".";
      } else {
        hint = "Kein materialabhängiger Vorschlag verfügbar – Werte bei Bedarf selbst eintragen oder leer lassen.";
      }
      var body =
        '<p>' + esc(spoolShort(s)) + (s.remaining_g != null ? " · Rest " + esc(gramsText(s.remaining_g, fmt)) : "") + '</p>' +
        '<div class="fl-form-grid">' +
          this._field("fl-dry-temp", "Temperatur (°C, optional)", '<input type="number" id="fl-dry-temp" min="0" step="1" inputmode="numeric" value="' + esc(initTemp) + '" placeholder="z. B. 45">') +
          this._field("fl-dry-dur", "Dauer (Minuten, optional)", '<input type="number" id="fl-dry-dur" min="0" step="1" inputmode="numeric" value="' + esc(initDur) + '" placeholder="z. B. 360">') +
          this._field("fl-dry-note", "Notiz", '<input type="text" id="fl-dry-note" placeholder="optional, z. B. vor dem Druck">', true) +
        '</div>' +
        '<p class="fl-inline-hint">' + esc(hint) + '</p>' +
        '<p class="fl-form-error" id="fl-form-err" role="alert" hidden></p>';
      this._modal({
        title: "Trocknung buchen · " + (spool.code || ("#" + spool.id)),
        bodyHtml: body,
        okLabel: "Trocknung buchen",
        cancelLabel: "Abbrechen",
        onOk: async function (box) {
          var tEl = box.querySelector("#fl-dry-temp");
          var dEl = box.querySelector("#fl-dry-dur");
          var t = parseOptNumber(tEl ? tEl.value : "");
          var d = parseOptNumber(dEl ? dEl.value : "");
          if (!t.ok || (t.value != null && t.value <= 0)) {
            self._modalError(box, "Temperatur muss eine Zahl größer als 0 sein oder leer bleiben.");
            return false;
          }
          if (!d.ok || (d.value != null && d.value <= 0)) {
            self._modalError(box, "Dauer muss eine Zahl größer als 0 sein oder leer bleiben.");
            return false;
          }
          var payload = {};
          if (t.value != null) payload.temp_c = t.value;
          if (d.value != null) payload.duration_min = d.value;
          var note = box.querySelector("#fl-dry-note") ? strOrNull(box.querySelector("#fl-dry-note").value) : null;
          if (note) payload.note = note;
          self._busy = true;
          try {
            await self._ctx.api.post("/api/filament/spools/" + encodeURIComponent(spool.id) + "/dry", payload);
            if (self._ctx) self._ctx.toast("Trocknung gebucht.");
            self._closeModal();
            await self._reload();
            return true;
          } catch (err) {
            self._modalError(box, (err && err.message) ? err.message : "Trocknung konnte nicht gebucht werden.");
            return false;
          } finally {
            self._busy = false;
          }
        }
      });
    },

    /* ------------------------------------------------------ Verbrauch buchen */
    _openUsage: function (spool) {
      var self = this;
      var fmt = this._ctx.fmt;
      var body =
        '<p>' + esc(spoolShort(spool)) + ' · Rest ' + esc(gramsText(spool.remaining_g, fmt)) +
        ' (' + esc(sourceLabel(spool.remaining_source)) + '). Die Menge wird von der Restmenge abgezogen und dem Düsenzähler gutgeschrieben.</p>' +
        '<div class="fl-form-grid">' +
          this._field("fl-use-grams", "Menge (g) *", '<input type="number" id="fl-use-grams" min="0" step="any" inputmode="decimal" placeholder="z. B. 12,5">') +
          this._field("fl-use-note", "Notiz", '<input type="text" id="fl-use-note" placeholder="optional">') +
        '</div>' +
        '<p class="fl-form-error" id="fl-form-err" role="alert" hidden></p>';
      this._modal({
        title: "Verbrauch buchen · " + (spool.code || ("#" + spool.id)),
        bodyHtml: body,
        okLabel: "Verbrauch buchen",
        cancelLabel: "Abbrechen",
        onOk: async function (box) {
          var g = parseOptNumber(box.querySelector("#fl-use-grams") ? box.querySelector("#fl-use-grams").value : "");
          if (!g.ok || g.value == null || g.value <= 0) {
            self._modalError(box, "Bitte eine Menge größer als 0 g eingeben.");
            return false;
          }
          var payload = { grams: g.value };
          var note = box.querySelector("#fl-use-note") ? strOrNull(box.querySelector("#fl-use-note").value) : null;
          if (note) payload.note = note;
          self._busy = true;
          try {
            var res = await self._ctx.api.post("/api/filament/spools/" + encodeURIComponent(spool.id) + "/usage", payload);
            var msg = "Verbrauch gebucht.";
            if (res && res.usage && res.usage.cost_eur != null) msg += " Kosten: " + fmt.num(res.usage.cost_eur, 2) + " €.";
            if (self._ctx) self._ctx.toast(msg);
            self._closeModal();
            await self._reload();
            return true;
          } catch (err) {
            self._modalError(box, (err && err.message) ? err.message : "Verbrauch konnte nicht gebucht werden.");
            return false;
          } finally {
            self._busy = false;
          }
        }
      });
    },

    /* ----------------------------------------------------------------- QR */
    _openQr: function (spool) {
      var qrUrl = spool.qr_url || ("/api/filament/spools/" + encodeURIComponent(spool.id) + "/qr.svg");
      var pngUrl = qrUrl.replace(/\.svg(\?.*)?$/, ".png");
      var sep = qrUrl.indexOf("?") === -1 ? "?" : "&";
      var abs = location.origin + "/#/filament?spool=" + encodeURIComponent(spool.code || "");
      var body =
        '<div class="fl-qr">' +
          '<img src="' + esc(qrUrl + sep + "t=" + Date.now()) + '" alt="QR-Code für Spule ' + esc(spool.code || "") + '">' +
          '<b>' + esc(spool.code || "") + '</b>' +
          '<span class="fl-qr-sub">' + esc(spoolShort(spool)) + (spool.remaining_g != null ? " · Rest " + esc(gramsText(spool.remaining_g, this._ctx.fmt)) : "") + '</span>' +
          '<code>' + esc(abs) + '</code>' +
          '<div class="btn-row"><a class="btn small" href="' + esc(pngUrl) + '" target="_blank" rel="noopener">PNG öffnen</a></div>' +
          '<p class="hint" style="margin:2px 0 0">Scannen öffnet das Filamentlager mit dieser Spule. Der QR-Code enthält die Adresse dieses Servers.</p>' +
        '</div>';
      this._modal({
        title: "QR-Code · " + (spool.code || ("#" + spool.id)),
        bodyHtml: body,
        cancelLabel: "Schließen"
      });
    },

    /* -------------------------------------------------------------- Löschen */
    _openDelete: function (spool) {
      var self = this;
      var body =
        '<p>Spule <b>' + esc(spool.code || ("#" + spool.id)) + '</b> (' + esc(spoolShort(spool)) + ') wird gelöscht.</p>' +
        '<p>Die Spule wird aus dem Lager und allen ACE-Zuordnungen entfernt. Die Verbrauchshistorie bleibt ohne Spulenbezug erhalten. ' +
        'Das lässt sich nicht rückgängig machen.</p>' +
        '<p class="fl-form-error" id="fl-form-err" role="alert" hidden></p>';
      this._modal({
        title: "Spule löschen?",
        bodyHtml: body,
        okLabel: "Endgültig löschen",
        danger: true,
        cancelLabel: "Abbrechen",
        onOk: async function (box) {
          self._busy = true;
          try {
            var res = await self._ctx.api.del("/api/filament/spools/" + encodeURIComponent(spool.id));
            if (self._ctx) self._ctx.toast((res && res.message) ? res.message : "Spool gelöscht.");
            self._closeModal();
            await self._reload();
            return true;
          } catch (err) {
            self._modalError(box, (err && err.message) ? err.message : "Spule konnte nicht gelöscht werden.");
            return false;
          } finally {
            self._busy = false;
          }
        }
      });
    },

    /* ---------------------------------------------------------------- Düse */
    _openNozzleChange: function () {
      var self = this;
      var n = (this._overview && this._overview.nozzle) ? this._overview.nozzle : {};
      var current = n.nozzle_type || "brass";
      var typeOptions = NOZZLE_TYPES.map(function (t) {
        return '<option value="' + t.value + '"' + (t.value === current ? " selected" : "") + '>' + esc(t.label) + '</option>';
      }).join("");
      var body =
        '<p>Aktuell: <b>' + esc(nozzleTypeLabel(current)) + '</b>, Ø ' + esc(this._ctx.fmt.num(n.diameter_mm, 2)) + ' mm, ' +
        'Gesamt ' + esc(gramsText(n.total_g, this._ctx.fmt)) + ', abrasiv ' + esc(gramsText(n.abrasive_g, this._ctx.fmt)) + '.</p>' +
        '<div class="fl-form-grid">' +
          this._field("fl-nz-type", "Düsentyp", '<select id="fl-nz-type">' + typeOptions + '</select>') +
          this._field("fl-nz-dia", "Durchmesser (mm)", '<input type="number" id="fl-nz-dia" min="0.2" max="1.2" step="0.05" inputmode="decimal" value="' + esc(n.diameter_mm == null ? 0.4 : n.diameter_mm) + '">') +
          '<div class="fl-field full"><label class="fl-check" for="fl-nz-reset"><input type="checkbox" id="fl-nz-reset" checked> Zähler zurücksetzen und alten Stand archivieren</label></div>' +
        '</div>' +
        '<p class="fl-inline-hint">Zähler dieser App seit Einrichtung – keine Gerätewerte. Beim Wechsel wird der bisherige Stand in der Wechselhistorie archiviert.</p>' +
        '<p class="fl-form-error" id="fl-form-err" role="alert" hidden></p>';
      this._modal({
        title: "Düse wechseln",
        bodyHtml: body,
        okLabel: "Düse speichern",
        cancelLabel: "Abbrechen",
        onOk: async function (box) {
          var type = box.querySelector("#fl-nz-type") ? box.querySelector("#fl-nz-type").value : "";
          var validType = false;
          NOZZLE_TYPES.forEach(function (t) { if (t.value === type) validType = true; });
          if (!validType) {
            self._modalError(box, "Bitte einen Düsentyp wählen.");
            return false;
          }
          var dia = parseOptNumber(box.querySelector("#fl-nz-dia") ? box.querySelector("#fl-nz-dia").value : "");
          if (!dia.ok || dia.value == null || dia.value < 0.2 || dia.value > 1.2) {
            self._modalError(box, "Durchmesser muss zwischen 0,2 und 1,2 mm liegen.");
            return false;
          }
          var reset = !!(box.querySelector("#fl-nz-reset") && box.querySelector("#fl-nz-reset").checked);
          self._busy = true;
          try {
            await self._ctx.api.put("/api/filament/nozzle", { nozzle_type: type, diameter_mm: dia.value, reset_counters: reset });
            if (self._ctx) self._ctx.toast("Düse gespeichert.");
            self._closeModal();
            await self._reload();
            return true;
          } catch (err) {
            self._modalError(box, (err && err.message) ? err.message : "Düse konnte nicht gespeichert werden.");
            return false;
          } finally {
            self._busy = false;
          }
        }
      });
    },

    _openNozzleReset: function () {
      var self = this;
      var n = (this._overview && this._overview.nozzle) ? this._overview.nozzle : {};
      var body =
        '<p>Die Zähler werden auf 0 gesetzt und der bisherige Stand wird archiviert. ' +
        'Aktuell: Gesamt <b>' + esc(gramsText(n.total_g, this._ctx.fmt)) + '</b>, abrasiv <b>' + esc(gramsText(n.abrasive_g, this._ctx.fmt)) + '</b>.</p>' +
        '<div class="fl-form-grid">' +
          this._field("fl-nzr-note", "Notiz", '<input type="text" id="fl-nzr-note" placeholder="optional, z. B. Düse gereinigt">', true) +
        '</div>' +
        '<p class="fl-form-error" id="fl-form-err" role="alert" hidden></p>';
      this._modal({
        title: "Düsenzähler zurücksetzen?",
        bodyHtml: body,
        okLabel: "Zähler zurücksetzen",
        danger: true,
        cancelLabel: "Abbrechen",
        onOk: async function (box) {
          var note = box.querySelector("#fl-nzr-note") ? strOrNull(box.querySelector("#fl-nzr-note").value) : null;
          self._busy = true;
          try {
            await self._ctx.api.post("/api/filament/nozzle/reset", note ? { note: note } : {});
            if (self._ctx) self._ctx.toast("Zähler zurückgesetzt.");
            self._closeModal();
            await self._reload();
            return true;
          } catch (err) {
            self._modalError(box, (err && err.message) ? err.message : "Zähler konnten nicht zurückgesetzt werden.");
            return false;
          } finally {
            self._busy = false;
          }
        }
      });
    }
  };

  KOBRA.registerView(view);
})();
