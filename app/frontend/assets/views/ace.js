/* KOBRA S1 Control Center – ACE-Verwaltung (Welle 4)
 * Slots mit Live-Werten, Spulenzuordnung zum Filamentlager, Zuführen,
 * Zurückziehen, Trocknung und Auto-Refill (ungetestet). Befehle laufen über
 * die bestehenden geprüften Endpunkte /api/control/ace, Zuordnungen über
 * /api/filament/slots/{n}. Keine erfundenen Befehle.
 */
(function () {
  "use strict";
  var KOBRA = window.KOBRA;
  var CSS_HREF = "/assets/filament.css";

  var CONN_REASON = "Keine Verbindung zur Anycubic Cloud.";
  var PRINT_REASON = "Während eines Drucks gesperrt.";
  var DRY_PRESETS = [
    { id: "none", label: "Ohne Material – 45 °C, 6 h", temp: 45, min: 360 },
    { id: "pla", label: "PLA – 45 °C, 6 h", temp: 45, min: 360 },
    { id: "petg", label: "PETG – 65 °C, 6 h", temp: 65, min: 360 },
    { id: "abs", label: "ABS – 70 °C, 4 h", temp: 70, min: 240 },
    { id: "asa", label: "ASA – 70 °C, 4 h", temp: 70, min: 240 },
    { id: "tpu", label: "TPU – 50 °C, 8 h", temp: 50, min: 480 },
    { id: "pc", label: "PC – 70 °C, 6 h", temp: 70, min: 360 },
    { id: "pa", label: "PA – 70 °C, 12 h", temp: 70, min: 720 }
  ];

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

  function setDisabled(btn, disabled, reason) {
    if (!btn) return;
    btn.disabled = !!disabled;
    if (disabled && reason) btn.title = reason;
    else btn.removeAttribute("title");
  }

  function sourceLabel(src) {
    if (src === "manual") return "manuell";
    if (src === "calculated") return "berechnet";
    return "unbekannt";
  }

  function dryingLabel(d, fmt) {
    if (!d) return "keine Daten";
    if (!d.active) return "aus";
    var parts = ["aktiv"];
    if (d.target_temp != null) parts.push(fmt.num(d.target_temp, 0) + " °C");
    if (d.remaining_min != null) parts.push("noch " + fmt.durationMin(d.remaining_min));
    return parts.join(" · ");
  }

  function gramsText(v, fmt) {
    if (v == null) return "unbekannt";
    return fmt.num(v, 1) + " g";
  }

  var view = {
    id: "ace",
    title: "ACE",
    group: "Betrieb",
    stage: 2,

    mount: function (el, ctx) {
      var self = this;
      ensureCss();
      this._el = el;
      this._ctx = ctx;
      this._overview = null;
      this._loading = false;
      this._queuedLoad = false;
      this._loadError = null;
      this._busy = false;
      this._assignBusy = false;
      this._lastFeedSlot = 1;
      this._dryTouched = false;
      this._slotsSig = null;
      this._lastLoad = 0;
      this._timer = null;
      this._modal = null;
      this._modalResolve = null;
      this._modalKey = null;

      this._onClick = function (ev) { self._handleClick(ev); };
      this._onChange = function (ev) { self._handleChange(ev); };
      this._onInput = function (ev) { self._handleInput(ev); };
      this._onState = function () { self._onPrinterState(); };

      el.addEventListener("click", this._onClick);
      el.addEventListener("change", this._onChange);
      el.addEventListener("input", this._onInput);
      ctx.onState(this._onState);
      this._buildSkeleton();
      this._loadOverview(false);
    },

    unmount: function () {
      this._closeModal(false);
      if (this._timer) { clearTimeout(this._timer); this._timer = null; }
      if (this._el) {
        this._el.removeEventListener("click", this._onClick);
        this._el.removeEventListener("change", this._onChange);
        this._el.removeEventListener("input", this._onInput);
      }
      if (this._ctx) this._ctx.offState(this._onState);
      this._el = null;
      this._ctx = null;
      this._modal = null;
      this._overview = null;
    },

    /* ------------------------------------------------------------ Skeleton */
    _buildSkeleton: function () {
      var presets = DRY_PRESETS.map(function (p) {
        return '<option value="' + p.id + '">' + esc(p.label) + '</option>';
      }).join("");
      this._el.innerHTML =
        '<div class="page-head"><div><h1>ACE</h1>' +
          '<p>Vier Slots mit Live-Werten, Spulenzuordnung, Filament zuführen und zurückziehen, Trocknung und Auto-Refill.</p></div>' +
          '<div class="stamp">Kobra S1 Control Center · Welle 4</div></div>' +
        '<div id="ace-alert"></div>' +
        '<div class="grid">' +
          '<article class="card c12">' +
            '<div class="card-head"><h2>ACE-Slots</h2><span class="status-pill muted" id="ace-model">—</span></div>' +
            '<p class="na-text" id="ace-empty">Lade ACE-Daten …</p>' +
            '<div id="ace-slots" class="fl-ace-grid"></div>' +
            '<p class="hint" style="margin:10px 0 0">Restmengen laut ACE sind berechnet – der ACE Pro Gen 1 wiegt nicht. ' +
              'Die Spulenzuordnung bestimmt, welchem Spool der Verbrauch gutgeschrieben wird.</p>' +
          '</article>' +
          '<article class="card c6">' +
            '<div class="card-head"><h2>Filament</h2><span class="hint" id="ace-active">Aktiver Slot: —</span></div>' +
            '<div class="btn-row">' +
              '<button class="btn" type="button" data-ace="feed-finish" id="ace-finish">Zuführen beenden (Slot 1)</button>' +
              '<button class="btn" type="button" data-ace="retract">Zurückziehen</button>' +
            '</div>' +
            '<p class="hint fl-reason" id="ace-feed-reason"></p>' +
            '<p class="form-error" id="ace-err-feed" role="alert" hidden></p>' +
            '<div class="fl-autofeed">' +
              '<label class="toggle"><input type="checkbox" id="ace-autofeed">' +
                '<span class="switch" aria-hidden="true"></span>' +
                '<span class="toggle-text"><b>Auto-Refill (ungetestet)</b>' +
                '<small>Verhalten nicht dokumentiert, ungetestet. Status: <span id="ace-autofeed-state">unbekannt</span></small></span></label>' +
            '</div>' +
          '</article>' +
          '<article class="card c6">' +
            '<div class="card-head"><h2>Trocknung</h2><span class="hint" id="ace-dry-state">Trocknung: keine Daten</span></div>' +
            '<label class="fl-field" for="ace-dry-material" style="margin-bottom:10px"><span>Material (Richtwert)</span>' +
              '<select id="ace-dry-material">' + presets + '</select></label>' +
            '<div class="fl-ace-fields">' +
              '<label class="fl-field" for="ace-dry-temp"><span id="ace-dry-temp-label">Temperatur (35–55 °C)</span>' +
                '<input type="number" id="ace-dry-temp" min="35" max="55" step="1" inputmode="numeric" value="45"></label>' +
              '<label class="fl-field" for="ace-dry-dur"><span>Dauer (1–720 Minuten)</span>' +
                '<input type="number" id="ace-dry-dur" min="1" max="720" step="1" inputmode="numeric" value="360"></label>' +
            '</div>' +
            '<div class="btn-row">' +
              '<button class="btn primary" type="button" data-ace="drying-start">Trocknung starten</button>' +
              '<button class="btn" type="button" data-ace="drying-stop">Trocknung stoppen</button>' +
            '</div>' +
            '<p class="hint">Richtwerte laut Referenzprojekt (hass-anycubic), keine Herstellerfreigabe. ' +
              '<span id="ace-dry-limit-hint"></span> <span id="ace-dry-clamp"></span></p>' +
            '<p class="form-error" id="ace-err-dry" role="alert" hidden></p>' +
          '</article>' +
          '<article class="card c12">' +
            '<div class="btn-row">' +
              '<button class="btn" type="button" data-ace="goto-filament">Zum Filamentlager</button>' +
              '<span class="hint" style="align-self:center">Spulen anlegen, Restmengen, Trocknungen und Kosten pflegen: im Filamentlager.</span>' +
            '</div>' +
          '</article>' +
        '</div>';
    },

    /* --------------------------------------------------------------- Laden */
    _onPrinterState: function () {
      if (!this._el) return;
      this._renderSlots();
      this._updateLive();
      var self = this;
      if (this._loading || this._timer || this._busy) return;
      var ovSlots = (this._overview && Array.isArray(this._overview.slots)) ? this._overview.slots : [];
      var needFast = !this._overview || ovSlots.length === 0 || this._lastLoad === 0;
      if (!needFast && Date.now() - this._lastLoad < 5000) return;
      this._timer = setTimeout(function () {
        self._timer = null;
        if (!self._el || self._busy) return;
        self._loadOverview(true);
      }, 1200);
    },

    _loadOverview: async function (silent) {
      var self = this;
      if (!this._el || !this._ctx) return;
      if (this._loading) { this._queuedLoad = true; return; }
      this._loading = true;
      try {
        var ov = await this._ctx.api.get("/api/filament/overview");
        if (!this._el) return;
        this._overview = ov || {};
        this._loadError = null;
        this._lastLoad = Date.now();
        this._renderSlots();
        this._updateLive();
      } catch (err) {
        if (!this._el) return;
        var msg = (err && err.message) ? err.message : "Filamentdaten konnten nicht geladen werden.";
        if (!this._overview) {
          this._loadError = msg;
          this._renderLoadError(msg);
        } else if (!silent && this._ctx) {
          this._ctx.toast(msg);
        }
      } finally {
        this._loading = false;
        if (this._queuedLoad && this._el) {
          this._queuedLoad = false;
          this._loadOverview(true);
        }
      }
    },

    _renderLoadError: function (msg) {
      var empty = this._el.querySelector("#ace-empty");
      var box = this._el.querySelector("#ace-slots");
      this._slotsSig = null;
      if (empty) {
        empty.hidden = false;
        empty.innerHTML = 'ACE-Daten nicht verfügbar: ' + esc(msg) +
          ' <button class="btn small" type="button" data-ace="retry">Erneut versuchen</button>';
      }
      if (box) box.innerHTML = "";
      this._updateLive();
    },

    /* ------------------------------------------------------ Slot-Modelle */
    _stateAce: function () {
      var p = this._ctx && this._ctx.state ? this._ctx.state.printer : null;
      return p && p.ace ? p.ace : null;
    },

    _maxDryTemp: function () {
      var ace = this._stateAce();
      if (ace && ace.model_id != null && ace.model_id !== 40001) return 70;
      return 55;
    },

    _slotModels: function () {
      var p = this._ctx && this._ctx.state ? this._ctx.state.printer : null;
      var ace = p && p.ace ? p.ace : null;
      var ov = this._overview || {};
      var ovSlots = Array.isArray(ov.slots) ? ov.slots : [];
      var ovSpools = Array.isArray(ov.spools) ? ov.spools : [];
      var liveSlots = ace && Array.isArray(ace.slots) ? ace.slots : [];
      var liveBy = {};
      var ovBy = {};
      var indexes = [];
      liveSlots.forEach(function (sl) {
        if (!sl || sl.index == null) return;
        var i = Number(sl.index);
        liveBy[i] = sl;
        if (indexes.indexOf(i) === -1) indexes.push(i);
      });
      ovSlots.forEach(function (sl) {
        if (!sl || sl.index == null) return;
        var i = Number(sl.index);
        ovBy[i] = sl;
        if (indexes.indexOf(i) === -1) indexes.push(i);
      });
      if (!indexes.length && ace) indexes = [1, 2, 3, 4];
      if (!indexes.length) return [];
      indexes.sort(function (a, b) { return a - b; });
      return indexes.map(function (i) {
        var live = liveBy[i] || null;
        var os = ovBy[i] || null;
        var spool = os ? (os.spool || null) : null;
        if (!spool && os && os.assigned_spool_id != null) {
          ovSpools.forEach(function (s) { if (s && Number(s.id) === Number(os.assigned_spool_id)) spool = s; });
        }
        return {
          index: i,
          live: live,
          ov: os,
          spool: spool,
          present: live ? live.present === true : !!(os && os.present === true),
          material: (live && live.material != null) ? live.material : (os ? os.material : null),
          color_hex: (live && live.color_hex != null) ? live.color_hex : (os ? os.color_hex : null),
          color_name: (live && live.color_name != null) ? live.color_name : (os ? os.color_name : null),
          loaded: live ? live.loaded === true : !!(os && os.loaded === true),
          remaining_g: (live && live.remaining_g != null) ? live.remaining_g : (os ? os.remaining_g : null),
          mismatch: !!(os && os.mismatch),
          mismatch_note: os ? os.mismatch_note : null
        };
      });
    },

    _spoolOptionLabel: function (s) {
      var parts = [s.code || ("#" + s.id), s.material || "Material unbekannt"];
      if (s.color_name) parts.push(s.color_name);
      parts.push(s.remaining_g == null ? "Rest unbekannt" : "Rest " + this._ctx.fmt.num(s.remaining_g, 1) + " g (" + sourceLabel(s.remaining_source) + ")");
      if (s.status === "empty") parts.push("leer");
      return parts.join(" · ");
    },

    _renderSlots: function () {
      if (!this._el) return;
      var models = this._slotModels();
      var empty = this._el.querySelector("#ace-empty");
      var box = this._el.querySelector("#ace-slots");
      if (!box) return;
      if (!models.length) {
        this._slotsSig = null;
        if (empty) {
          empty.hidden = false;
          empty.textContent = "Kein ACE erkannt. ACE-Daten und -Befehle sind nicht verfügbar.";
        }
        box.innerHTML = "";
        return;
      }
      if (empty) empty.hidden = true;
      var self = this;
      var ov = this._overview || {};
      var activeSpools = (Array.isArray(ov.spools) ? ov.spools : []).filter(function (s) { return s && s.status === "active"; });
      var sig = JSON.stringify({
        idx: models.map(function (m) { return m.index; }),
        spools: activeSpools.map(function (s) { return [s.id, s.code, s.material, s.color_name, s.remaining_g, s.remaining_source, s.status]; }),
        assigned: models.map(function (m) { return [m.index, m.spool ? m.spool.id : null, m.spool ? m.spool.status : null, m.spool ? m.spool.code : null]; })
      });
      if (sig === this._slotsSig) return;
      this._slotsSig = sig;

      var html = models.map(function (m) {
        var idx = m.index;
        var opts = '<option value="">Keine Zuordnung</option>';
        var assignedId = m.spool ? Number(m.spool.id) : null;
        var assignedListed = false;
        activeSpools.forEach(function (s) {
          var sel = assignedId != null && Number(s.id) === assignedId;
          if (sel) assignedListed = true;
          opts += '<option value="' + esc(s.id) + '"' + (sel ? " selected" : "") + '>' + esc(self._spoolOptionLabel(s)) + '</option>';
        });
        if (m.spool && !assignedListed) {
          opts += '<option value="' + esc(m.spool.id) + '" selected>' + esc(self._spoolOptionLabel(m.spool)) + '</option>';
        }
        return (
          '<div class="fl-ace-slot" data-slot-card="' + esc(idx) + '">' +
            '<div class="fl-slot-head"><span class="fl-slot-no">SLOT ' + esc(idx) + '</span>' +
              '<span class="fl-tags" data-r="tags"></span></div>' +
            '<div class="fl-slot-live">' +
              '<span class="fl-swatch" data-r="swatch"></span>' +
              '<div><b data-r="live-name">—</b><span data-r="live-rest">—</span></div>' +
            '</div>' +
            '<p class="fl-mismatch" data-r="mismatch" role="note" hidden></p>' +
            '<div class="fl-assign-row">' +
              '<label class="fl-field" for="ace-assign-' + esc(idx) + '"><span>Zugewiesener Spool</span>' +
                '<select id="ace-assign-' + esc(idx) + '" data-ace-assign="' + esc(idx) + '">' + opts + '</select></label>' +
              '<button class="btn small" type="button" data-ace="feed" data-slot="' + esc(idx) + '">Zuführen</button>' +
            '</div>' +
            '<div class="fl-ace-assigned" data-r="assigned"></div>' +
          '</div>'
        );
      }).join("");
      box.innerHTML = html;
    },

    /* --------------------------------------------------- Live-Werte / Sperren */
    _updateLive: function () {
      if (!this._el || !this._ctx) return;
      var s = this._ctx.state;
      var p = s.printer;
      var fmt = this._ctx.fmt;
      var root = this._el;
      var byId = function (id) { return root.querySelector("#" + id); };
      var isDemo = !!(p && p.source === "demo");
      var hasSource = !!(p && p.source && p.source !== "none");
      var conn = p && p.connection ? p.connection : {};
      var status = p ? (p.status || "unknown") : "unknown";
      var connected = isDemo || (conn.cloud === "connected" && conn.mqtt === "connected");
      var blockedPrint = status === "printing" || status === "paused";
      var ace = p && p.ace ? p.ace : null;
      var hasAce = !!ace;
      var drying = ace && ace.drying ? ace.drying : null;
      var busy = this._busy;

      /* Banner */
      var alert = byId("ace-alert");
      if (alert) {
        if (isDemo) {
          alert.innerHTML = '<div class="alert warn" role="status"><b>Demo-Modus: Befehle wirken nur auf die Simulation, nicht auf einen Drucker.</b> ' +
            'Die Antworten sind als simuliert gekennzeichnet.</div>';
        } else if (p && !hasSource) {
          alert.innerHTML = '<div class="alert warn" role="status"><b>Keine Datenquelle.</b> Richte unter Einstellungen einen Token oder den Demo-Modus ein.</div>';
        } else if (p && !connected) {
          alert.innerHTML = '<div class="alert warn" role="status"><b>Keine Verbindung zur Anycubic Cloud.</b> ' +
            'ACE-Befehle sind gesperrt, bis Cloud und MQTT verbunden sind.</div>';
        } else {
          alert.innerHTML = "";
        }
      }

      /* Modell */
      var modelEl = byId("ace-model");
      if (modelEl) {
        modelEl.className = "status-pill " + (hasAce ? "ok" : "muted");
        modelEl.textContent = hasAce ? (ace.model || "ACE") : "Kein ACE erkannt";
      }

      /* Slots aktualisieren */
      var models = this._slotModels();
      models.forEach(function (m) {
        var card = root.querySelector('[data-slot-card="' + m.index + '"]');
        if (!card) return;
        var swatch = card.querySelector('[data-r="swatch"]');
        var nameEl = card.querySelector('[data-r="live-name"]');
        var restEl = card.querySelector('[data-r="live-rest"]');
        var tagsEl = card.querySelector('[data-r="tags"]');
        var mismatchEl = card.querySelector('[data-r="mismatch"]');
        var assignedEl = card.querySelector('[data-r="assigned"]');
        card.classList.toggle("loaded", m.present && m.loaded);
        card.classList.toggle("warn", m.mismatch);
        if (swatch) swatch.style.background = safeColor(m.color_hex || (m.spool && m.spool.color_hex));
        if (nameEl) {
          nameEl.textContent = m.present
            ? ((m.material || "Material unbekannt") + " · " + (m.color_name || m.color_hex || "Farbe unbekannt"))
            : "Kein Filament gemeldet";
        }
        if (restEl) {
          restEl.textContent = m.present
            ? ("ACE-Restmenge: " + (m.remaining_g == null ? "unbekannt" : fmt.num(m.remaining_g, 1) + " g (berechnet)"))
            : "Slot leer gemeldet";
        }
        if (tagsEl) {
          var tags = "";
          if (m.present && m.loaded) tags += '<span class="status-pill hot">geladen</span>';
          if (m.mismatch) tags += '<span class="status-pill warn">Abweichung</span>';
          tagsEl.innerHTML = tags;
        }
        if (mismatchEl) {
          mismatchEl.hidden = !m.mismatch;
          mismatchEl.textContent = m.mismatch ? (m.mismatch_note || "Zuordnung weicht von der Slot-Meldung ab.") : "";
        }
        if (assignedEl) {
          if (m.spool) {
            assignedEl.innerHTML = 'Zugewiesen: <b>' + esc(m.spool.code || ("#" + m.spool.id)) + '</b> · ' +
              esc(m.spool.material || "Material unbekannt") + (m.spool.color_name ? " " + esc(m.spool.color_name) : "") +
              ' · Rest ' + esc(gramsText(m.spool.remaining_g, fmt)) + " (" + esc(sourceLabel(m.spool.remaining_source)) + ")" +
              (m.spool.low ? ' <span class="status-pill warn" style="margin-left:4px">niedrig</span>' : "");
          } else {
            assignedEl.textContent = "Kein Spool zugeordnet.";
          }
        }
      });

      /* Filament-Steuerung */
      var activeSlot = null;
      if (ace && Array.isArray(ace.slots)) {
        ace.slots.forEach(function (sl) { if (sl && sl.loaded === true) activeSlot = sl.index; });
      }
      var activeEl = byId("ace-active");
      if (activeEl) activeEl.textContent = "Aktiver Slot: " + (activeSlot != null ? activeSlot : "keiner gemeldet");
      var feedReason = byId("ace-feed-reason");
      if (feedReason) {
        if (!hasSource) feedReason.textContent = "Keine Datenquelle.";
        else if (!connected) feedReason.textContent = CONN_REASON;
        else if (blockedPrint) feedReason.textContent = PRINT_REASON;
        else if (!hasAce) feedReason.textContent = "Kein ACE erkannt.";
        else feedReason.textContent = "";
      }
      var fin = byId("ace-finish");
      if (fin) fin.textContent = "Zuführen beenden (Slot " + this._lastFeedSlot + ")";

      var baseDis = !connected || busy || !hasAce;
      var baseWhy = !hasSource ? "Keine Datenquelle." : (!connected ? CONN_REASON : (busy ? "Bitte warten …" : (!hasAce ? "Kein ACE erkannt." : "")));
      var feedDis = baseDis || blockedPrint;
      var feedWhy = !hasSource ? "Keine Datenquelle." : (!connected ? CONN_REASON : (busy ? "Bitte warten …" : (!hasAce ? "Kein ACE erkannt." : (blockedPrint ? PRINT_REASON : ""))));
      Array.prototype.forEach.call(root.querySelectorAll('[data-ace="feed"]'), function (b) {
        setDisabled(b, feedDis, feedWhy);
      });
      Array.prototype.forEach.call(root.querySelectorAll('[data-ace="feed-finish"], [data-ace="retract"]'), function (b) {
        setDisabled(b, feedDis, feedWhy);
      });

      var cb = byId("ace-autofeed");
      if (cb) {
        setDisabled(cb, baseDis, baseWhy);
        if (!busy) cb.checked = !!(ace && ace.auto_feed === true);
        var afState = byId("ace-autofeed-state");
        if (afState) afState.textContent = !ace ? "unbekannt" : (ace.auto_feed === true ? "An" : (ace.auto_feed === false ? "Aus" : "unbekannt"));
      }

      /* Trocknung */
      var maxT = this._maxDryTemp();
      var isPro = !!(ace && ace.model_id === 40001);
      var dryState = byId("ace-dry-state");
      if (dryState) dryState.textContent = "Trocknung: " + dryingLabel(drying, fmt);
      var tempIn = byId("ace-dry-temp");
      var durIn = byId("ace-dry-dur");
      var tempLbl = byId("ace-dry-temp-label");
      var limitHint = byId("ace-dry-limit-hint");
      var presetSel = byId("ace-dry-material");
      if (presetSel) presetSel.disabled = !connected || busy || !hasAce;
      if (tempIn) {
        tempIn.max = String(maxT);
        tempIn.disabled = !connected || busy || !hasAce;
      }
      if (durIn) durIn.disabled = !connected || busy || !hasAce;
      if (tempLbl) tempLbl.textContent = "Temperatur (35–" + maxT + " °C)";
      if (limitHint) {
        if (isPro) limitHint.textContent = "ACE Pro Gen 1: höchstens 55 °C Trocknungstemperatur.";
        else if (!ace || ace.model_id == null) limitHint.textContent = "ACE-Modell unbekannt: sicherheitshalber höchstens 55 °C.";
        else if (ace.model_id === 40002) limitHint.textContent = "ACE 2 Pro: hier ungetestet, höchstens 70 °C.";
        else limitHint.textContent = "Höchstens 70 °C.";
      }
      if (tempIn && durIn) {
        if (!this._dryTouched) {
          var initTemp = drying && drying.target_temp != null ? Number(drying.target_temp) : 45;
          var initDur = drying && drying.total_min != null && drying.total_min > 0 ? Number(drying.total_min) : 360;
          tempIn.value = String(Math.min(Math.max(35, Math.round(initTemp)), maxT));
          durIn.value = String(Math.min(720, Math.max(1, Math.round(initDur))));
        } else if (Number(tempIn.value) > maxT) {
          tempIn.value = String(maxT);
        }
      }
      Array.prototype.forEach.call(root.querySelectorAll('[data-ace="drying-start"]'), function (b) {
        setDisabled(b, baseDis, baseWhy);
      });
      Array.prototype.forEach.call(root.querySelectorAll('[data-ace="drying-stop"]'), function (b) {
        var stopBlocked = !(drying == null || drying.active === true);
        setDisabled(b, baseDis || stopBlocked, !baseDis && stopBlocked ? "Es läuft keine Trocknung." : baseWhy);
      });
    },

    /* ------------------------------------------------------------- Eingaben */
    _handleInput: function (ev) {
      var t = ev.target;
      if (!t || !t.id) return;
      if (t.id === "ace-dry-temp" || t.id === "ace-dry-dur") this._dryTouched = true;
    },

    _handleChange: function (ev) {
      var t = ev.target;
      if (!t || !t.getAttribute) return;
      var assign = t.getAttribute("data-ace-assign");
      if (assign != null && t.tagName === "SELECT") {
        this._assign(parseInt(assign, 10), t.value);
        return;
      }
      if (t.id === "ace-dry-material") {
        this._applyDryPreset(t.value);
      } else if (t.id === "ace-autofeed") {
        this._onAutoFeedChange(t.checked);
      }
    },

    _applyDryPreset: function (id) {
      var preset = null;
      DRY_PRESETS.forEach(function (p) { if (p.id === id) preset = p; });
      if (!preset) return;
      var maxT = this._maxDryTemp();
      var tIn = this._el ? this._el.querySelector("#ace-dry-temp") : null;
      var dIn = this._el ? this._el.querySelector("#ace-dry-dur") : null;
      var clampEl = this._el ? this._el.querySelector("#ace-dry-clamp") : null;
      if (tIn) tIn.value = String(Math.min(preset.temp, maxT));
      if (dIn) dIn.value = String(preset.min);
      if (clampEl) clampEl.textContent = preset.temp > maxT ? ("Temperatur auf " + maxT + " °C begrenzt.") : "";
      this._dryTouched = true;
      this._showError("dry", "");
    },

    /* ----------------------------------------------------------- Zuordnung */
    _assign: async function (slot, value) {
      if (this._assignBusy || this._busy || !this._el || !this._ctx) return;
      var wasEmpty = value === "";
      var spoolId = wasEmpty ? null : parseInt(value, 10);
      if (!wasEmpty && isNaN(spoolId)) return;
      this._assignBusy = true;
      this._showError("assign", "");
      try {
        await this._ctx.api.put("/api/filament/slots/" + encodeURIComponent(slot), { spool_id: spoolId });
        if (this._ctx) {
          this._ctx.toast(wasEmpty ? ("Slot " + slot + ": Zuordnung entfernt.") : ("Slot " + slot + ": Spool zugeordnet."));
        }
      } catch (err) {
        if (this._ctx) this._ctx.toast((err && err.message) ? err.message : "Zuordnung fehlgeschlagen.");
      } finally {
        this._assignBusy = false;
        if (this._el) await this._loadOverview(true);
      }
    },

    /* -------------------------------------------------------------- Befehle */
    _showError: function (kind, msg) {
      var el = this._el ? this._el.querySelector("#ace-err-" + kind) : null;
      if (!el) return;
      el.textContent = msg || "";
      el.hidden = !msg;
    },

    _failInput: function (kind, res) {
      this._showError(kind, res.error);
      var f = res.field && this._el ? this._el.querySelector("#" + res.field) : null;
      if (f && f.focus) f.focus();
    },

    _run: async function (kind, fn) {
      if (this._busy || !this._el) return false;
      var self = this;
      this._busy = true;
      this._showError(kind, "");
      this._updateLive();
      try {
        var res = await fn();
        var msg = res && res.message ? res.message : "Befehl gesendet.";
        if (self._ctx) self._ctx.toast(msg);
        return true;
      } catch (err) {
        self._showError(kind, (err && err.message) ? err.message : "Befehl fehlgeschlagen.");
        return false;
      } finally {
        self._busy = false;
        if (self._el) self._updateLive();
      }
    },

    _readDrying: function () {
      var root = this._el;
      var tIn = root.querySelector("#ace-dry-temp");
      var dIn = root.querySelector("#ace-dry-dur");
      var maxT = this._maxDryTemp();
      var rawT = tIn ? String(tIn.value).trim() : "";
      var rawD = dIn ? String(dIn.value).trim() : "";
      if (rawT === "") return { error: "Bitte eine Trocknungstemperatur eingeben.", field: "ace-dry-temp" };
      if (!/^\d+$/.test(rawT)) return { error: "Trocknungstemperatur muss eine ganze Zahl sein.", field: "ace-dry-temp" };
      var temp = parseInt(rawT, 10);
      if (temp > maxT) {
        return {
          error: maxT === 55 ? "ACE Pro Gen 1 erlaubt höchstens 55 °C Trocknungstemperatur." : ("Trocknungstemperatur darf höchstens " + maxT + " °C sein."),
          field: "ace-dry-temp"
        };
      }
      if (temp < 35) return { error: "Trocknungstemperatur muss zwischen 35 und " + maxT + " °C liegen.", field: "ace-dry-temp" };
      if (rawD === "") return { error: "Bitte eine Trocknungsdauer eingeben.", field: "ace-dry-dur" };
      if (!/^\d+$/.test(rawD)) return { error: "Trocknungsdauer muss eine ganze Zahl sein.", field: "ace-dry-dur" };
      var dur = parseInt(rawD, 10);
      if (dur < 1 || dur > 720) return { error: "Trocknungsdauer muss zwischen 1 und 720 Minuten liegen.", field: "ace-dry-dur" };
      return { temp: temp, duration_min: dur };
    },

    _onAutoFeedChange: async function (checked) {
      if (this._busy || !this._ctx) return;
      var ok = await this._run("feed", () => this._ctx.api.post("/api/control/ace", { action: "auto_feed", enabled: !!checked }));
      if (!ok && this._el) this._updateLive();
    },

    _handleClick: async function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest("[data-ace]") : null;
      if (!btn || btn.disabled || !this._el) return;
      var ctl = btn.getAttribute("data-ace");
      var api = this._ctx.api;

      if (ctl === "goto-filament") {
        this._ctx.navigate("filament");
        return;
      }
      if (ctl === "retry") {
        this._overview = null;
        this._loadError = null;
        this._loadOverview(false);
        return;
      }
      if (this._busy || this._assignBusy) return;

      if (ctl === "feed") {
        var slot = parseInt(btn.getAttribute("data-slot"), 10);
        if (isNaN(slot)) return;
        var okFeed = await this._askConfirm({
          title: "Filament zuführen?",
          text: "Slot " + slot + " wird bis zur Düse zugeführt. Der Drucker muss dafür bereit sein. Währenddessen nicht am Hotend arbeiten.",
          okLabel: "Zuführen"
        });
        if (!okFeed) return;
        var okF = await this._run("feed", function () {
          return api.post("/api/control/ace", { action: "feed", slot: slot });
        });
        if (okF) {
          this._lastFeedSlot = slot;
          if (this._el) this._updateLive();
        }
        return;
      }

      if (ctl === "feed-finish") {
        var finishSlot = this._lastFeedSlot;
        await this._run("feed", function () {
          return api.post("/api/control/ace", { action: "feed_finish", slot: finishSlot });
        });
        return;
      }

      if (ctl === "retract") {
        var okRet = await this._askConfirm({
          title: "Filament zurückziehen?",
          text: "Das aktuell geladene Filament wird aus dem Hotend zurückgezogen.",
          okLabel: "Zurückziehen"
        });
        if (!okRet) return;
        await this._run("feed", function () {
          return api.post("/api/control/ace", { action: "retract" });
        });
        return;
      }

      if (ctl === "drying-start") {
        var dr = this._readDrying();
        if (dr.error) { this._failInput("dry", dr); return; }
        var fmt = this._ctx.fmt;
        var okStart = await this._askConfirm({
          title: "Trocknung starten?",
          text: "Der ACE trocknet mit " + dr.temp + " °C für " + dr.duration_min + " Minuten (" + fmt.durationMin(dr.duration_min) +
            "). Achte auf ausreichende Belüftung und die Herstellerangaben deines Filaments.",
          okLabel: "Trocknung starten"
        });
        if (!okStart) return;
        await this._run("dry", function () {
          return api.post("/api/control/ace", { action: "drying_start", temp: dr.temp, duration_min: dr.duration_min, confirm: true });
        });
        return;
      }

      if (ctl === "drying-stop") {
        await this._run("dry", function () {
          return api.post("/api/control/ace", { action: "drying_stop" });
        });
        return;
      }
    },

    /* -------------------------------------------------------------- Dialog */
    _askConfirm: function (opts) {
      var self = this;
      return new Promise(function (resolve) {
        self._openModal(opts || {}, resolve);
      });
    },

    _openModal: function (opts, resolve) {
      this._closeModal(false);
      var self = this;
      this._modalResolve = resolve;
      var m = document.createElement("div");
      m.className = "fl-modal";
      m.innerHTML =
        '<div class="fl-modal-back" data-modal-cancel></div>' +
        '<div class="fl-modal-box" role="dialog" aria-modal="true" aria-labelledby="ace-modal-title" aria-describedby="ace-modal-text">' +
          '<div class="fl-modal-head"><h3 id="ace-modal-title"></h3>' +
            '<button class="btn ghost small" type="button" data-modal-cancel aria-label="Schließen">✕</button></div>' +
          '<div class="fl-modal-body"><p id="ace-modal-text"></p></div>' +
          '<div class="fl-modal-actions">' +
            '<button class="btn" type="button" data-modal-cancel>Abbrechen</button>' +
            '<button class="btn ' + (opts.danger ? "danger" : "primary") + '" type="button" id="ace-modal-ok"></button>' +
          '</div>' +
        '</div>';
      m.querySelector("#ace-modal-title").textContent = opts.title || "Bestätigen";
      m.querySelector("#ace-modal-text").textContent = opts.text || "";
      m.querySelector("#ace-modal-ok").textContent = opts.okLabel || "Bestätigen";
      m.addEventListener("click", function (ev) {
        var t = ev.target;
        if (t && t.closest) {
          if (t.closest("[data-modal-cancel]")) self._closeModal(false);
          else if (t.closest("#ace-modal-ok")) self._closeModal(true);
        }
      });
      this._modalKey = function (ev) {
        if (ev.key === "Escape") {
          ev.preventDefault();
          self._closeModal(false);
        }
      };
      document.addEventListener("keydown", this._modalKey);
      document.body.appendChild(m);
      this._modal = m;
      try { m.querySelector("#ace-modal-ok").focus(); } catch (e) { /* egal */ }
    },

    _closeModal: function (result) {
      if (this._modalKey) {
        document.removeEventListener("keydown", this._modalKey);
        this._modalKey = null;
      }
      if (this._modal && this._modal.parentNode) this._modal.parentNode.removeChild(this._modal);
      this._modal = null;
      var r = this._modalResolve;
      this._modalResolve = null;
      if (r) r(!!result);
    }
  };

  KOBRA.registerView(view);
})();
