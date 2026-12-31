/* KOBRA S1 Control Center – Vorlagen (Welle 5)
 * Favoriten, eigene Notizen, meistgedruckte und zuletzt gedruckte Dateien.
 * Nutzt GET /api/templates und PUT /api/files/{id}; alle Texte werden maskiert.
 */
(function () {
  "use strict";
  var KOBRA = window.KOBRA;
  var CSS_HREF = "/assets/templates.css";

  var STATUS = {
    finished: { label: "fertig", cls: "ok" },
    failed: { label: "fehlgeschlagen", cls: "bad" },
    cancelled: { label: "abgebrochen", cls: "muted" },
    tracked: { label: "mitprotokolliert", cls: "muted" }
  };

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

  function safePreview(url, id) {
    var expected = "/api/files/" + Number(id) + "/preview";
    return String(url || "") === expected ? expected : null;
  }

  function plural(n, one, many) {
    return Number(n) === 1 ? one : many;
  }

  var view = {
    id: "templates",
    title: "Vorlagen",
    group: "Material & Dateien",
    stage: 3,

    mount: function (el, ctx) {
      var self = this;
      ensureCss();
      this._el = el;
      this._ctx = ctx;
      this._data = null;
      this._loaded = false;
      this._loading = false;
      this._queuedLoad = false;
      this._busy = false;
      this._modalEl = null;
      this._modalKey = null;

      this._onClick = function (ev) { self._handleClick(ev); };
      this._onError = function (ev) { self._handleMediaError(ev); };
      el.addEventListener("click", this._onClick);
      el.addEventListener("error", this._onError, true);
      this._buildSkeleton();
      this._load(true);
    },

    unmount: function () {
      this._closeModal();
      if (this._el) {
        this._el.removeEventListener("click", this._onClick);
        this._el.removeEventListener("error", this._onError, true);
      }
      this._el = null;
      this._ctx = null;
      this._data = null;
      this._modalEl = null;
    },

    /* ------------------------------------------------------------ Skeleton */
    _buildSkeleton: function () {
      this._el.innerHTML =
        '<div class="page-head"><div><h1>Vorlagen</h1>' +
          '<p>Favoriten, eigene Notizen sowie zuletzt und häufig gedruckte Dateien – schnell wieder in die Warteschlange.</p></div>' +
          '<div class="stamp">Kobra S1 Control Center · Welle 5</div></div>' +
        '<div id="tpl-alert"></div>' +
        '<div class="tpl-toolbar">' +
          '<button class="btn small" type="button" data-tpl="refresh">Aktualisieren</button>' +
          '<span class="hint" id="tpl-status" role="status"></span>' +
        '</div>' +
        '<div class="grid">' +
          '<article class="card c12">' +
            '<div class="card-head"><h2>Favoriten</h2><span class="hint" id="tpl-fav-count"></span></div>' +
            '<div id="tpl-favorites"></div>' +
          '</article>' +
          '<article class="card c12">' +
            '<div class="card-head"><h2>Eigene Notizen</h2><span class="hint" id="tpl-note-count"></span></div>' +
            '<div id="tpl-noted"></div>' +
          '</article>' +
          '<article class="card c6">' +
            '<div class="card-head"><h2>Meistgedruckt</h2><span class="hint">Top 10</span></div>' +
            '<div id="tpl-frequent"></div>' +
          '</article>' +
          '<article class="card c6">' +
            '<div class="card-head"><h2>Zuletzt gedruckt</h2><span class="hint">letzte 10</span></div>' +
            '<div id="tpl-recent"></div>' +
          '</article>' +
        '</div>' +
        '<div id="tpl-notes"></div>';
    },

    /* --------------------------------------------------------------- Laden */
    _load: async function (silent) {
      if (!this._el) return;
      if (this._loading) { this._queuedLoad = true; return; }
      this._loading = true;
      var status = this._el.querySelector("#tpl-status");
      if (status && !silent) status.textContent = "Lädt …";
      try {
        var res = await this._ctx.api.get("/api/templates");
        if (!this._el) return;
        this._data = (res && typeof res === "object") ? res : {};
        this._loaded = true;
        this._renderAll();
      } catch (err) {
        if (!this._el) return;
        var msg = errMsg(err, "Vorlagen konnten nicht geladen werden.");
        if (!this._loaded) this._renderError(msg);
        else if (this._ctx) this._ctx.toast(msg);
      } finally {
        this._loading = false;
        if (this._el) {
          var st = this._el.querySelector("#tpl-status");
          if (st) st.textContent = "";
        }
        if (this._queuedLoad && this._el) {
          this._queuedLoad = false;
          this._load(true);
        }
      }
    },

    _renderError: function (msg) {
      if (!this._el) return;
      var alert = this._el.querySelector("#tpl-alert");
      if (alert) {
        alert.innerHTML =
          '<div class="alert warn" role="alert"><b>Vorlagen nicht verfügbar.</b> ' + esc(msg) +
          ' <button class="btn small" type="button" data-tpl="retry">Erneut versuchen</button></div>';
      }
      ["tpl-favorites", "tpl-noted", "tpl-frequent", "tpl-recent", "tpl-notes"].forEach(function (id) {
        var box = this._el.querySelector("#" + id);
        if (box) box.innerHTML = "";
      }, this);
      ["tpl-fav-count", "tpl-note-count"].forEach(function (id) {
        var el = this._el.querySelector("#" + id);
        if (el) el.textContent = "";
      }, this);
    },

    /* ------------------------------------------------------------- Rendern */
    _renderAll: function () {
      if (!this._el || !this._data) return;
      var d = this._data;
      var alert = this._el.querySelector("#tpl-alert");
      if (alert) {
        alert.innerHTML = d.demo
          ? '<div class="alert warn" role="status"><b>Demo-Modus.</b> ' +
            'Favoriten und Notizen werden lokal gespeichert. Einträge der Druckhistorie mit Quelle „Demo“ sind simuliert und als Demo gekennzeichnet.</div>'
          : "";
      }
      var favorites = Array.isArray(d.favorites) ? d.favorites : [];
      var noted = Array.isArray(d.noted) ? d.noted : [];
      var recent = Array.isArray(d.recent) ? d.recent : [];
      var frequent = Array.isArray(d.frequent) ? d.frequent : [];

      this._setCount("tpl-fav-count", favorites.length, "Favorit", "Favoriten");
      this._setCount("tpl-note-count", noted.length, "Datei mit Notiz", "Dateien mit Notiz");

      var favBox = this._el.querySelector("#tpl-favorites");
      if (favBox) {
        if (!favorites.length) {
          favBox.innerHTML = '<p class="na-text">Noch keine Favoriten. In der Dateibibliothek eine Datei mit dem Stern markieren.</p>' +
            '<button class="btn small" type="button" data-tpl="goto-files">Zur Dateibibliothek</button>';
        } else {
          favBox.innerHTML = '<div class="tpl-file-list">' + favorites.map(this._fileCard, this).join("") + '</div>';
        }
      }

      var noteBox = this._el.querySelector("#tpl-noted");
      if (noteBox) {
        if (!noted.length) {
          noteBox.innerHTML = '<p class="na-text">Noch keine Notizen. In der Dateibibliothek bei einer Datei „Notiz“ wählen.</p>' +
            '<button class="btn small" type="button" data-tpl="goto-files">Zur Dateibibliothek</button>';
        } else {
          noteBox.innerHTML = '<div class="tpl-file-list">' + noted.map(this._fileCard, this).join("") + '</div>';
        }
      }

      var freqBox = this._el.querySelector("#tpl-frequent");
      if (freqBox) {
        freqBox.innerHTML = frequent.length
          ? '<div class="tpl-rows">' + frequent.map(function (e) { return this._printRow(e); }, this).join("") + '</div>'
          : '<p class="na-text">Noch keine Drucke in der Historie.</p>';
      }

      var recentBox = this._el.querySelector("#tpl-recent");
      if (recentBox) {
        recentBox.innerHTML = recent.length
          ? '<div class="tpl-rows">' + recent.map(function (e) { return this._printRow(e); }, this).join("") + '</div>'
          : '<p class="na-text">Noch keine Drucke in der Historie.</p>';
      }

      var notesBox = this._el.querySelector("#tpl-notes");
      var notes = Array.isArray(d.notes) ? d.notes : [];
      if (notesBox) {
        notesBox.innerHTML = notes.length
          ? '<p class="hint tpl-footnote">' + notes.map(function (n) { return esc(n); }).join(" ") + '</p>'
          : "";
      }
    },

    _setCount: function (id, n, one, many) {
      var el = this._el.querySelector("#" + id);
      if (el) el.textContent = n ? n + " " + plural(n, one, many) : "";
    },

    _fileCard: function (f) {
      var id = Number(f.id);
      var preview = safePreview(f.preview_url, id);
      var bits = [];
      bits.push('<div class="tpl-file-head"><b class="tpl-file-name">' + esc(f.filename) + '</b>' +
        (f.favorite ? '<span class="status-pill hot">Favorit</span>' : '') + '</div>');
      if (f.notes) bits.push('<p class="tpl-file-note"><span class="tpl-label">Notiz</span>' + esc(f.notes) + '</p>');
      bits.push('<div class="btn-row tpl-actions">' +
        '<button class="btn small primary" type="button" data-tpl="queue" data-id="' + id + '">In Warteschlange</button>' +
        '<button class="btn small" type="button" data-tpl="details" data-id="' + id + '">Details</button>' +
        (f.favorite ? '<button class="btn small" type="button" data-tpl="unfav" data-id="' + id + '">Favorit entfernen</button>' : '') +
        '<button class="btn small" type="button" data-tpl="note" data-id="' + id + '">' + (f.notes ? "Notiz bearbeiten" : "Notiz") + '</button>' +
        '</div>');
      return '<article class="tpl-file">' +
        '<div class="tpl-thumb">' +
          (preview
            ? '<img src="' + esc(preview) + '" alt="Vorschau von ' + esc(f.filename) + '" loading="lazy" data-tpl-preview>'
            : '<span class="tpl-thumb-none">Keine Vorschau</span>') +
        '</div>' +
        '<div class="tpl-file-main">' + bits.join("") + '</div>' +
      '</article>';
    },

    _printRow: function (e) {
      var st = STATUS[e.last_status] || { label: e.last_status || "unbekannt", cls: "muted" };
      var count = Number(e.print_count) || 0;
      var meta = esc(String(count) + " " + plural(count, "Druck", "Drucke") + " · zuletzt " + this._ctx.fmt.dateTime(e.last_printed_at)) +
        ' <span class="status-pill ' + st.cls + '">' + esc(st.label) + '</span>' +
        (e.last_source === "demo" ? ' <span class="status-pill warn">Demo</span>' : '');
      var action = e.file_id != null
        ? '<button class="btn small primary" type="button" data-tpl="queue" data-id="' + Number(e.file_id) + '">In Warteschlange</button>'
        : '<span class="hint">Datei nicht in der Bibliothek</span>';
      return '<div class="tpl-row">' +
        '<div class="tpl-row-main">' +
          '<b class="tpl-row-name">' + esc(e.filename) + '</b>' +
          '<span class="tpl-row-meta">' + meta + '</span>' +
        '</div>' +
        '<div class="tpl-row-actions">' + action + '</div>' +
      '</div>';
    },

    /* ----------------------------------------------------------- Ereignisse */
    _handleMediaError: function (ev) {
      var t = ev.target;
      if (!t || t.tagName !== "IMG" || !t.hasAttribute || !t.hasAttribute("data-tpl-preview")) return;
      var ph = document.createElement("span");
      ph.className = "tpl-thumb-none";
      ph.textContent = "Keine Vorschau";
      if (t.parentNode) t.parentNode.replaceChild(ph, t);
    },

    _handleClick: function (ev) {
      var t = ev.target && ev.target.closest ? ev.target.closest("[data-tpl]") : null;
      if (!t || !this._el || !this._el.contains(t) || t.disabled) return;
      var act = t.getAttribute("data-tpl");
      var id = t.getAttribute("data-id") != null ? Number(t.getAttribute("data-id")) : null;
      if (act === "retry") { this._load(false); return; }
      if (act === "refresh") { this._load(false); return; }
      if (act === "goto-files") { this._ctx.navigate("files"); return; }
      if (act === "queue" && id != null) { location.hash = "#/queue?add=local:" + id; return; }
      if (act === "details" && id != null) { location.hash = "#/files?file=" + id; return; }
      if (act === "unfav" && id != null) { this._setFavorite(id, false); return; }
      if (act === "note" && id != null) { this._openNote(id); return; }
    },

    /* ---------------------------------------------------------- Aktionen */
    _findFile: function (id) {
      var d = this._data || {};
      var lists = [d.favorites, d.noted];
      for (var i = 0; i < lists.length; i++) {
        var list = Array.isArray(lists[i]) ? lists[i] : [];
        for (var k = 0; k < list.length; k++) {
          if (Number(list[k].id) === Number(id)) return list[k];
        }
      }
      return null;
    },

    _setFavorite: async function (id, value) {
      if (this._busy || !this._el) return;
      this._busy = true;
      try {
        await this._ctx.api.put("/api/files/" + Number(id), { favorite: !!value });
        if (!this._el) return;
        this._ctx.toast(value ? "Als Favorit markiert." : "Favorit entfernt.");
        await this._load(true);
      } catch (err) {
        if (this._ctx && this._el) this._ctx.toast(errMsg(err, "Favorit konnte nicht geändert werden."));
      } finally {
        this._busy = false;
      }
    },

    _openNote: function (id) {
      var self = this;
      var file = this._findFile(id);
      if (!file || !this._el) return;
      var note = typeof file.notes === "string" ? file.notes : "";
      this._modal({
        title: "Notiz – " + file.filename,
        bodyHtml:
          '<label class="tpl-field" for="tpl-note-input"><span>Notiz (leer = keine Notiz)</span>' +
            '<textarea id="tpl-note-input" rows="5" maxlength="2000" placeholder="z. B. Ersatzteil, Einstellung, Besonderheit">' + esc(note) + '</textarea></label>' +
          '<p class="tpl-inline-hint">Maximal 2000 Zeichen. Die Notiz wird nur lokal in der Bibliothek gespeichert.</p>',
        okLabel: "Speichern",
        onOk: async function (box) {
          var ta = box.querySelector("#tpl-note-input");
          var value = ta ? ta.value.trim() : "";
          await self._ctx.api.put("/api/files/" + Number(file.id), { notes: value ? value : null });
          if (!self._el) return true;
          self._ctx.toast("Notiz gespeichert.");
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
        '<div class="tpl-modal-back" data-tpl-cancel></div>' +
        '<div class="tpl-modal-box" role="dialog" aria-modal="true" aria-labelledby="tpl-modal-title">' +
          '<div class="tpl-modal-head"><h3 id="tpl-modal-title">' + esc(opts.title || "Vorlage") + '</h3>' +
            '<button class="btn ghost small" type="button" data-tpl-cancel aria-label="Schließen">✕</button></div>' +
          '<div class="tpl-modal-body">' + (opts.bodyHtml || "") +
            '<p class="tpl-form-error" id="tpl-form-err" role="alert" hidden></p></div>' +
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
          var errBox = box.querySelector("#tpl-form-err");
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
        var t = ev.target && ev.target.closest ? ev.target.closest("[data-tpl-cancel]") : null;
        if (t) close();
      });
      this._modalKey = function (ev) {
        if (ev.key === "Escape") { ev.preventDefault(); close(); }
      };
      document.addEventListener("keydown", this._modalKey);
      document.body.appendChild(m);
      this._modalEl = m;
      try {
        var focusEl = box.querySelector("textarea, input, select") || okBtn;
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
