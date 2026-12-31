/* KOBRA S1 Control Center – Statistiken (Welle 5)
 * Auswertung der Druckhistorie über /api/stats: Drucke, Erfolgsquote,
 * Zeiten, gebuchter Verbrauch und Materialkosten. Unbekannte Werte bleiben
 * „—“ / „unbekannt“; Stromkosten sind grundsätzlich nicht verfügbar.
 */
(function () {
  "use strict";
  var KOBRA = window.KOBRA;
  var CSS_HREF = "/assets/history.css";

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

  function gramsText(v, fmt) {
    return (v === null || v === undefined) ? "unbekannt" : fmt.num(v, 1) + " g";
  }

  function eurText(v, fmt) {
    return (v === null || v === undefined) ? "unbekannt" : fmt.num(v, 2) + " €";
  }

  function costCell(cost, unknownCount, fmt) {
    if (cost === null || cost === undefined) {
      return '<span class="st-unknown">unbekannt' +
        (unknownCount > 0 ? ' <small class="st-sub-inline">(' + esc(String(unknownCount)) + ' ohne Preis)</small>' : "") +
        '</span>';
    }
    var html = esc(fmt.num(cost, 2) + " €");
    if (unknownCount > 0) {
      html += '<small class="st-sub">' + esc(String(unknownCount)) + (unknownCount === 1 ? " Buchung ohne Preis" : " Buchungen ohne Preis") + '</small>';
    }
    return html;
  }

  function kpi(label, valueHtml, subHtml) {
    return '<div class="st-kpi">' +
      '<span class="st-kpi-label">' + esc(label) + '</span>' +
      '<b class="st-kpi-value">' + valueHtml + '</b>' +
      '<span class="st-kpi-sub">' + subHtml + '</span>' +
    '</div>';
  }

  function tableCard(title, headHtml, rowsHtml, emptyText) {
    var body = rowsHtml.length
      ? '<div class="hs-table-wrap"><table class="hs-table st-table"><thead><tr>' + headHtml + '</tr></thead><tbody>' + rowsHtml.join("") + '</tbody></table></div>'
      : '<p class="na-text">' + esc(emptyText) + '</p>';
    return '<article class="card c4">' +
      '<div class="card-head"><h2>' + esc(title) + '</h2><span class="hint">gebucht</span></div>' +
      body +
    '</article>';
  }

  var view = {
    id: "stats",
    title: "Statistiken",
    group: "Rückblick",
    stage: 3,

    mount: function (el, ctx) {
      var self = this;
      ensureCss();
      this._el = el;
      this._ctx = ctx;
      this._days = "";
      this._data = null;
      this._loaded = false;
      this._loading = false;
      this._queued = false;

      this._onClick = function (ev) { self._handleClick(ev); };
      el.addEventListener("click", this._onClick);
      this._buildSkeleton();
      this._load();
    },

    unmount: function () {
      if (this._el) this._el.removeEventListener("click", this._onClick);
      this._el = null;
      this._ctx = null;
      this._data = null;
    },

    /* ------------------------------------------------------------ Skeleton */
    _buildSkeleton: function () {
      this._el.innerHTML =
        '<div class="page-head"><div><h1>Statistiken</h1>' +
          '<p>Auswertung der Druckhistorie: Anzahl, Erfolgsquote, Druckzeiten, gebuchter Verbrauch und Materialkosten. Nicht gebuchte Drucke und manueller Verbrauch zählen nicht in den Verbrauch.</p></div>' +
          '<div class="stamp">Kobra S1 Control Center · Welle 5</div></div>' +
        '<div id="st-alert"></div>' +
        '<div class="st-toolbar">' +
          '<div class="st-range" role="group" aria-label="Zeitraum">' +
            '<button class="btn small" type="button" data-st="range" data-days="" aria-pressed="true">Alle</button>' +
            '<button class="btn small" type="button" data-st="range" data-days="30" aria-pressed="false">30 Tage</button>' +
            '<button class="btn small" type="button" data-st="range" data-days="7" aria-pressed="false">7 Tage</button>' +
          '</div>' +
          '<button class="btn small" type="button" data-st="refresh">Aktualisieren</button>' +
          '<span class="hint" id="st-generated"></span>' +
        '</div>' +
        '<div id="st-body"></div>';
    },

    /* --------------------------------------------------------------- Laden */
    _handleClick: function (ev) {
      var t = ev.target && ev.target.closest ? ev.target.closest("[data-st]") : null;
      if (!t || !this._el || !this._el.contains(t)) return;
      var act = t.getAttribute("data-st");
      if (act === "refresh" || act === "retry") {
        this._load();
      } else if (act === "range") {
        if (t.disabled) return;
        var d = t.getAttribute("data-days") || "";
        if (d === this._days) return;
        this._days = d;
        this._syncToolbar();
        this._load();
      }
    },

    _load: async function () {
      if (!this._el) return;
      if (this._loading) { this._queued = true; return; }
      this._loading = true;
      this._syncToolbar();
      try {
        var url = "/api/stats" + (this._days !== "" ? "?days=" + encodeURIComponent(this._days) : "");
        var res = await this._ctx.api.get(url);
        if (!this._el) return;
        this._data = (res && typeof res === "object") ? res : null;
        this._loaded = !!this._data;
        this._renderAll();
      } catch (err) {
        if (!this._el) return;
        var msg = errMsg(err, "Statistik konnte nicht geladen werden.");
        if (!this._loaded) this._renderError(msg);
        else if (this._ctx) this._ctx.toast(msg);
      } finally {
        this._loading = false;
        if (this._el) {
          this._syncToolbar();
          if (this._queued) {
            this._queued = false;
            this._load();
          }
        }
      }
    },

    _syncToolbar: function () {
      if (!this._el) return;
      var btns = this._el.querySelectorAll('[data-st="range"]');
      for (var i = 0; i < btns.length; i++) {
        var active = (btns[i].getAttribute("data-days") || "") === this._days;
        btns[i].classList.toggle("active", active);
        btns[i].setAttribute("aria-pressed", active ? "true" : "false");
        btns[i].disabled = this._loading;
      }
      var refresh = this._el.querySelectorAll('[data-st="refresh"], [data-st="retry"]');
      for (var j = 0; j < refresh.length; j++) refresh[j].disabled = this._loading;
      var gen = this._el.querySelector("#st-generated");
      if (gen) {
        gen.textContent = (this._data && this._data.generated_at)
          ? "Stand: " + this._ctx.fmt.dateTime(this._data.generated_at)
          : "";
      }
    },

    /* ------------------------------------------------------------- Rendern */
    _renderAll: function () {
      if (!this._el) return;
      this._renderAlert();
      this._renderBody();
      this._syncToolbar();
    },

    _renderError: function (msg) {
      if (!this._el) return;
      var alert = this._el.querySelector("#st-alert");
      if (alert) {
        alert.innerHTML =
          '<div class="alert warn" role="alert"><b>Statistik nicht verfügbar.</b> ' + esc(msg) +
          ' <button class="btn small" type="button" data-st="retry">Erneut versuchen</button></div>';
      }
      var body = this._el.querySelector("#st-body");
      if (body) body.innerHTML = "";
      var gen = this._el.querySelector("#st-generated");
      if (gen) gen.textContent = "";
    },

    _renderAlert: function () {
      if (!this._el) return;
      var box = this._el.querySelector("#st-alert");
      if (!box) return;
      if (this._data && this._data.demo) {
        box.innerHTML = '<div class="alert warn" role="status"><b>Demo-Modus.</b> ' +
          'Die Statistik rechnet alle Einträge der Druckhistorie ein – im Demo-Modus auch simulierte Demo-Drucke. ' +
          'Welche Einträge Demo sind, steht in der Druckhistorie.</div>';
      } else {
        box.innerHTML = "";
      }
    },

    _renderBody: function () {
      if (!this._el) return;
      var box = this._el.querySelector("#st-body");
      if (!box) return;
      var d = this._data;
      if (!d) { box.innerHTML = ""; return; }
      var fmt = this._ctx.fmt;
      var c = d.print_counts || {};
      var f = d.filament || {};
      var co = d.costs || {};

      var html = '<div class="st-kpis">';

      html += kpi("Drucke gesamt", esc(fmt.int(c.total)),
        "fertig " + esc(fmt.int(c.finished)) +
        " · fehlgeschlagen " + esc(fmt.int(c.failed)) +
        " · abgebrochen " + esc(fmt.int(c.cancelled)) +
        " · mitprotokolliert " + esc(fmt.int(c.tracked)));

      var rateValue = (d.success_rate_pct != null) ? esc(fmt.num(d.success_rate_pct, 1) + " %") : "—";
      var rateSub = (d.success_rate_pct != null)
        ? "fertig ÷ (fertig + fehlgeschlagen + abgebrochen)"
        : "keine fertigen, fehlgeschlagenen oder abgebrochenen Drucke im Zeitraum";
      html += kpi("Erfolgsquote", rateValue, esc(rateSub));

      html += kpi("Gesamtdruckzeit",
        d.total_duration_min != null ? esc(fmt.durationMin(d.total_duration_min)) : "—",
        "davon fertige Drucke: " + esc(d.finished_duration_min != null ? fmt.durationMin(d.finished_duration_min) : "—"));

      html += kpi("Ø Dauer (fertig)",
        d.avg_duration_min != null ? esc(fmt.durationMin(d.avg_duration_min)) : "—",
        "über fertige Drucke mit bekannter Dauer");

      var totalG = (f.total_g != null) ? esc(fmt.num(f.total_g, 1) + " g") : "—";
      var booked = Number(f.booked_entries || 0);
      var filSub;
      if (booked > 0) {
        filSub = "aus " + esc(fmt.int(booked)) + (booked === 1 ? " gebuchten Verbrauch" : " gebuchten Verbräuchen") +
          ((f.total_g == null) ? " (Menge unbekannt)" : "");
      } else {
        filSub = "keine gebuchten Verbräuche im Zeitraum";
      }
      html += kpi("Filament gesamt", totalG, filSub);

      var matCost = (co.material_cost_eur != null) ? esc(eurText(co.material_cost_eur, fmt)) : "unbekannt";
      var unknownCosts = Number(f.unknown_cost_entries || 0);
      var matCostSub = unknownCosts > 0
        ? esc(fmt.int(unknownCosts)) + (unknownCosts === 1 ? " Buchung" : " Buchungen") + " ohne bekannten Preis"
        : "aus gebuchten Verbräuchen";
      html += kpi("Materialkosten", matCost, matCostSub);

      var totalCost = (co.total_cost_eur != null) ? esc(eurText(co.total_cost_eur, fmt)) : "unbekannt";
      html += kpi("Gesamtkosten", totalCost, "Stromkosten nicht enthalten (keine Messung)");

      var avgCost = co.avg_material_cost_per_print_eur;
      html += kpi("Ø Kosten je Druck",
        (avgCost != null) ? esc(eurText(avgCost, fmt)) : "—",
        "Materialkosten; fertige Drucke mit bekanntem Spulenpreis, ohne Stromkosten");
      html += '</div>';

      var costNote = esc(co.electricity_note || "Stromkosten sind nicht verfügbar: Der Drucker liefert keine Strommessung.");
      if (co.material_cost_eur == null) {
        costNote += " Es sind keine Materialkosten bekannt.";
      } else if (unknownCosts > 0) {
        costNote += " Ohne bekannten Spulenpreis: " + esc(fmt.int(unknownCosts)) + (unknownCosts === 1 ? " Buchung" : " Buchungen") +
          " – nicht in den Kosten enthalten.";
      }
      html += '<div class="alert info st-cost-note"><b>Kostenhinweis.</b> ' + costNote + '</div>';

      var matRows = [];
      (Array.isArray(f.by_material) ? f.by_material : []).forEach(function (m) {
        matRows.push('<tr>' +
          '<td>' + esc(m.material || "Unbekannt") + '</td>' +
          '<td class="hs-num">' + esc(gramsText(m.grams, fmt)) + '</td>' +
          '<td class="hs-num">' + costCell(m.cost_eur, Number(m.unknown_cost_count || 0), fmt) + '</td>' +
        '</tr>');
      });

      var colorRows = [];
      (Array.isArray(f.by_color) ? f.by_color : []).forEach(function (col) {
        var hex = safeColor(col.color_hex);
        colorRows.push('<tr>' +
          '<td><span class="hs-swatch' + (hex ? "" : " none") + '"' + (hex ? ' style="background:' + hex + '"' : "") + '></span>' +
            esc(col.color_name || "ohne Namen") +
            (hex ? ' <span class="hs-hex">' + esc(hex) + '</span>' : "") +
          '</td>' +
          '<td class="hs-num">' + esc(gramsText(col.grams, fmt)) + '</td>' +
        '</tr>');
      });

      var makerRows = [];
      (Array.isArray(f.by_manufacturer) ? f.by_manufacturer : []).forEach(function (m) {
        makerRows.push('<tr>' +
          '<td>' + esc(m.manufacturer || "Unbekannt") + '</td>' +
          '<td class="hs-num">' + esc(gramsText(m.grams, fmt)) + '</td>' +
          '<td class="hs-num">' + costCell(m.cost_eur, Number(m.unknown_cost_count || 0), fmt) + '</td>' +
        '</tr>');
      });

      var emptyText = "Keine gebuchten Verbräuche im Zeitraum.";
      html += '<div class="grid st-tables">' +
        tableCard("Nach Material", '<th>Material</th><th class="hs-num">Gramm</th><th class="hs-num">Kosten</th>', matRows, emptyText) +
        tableCard("Nach Farbe", '<th>Farbe</th><th class="hs-num">Gramm</th>', colorRows, emptyText) +
        tableCard("Nach Hersteller", '<th>Hersteller</th><th class="hs-num">Gramm</th><th class="hs-num">Kosten</th>', makerRows, emptyText) +
      '</div>';

      if (Array.isArray(d.notes) && d.notes.length) {
        html += '<ul class="st-notes">' +
          d.notes.map(function (n) { return '<li>' + esc(n) + '</li>'; }).join("") +
          '</ul>';
      }

      box.innerHTML = html;
    }
  };

  KOBRA.registerView(view);
})();
