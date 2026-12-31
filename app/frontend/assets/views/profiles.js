/* KOBRA S1 Control Center – Materialprofile (Welle 5)
 * Richtwerte für Düse, Bett und Trocknung. Standardprofile bearbeiten und
 * zurücksetzen, eigene Profile anlegen und löschen.
 * Nutzt /api/profiles; alle Texte werden maskiert.
 */
(function () {
  "use strict";
  var KOBRA = window.KOBRA;
  var CSS_HREF = "/assets/templates.css";

  function ensureCss() {
    if (document.querySelector('link[data-kobra-css="templates"], link[href="/assets/templates.css"]')) return;
    var l = document.createElement("link");
    l.rel = "stylesheet";
    l.href = CSS_HREF;
    l.setAttribute("data-kobra-css", "templates");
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

  function tempText(v, fmt) {
    return (v === null || v === undefined) ? "unbekannt" : fmt.num(v, 0) + " °C";
  }

  function hoursText(v, fmt) {
    if (v === null || v === undefined) return null;
    var n = Number(v);
    if (!isFinite(n)) return null;
    return fmt.num(n, Math.round(n) === n ? 0 : 1) + " Std.";
  }

  function inputValue(v) {
    return (v === null || v === undefined) ? "" : String(v);
  }

  var view = {
    id: "profiles",
    title: "Materialprofile",
    group: "Material & Dateien",
    stage: 3,

    mount: function (el, ctx) {
      var self = this;
      ensureCss();
      this._el = el;
      this._ctx = ctx;
      this._profiles = [];
      this._disclaimer = "";
      this._loaded = false;
      this._loading = false;
      this._queuedLoad = false;
      this._busy = false;
      this._modalEl = null;
      this._modalKey = null;

      this._onClick = function (ev) { self._handleClick(ev); };
      el.addEventListener("click", this._onClick);
      this._buildSkeleton();
      this._load(true);
    },

    unmount: function () {
      this._closeModal();
      if (this._el) this._el.removeEventListener("click", this._onClick);
      this._el = null;
      this._ctx = null;
      this._profiles = [];
      this._modalEl = null;
    },

    /* ------------------------------------------------------------ Skeleton */
    _buildSkeleton: function () {
      this._el.innerHTML =
        '<div class="page-head"><div><h1>Materialprofile</h1>' +
          '<p>Richtwerte für Düse, Bett und Trocknung je Material. Eigene Profile ergänzen oder Standardprofile anpassen – die Werte sind Orientierung, keine Herstellergarantie.</p></div>' +
          '<div class="stamp">Kobra S1 Control Center · Welle 5</div></div>' +
        '<div id="prf-alert"></div>' +
        '<div class="alert info" id="prf-disclaimer" role="note"></div>' +
        '<div class="tpl-toolbar">' +
          '<button class="btn primary small" type="button" data-prf="new">Neues Profil</button>' +
          '<button class="btn small" type="button" data-prf="refresh">Aktualisieren</button>' +
          '<span class="hint" id="prf-count"></span>' +
        '</div>' +
        '<div id="prf-list"></div>';
    },

    /* --------------------------------------------------------------- Laden */
    _load: async function (silent) {
      if (!this._el) return;
      if (this._loading) { this._queuedLoad = true; return; }
      this._loading = true;
      try {
        var res = await this._ctx.api.get("/api/profiles");
        if (!this._el) return;
        this._profiles = (res && Array.isArray(res.profiles)) ? res.profiles : [];
        this._disclaimer = (res && typeof res.disclaimer === "string") ? res.disclaimer : "";
        this._loaded = true;
        this._renderAll();
      } catch (err) {
        if (!this._el) return;
        var msg = errMsg(err, "Materialprofile konnten nicht geladen werden.");
        if (!this._loaded) this._renderError(msg);
        else if (!silent && this._ctx) this._ctx.toast(msg);
      } finally {
        this._loading = false;
        if (this._queuedLoad && this._el) {
          this._queuedLoad = false;
          this._load(true);
        }
      }
    },

    _renderError: function (msg) {
      if (!this._el) return;
      var alert = this._el.querySelector("#prf-alert");
      if (alert) {
        alert.innerHTML =
          '<div class="alert warn" role="alert"><b>Materialprofile nicht verfügbar.</b> ' + esc(msg) +
          ' <button class="btn small" type="button" data-prf="retry">Erneut versuchen</button></div>';
      }
      var list = this._el.querySelector("#prf-list");
      if (list) list.innerHTML = "";
      var count = this._el.querySelector("#prf-count");
      if (count) count.textContent = "";
    },

    /* ------------------------------------------------------------- Rendern */
    _renderAll: function () {
      if (!this._el) return;
      var alert = this._el.querySelector("#prf-alert");
      if (alert) alert.innerHTML = "";
      var disc = this._el.querySelector("#prf-disclaimer");
      if (disc) {
        disc.innerHTML = this._disclaimer
          ? '<b>Richtwerte.</b> ' + esc(this._disclaimer)
          : '<b>Richtwerte.</b> Herstellerangaben der Spule prüfen – die Profile sind Orientierung, keine Garantie.';
      }
      var count = this._el.querySelector("#prf-count");
      if (count) {
        count.textContent = this._profiles.length
          ? this._profiles.length + (this._profiles.length === 1 ? " Profil" : " Profile")
          : "";
      }
      var list = this._el.querySelector("#prf-list");
      if (!list) return;
      if (!this._profiles.length) {
        list.innerHTML = '<p class="na-text">Keine Materialprofile vorhanden. Mit „Neues Profil“ ein eigenes Profil anlegen.</p>';
        return;
      }
      list.innerHTML = '<div class="prf-list">' + this._profiles.map(this._card, this).join("") + '</div>';
    },

    _val: function (label, value) {
      return '<div class="prf-val"><span>' + esc(label) + '</span><b>' + esc(value) + '</b></div>';
    },

    _dryingText: function (p) {
      var fmt = this._ctx.fmt;
      var bits = [];
      if (p.drying_temp_c !== null && p.drying_temp_c !== undefined) bits.push(fmt.num(p.drying_temp_c, 0) + " °C");
      var h = hoursText(p.drying_hours, fmt);
      if (h) bits.push(h);
      return bits.length ? bits.join(" · ") : "unbekannt";
    },

    _maxText: function (p) {
      var fmt = this._ctx.fmt;
      var bits = [];
      if (p.max_nozzle_temp_c !== null && p.max_nozzle_temp_c !== undefined) bits.push("Düse " + fmt.num(p.max_nozzle_temp_c, 0) + " °C");
      if (p.max_bed_temp_c !== null && p.max_bed_temp_c !== undefined) bits.push("Bett " + fmt.num(p.max_bed_temp_c, 0) + " °C");
      return bits.length ? bits.join(" · ") : "unbekannt";
    },

    _card: function (p) {
      var fmt = this._ctx.fmt;
      var id = Number(p.id);
      return '<article class="prf-card">' +
        '<div class="prf-head">' +
          '<b class="prf-name">' + esc(p.material) + '</b>' +
          (p.is_builtin
            ? '<span class="status-pill hot">Standard</span>'
            : '<span class="status-pill muted">Eigenes Profil</span>') +
        '</div>' +
        '<div class="prf-vals">' +
          this._val("Düse", tempText(p.nozzle_temp_c, fmt)) +
          this._val("Bett", tempText(p.bed_temp_c, fmt)) +
          this._val("Trocknung", this._dryingText(p)) +
          this._val("Maximalwerte", this._maxText(p)) +
        '</div>' +
        (p.notes ? '<p class="prf-note">' + esc(p.notes) + '</p>' : '') +
        '<div class="btn-row prf-actions">' +
          '<button class="btn small" type="button" data-prf="edit" data-id="' + id + '">Bearbeiten</button>' +
          (p.is_builtin
            ? '<button class="btn small" type="button" data-prf="reset" data-id="' + id + '">Zurücksetzen</button>'
            : '<button class="btn small danger" type="button" data-prf="delete" data-id="' + id + '">Löschen</button>') +
        '</div>' +
      '</article>';
    },

    /* ----------------------------------------------------------- Ereignisse */
    _handleClick: function (ev) {
      var t = ev.target && ev.target.closest ? ev.target.closest("[data-prf]") : null;
      if (!t || !this._el || !this._el.contains(t) || t.disabled) return;
      var act = t.getAttribute("data-prf");
      var id = t.getAttribute("data-id") != null ? Number(t.getAttribute("data-id")) : null;
      if (act === "retry") { this._load(false); return; }
      if (act === "refresh") { this._load(false); return; }
      if (act === "new") { this._openForm(null); return; }
      if (id == null) return;
      var p = this._findProfile(id);
      if (!p) { if (this._ctx) this._ctx.toast("Materialprofil nicht gefunden."); this._load(true); return; }
      if (act === "edit") { this._openForm(p); return; }
      if (act === "reset") { this._openReset(p); return; }
      if (act === "delete") { this._openDelete(p); return; }
    },

    _findProfile: function (id) {
      for (var i = 0; i < this._profiles.length; i++) {
        if (Number(this._profiles[i].id) === Number(id)) return this._profiles[i];
      }
      return null;
    },

    /* ---------------------------------------------------------- Formulare */
    _field: function (id, label, ctrl, full) {
      return '<label class="tpl-field' + (full ? " full" : "") + '" for="' + id + '"><span>' + label + '</span>' + ctrl + '</label>';
    },

    _numValue: function (box, id, kind) {
      var raw = String(box.querySelector("#" + id).value || "").trim();
      if (raw === "") return null;
      var n = Number(raw.replace(",", "."));
      if (kind === "temp") {
        if (!isFinite(n) || Math.floor(n) !== n || n < 0 || n > 500) {
          throw new Error("Temperatur muss eine Zahl zwischen 0 und 500 sein.");
        }
        return n;
      }
      if (!isFinite(n) || n <= 0 || n > 200) {
        throw new Error("Trocknungsdauer muss größer als 0 sein.");
      }
      return n;
    },

    _openForm: function (profile) {
      var self = this;
      var editing = !!profile;
      var p = profile || {};
      var builtin = !!(editing && p.is_builtin);
      var body =
        '<form id="prf-form" novalidate class="tpl-form-grid" autocomplete="off">' +
          this._field("prf-f-material", "Material *",
            '<input type="text" id="prf-f-material" maxlength="60" value="' + esc(p.material || "") + '" placeholder="z. B. PLA"' +
              (builtin ? ' disabled title="Material von Standardprofilen kann nicht geändert werden."' : '') + '>', true) +
          this._field("prf-f-nozzle", "Düse (°C)",
            '<input type="number" id="prf-f-nozzle" min="0" max="500" step="1" inputmode="numeric" value="' + esc(inputValue(p.nozzle_temp_c)) + '" placeholder="unbekannt">') +
          this._field("prf-f-bed", "Bett (°C)",
            '<input type="number" id="prf-f-bed" min="0" max="500" step="1" inputmode="numeric" value="' + esc(inputValue(p.bed_temp_c)) + '" placeholder="unbekannt">') +
          this._field("prf-f-dry-temp", "Trocknungstemperatur (°C)",
            '<input type="number" id="prf-f-dry-temp" min="0" max="500" step="1" inputmode="numeric" value="' + esc(inputValue(p.drying_temp_c)) + '" placeholder="unbekannt">') +
          this._field("prf-f-dry-hours", "Trocknungsdauer (Std.)",
            '<input type="number" id="prf-f-dry-hours" min="0" max="200" step="any" inputmode="decimal" value="' + esc(inputValue(p.drying_hours)) + '" placeholder="unbekannt">') +
          this._field("prf-f-max-nozzle", "Max. Düsentemperatur (°C)",
            '<input type="number" id="prf-f-max-nozzle" min="0" max="500" step="1" inputmode="numeric" value="' + esc(inputValue(p.max_nozzle_temp_c)) + '" placeholder="unbekannt">') +
          this._field("prf-f-max-bed", "Max. Betttemperatur (°C)",
            '<input type="number" id="prf-f-max-bed" min="0" max="500" step="1" inputmode="numeric" value="' + esc(inputValue(p.max_bed_temp_c)) + '" placeholder="unbekannt">') +
          this._field("prf-f-notes", "Notiz",
            '<textarea id="prf-f-notes" maxlength="2000" placeholder="optional">' + esc(p.notes || "") + '</textarea>', true) +
        '</form>' +
        '<p class="tpl-inline-hint">Leere Felder bedeuten „unbekannt“ – es wird kein 0-Wert gespeichert.' +
          (builtin ? ' Der Materialname eines Standardprofils bleibt fest.' : '') + '</p>';

      var modal = this._modal({
        title: editing ? ("Profil " + p.material + " bearbeiten") : "Neues Materialprofil",
        bodyHtml: body,
        okLabel: editing ? "Speichern" : "Profil anlegen",
        onOk: async function (box) {
          var materialEl = box.querySelector("#prf-f-material");
          var material = materialEl ? materialEl.value.trim() : "";
          if (!builtin && !material) throw new Error("Material fehlt.");
          var payload = {
            nozzle_temp_c: self._numValue(box, "prf-f-nozzle", "temp"),
            bed_temp_c: self._numValue(box, "prf-f-bed", "temp"),
            drying_temp_c: self._numValue(box, "prf-f-dry-temp", "temp"),
            drying_hours: self._numValue(box, "prf-f-dry-hours", "hours"),
            max_nozzle_temp_c: self._numValue(box, "prf-f-max-nozzle", "temp"),
            max_bed_temp_c: self._numValue(box, "prf-f-max-bed", "temp"),
            notes: (box.querySelector("#prf-f-notes").value || "").trim() || null
          };
          if (!builtin) payload.material = material;
          if (editing) {
            await self._ctx.api.put("/api/profiles/" + Number(p.id), payload);
            if (!self._el) return true;
            self._ctx.toast("Materialprofil gespeichert.");
          } else {
            await self._ctx.api.post("/api/profiles", payload);
            if (!self._el) return true;
            self._ctx.toast("Materialprofil angelegt.");
          }
          await self._load(true);
          return true;
        }
      });
      var form = modal.box.querySelector("#prf-form");
      if (form && modal.okBtn) {
        form.addEventListener("submit", function (ev) {
          ev.preventDefault();
          if (!modal.okBtn.disabled) modal.okBtn.click();
        });
      }
    },

    _openReset: function (p) {
      var self = this;
      this._modal({
        title: "Standardprofil zurücksetzen?",
        bodyHtml: '<p>Das Profil <b>' + esc(p.material) + '</b> wird auf die mitgelieferten Standardwerte zurückgesetzt.</p>' +
          '<p class="tpl-inline-hint">Eigene Änderungen an diesem Profil gehen verloren. Eigene Profile bleiben unberührt.</p>',
        okLabel: "Zurücksetzen",
        onOk: async function () {
          await self._ctx.api.post("/api/profiles/" + Number(p.id) + "/reset");
          if (!self._el) return true;
          self._ctx.toast("Standardwerte wiederhergestellt.");
          await self._load(true);
          return true;
        }
      });
    },

    _openDelete: function (p) {
      var self = this;
      this._modal({
        title: "Materialprofil löschen?",
        bodyHtml: '<p>Das eigene Profil <b>' + esc(p.material) + '</b> wird gelöscht. Das lässt sich nicht rückgängig machen.</p>' +
          '<p class="tpl-inline-hint">Bestehende Spulen und Drucke behalten ihre Materialangabe.</p>',
        okLabel: "Löschen",
        danger: true,
        onOk: async function () {
          var res = await self._ctx.api.del("/api/profiles/" + Number(p.id));
          if (!self._el) return true;
          self._ctx.toast((res && res.message) ? res.message : "Materialprofil gelöscht.");
          await self._load(true);
          return true;
        }
      });
    },

    /* -------------------------------------------------------------- Dialog */
    _modal: function (opts) {
      var self = this;
      this._closeModal();
      var m = document.createElement("div");
      m.className = "tpl-modal";
      m.innerHTML =
        '<div class="tpl-modal-back" data-prf-cancel></div>' +
        '<div class="tpl-modal-box' + (opts.wide ? " wide" : "") + '" role="dialog" aria-modal="true" aria-labelledby="prf-modal-title">' +
          '<div class="tpl-modal-head"><h3 id="prf-modal-title">' + esc(opts.title || "Materialprofil") + '</h3>' +
            '<button class="btn ghost small" type="button" data-prf-cancel aria-label="Schließen">✕</button></div>' +
          '<div class="tpl-modal-body">' + (opts.bodyHtml || "") +
            '<p class="tpl-form-error" id="prf-form-err" role="alert" hidden></p></div>' +
          '<div class="tpl-modal-actions"></div>' +
        '</div>';
      var box = m.querySelector(".tpl-modal-box");
      var actions = m.querySelector(".tpl-modal-actions");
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
        okBtn.textContent = opts.okLabel;
        okBtn.addEventListener("click", async function () {
          if (!opts.onOk || okBtn.disabled) return;
          okBtn.disabled = true;
          var errBox = box.querySelector("#prf-form-err");
          if (errBox) { errBox.hidden = true; errBox.textContent = ""; }
          try {
            var res = await opts.onOk(box, close);
            if (res !== false) close();
          } catch (err) {
            if (errBox) {
              errBox.textContent = errMsg(err, "Aktion fehlgeschlagen.");
              errBox.hidden = false;
              if (errBox.scrollIntoView) {
                try { errBox.scrollIntoView({ block: "nearest" }); } catch (e) { /* egal */ }
              }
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
        var t = ev.target && ev.target.closest ? ev.target.closest("[data-prf-cancel]") : null;
        if (t) close();
      });
      this._modalKey = function (ev) {
        if (ev.key === "Escape") { ev.preventDefault(); close(); }
      };
      document.addEventListener("keydown", this._modalKey);
      document.body.appendChild(m);
      this._modalEl = m;
      try {
        var focusEl = box.querySelector("textarea, input:not([disabled]), select") || okBtn;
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
