/* KOBRA S1 Control Center – Druckhistorie (Welle 5)
 * Liste vergangener Drucke mit Verbrauch, Kosten, Notiz, Vorschau und
 * „Erneut drucken“. Alle Daten kommen aus /api/history.
 * Unbekannte Werte bleiben „unbekannt“ / „—“ – nie 0 als Ersatz.
 */
(function () {
  "use strict";
  var KOBRA = window.KOBRA;
  var CSS_HREF = "/assets/history.css";
  var PAGE = 25;

  var STATUS = {
    finished: { label: "fertig", cls: "ok" },
    failed: { label: "fehlgeschlagen", cls: "bad" },
    cancelled: { label: "abgebrochen", cls: "muted" },
    tracked: { label: "mitprotokolliert", cls: "muted" }
  };
  var SOURCE_LABEL = { demo: "Demo (simuliert)", live: "Live" };

  function ensureCss() {
    if (document.querySelector('link[data-kobra-css="history"], link[href="/assets/history.css"]')) return;
    var l = document.createElement("link");
    l.rel = "stylesheet";
    l.href = CSS_HREF;
    l.setAttribute("data-kobra-css", "history");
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

  function safeColor(hex) {
    return /^#[0-9a-fA-F]{6}$/.test(String(hex || "")) ? hex : null;
  }

  function statusInfo(s) {
    return STATUS[s] || { label: s ? String(s) : "unbekannt", cls: "muted" };
  }

  function sourceLabel(src) {
    return SOURCE_LABEL[src] || (src ? String(src) : "unbekannt");
  }

  function fileLabel(e) {
    var n = e && e.filename != null ? String(e.filename).trim() : "";
    return n || "Unbenannter Druck";
  }

  function gramsText(v, fmt) {
    return (v === null || v === undefined) ? "unbekannt" : fmt.num(v, 1) + " g";
  }

  function eurText(v, fmt) {
    return (v === null || v === undefined) ? "unbekannt" : fmt.num(v, 2) + " €";
  }

  function safePreview(url) {
    return (typeof url === "string" && url.indexOf("/api/") === 0) ? url : null;
  }

  function usageList(e) {
    return (e && Array.isArray(e.usage)) ? e.usage : [];
  }

  function attributedList(e) {
    return (e && Array.isArray(e.attributed)) ? e.attributed : [];
  }

  function uniqueJoin(values) {
    var seen = {};
    var out = [];
    values.forEach(function (v) {
      var s = (v == null ? "" : String(v)).trim();
      if (!s || seen[s]) return;
      seen[s] = true;
      out.push(s);
    });
    return out;
  }

  function usageMaterials(usage) {
    return uniqueJoin(usage.map(function (u) {
      if (!u || typeof u !== "object") return "Material unbekannt";
      return u.material ? String(u.material) : "Material unbekannt";
    }));
  }

  function usageSpools(usage) {
    return uniqueJoin(usage.map(function (u) {
      if (!u || typeof u !== "object") return "";
      if (u.spool_code) return String(u.spool_code);
      if (u.spool_id !== null && u.spool_id !== undefined) return "Spule #" + u.spool_id;
      return "";
    }));
  }

  function usageRows(usage) {
    var seen = {};
    var out = [];
    usage.forEach(function (u) {
      if (!u || typeof u !== "object") return;
      var key = [u.slot_index, u.spool_code, u.material, u.color_name, u.color_hex, u.manufacturer, u.grams, u.cost_eur].join("|");
      if (seen[key]) return;
      seen[key] = true;
      out.push(u);
    });
    return out;
  }

  var view = {
    id: "history",
    title: "Druckhistorie",
    group: "Rückblick",
    stage: 2,

    mount: function (el, ctx) {
      var self = this;
      ensureCss();
      this._el = el;
      this._ctx = ctx;
      this._items = [];
      this._total = 0;
      this._demo = false;
      this._loaded = false;
      this._loading = false;
      this._queued = false;
      this._queuedReset = false;
      this._status = "";
      this._q = "";
      this._searchTimer = null;
      this._busy = false;
      this._repeatInfo = null;
      this._modalEl = null;
      this._modalKey = null;
      this._lastFocus = null;
      this._lastDetail = null;

      this._onClick = function (ev) { self._handleClick(ev); };
      this._onInput = function (ev) { self._handleInput(ev); };
      this._onChange = function (ev) { self._handleChange(ev); };
      this._onKeydown = function (ev) { self._handleKeydown(ev); };
      this._onImgError = function (ev) { self._handleImgError(ev); };

      el.addEventListener("click", this._onClick);
      el.addEventListener("input", this._onInput);
      el.addEventListener("change", this._onChange);
      el.addEventListener("keydown", this._onKeydown);
      el.addEventListener("error", this._onImgError, true);
      this._buildSkeleton();
      this._load(true);
    },

    unmount: function () {
      this._closeModal();
      if (this._searchTimer) { clearTimeout(this._searchTimer); this._searchTimer = null; }
      if (this._el) {
        this._el.removeEventListener("click", this._onClick);
        this._el.removeEventListener("input", this._onInput);
        this._el.removeEventListener("change", this._onChange);
        this._el.removeEventListener("keydown", this._onKeydown);
        this._el.removeEventListener("error", this._onImgError, true);
      }
      this._el = null;
      this._ctx = null;
      this._items = [];
      this._repeatInfo = null;
    },

    /* ------------------------------------------------------------ Skeleton */
    _buildSkeleton: function () {
      this._el.innerHTML =
        '<div class="page-head"><div><h1>Druckhistorie</h1>' +
          '<p>Abgeschlossene, fehlgeschlagene und abgebrochene Drucke mit Verbrauch, Kosten, Notiz und Vorschau. Von hier aus lässt sich ein Druck erneut in die Warteschlange legen.</p></div>' +
          '<div class="stamp">Kobra S1 Control Center · Welle 5</div></div>' +
        '<div id="hs-alert"></div>' +
        '<div id="hs-banner"></div>' +
        '<article class="card">' +
          '<div class="hs-toolbar">' +
            '<input class="hs-input" id="hs-q" type="search" placeholder="Dateiname suchen" aria-label="Druckhistorie durchsuchen" autocomplete="off">' +
            '<select class="hs-select" id="hs-status" aria-label="Status filtern">' +
              '<option value="">Alle Status</option>' +
              '<option value="finished">Fertig</option>' +
              '<option value="failed">Fehlgeschlagen</option>' +
              '<option value="cancelled">Abgebrochen</option>' +
              '<option value="tracked">Mitprotokolliert</option>' +
            '</select>' +
            '<button class="btn small" type="button" data-hs="refresh">Aktualisieren</button>' +
            '<span class="hs-toolbar-spacer"></span>' +
            '<a class="btn small" href="/api/export/history.csv" download title="Druckhistorie als CSV herunterladen">CSV</a>' +
            '<a class="btn small" href="/api/export/json" download title="Alle Daten als JSON herunterladen">JSON</a>' +
          '</div>' +
          '<div class="hs-count hint" id="hs-count" role="status"></div>' +
          '<div id="hs-list"></div>' +
          '<div class="hs-more" id="hs-more"></div>' +
        '</article>' +
        '<div id="hs-modal-root"></div>';
    },

    /* --------------------------------------------------------------- Laden */
    _handleImgError: function (ev) {
      var t = ev.target;
      if (t && t.tagName === "IMG" && t.getAttribute("data-hs-preview") !== null) {
        t.style.display = "none";
      }
    },

    _handleInput: function (ev) {
      var t = ev.target;
      if (!t) return;
      if (t.id === "hs-q") {
        var self = this;
        if (this._searchTimer) clearTimeout(this._searchTimer);
        this._searchTimer = setTimeout(function () {
          self._searchTimer = null;
          self._applyFilters();
        }, 320);
      } else if (t.id === "hs-note-input") {
        var count = this._el ? this._el.querySelector("#hs-note-count") : null;
        if (count) count.textContent = String(t.value.length) + " / 2000";
      }
    },

    _handleChange: function (ev) {
      var t = ev.target;
      if (t && t.id === "hs-status") this._applyFilters();
    },

    _handleKeydown: function (ev) {
      var t = ev.target;
      if (!t) return;
      if (t.id === "hs-q" && ev.key === "Enter") {
        ev.preventDefault();
        if (this._searchTimer) { clearTimeout(this._searchTimer); this._searchTimer = null; }
        this._applyFilters();
      }
    },

    _handleClick: function (ev) {
      var t = ev.target && ev.target.closest ? ev.target.closest("[data-hs]") : null;
      if (!t || !this._el || !this._el.contains(t)) return;
      var act = t.getAttribute("data-hs");
      if (act === "refresh" || act === "retry") {
        this._load(true);
      } else if (act === "more") {
        if (!this._loading) this._load(false);
      } else if (act === "details") {
        this._openDetails(t.getAttribute("data-id"));
      } else if (act === "note") {
        var id = t.getAttribute("data-id");
        var entry = this._findEntry(id);
        this._openNote(id, entry && entry.note ? String(entry.note) : "");
      } else if (act === "note-edit") {
        var nid = t.getAttribute("data-id");
        var cur = (this._lastDetail && String(this._lastDetail.id) === String(nid))
          ? (this._lastDetail.note || "")
          : ((this._findEntry(nid) || {}).note || "");
        this._closeModal();
        this._openNote(nid, cur);
      } else if (act === "repeat") {
        this._repeat(t.getAttribute("data-id"), t);
      } else if (act === "goto-queue") {
        if (this._ctx) this._ctx.navigate("queue");
      } else if (act === "dismiss-banner") {
        this._repeatInfo = null;
        this._renderBanner();
      }
    },

    _applyFilters: function () {
      if (!this._el) return;
      var q = this._el.querySelector("#hs-q");
      var st = this._el.querySelector("#hs-status");
      this._q = q ? String(q.value || "").trim() : "";
      this._status = st ? String(st.value || "") : "";
      this._load(true);
    },

    _load: async function (reset) {
      if (!this._el) return;
      if (this._loading) {
        this._queued = true;
        this._queuedReset = this._queuedReset || !!reset;
        return;
      }
      this._loading = true;
      this._syncBusyUi();
      var offset = reset ? 0 : this._items.length;
      var params = ["limit=" + PAGE, "offset=" + offset];
      if (this._status) params.push("status=" + encodeURIComponent(this._status));
      if (this._q) params.push("q=" + encodeURIComponent(this._q));
      try {
        var res = await this._ctx.api.get("/api/history?" + params.join("&"));
        if (!this._el) return;
        var items = (res && Array.isArray(res.items)) ? res.items : [];
        this._items = reset ? items : this._items.concat(items);
        this._total = (res && typeof res.total === "number") ? res.total : this._items.length;
        this._demo = !!(res && res.demo);
        this._loaded = true;
        this._renderAll();
      } catch (err) {
        if (!this._el) return;
        var msg = errMsg(err, "Historie konnte nicht geladen werden.");
        if (!this._loaded) this._renderError(msg);
        else if (this._ctx) this._ctx.toast(msg);
      } finally {
        this._loading = false;
        if (this._el) {
          this._syncBusyUi();
          if (this._loaded) this._renderMore();
          if (this._queued) {
            var qr = this._queuedReset;
            this._queued = false;
            this._queuedReset = false;
            this._load(qr);
          }
        }
      }
    },

    _syncBusyUi: function () {
      if (!this._el) return;
      var buttons = this._el.querySelectorAll('[data-hs="refresh"], [data-hs="more"], [data-hs="retry"]');
      for (var i = 0; i < buttons.length; i++) {
        buttons[i].disabled = this._loading;
      }
    },

    _findEntry: function (id) {
      for (var i = 0; i < this._items.length; i++) {
        if (String(this._items[i].id) === String(id)) return this._items[i];
      }
      return null;
    },

    /* ------------------------------------------------------------- Rendern */
    _renderAll: function () {
      if (!this._el) return;
      this._renderAlert();
      this._renderBanner();
      this._renderCount();
      this._renderList();
      this._renderMore();
    },

    _renderError: function (msg) {
      if (!this._el) return;
      var alert = this._el.querySelector("#hs-alert");
      if (alert) {
        alert.innerHTML =
          '<div class="alert warn" role="alert"><b>Historie nicht verfügbar.</b> ' + esc(msg) +
          ' <button class="btn small" type="button" data-hs="retry">Erneut versuchen</button></div>';
      }
      var list = this._el.querySelector("#hs-list");
      if (list) list.innerHTML = "";
      var more = this._el.querySelector("#hs-more");
      if (more) more.innerHTML = "";
      var count = this._el.querySelector("#hs-count");
      if (count) count.textContent = "";
    },

    _renderAlert: function () {
      if (!this._el) return;
      var box = this._el.querySelector("#hs-alert");
      if (!box) return;
      if (this._demo) {
        box.innerHTML = '<div class="alert warn" role="status"><b>Demo-Modus.</b> ' +
          'Die Historie enthält auch simulierte Demo-Drucke. Sie sind in der Liste und in den Details mit „Demo“ gekennzeichnet.</div>';
      } else {
        box.innerHTML = "";
      }
    },

    _renderBanner: function () {
      if (!this._el) return;
      var box = this._el.querySelector("#hs-banner");
      if (!box) return;
      if (!this._repeatInfo) {
        box.innerHTML = "";
        return;
      }
      var info = this._repeatInfo;
      box.innerHTML = '<div class="alert info hs-banner" role="status">' +
        '<span><b>Erneut eingereiht:</b> ' + esc(info.filename || "Druck") + ' – ' + esc(info.message || "Auftrag wieder in die Warteschlange aufgenommen.") + '</span>' +
        '<span class="hs-banner-actions">' +
          '<button class="btn small primary" type="button" data-hs="goto-queue">Zur Warteschlange</button>' +
          '<button class="btn ghost small" type="button" data-hs="dismiss-banner" aria-label="Hinweis schließen">✕</button>' +
        '</span></div>';
    },

    _renderCount: function () {
      if (!this._el) return;
      var el = this._el.querySelector("#hs-count");
      if (!el) return;
      var shown = this._items.length;
      var total = this._total;
      if (!total) {
        el.textContent = "0 Einträge";
        return;
      }
      el.textContent = shown + " von " + total + (total === 1 ? " Eintrag" : " Einträgen");
    },

    _renderList: function () {
      if (!this._el) return;
      var box = this._el.querySelector("#hs-list");
      if (!box) return;
      if (!this._items.length) {
        var filtered = !!(this._q || this._status);
        box.innerHTML = '<p class="na-text hs-empty">' + (filtered
          ? "Keine Einträge für diese Suche oder diesen Statusfilter."
          : "Noch keine Drucke in der Historie. Sobald ein Druck abgeschlossen, fehlgeschlagen oder abgebrochen wurde, erscheint er hier. Mitprotokollierte Drucke werden ebenfalls übernommen.") + '</p>';
        return;
      }
      var self = this;
      box.innerHTML = '<div class="hs-list">' +
        this._items.map(function (e) { return self._entryCard(e); }).join("") +
        '</div>';
    },

    _renderMore: function () {
      if (!this._el) return;
      var box = this._el.querySelector("#hs-more");
      if (!box) return;
      if (this._items.length < this._total) {
        box.innerHTML = '<button class="btn" type="button" data-hs="more"' + (this._loading ? " disabled" : "") + '>' +
          (this._loading ? "Lädt …" : "Mehr laden") + '</button>';
      } else {
        box.innerHTML = "";
      }
    },

    _entryCard: function (e) {
      var fmt = this._ctx.fmt;
      var st = statusInfo(e.status);
      var usage = usageList(e);
      var preview = safePreview(e.preview_url);
      var thumb = preview
        ? '<img src="' + esc(preview) + '" alt="Vorschau von ' + esc(fileLabel(e)) + '" loading="lazy" data-hs-preview>'
        : '<span class="hs-thumb-none">Keine Vorschau</span>';

      var meta = [];
      meta.push("Start: " + fmt.dateTime(e.started_at));
      meta.push("Ende: " + (e.ended_at ? fmt.dateTime(e.ended_at) : "—"));
      meta.push("Dauer: " + fmt.durationMin(e.duration_min));

      var facts = [];
      if (usage.length) {
        var mats = usageMaterials(usage);
        facts.push("Material: " + (mats.length ? mats.join(", ") : "unbekannt"));
        facts.push("Filament: " + (e.grams_total != null ? gramsText(e.grams_total, fmt) : "Menge unbekannt"));
        facts.push("Kosten: " + (e.cost_eur != null ? eurText(e.cost_eur, fmt) : (e.unknown_cost_count > 0 ? "unbekannt" : "—")));
        var spools = usageSpools(usage);
        if (spools.length) facts.push("Spulen: " + spools.join(", "));
      } else {
        facts.push("Verbrauch: nicht gebucht");
      }

      var errHtml = "";
      if (e.error_code != null || e.error_message) {
        var parts = [];
        if (e.error_code != null) parts.push("Code " + e.error_code);
        if (e.error_message) parts.push(String(e.error_message));
        errHtml = '<p class="hs-entry-err">Fehler: ' + esc(parts.join(" – ")) + '</p>';
      }

      var noteHtml = "";
      if (e.note) {
        noteHtml = '<p class="hs-note"><span>Notiz</span>' + esc(e.note) + '</p>';
      }

      var repeatTitle = e.repeatable ? "" : ' disabled title="Keine passende Datei in der Bibliothek."';

      return '<article class="hs-entry" data-entry-id="' + esc(String(e.id)) + '">' +
        '<div class="hs-entry-thumb">' + thumb + '</div>' +
        '<div class="hs-entry-main">' +
          '<div class="hs-entry-head">' +
            '<b class="hs-entry-name">' + esc(fileLabel(e)) + '</b>' +
            '<span class="status-pill ' + st.cls + '">' + esc(st.label) + '</span>' +
            (e.source === "demo" ? '<span class="status-pill warn">Demo</span>' : '') +
          '</div>' +
          '<div class="hs-entry-meta">' + meta.map(function (m) { return '<span>' + esc(m) + '</span>'; }).join("") + '</div>' +
          '<p class="hs-entry-facts">' + esc(facts.join(" · ")) + '</p>' +
          errHtml + noteHtml +
          '<div class="btn-row hs-actions">' +
            '<button class="btn small" type="button" data-hs="details" data-id="' + esc(String(e.id)) + '">Details</button>' +
            '<button class="btn small" type="button" data-hs="note" data-id="' + esc(String(e.id)) + '">Notiz</button>' +
            '<button class="btn small primary" type="button" data-hs="repeat" data-id="' + esc(String(e.id)) + '"' + repeatTitle + '>Erneut drucken</button>' +
          '</div>' +
        '</div>' +
      '</article>';
    },

    /* ------------------------------------------------------------- Details */
    _kv: function (label, valueHtml) {
      return '<div class="kv"><span>' + esc(label) + '</span><b>' + valueHtml + '</b></div>';
    },

    _detailsHtml: function (e) {
      var fmt = this._ctx.fmt;
      var st = statusInfo(e.status);
      var usage = usageList(e);
      var attributed = attributedList(e);
      var preview = safePreview(e.preview_url);
      var html = "";

      if (preview) {
        html += '<div class="hs-detail-preview"><img src="' + esc(preview) + '" alt="Vorschau von ' + esc(fileLabel(e)) + '" loading="lazy" data-hs-preview></div>';
      }

      var rows = [];
      rows.push(this._kv("Dateiname", esc(fileLabel(e))));
      rows.push(this._kv("Status", '<span class="status-pill ' + st.cls + '">' + esc(st.label) + '</span>'));
      rows.push(this._kv("Quelle", esc(sourceLabel(e.source)) + (e.source === "demo" ? ' <span class="status-pill warn">Demo</span>' : "")));
      rows.push(this._kv("Start", esc(fmt.dateTime(e.started_at))));
      rows.push(this._kv("Ende", esc(e.ended_at ? fmt.dateTime(e.ended_at) : "—")));
      rows.push(this._kv("Dauer", esc(fmt.durationMin(e.duration_min))));
      rows.push(this._kv("Fortschritt", e.progress_pct != null ? esc(fmt.num(e.progress_pct, 1) + " %") : "—"));
      rows.push(this._kv("Filament (mm)", e.filament_mm != null ? esc(fmt.num(e.filament_mm, 1) + " mm") : "unbekannt"));
      rows.push(this._kv("Fehlercode", e.error_code != null ? esc(String(e.error_code)) : "—"));
      rows.push(this._kv("Fehlermeldung", e.error_message ? esc(e.error_message) : "—"));
      rows.push(this._kv("Material gesamt", usage.length
        ? (e.grams_total != null ? esc(gramsText(e.grams_total, fmt)) : "Menge unbekannt")
        : "nicht gebucht"));
      rows.push(this._kv("Kosten", e.cost_eur != null
        ? esc(eurText(e.cost_eur, fmt))
        : (e.unknown_cost_count > 0 ? "unbekannt" : "—")));
      if (e.unknown_cost_count > 0) {
        rows.push(this._kv("Ohne bekannten Preis", esc(String(e.unknown_cost_count) + (e.unknown_cost_count === 1 ? " Buchung" : " Buchungen"))));
      }
      html += '<div class="hs-kv-grid">' + rows.join("") + '</div>';
      if (e.job_ref) {
        html += '<p class="hint hs-ref">Referenz: ' + esc(String(e.job_ref)) + '</p>';
      }
      if (e.note) {
        html += '<div class="hs-note hs-note-detail"><span>Notiz</span>' + esc(e.note) + '</div>';
      }

      html += '<div class="hs-section-title">Gebuchter Verbrauch</div>';
      if (usage.length) {
        html += '<div class="hs-table-wrap"><table class="hs-table"><thead><tr>' +
          '<th>Slot</th><th>Spule</th><th>Material</th><th>Farbe</th><th>Hersteller</th>' +
          '<th class="hs-num">Gramm</th><th class="hs-num">Kosten</th></tr></thead><tbody>';
        usageRows(usage).forEach(function (u) {
          var hex = safeColor(u.color_hex);
          var colorCell = '<span class="hs-swatch' + (hex ? "" : " none") + '"' + (hex ? ' style="background:' + hex + '"' : "") + '></span>' +
            esc(u.color_name || "unbekannt") + (hex ? ' <span class="hs-hex">' + esc(hex) + '</span>' : "");
          var spoolCell;
          if (u.spool_code) spoolCell = esc(String(u.spool_code));
          else if (u.spool_id != null) spoolCell = "Spule #" + esc(String(u.spool_id));
          else spoolCell = "—";
          html += '<tr>' +
            '<td>' + (u.slot_index != null ? esc("Slot " + u.slot_index) : "—") + '</td>' +
            '<td>' + spoolCell + '</td>' +
            '<td>' + esc(u.material || "unbekannt") + '</td>' +
            '<td>' + colorCell + '</td>' +
            '<td>' + esc(u.manufacturer || "unbekannt") + '</td>' +
            '<td class="hs-num">' + esc(u.grams != null ? gramsText(u.grams, fmt) : "unbekannt") + '</td>' +
            '<td class="hs-num">' + esc(u.cost_eur != null ? eurText(u.cost_eur, fmt) : "unbekannt") + '</td>' +
          '</tr>';
        });
        html += '</tbody></table></div>';
        if (e.unknown_cost_count > 0) {
          html += '<p class="hint hs-detail-hint">Bei ' + esc(String(e.unknown_cost_count)) +
            (e.unknown_cost_count === 1 ? " Buchung ist" : " Buchungen ist") +
            ' kein Spulenpreis bekannt; die Kosten sind dort unbekannt und nicht in der Summe enthalten.</p>';
        }
      } else {
        html += '<p class="na-text">Keine Verbrauchsbuchung vorhanden. Verbrauch wird nur gebucht, wenn der Druck mit beobachteter Slot-Zuordnung und bekannter Restmenge abgeschlossen wurde.</p>';
      }

      html += '<div class="hs-section-title">Zuordnung</div>';
      if (attributed.length) {
        html += '<ul class="hs-list-plain">';
        attributed.forEach(function (a) {
          var text;
          if (typeof a === "string") {
            text = a;
          } else if (a && typeof a === "object") {
            var bits = [];
            if (a.slot_index != null) bits.push("Slot " + a.slot_index);
            if (a.material) bits.push(String(a.material));
            if (a.grams != null) bits.push(gramsText(a.grams, fmt));
            if (a.mm != null) bits.push(fmt.num(a.mm, 1) + " mm");
            if (a.spool_code) bits.push("Spule " + a.spool_code);
            else if (a.spool_id != null) bits.push("Spule #" + a.spool_id);
            if (a.booked === true) bits.push("gebucht");
            else if (a.booked === false) {
              bits.push("nicht gebucht" + (a.reason ? " – " + a.reason : ""));
            }
            text = bits.length ? bits.join(" · ") : "Eintrag ohne Details";
          } else {
            text = "Eintrag ohne Details";
          }
          html += '<li>' + esc(text) + '</li>';
        });
        html += '</ul>';
      } else {
        html += '<p class="na-text">Keine Zuordnungsdaten vorhanden.</p>';
      }

      var repeatTitle = e.repeatable ? "" : ' disabled title="Keine passende Datei in der Bibliothek."';
      html += '<div class="btn-row hs-detail-actions">' +
        '<button class="btn small primary" type="button" data-hs="repeat" data-id="' + esc(String(e.id)) + '"' + repeatTitle + '>Erneut drucken</button>' +
        '<button class="btn small" type="button" data-hs="note-edit" data-id="' + esc(String(e.id)) + '">Notiz bearbeiten</button>' +
      '</div>';

      return html;
    },

    _openDetails: async function (id) {
      if (!this._el || id == null) return;
      var res;
      try {
        res = await this._ctx.api.get("/api/history/" + encodeURIComponent(String(id)));
      } catch (err) {
        if (this._ctx) this._ctx.toast(errMsg(err, "Eintrag konnte nicht geladen werden."));
        return;
      }
      if (!this._el || !res) return;
      this._removeModalNode();
      this._lastDetail = res;
      this._modal({
        title: "Druckdetails",
        wide: true,
        bodyHtml: this._detailsHtml(res),
        cancelLabel: "Schließen",
        okLabel: null
      });
    },

    _openNote: function (id, note) {
      if (!this._el || id == null) return;
      var self = this;
      var entry = this._findEntry(id);
      var label = entry ? fileLabel(entry) : "Druck #" + id;
      var current = (note == null) ? "" : String(note);
      this._modal({
        title: "Notiz bearbeiten",
        bodyHtml:
          '<p class="hs-modal-text">Eigene Notiz zu <b>' + esc(label) + '</b>. Leer lassen löscht die Notiz.</p>' +
          '<div class="hs-field">' +
            '<label for="hs-note-input">Notiz</label>' +
            '<textarea class="hs-textarea" id="hs-note-input" rows="5" placeholder="z. B. Ersatzteil, Problem, Beobachtung">' + esc(current) + '</textarea>' +
            '<span class="hint" id="hs-note-count">' + current.length + ' / 2000</span>' +
          '</div>',
        okLabel: "Speichern",
        onOk: async function (box) {
          var ta = box.querySelector("#hs-note-input");
          var val = ta ? String(ta.value || "").trim() : "";
          if (val.length > 2000) throw new Error("Notiz ist zu lang (maximal 2000 Zeichen).");
          var res = await self._ctx.api.put("/api/history/" + encodeURIComponent(String(id)), { note: val === "" ? null : val });
          if (!self._el) return true;
          if (self._ctx) self._ctx.toast("Notiz gespeichert.");
          if (self._lastDetail && String(self._lastDetail.id) === String(id) && res) self._lastDetail = res;
          await self._load(true);
          return true;
        }
      });
    },

    _repeat: async function (id, btn) {
      if (!this._el || this._busy || id == null) return;
      var self = this;
      var entry = this._findEntry(id);
      var errBox = this._modalEl ? this._modalEl.querySelector(".hs-form-error") : null;
      if (errBox) { errBox.hidden = true; errBox.textContent = ""; }
      this._busy = true;
      if (btn) btn.disabled = true;
      try {
        var res = await this._ctx.api.post("/api/history/" + encodeURIComponent(String(id)) + "/repeat", {});
        if (!this._el) return;
        var message = (res && res.message) ? res.message : "Auftrag wieder in die Warteschlange aufgenommen.";
        this._repeatInfo = { message: message, filename: entry ? fileLabel(entry) : "" };
        this._closeModal();
        if (this._ctx) this._ctx.toast(message);
        this._renderBanner();
        await this._load(true);
      } catch (err) {
        var msg = errMsg(err, "Druck konnte nicht wiederholt werden.");
        if (errBox && this._modalEl) {
          errBox.textContent = msg;
          errBox.hidden = false;
        } else if (this._ctx) {
          this._ctx.toast(msg);
        }
        if (btn) btn.disabled = false;
      } finally {
        self._busy = false;
      }
    },

    /* --------------------------------------------------------------- Modal */
    _modal: function (opts) {
      var self = this;
      this._removeModalNode();
      var root = this._el ? this._el.querySelector("#hs-modal-root") : null;
      if (!root) return null;
      var m = document.createElement("div");
      m.className = "hs-modal";
      m.innerHTML =
        '<div class="hs-modal-back" data-hs-cancel></div>' +
        '<div class="hs-modal-box' + (opts.wide ? " wide" : "") + '" role="dialog" aria-modal="true" aria-labelledby="hs-modal-title">' +
          '<div class="hs-modal-head"><h3 id="hs-modal-title">' + esc(opts.title || "Druck") + '</h3>' +
            '<button class="btn ghost small" type="button" data-hs-cancel aria-label="Schließen">✕</button></div>' +
          '<div class="hs-modal-body">' + (opts.bodyHtml || "") +
            '<p class="hs-form-error" role="alert" hidden></p></div>' +
          '<div class="hs-modal-actions"></div>' +
        '</div>';
      var box = m.querySelector(".hs-modal-box");
      var actions = m.querySelector(".hs-modal-actions");
      var errBox = box.querySelector(".hs-form-error");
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
        var t = ev.target && ev.target.closest ? ev.target.closest("[data-hs-cancel]") : null;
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
        var textEl = box.querySelector("textarea, input");
        if (textEl) {
          textEl.focus();
          if (textEl.setSelectionRange && typeof textEl.value === "string") {
            var len = textEl.value.length;
            textEl.setSelectionRange(len, len);
          }
        } else {
          var firstBtn = actions.querySelector("button") || box.querySelector("button");
          if (firstBtn) firstBtn.focus();
        }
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
      this._lastDetail = null;
    }
  };

  KOBRA.registerView(view);
})();
