/* KOBRA S1 Control Center – Wartungsplaner (Welle 5)
 * Aufgaben mit optionalen Intervallen (Druckstunden und/oder Tage), Verlauf
 * und manuellem Buchen. Gezählt wird aus der Druckhistorie dieser App.
 * Keine erfundenen Herstellerintervalle: Standardaufgaben starten ohne Intervall.
 */
(function () {
  "use strict";
  var KOBRA = window.KOBRA;
  var CSS_HREF = "/assets/comfort.css";

  var STATUS = {
    due: { label: "Fällig", cls: "warn", dot: "warn" },
    ok: { label: "OK", cls: "ok", dot: "ok" },
    unconfigured: { label: "Kein Intervall", cls: "muted", dot: "" }
  };

  function ensureCss() {
    if (document.querySelector('link[data-kobra-css="comfort"], link[href="/assets/comfort.css"]')) return;
    var l = document.createElement("link");
    l.rel = "stylesheet";
    l.href = CSS_HREF;
    l.setAttribute("data-kobra-css", "comfort");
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

  function isNum(v) {
    return typeof v === "number" && isFinite(v);
  }

  function intText(v) {
    return isNum(v) ? String(Math.round(v)) : "—";
  }

  function statusInfo(s) {
    return STATUS[s] || { label: s ? String(s) : "Unbekannt", cls: "muted", dot: "" };
  }

  function intervalText(t) {
    var parts = [];
    if (isNum(t.interval_hours)) parts.push("alle " + fmtNum(t.interval_hours, 2) + " Std.");
    if (isNum(t.interval_days)) parts.push("alle " + String(t.interval_days) + (t.interval_days === 1 ? " Tag" : " Tage"));
    return parts.length ? parts.join(" · ") : "kein Intervall";
  }

  var _fmtRef = null;
  function fmtNum(v, digits) {
    if (_fmtRef) return _fmtRef.num(v, digits);
    return String(v);
  }

  function setFormError(box, msg) {
    var e = box ? box.querySelector(".cf-form-error") : null;
    if (!e) return;
    if (msg) { e.textContent = msg; e.hidden = false; }
    else { e.textContent = ""; e.hidden = true; }
  }

  var view = {
    id: "maintenance",
    title: "Wartung",
    group: "Wartung & Komfort",
    stage: 3,

    mount: function (el, ctx) {
      var self = this;
      ensureCss();
      this._el = el;
      this._ctx = ctx;
      _fmtRef = ctx.fmt;
      this._data = null;
      this._loaded = false;
      this._loading = false;
      this._queued = false;
      this._modalEl = null;
      this._modalKey = null;
      this._lastFocus = null;
      this._pollTimer = null;

      this._onClick = function (ev) { self._handleClick(ev); };
      this._onSubmit = function (ev) {
        if (ev.target && ev.target.closest && ev.target.closest(".cf-modal")) ev.preventDefault();
      };
      el.addEventListener("click", this._onClick);
      el.addEventListener("submit", this._onSubmit);

      this._buildSkeleton();
      this._load(true);
      this._pollTimer = setInterval(function () { self._poll(); }, 20000);
    },

    unmount: function () {
      this._closeModal();
      if (this._pollTimer) { clearInterval(this._pollTimer); this._pollTimer = null; }
      if (this._el) {
        this._el.removeEventListener("click", this._onClick);
        this._el.removeEventListener("submit", this._onSubmit);
      }
      this._el = null;
      this._ctx = null;
      this._data = null;
      this._modalEl = null;
      _fmtRef = null;
    },

    /* ------------------------------------------------------------ Skeleton */
    _buildSkeleton: function () {
      this._el.innerHTML =
        '<div class="page-head"><div><h1>Wartung</h1>' +
          '<p>Wartungsaufgaben mit optionalen Intervallen nach Druckstunden und/oder Tagen. Gezählt werden abgeschlossene, fehlgeschlagene und abgebrochene Drucke aus der Druckhistorie dieser App.</p></div>' +
          '<div class="stamp">Kobra S1 Control Center · Welle 5</div></div>' +
        '<div id="mt-alert"></div>' +
        '<div class="cf-kpis" id="mt-summary"></div>' +
        '<article class="card">' +
          '<div class="cf-head-row"><h2>Wartungsaufgaben</h2>' +
            '<button class="btn primary small" type="button" data-mt="new">Neue Wartung</button></div>' +
          '<p class="hint" id="mt-note" style="margin:0 0 12px"></p>' +
          '<div id="mt-tasks"><p class="hint">Lade Wartung …</p></div>' +
        '</article>' +
        '<div id="mt-modal-root"></div>';
    },

    /* --------------------------------------------------------------- Laden */
    _load: async function (silent) {
      if (!this._el) return;
      if (this._loading) { this._queued = true; return; }
      this._loading = true;
      try {
        var data = await this._ctx.api.get("/api/maintenance");
        if (!this._el) return;
        this._data = (data && Array.isArray(data.tasks)) ? data : null;
        this._loaded = !!this._data;
        if (this._data) this._render();
        else if (!silent) this._ctx.toast("Wartungsdaten konnten nicht gelesen werden.");
      } catch (err) {
        if (!this._el) return;
        var msg = errMsg(err, "Wartung konnte nicht geladen werden.");
        if (!this._loaded) this._renderError(msg);
        else if (!silent) this._ctx.toast(msg);
      } finally {
        this._loading = false;
        if (this._queued && this._el) {
          this._queued = false;
          this._load(true);
        }
      }
    },

    _poll: function () {
      if (!this._el || !this._ctx) return;
      if (!this._loaded || this._loading || this._modalEl) return;
      this._load(true);
    },

    /* ------------------------------------------------------------ Rendern */
    _renderError: function (msg) {
      if (!this._el) return;
      var alert = this._el.querySelector("#mt-alert");
      if (alert) {
        alert.innerHTML =
          '<div class="alert warn" role="alert"><b>Wartung nicht verfügbar.</b> ' + esc(msg) +
          ' <button class="btn small" type="button" data-mt="retry">Erneut versuchen</button></div>';
      }
      var sum = this._el.querySelector("#mt-summary");
      if (sum) sum.innerHTML = "";
      var note = this._el.querySelector("#mt-note");
      if (note) note.textContent = "";
      var tasks = this._el.querySelector("#mt-tasks");
      if (tasks) tasks.innerHTML = "";
    },

    _render: function () {
      if (!this._el || !this._data) return;
      var alert = this._el.querySelector("#mt-alert");
      if (alert) alert.innerHTML = "";
      var note = this._el.querySelector("#mt-note");
      if (note) note.textContent = this._data.counters_note ? String(this._data.counters_note) : "";
      this._renderSummary();
      this._renderTasks();
    },

    _renderSummary: function () {
      var sum = this._el ? this._el.querySelector("#mt-summary") : null;
      if (!sum) return;
      var s = (this._data && this._data.summary && typeof this._data.summary === "object") ? this._data.summary : {};
      var total = isNum(s.total) ? s.total : null;
      var due = isNum(s.due_count) ? s.due_count : null;
      var configured = isNum(s.configured_count) ? s.configured_count : null;
      var unconfigured = isNum(s.unconfigured_count) ? s.unconfigured_count : null;
      if (total === null && due === null && configured === null && unconfigured === null) {
        sum.innerHTML = "";
        return;
      }
      sum.innerHTML =
        '<div class="cf-kpi"><span>Aufgaben gesamt</span><b>' + esc(total === null ? "—" : String(total)) + '</b>' +
          '<small>in der Wartungsliste</small></div>' +
        '<div class="cf-kpi ' + (due === null ? "muted" : due > 0 ? "warn" : "ok") + '"><span>Fällig</span><b>' +
          esc(due === null ? "—" : String(due)) + '</b><small>' +
          esc(due === null ? "unbekannt" : due > 0 ? "jetzt erledigen" : "nichts überfällig") + '</small></div>' +
        '<div class="cf-kpi"><span>Mit Intervall</span><b>' + esc(configured === null ? "—" : String(configured)) + '</b>' +
          '<small>Fälligkeit wird berechnet</small></div>' +
        '<div class="cf-kpi muted"><span>Ohne Intervall</span><b>' + esc(unconfigured === null ? "—" : String(unconfigured)) + '</b>' +
          '<small>nur Erinnerung, keine Fälligkeit</small></div>';
    },

    _renderTasks: function () {
      var box = this._el ? this._el.querySelector("#mt-tasks") : null;
      if (!box) return;
      var tasks = (this._data && Array.isArray(this._data.tasks)) ? this._data.tasks : [];
      if (!tasks.length) {
        box.innerHTML = '<div class="cf-empty"><b>Noch keine Wartungsaufgaben.</b>' +
          '<p>Lege mit „Neue Wartung“ eine eigene Aufgabe an.</p></div>';
        return;
      }
      var html = '<div class="cf-list">';
      tasks.forEach(function (t) { html += this._taskHtml(t); }, this);
      html += '</div>';
      box.innerHTML = html;
    },

    _taskHtml: function (t) {
      var fmt = this._ctx.fmt;
      var st = statusInfo(t.status);
      var never = !t.last_done_at;
      var facts = [];

      facts.push(
        '<div class="cf-fact"><span>Letzte Wartung</span><b>' +
          esc(never ? "noch nie" : fmt.dateTime(t.last_done_at)) + '</b>' +
          (never ? '<small>Zählung seit Beginn der Aufzeichnung</small>' : '') +
        '</div>'
      );

      facts.push(
        '<div class="cf-fact"><span>Seit letzter Wartung</span><b>' +
          esc(intText(t.prints_since) + " Drucke · " + (isNum(t.hours_since) ? fmt.num(t.hours_since, 2) + " Std." : "—")) +
          '</b><small>' + (never ? "alle Einträge der Druckhistorie" : "gezählt aus der Druckhistorie") + '</small></div>'
      );

      var hasInterval = isNum(t.interval_hours) || isNum(t.interval_days);
      facts.push(
        '<div class="cf-fact' + (hasInterval ? "" : " muted") + '"><span>Intervall</span><b>' +
          esc(intervalText(t)) + '</b></div>'
      );

      var dueText = "";
      if (isNum(t.hours_remaining)) dueText += "noch " + fmt.num(t.hours_remaining, 2) + " Std.";
      if (isNum(t.days_remaining)) {
        if (dueText) dueText += " · ";
        dueText += "noch " + fmt.num(t.days_remaining, 1) + " Tage";
      }
      if (t.due) dueText = "fällig";
      else if (!dueText && !t.next_due_at) dueText = "kein Zeitintervall";
      facts.push(
        '<div class="cf-fact' + (t.due ? " warn" : "") + '"><span>Nächster Termin</span><b>' +
          esc(t.next_due_at ? fmt.dateTime(t.next_due_at) : "kein Zeitintervall") +
          '</b>' + (dueText ? '<small>' + esc(dueText) + '</small>' : '') + '</div>'
      );

      var html =
        '<div class="cf-item' + (t.due ? " due" : "") + '">' +
          '<div class="cf-item-head">' +
            '<span class="cf-item-title">' + esc(t.name || "Unbenannte Wartung") + '</span>' +
            '<span class="spacer"></span>' +
            '<span class="status-pill ' + st.cls + '">' +
              (st.dot ? '<span class="dot ' + st.dot + '"></span>' : '') + esc(st.label) +
            '</span>' +
          '</div>' +
          '<div class="cf-facts">' + facts.join("") + '</div>';

      if (Array.isArray(t.due_reasons) && t.due_reasons.length) {
        html += '<p class="cf-reasons">Fällig: ' + esc(t.due_reasons.join(" · ")) + '</p>';
      }

      if (t.notes) {
        html += '<div class="cf-note"><span>Notiz</span>' + esc(t.notes) + '</div>';
      }

      if (t.last_log && t.last_log.done_at) {
        var logLine = "Letzte Buchung: " + fmt.dateTime(t.last_log.done_at) +
          " · " + intText(t.last_log.prints_since) + " Drucke · " +
          (isNum(t.last_log.hours_since) ? fmt.num(t.last_log.hours_since, 2) + " Std." : "—");
        if (t.last_log.note) logLine += " · " + String(t.last_log.note);
        html += '<p class="cf-lastlog">' + esc(logLine) + '</p>';
      }

      var id = parseInt(t.id, 10);
      html +=
          '<div class="cf-actions">' +
            '<button class="btn primary small" type="button" data-mt="done" data-id="' + esc(id) + '">Erledigt</button>' +
            '<button class="btn small" type="button" data-mt="edit" data-id="' + esc(id) + '">Bearbeiten</button>' +
            '<button class="btn small" type="button" data-mt="history" data-id="' + esc(id) + '">Verlauf</button>' +
            '<button class="btn danger small" type="button" data-mt="delete" data-id="' + esc(id) + '">Löschen</button>' +
          '</div>' +
        '</div>';
      return html;
    },

    _findTask: function (id) {
      var tasks = (this._data && Array.isArray(this._data.tasks)) ? this._data.tasks : [];
      var num = parseInt(id, 10);
      for (var i = 0; i < tasks.length; i++) {
        if (parseInt(tasks[i].id, 10) === num) return tasks[i];
      }
      return null;
    },

    /* -------------------------------------------------------------- Klicks */
    _handleClick: function (ev) {
      var t = ev.target && ev.target.closest ? ev.target.closest("[data-mt]") : null;
      if (!t || !this._el || !this._el.contains(t)) return;
      var act = t.getAttribute("data-mt");
      var id = t.getAttribute("data-id");
      if (act === "retry") {
        var alert = this._el.querySelector("#mt-alert");
        if (alert) alert.innerHTML = "";
        var tasks = this._el.querySelector("#mt-tasks");
        if (tasks) tasks.innerHTML = '<p class="hint">Lade Wartung …</p>';
        this._loaded = false;
        this._load(true);
        return;
      }
      if (act === "new") { this._openForm(null); return; }
      if (act === "done") { this._openDone(id); return; }
      if (act === "edit") { this._openForm(this._findTask(id)); return; }
      if (act === "history") { this._openHistory(id, t); return; }
      if (act === "delete") { this._openDelete(id); return; }
    },

    /* --------------------------------------------------------------- Dialog */
    _openDone: function (id) {
      var self = this;
      var task = this._findTask(id);
      if (!task) return;
      var fmt = this._ctx.fmt;
      var body =
        '<form class="cf-form" novalidate autocomplete="off">' +
          '<p>Wartung <b>' + esc(task.name || "Unbenannte Wartung") + '</b> als erledigt buchen?</p>' +
          '<p class="hint">Stand seit letzter Wartung: ' + esc(intText(task.prints_since)) + ' Drucke · ' +
            esc(isNum(task.hours_since) ? fmt.num(task.hours_since, 2) + " Std." : "—") + '. Diese Zahlen werden mit der Buchung im Verlauf gespeichert.</p>' +
          '<label class="cf-field" for="mt-done-note"><span>Notiz (optional, max. 2000 Zeichen)</span>' +
            '<textarea class="cf-input" id="mt-done-note" rows="2" maxlength="2000" placeholder="z. B. Düse gereinigt und neu eingemessen"></textarea></label>' +
          '<label class="cf-field" for="mt-done-at"><span>Datum und Uhrzeit (optional, leer = jetzt)</span>' +
            '<input class="cf-input" id="mt-done-at" type="datetime-local"></label>' +
          '<p class="hint">Ein vergangener Zeitpunkt ist erlaubt (Nachbuchen). Die Eingabe gilt in deiner lokalen Zeitzone.</p>' +
        '</form>';
      this._modal({
        title: "Wartung erledigt",
        bodyHtml: body,
        okLabel: "Als erledigt buchen",
        onOk: async function (box) {
          var payload = {};
          var noteEl = box.querySelector("#mt-done-note");
          var atEl = box.querySelector("#mt-done-at");
          var note = noteEl ? noteEl.value.trim() : "";
          if (note) payload.note = note;
          var rawAt = atEl ? atEl.value.trim() : "";
          if (rawAt) {
            var d = new Date(rawAt);
            if (isNaN(d.getTime())) throw new Error("Datum ist ungültig.");
            payload.done_at = d.toISOString();
          }
          var res = await self._ctx.api.post("/api/maintenance/tasks/" + task.id + "/done", payload);
          if (!self._el) return true;
          var name = (res && res.task && res.task.name) ? res.task.name : task.name;
          self._ctx.toast("„" + name + "“ als erledigt gebucht.");
          self._load(true);
          return true;
        }
      });
    },

    _openForm: function (task) {
      var self = this;
      var isEdit = !!task;
      var nameVal = isEdit && task.name ? String(task.name) : "";
      var hoursVal = (isEdit && isNum(task.interval_hours)) ? String(task.interval_hours) : "";
      var daysVal = (isEdit && isNum(task.interval_days)) ? String(task.interval_days) : "";
      var notesVal = (isEdit && task.notes) ? String(task.notes) : "";
      var body =
        '<form class="cf-form" novalidate autocomplete="off">' +
          '<div class="cf-form-grid">' +
            '<label class="cf-field full" for="mt-f-name"><span>Name *</span>' +
              '<input class="cf-input" id="mt-f-name" type="text" maxlength="120" value="' + esc(nameVal) + '" placeholder="z. B. Düse wechseln"></label>' +
            '<label class="cf-field" for="mt-f-hours"><span>Intervall in Druckstunden (optional)</span>' +
              '<input class="cf-input" id="mt-f-hours" type="number" min="0.01" step="0.01" inputmode="decimal" value="' + esc(hoursVal) + '" placeholder="z. B. 20"></label>' +
            '<label class="cf-field" for="mt-f-days"><span>Intervall in Tagen (optional)</span>' +
              '<input class="cf-input" id="mt-f-days" type="number" min="1" step="1" inputmode="numeric" value="' + esc(daysVal) + '" placeholder="z. B. 30"></label>' +
            '<label class="cf-field full" for="mt-f-notes"><span>Notiz (optional, max. 2000 Zeichen)</span>' +
              '<textarea class="cf-input" id="mt-f-notes" rows="3" maxlength="2000">' + esc(notesVal) + '</textarea></label>' +
          '</div>' +
          '<p class="hint">Leere Intervalle bedeuten: keine Fälligkeit. Eine Aufgabe kann nach Druckstunden, nach Tagen oder nach beidem fällig werden. Es werden keine Herstellerintervalle vorgegeben.</p>' +
        '</form>';
      this._modal({
        title: isEdit ? "Wartung bearbeiten" : "Neue Wartung",
        bodyHtml: body,
        okLabel: isEdit ? "Speichern" : "Anlegen",
        onOk: async function (box) {
          var nameEl = box.querySelector("#mt-f-name");
          var name = nameEl ? nameEl.value.trim() : "";
          if (!name) throw new Error("Name fehlt.");
          if (name.length > 120) throw new Error("Name ist zu lang (maximal 120 Zeichen).");
          var hoursRaw = box.querySelector("#mt-f-hours") ? box.querySelector("#mt-f-hours").value.trim() : "";
          var daysRaw = box.querySelector("#mt-f-days") ? box.querySelector("#mt-f-days").value.trim() : "";
          var notesEl = box.querySelector("#mt-f-notes");
          var notesText = notesEl ? notesEl.value.trim() : "";
          var payload = { name: name, notes: notesText ? notesText : null };
          if (hoursRaw === "") {
            payload.interval_hours = null;
          } else {
            var h = Number(hoursRaw.replace(",", "."));
            if (!isFinite(h) || h <= 0) throw new Error("Stunden-Intervall muss größer als 0 sein.");
            payload.interval_hours = h;
          }
          if (daysRaw === "") {
            payload.interval_days = null;
          } else {
            if (!/^\d+$/.test(daysRaw) || Number(daysRaw) <= 0) {
              throw new Error("Tage-Intervall muss eine ganze Zahl größer als 0 sein.");
            }
            payload.interval_days = parseInt(daysRaw, 10);
          }
          if (isEdit) {
            await self._ctx.api.put("/api/maintenance/tasks/" + task.id, payload);
            if (!self._el) return true;
            self._ctx.toast("Wartung gespeichert.");
          } else {
            await self._ctx.api.post("/api/maintenance/tasks", payload);
            if (!self._el) return true;
            self._ctx.toast("Wartung angelegt.");
          }
          self._load(true);
          return true;
        }
      });
    },

    _openHistory: async function (id, btn) {
      var self = this;
      if (btn) btn.disabled = true;
      var detail = null;
      try {
        detail = await this._ctx.api.get("/api/maintenance/tasks/" + parseInt(id, 10));
      } catch (err) {
        if (this._el && this._ctx) this._ctx.toast(errMsg(err, "Verlauf konnte nicht geladen werden."));
        return;
      } finally {
        if (btn) btn.disabled = false;
      }
      if (!this._el || !detail) return;
      var task = this._findTask(id) || {};
      var fmt = this._ctx.fmt;
      var title = detail.name || task.name || "Wartung";
      var logs = Array.isArray(detail.logs) ? detail.logs : [];
      var html =
        '<div class="cf-facts" style="margin-top:0">' +
          '<div class="cf-fact"><span>Letzte Wartung</span><b>' +
            esc(detail.last_done_at ? fmt.dateTime(detail.last_done_at) : "noch nie") + '</b></div>' +
          '<div class="cf-fact"><span>Intervall</span><b>' + esc(intervalText(detail)) + '</b></div>' +
          '<div class="cf-fact"><span>Seit letzter Wartung</span><b>' +
            esc(intText(detail.prints_since) + " Drucke · " + (isNum(detail.hours_since) ? fmt.num(detail.hours_since, 2) + " Std." : "—")) +
          '</b></div>' +
        '</div>';
      if (!logs.length) {
        html += '<div class="cf-empty" style="margin-top:10px"><b>Noch keine Wartung gebucht.</b>' +
          '<p>Mit „Erledigt“ wird eine Buchung mit Datum, Notiz und den bis dahin gezählten Drucken und Stunden angelegt.</p></div>';
      } else {
        html += '<div class="cf-log-list">';
        logs.forEach(function (l) {
          if (!l || typeof l !== "object") return;
          html += '<div class="cf-log-row">' +
            '<b>' + esc(fmt.dateTime(l.done_at)) + '</b>' +
            '<span>' + esc(intText(l.prints_since) + " Drucke · " +
              (isNum(l.hours_since) ? fmt.num(l.hours_since, 2) + " Std." : "—") + " bis zu dieser Buchung") + '</span>' +
            (l.note ? '<span>Notiz: ' + esc(l.note) + '</span>' : '') +
            '<small>Gebucht am ' + esc(fmt.dateTime(l.created_at)) + '</small>' +
          '</div>';
        });
        html += '</div>';
      }
      this._modal({
        title: "Verlauf – " + title,
        bodyHtml: html,
        cancelLabel: "Schließen",
        wide: true
      });
    },

    _openDelete: function (id) {
      var self = this;
      var task = this._findTask(id);
      if (!task) return;
      this._modal({
        title: "Wartung löschen?",
        bodyHtml: '<p>Die Wartung <b>' + esc(task.name || "Unbenannte Wartung") + '</b> wird gelöscht.</p>' +
          '<p class="hint">Der Verlauf dieser Aufgabe wird ebenfalls gelöscht. Andere Wartungen, die Druckhistorie und Dateien bleiben erhalten.</p>',
        okLabel: "Löschen",
        danger: true,
        onOk: async function () {
          var res = await self._ctx.api.del("/api/maintenance/tasks/" + task.id);
          if (!self._el) return true;
          self._ctx.toast((res && res.message) ? res.message : "Wartungsaufgabe gelöscht.");
          self._load(true);
          return true;
        }
      });
    },

    _modal: function (opts) {
      var self = this;
      this._closeModal();
      var root = this._el ? this._el.querySelector("#mt-modal-root") : null;
      if (!root) return null;
      var m = document.createElement("div");
      m.className = "cf-modal";
      m.innerHTML =
        '<div class="cf-modal-back" data-mt-cancel></div>' +
        '<div class="cf-modal-box' + (opts.wide ? " wide" : "") + '" role="dialog" aria-modal="true" aria-labelledby="mt-modal-title">' +
          '<div class="cf-modal-head"><h3 id="mt-modal-title">' + esc(opts.title || "Wartung") + '</h3>' +
            '<button class="btn ghost small" type="button" data-mt-cancel aria-label="Schließen">✕</button></div>' +
          '<div class="cf-modal-body">' + (opts.bodyHtml || "") +
            '<p class="cf-form-error" role="alert" hidden></p></div>' +
          '<div class="cf-modal-actions"></div>' +
        '</div>';
      var box = m.querySelector(".cf-modal-box");
      var actions = m.querySelector(".cf-modal-actions");
      var okBtn = null;

      function close() {
        if (self._modalEl === m) self._closeModal();
        else if (m.parentNode) m.parentNode.removeChild(m);
        if (self._lastFocus && self._lastFocus.focus && document.body.contains(self._lastFocus)) {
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
        okBtn.setAttribute("data-mt-ok", "1");
        okBtn.addEventListener("click", async function () {
          if (!opts.onOk || okBtn.disabled) return;
          okBtn.disabled = true;
          setFormError(box, "");
          try {
            var res = await opts.onOk(box, close);
            if (res !== false) close();
          } catch (err) {
            setFormError(box, errMsg(err, "Aktion fehlgeschlagen."));
          } finally {
            okBtn.disabled = false;
          }
        });
        actions.appendChild(okBtn);
      }

      m.addEventListener("click", function (ev) {
        var t = ev.target && ev.target.closest ? ev.target.closest("[data-mt-cancel]") : null;
        if (t) close();
      });
      m.addEventListener("submit", function (ev) {
        ev.preventDefault();
        if (okBtn && !okBtn.disabled) okBtn.click();
      });

      this._modalKey = function (ev) {
        if (ev.key === "Escape") { ev.preventDefault(); close(); }
      };
      document.addEventListener("keydown", this._modalKey);
      this._lastFocus = document.activeElement;
      root.appendChild(m);
      this._modalEl = m;

      try {
        var focusEl = null;
        if (box.querySelector("input, textarea, select")) focusEl = box.querySelector("input, textarea, select");
        else if (okBtn) focusEl = okBtn;
        else focusEl = actions.querySelector("button");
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
