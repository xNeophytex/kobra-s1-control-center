/* KOBRA S1 Control Center – Druckersteuerung (Welle 3)
 * Feste, geprüfte Steuerbefehle. Alle Grenzwerte prüft zusätzlich das Backend.
 * Keine rohen G-Code-Befehle, keine Optimistik-Anzeige.
 */
(function () {
  "use strict";
  var KOBRA = window.KOBRA;

  var NOZZLE_MAX = 320;
  var BED_MAX = 120;
  var STEPS = [1, 15, 50];
  var AXES = [
    { key: "x", label: "X" },
    { key: "y", label: "Y" },
    { key: "z", label: "Z" }
  ];
  var FANS = [
    { key: "part", label: "Bauteil", fanLabel: "Bauteillüfter" },
    { key: "aux", label: "Aux", fanLabel: "Auxiliary-Lüfter" },
    { key: "ace", label: "ACE", fanLabel: "ACE-/Gehäuselüfter" }
  ];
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
  var CONN_REASON = "Keine Verbindung zur Anycubic Cloud.";
  var PRINT_REASON = "Während eines Drucks gesperrt.";

  function esc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function safeColor(hex) {
    return /^#[0-9a-fA-F]{3,8}$/.test(String(hex || "")) ? hex : "#7d776d";
  }

  function setDisabled(btn, disabled, reason) {
    if (!btn) return;
    btn.disabled = !!disabled;
    if (disabled && reason) btn.title = reason;
    else btn.removeAttribute("title");
  }

  function dryingLabel(d, fmt) {
    if (!d) return "keine Daten";
    if (!d.active) return "aus";
    var parts = ["aktiv"];
    if (d.target_temp != null) parts.push(fmt.num(d.target_temp, 0) + " °C");
    if (d.remaining_min != null) parts.push("noch " + fmt.durationMin(d.remaining_min));
    return parts.join(" · ");
  }

  var view = {
    id: "control",
    title: "Druckersteuerung",
    group: "Betrieb",
    stage: 1,

    mount: function (el, ctx) {
      var self = this;
      this._el = el;
      this._ctx = ctx;
      this._mode = null;
      this._skeletonBuilt = false;
      this._busy = false;
      this._step = 15;
      this._zHomed = false;
      this._connKey = null;
      this._lastFeedSlot = 1;
      this._inputSourceKey = null;
      this._nozzleDirty = false;
      this._bedDirty = false;
      this._dryTouched = false;
      this._fanTouched = { part: false, aux: false, ace: false };
      this._speedSig = null;
      this._aceSlotsSig = null;
      this._modal = null;
      this._modalResolve = null;
      this._modalKey = null;

      this._onState = function () { self._render(); };
      this._onSetup = function () { self._render(); };
      this._onClick = function (ev) { self._handleClick(ev); };
      this._onInput = function (ev) { self._handleInput(ev); };
      this._onChange = function (ev) { self._handleChange(ev); };

      el.addEventListener("click", this._onClick);
      el.addEventListener("input", this._onInput);
      el.addEventListener("change", this._onChange);
      ctx.onState(this._onState);
      ctx.onSetup(this._onSetup);
      this._render();
    },

    unmount: function () {
      this._closeModal(false);
      if (this._el) {
        this._el.removeEventListener("click", this._onClick);
        this._el.removeEventListener("input", this._onInput);
        this._el.removeEventListener("change", this._onChange);
      }
      if (this._ctx) {
        this._ctx.offState(this._onState);
        this._ctx.offSetup(this._onSetup);
      }
      this._el = null;
      this._ctx = null;
      this._skeletonBuilt = false;
      this._modal = null;
    },

    /* ------------------------------------------------------------ Rendern */
    _render: function () {
      if (!this._el || !this._ctx) return;
      var s = this._ctx.state;
      var p = s.printer;
      var active = !!(p && p.source && p.source !== "none");
      if (!active) {
        if (this._mode !== "setup") {
          this._mode = "setup";
          this._skeletonBuilt = false;
          this._buildSetup();
        }
        return;
      }
      if (this._mode !== "active" || !this._skeletonBuilt) {
        this._mode = "active";
        this._inputSourceKey = null;
        this._connKey = null;
        this._zHomed = false;
        this._step = 15;
        this._lastFeedSlot = 1;
        this._nozzleDirty = false;
        this._bedDirty = false;
        this._dryTouched = false;
        this._fanTouched = { part: false, aux: false, ace: false };
        this._speedSig = null;
        this._aceSlotsSig = null;
        this._buildSkeleton();
        this._skeletonBuilt = true;
      }
      this._updateState();
    },

    _buildSetup: function () {
      var el = this._el;
      var s = this._ctx.state;
      var head =
        '<div class="page-head"><div><h1>Druckersteuerung</h1>' +
        '<p>Pause, Fortsetzen, Temperaturen, Lüfter, Licht, Achsen und ACE.</p></div>' +
        '<div class="stamp">Kobra S1 Control Center · Welle 3</div></div>';
      if (!s.printer) {
        el.innerHTML = head + '<article class="card empty-card"><p class="na-text">Lade Status …</p></article>';
        return;
      }
      if (!s.setup && s.error) {
        el.innerHTML = head +
          '<article class="card empty-card">' +
            '<span class="status-pill bad">Server nicht erreichbar</span>' +
            '<h2>Das Backend antwortet nicht</h2>' +
            '<p>' + esc(s.error) + '. Läuft der Server? Prüfe die Adresse und versuche es erneut.</p>' +
            '<div class="btn-row"><button class="btn primary" type="button" data-ctl="retry">Erneut versuchen</button></div>' +
          '</article>';
        return;
      }
      el.innerHTML = head +
        '<article class="card empty-card">' +
          '<span class="status-pill muted">Nicht verbunden</span>' +
          '<h2>Noch keine Datenquelle eingerichtet</h2>' +
          '<p>Für die Druckersteuerung brauchst du eine Verbindung zur Anycubic Cloud (Slicer-Token) ' +
          'oder den Demo-Modus. Ohne Datenquelle gibt es keine Bedienelemente.</p>' +
          '<div class="btn-row">' +
            '<button class="btn primary" type="button" data-ctl="goto" data-route="settings">Zur Einrichtung</button>' +
            '<button class="btn" type="button" data-ctl="goto" data-route="diagnostics">Zur Diagnose</button>' +
          '</div>' +
        '</article>';
    },

    _fanRowHtml: function (def) {
      return (
        '<div class="ctl-fan">' +
          '<div class="ctl-fan-label">' + esc(def.label) + '<small>Ist: <b id="ctl-fan-' + def.key + '-cur">—</b></small></div>' +
          '<input type="range" min="0" max="100" step="1" value="0" id="ctl-fan-' + def.key + '" ' +
            'data-fan-range="' + def.key + '" aria-label="' + esc(def.fanLabel) + ' in Prozent">' +
          '<output id="ctl-fan-' + def.key + '-val" for="ctl-fan-' + def.key + '">0 %</output>' +
          '<button class="btn small" type="button" data-ctl="fan" data-fan="' + def.key + '">Setzen</button>' +
        '</div>'
      );
    },

    _buildSkeleton: function () {
      var el = this._el;
      var axisRows = AXES.map(function (a) {
        return (
          '<div class="ctl-axis">' +
            '<span class="ctl-axis-name">' + a.label + '</span>' +
            '<button class="btn small" type="button" data-ctl="axis-move" data-axis="' + a.key + '" data-dir="minus">' + a.label + ' −</button>' +
            '<button class="btn small" type="button" data-ctl="axis-move" data-axis="' + a.key + '" data-dir="plus">' + a.label + ' +</button>' +
          '</div>'
        );
      }).join("");
      var presetOptions = DRY_PRESETS.map(function (p) {
        return '<option value="' + p.id + '">' + esc(p.label) + '</option>';
      }).join("");

      el.innerHTML =
        '<div class="page-head"><div><h1>Druckersteuerung</h1>' +
          '<p>Pause, Fortsetzen, Temperaturen, Lüfter, Licht, Achsen und ACE. Jeder Befehl wird im Backend geprüft.</p></div>' +
          '<div class="stamp">Kobra S1 Control Center · Welle 3</div></div>' +
        '<div id="ctl-alert"></div>' +
        '<div class="grid">' +

          /* 1. Drucksteuerung */
          '<article class="card c7" data-card="print">' +
            '<div class="card-head"><h2>Drucksteuerung</h2><span class="status-pill muted" id="ctl-pill">—</span></div>' +
            '<div class="ctl-job" id="ctl-job">—</div>' +
            '<div class="btn-row">' +
              '<button class="btn" type="button" data-ctl="print" data-act="pause">Pause</button>' +
              '<button class="btn" type="button" data-ctl="print" data-act="resume">Fortsetzen</button>' +
              '<button class="btn danger" type="button" data-ctl="print" data-act="cancel">Abbruch</button>' +
            '</div>' +
            '<p class="hint ctl-reason" id="ctl-print-reason"></p>' +
            '<p class="form-error" id="ctl-err-print" role="alert" hidden></p>' +
          '</article>' +

          /* Geschwindigkeit + Licht */
          '<div class="c5 stack">' +
            '<article class="card" data-card="speed">' +
              '<div class="card-head"><h2>Geschwindigkeit</h2><span class="hint" id="ctl-speed-cur">—</span></div>' +
              '<div class="ctl-modes" id="ctl-speed-modes"></div>' +
              '<p class="hint ctl-reason" id="ctl-speed-reason"></p>' +
              '<p class="form-error" id="ctl-err-speed" role="alert" hidden></p>' +
            '</article>' +
            '<article class="card" data-card="light">' +
              '<div class="card-head"><h2>Licht</h2><span class="hint" id="ctl-light-state">—</span></div>' +
              '<div class="btn-row"><button class="btn" type="button" data-ctl="light" id="ctl-btn-light">Licht einschalten</button></div>' +
              '<p class="form-error" id="ctl-err-light" role="alert" hidden></p>' +
            '</article>' +
          '</div>' +

          /* Temperaturen */
          '<article class="card c6" data-card="temp">' +
            '<div class="card-head"><h2>Temperaturen</h2><span class="hint">°C</span></div>' +
            '<div class="ctl-now">' +
              '<div><span>Düse</span><b id="ctl-t-nozzle">—</b></div>' +
              '<div><span>Bett</span><b id="ctl-t-bed">—</b></div>' +
            '</div>' +
            '<div class="ctl-fields">' +
              '<label class="ctl-field" for="ctl-nozzle"><span>Düse (0–320 °C)</span>' +
                '<input type="number" id="ctl-nozzle" min="0" max="320" step="1" inputmode="numeric" placeholder="z. B. 215" autocomplete="off"></label>' +
              '<label class="ctl-field" for="ctl-bed"><span>Bett (0–120 °C)</span>' +
                '<input type="number" id="ctl-bed" min="0" max="120" step="1" inputmode="numeric" placeholder="z. B. 60" autocomplete="off"></label>' +
            '</div>' +
            '<div class="btn-row">' +
              '<button class="btn" type="button" data-ctl="temp" data-act="nozzle">Düse vorheizen</button>' +
              '<button class="btn" type="button" data-ctl="temp" data-act="bed">Bett vorheizen</button>' +
              '<button class="btn primary" type="button" data-ctl="temp" data-act="both">Ziele setzen</button>' +
              '<button class="btn danger" type="button" data-ctl="temp" data-act="off">Heizung aus</button>' +
            '</div>' +
            '<p class="hint">Grenzwerte des Geräts: Düse 0–320 °C, Bett 0–120 °C. 0 °C schaltet die Heizung aus.</p>' +
            '<p class="form-error" id="ctl-err-temp" role="alert" hidden></p>' +
          '</article>' +

          /* Lüfter */
          '<article class="card c6" data-card="fan">' +
            '<div class="card-head"><h2>Lüfter</h2><span class="hint">%</span></div>' +
            FANS.map(this._fanRowHtml).join("") +
            '<p class="hint">Ist-Werte werden nur während eines Drucks gemeldet; im Leerlauf bleiben sie leer.</p>' +
            '<p class="form-error" id="ctl-err-fan" role="alert" hidden></p>' +
          '</article>' +

          /* Achsen */
          '<article class="card c12" data-card="axis">' +
            '<div class="card-head"><h2>Achsen</h2><span class="hint">Nur im Stillstand</span></div>' +
            '<p class="hint ctl-note">Nur im Stillstand. Schrittweiten 1/15/50 mm. Z erst nach Z-Homing. Kritische Bewegungen mit Bestätigung.</p>' +
            '<div class="ctl-axis-top">' +
              '<div class="ctl-steps" role="group" aria-label="Schrittweite">' +
                STEPS.map(function (s) {
                  return '<button class="btn small ctl-step" type="button" data-ctl="step" data-step="' + s + '">' + s + ' mm</button>';
                }).join("") +
              '</div>' +
              '<span class="hint" id="ctl-step-cur">Schrittweite: 15 mm</span>' +
            '</div>' +
            '<div class="ctl-axis-grid">' + axisRows + '</div>' +
            '<div class="btn-row ctl-axis-home">' +
              '<button class="btn" type="button" data-ctl="axis-home" data-target="xy">X/Y homen</button>' +
              '<button class="btn" type="button" data-ctl="axis-home" data-target="z">Z homen</button>' +
              '<button class="btn" type="button" data-ctl="axis-home" data-target="all">Alle Achsen homen</button>' +
              '<button class="btn danger" type="button" data-ctl="disengage">Motoren lösen</button>' +
            '</div>' +
            '<p class="hint ctl-reason" id="ctl-axis-reason"></p>' +
            '<p class="form-error" id="ctl-err-axis" role="alert" hidden></p>' +
          '</article>' +

          /* ACE */
          '<article class="card c12" data-card="ace">' +
            '<div class="card-head"><h2>ACE</h2><span class="status-pill muted" id="ctl-ace-model">—</span></div>' +
            '<p class="na-text" id="ctl-ace-empty" hidden>Kein ACE erkannt. ACE-Daten und -Befehle sind nicht verfügbar.</p>' +
            '<div id="ctl-ace-content">' +
              '<div class="ctl-ace-grid">' +
                '<div class="ctl-ace-col">' +
                  '<div class="ctl-sub">Filament</div>' +
                  '<p class="hint" id="ctl-ace-active">Aktiver Slot: —</p>' +
                  '<div class="ctl-ace-slots" id="ctl-ace-slots"></div>' +
                  '<div class="btn-row">' +
                    '<button class="btn" type="button" data-ctl="ace-finish" id="ctl-ace-finish">Zuführen beenden (Slot 1)</button>' +
                    '<button class="btn" type="button" data-ctl="ace-retract">Zurückziehen</button>' +
                  '</div>' +
                  '<p class="hint ctl-reason" id="ctl-ace-feed-reason"></p>' +
                  '<div class="ctl-autofeed">' +
                    '<label class="toggle"><input type="checkbox" id="ctl-autofeed">' +
                      '<span class="switch" aria-hidden="true"></span>' +
                      '<span class="toggle-text"><b>Auto-Refill</b>' +
                      '<small>Verhalten nicht dokumentiert, ungetestet. Status: <span id="ctl-autofeed-state">unbekannt</span></small></span>' +
                    '</label>' +
                  '</div>' +
                '</div>' +
                '<div class="ctl-ace-col">' +
                  '<div class="ctl-sub">Trocknung</div>' +
                  '<p class="hint" id="ctl-dry-state">Trocknung: keine Daten</p>' +
                  '<label class="ctl-field" for="ctl-dry-material"><span>Material (Richtwert)</span>' +
                    '<select id="ctl-dry-material">' + presetOptions + '</select></label>' +
                  '<div class="ctl-fields">' +
                    '<label class="ctl-field" for="ctl-dry-temp"><span id="ctl-dry-temp-label">Temperatur (35–55 °C)</span>' +
                      '<input type="number" id="ctl-dry-temp" min="35" max="55" step="1" inputmode="numeric" value="45"></label>' +
                    '<label class="ctl-field" for="ctl-dry-dur"><span>Dauer (1–720 Minuten)</span>' +
                      '<input type="number" id="ctl-dry-dur" min="1" max="720" step="1" inputmode="numeric" value="360"></label>' +
                  '</div>' +
                  '<div class="btn-row">' +
                    '<button class="btn primary" type="button" data-ctl="drying-start">Trocknung starten</button>' +
                    '<button class="btn" type="button" data-ctl="drying-stop">Trocknung stoppen</button>' +
                  '</div>' +
                  '<p class="hint">Richtwerte laut Referenzprojekt (hass-anycubic), keine Herstellerfreigabe. ' +
                    '<span id="ctl-dry-limit-hint"></span></p>' +
                '</div>' +
              '</div>' +
              '<p class="form-error" id="ctl-err-ace" role="alert" hidden></p>' +
            '</div>' +
          '</article>' +
        '</div>';
    },

    /* --------------------------------------------------- Zustand aktualisieren */
    _updateState: function () {
      if (!this._el || !this._ctx || this._mode !== "active") return;
      var s = this._ctx.state;
      var p = s.printer;
      if (!p) return;
      var fmt = this._ctx.fmt;
      var root = this._el;
      var byId = function (id) { return root.querySelector("#" + id); };

      if (this._inputSourceKey !== p.source) {
        this._inputSourceKey = p.source;
        this._nozzleDirty = false;
        this._bedDirty = false;
        this._dryTouched = false;
        this._fanTouched = { part: false, aux: false, ace: false };
        this._zHomed = false;
        this._step = 15;
        this._lastFeedSlot = 1;
        this._speedSig = null;
        this._aceSlotsSig = null;
        var selInit = byId("ctl-dry-material");
        if (selInit) selInit.value = "none";
      }

      var isDemo = p.source === "demo";
      var conn = p.connection || {};
      var status = p.status || "unknown";
      var connected = isDemo || (conn.cloud === "connected" && conn.mqtt === "connected");
      var blockedPrint = status === "printing" || status === "paused";
      var busy = this._busy;
      var ace = p.ace || null;
      var hasAce = !!ace;
      var drying = ace && ace.drying ? ace.drying : null;

      var ck = p.source + "|" + (isDemo ? "demo" : ((conn.cloud || "") + "|" + (conn.mqtt || "")));
      if (this._connKey === null) this._connKey = ck;
      else if (this._connKey !== ck) {
        this._connKey = ck;
        this._zHomed = false;
      }

      /* Banner */
      var alert = byId("ctl-alert");
      if (alert) {
        if (isDemo) {
          alert.innerHTML = '<div class="alert warn" role="status"><b>Demo-Modus: Befehle wirken nur auf die Simulation, nicht auf einen Drucker.</b> ' +
            'Die Antworten sind als simuliert gekennzeichnet.</div>';
        } else if (!connected) {
          alert.innerHTML = '<div class="alert warn" role="status"><b>Keine Verbindung zur Anycubic Cloud.</b> ' +
            'Steuerbefehle sind gesperrt, bis Cloud und MQTT verbunden sind.</div>';
        } else {
          alert.innerHTML = "";
        }
      }

      /* Drucksteuerung */
      var pill = byId("ctl-pill");
      if (pill) {
        var badge = KOBRA.statusFor(p);
        pill.className = "status-pill " + badge.cls;
        pill.innerHTML = '<span class="dot ' + badge.dot + '"></span>' + esc(badge.label);
      }
      var jobEl = byId("ctl-job");
      if (jobEl) {
        jobEl.textContent = (p.job && p.job.filename)
          ? p.job.filename
          : (isDemo ? "Kein aktiver Druckauftrag." : "Kein Auftrag gemeldet.");
      }
      var printReason = byId("ctl-print-reason");
      if (printReason) {
        if (!connected) printReason.textContent = CONN_REASON;
        else if (blockedPrint) printReason.textContent = "";
        else if (status === "finished") printReason.textContent = "Der letzte Druck ist abgeschlossen. Es läuft kein Druck.";
        else if (status === "offline") printReason.textContent = "Der Drucker ist offline.";
        else printReason.textContent = "Es läuft gerade kein Druck.";
      }

      /* Temperaturen */
      var temps = p.temps || {};
      var nz = temps.nozzle || {};
      var bd = temps.bed || {};
      var tn = byId("ctl-t-nozzle");
      if (tn) tn.textContent = (nz.actual != null ? fmt.temp(nz.actual) : "—") + " · Ziel " + (nz.target != null ? fmt.temp(nz.target) : "—");
      var tb = byId("ctl-t-bed");
      if (tb) tb.textContent = (bd.actual != null ? fmt.temp(bd.actual) : "—") + " · Ziel " + (bd.target != null ? fmt.temp(bd.target) : "—");
      var nIn = byId("ctl-nozzle");
      var bIn = byId("ctl-bed");
      if (nIn && !this._nozzleDirty && document.activeElement !== nIn) {
        nIn.value = nz.target != null ? String(Math.round(Number(nz.target))) : "";
      }
      if (bIn && !this._bedDirty && document.activeElement !== bIn) {
        bIn.value = bd.target != null ? String(Math.round(Number(bd.target))) : "";
      }

      /* Lüfter */
      var fans = p.fans || {};
      FANS.forEach(function (def) {
        var cur = fans[def.key];
        var curEl = byId("ctl-fan-" + def.key + "-cur");
        if (curEl) curEl.textContent = cur != null && !isNaN(cur) ? fmt.num(cur, 0) + " %" : "—";
        var slider = byId("ctl-fan-" + def.key);
        var out = byId("ctl-fan-" + def.key + "-val");
        if (slider && out && !this._fanTouched[def.key] && document.activeElement !== slider) {
          slider.value = cur != null && !isNaN(cur) ? String(Math.max(0, Math.min(100, Math.round(Number(cur))))) : "0";
          out.textContent = slider.value + " %";
        }
      }, this);

      /* Geschwindigkeit */
      var speed = p.speed || null;
      var modes = (speed && Array.isArray(speed.available_modes) && speed.available_modes.length) ? speed.available_modes : null;
      var curMode = speed ? (speed.mode != null ? speed.mode : null) : null;
      var curPct = speed ? speed.pct : null;
      var speedCur = byId("ctl-speed-cur");
      if (speedCur) {
        speedCur.textContent = speed
          ? ((curMode != null ? curMode : "—") + (curPct != null ? " · " + fmt.num(curPct, 0) + " %" : ""))
          : "—";
      }
      var canSpeed = status === "printing" || status === "paused";
      var speedSig = JSON.stringify(modes) + "|" + (curMode == null ? "" : curMode) + "|" + (canSpeed ? "1" : "0") + "|" + (connected ? "1" : "0");
      if (speedSig !== this._speedSig) {
        this._speedSig = speedSig;
        var modesBox = byId("ctl-speed-modes");
        if (modesBox) {
          if (!modes) {
            modesBox.innerHTML = '<p class="na-text">Der Drucker meldet keine Geschwindigkeitsmodi.</p>';
          } else {
            modesBox.innerHTML = modes.map(function (m) {
              return '<button class="btn small ctl-mode' + (curMode != null && m.title === curMode ? " active" : "") +
                '" type="button" data-ctl="speed" data-mode="' + esc(m.mode) + '">' + esc(m.title) + '</button>';
            }).join("");
          }
        }
      }
      var speedReason = byId("ctl-speed-reason");
      if (speedReason) {
        if (!connected) speedReason.textContent = CONN_REASON;
        else if (!canSpeed) speedReason.textContent = "Nur während eines Drucks verfügbar.";
        else if (!modes) speedReason.textContent = "Der Drucker meldet keine Geschwindigkeitsmodi.";
        else speedReason.textContent = "";
      }

      /* Licht */
      var lightState = byId("ctl-light-state");
      if (lightState) lightState.textContent = p.light === true ? "An" : p.light === false ? "Aus" : "unbekannt";
      var lightBtn = byId("ctl-btn-light");
      if (lightBtn) lightBtn.textContent = p.light === true ? "Licht ausschalten" : "Licht einschalten";

      /* Achsen: Schrittweite und Beschriftungen */
      Array.prototype.forEach.call(root.querySelectorAll('[data-ctl="step"]'), function (b) {
        var on = Number(b.getAttribute("data-step")) === this._step;
        b.classList.toggle("active", on);
        b.setAttribute("aria-pressed", on ? "true" : "false");
      }, this);
      var stepCur = byId("ctl-step-cur");
      if (stepCur) stepCur.textContent = "Schrittweite: " + this._step + " mm";
      Array.prototype.forEach.call(root.querySelectorAll('[data-ctl="axis-move"]'), function (b) {
        var ax = b.getAttribute("data-axis");
        var dir = b.getAttribute("data-dir");
        var label = ax.toUpperCase() + (dir === "plus" ? " plus " : " minus ") + this._step + " Millimeter";
        b.setAttribute("aria-label", label);
      }, this);
      var axisReason = byId("ctl-axis-reason");
      if (axisReason) {
        if (!connected) axisReason.textContent = CONN_REASON;
        else if (blockedPrint) axisReason.textContent = "Achsen sind während eines Drucks gesperrt.";
        else if (!this._zHomed) axisReason.textContent = "Z zuerst separat homen, dann sind Z-Bewegungen möglich.";
        else axisReason.textContent = "";
      }

      /* ACE */
      var modelEl = byId("ctl-ace-model");
      var emptyEl = byId("ctl-ace-empty");
      var contentEl = byId("ctl-ace-content");
      if (modelEl) modelEl.textContent = hasAce ? (ace.model || "ACE") : "Kein ACE erkannt";
      if (emptyEl) emptyEl.hidden = hasAce;
      if (contentEl) contentEl.hidden = !hasAce;
      if (hasAce) {
        var activeSlot = null;
        (ace.slots || []).forEach(function (sl) {
          if (sl && sl.loaded === true) activeSlot = sl.index;
        });
        var activeEl = byId("ctl-ace-active");
        if (activeEl) activeEl.textContent = "Aktiver Slot: " + (activeSlot != null ? activeSlot : "keiner gemeldet");
        this._updateAceSlots(ace);

        var feedReason = byId("ctl-ace-feed-reason");
        if (feedReason) {
          if (!connected) feedReason.textContent = CONN_REASON;
          else if (blockedPrint) feedReason.textContent = "Während eines Drucks gesperrt.";
          else feedReason.textContent = "";
        }
        var cb = byId("ctl-autofeed");
        if (cb) {
          if (!busy) cb.checked = ace.auto_feed === true;
          var afState = byId("ctl-autofeed-state");
          if (afState) afState.textContent = ace.auto_feed === true ? "An" : ace.auto_feed === false ? "Aus" : "unbekannt";
        }
        var dryState = byId("ctl-dry-state");
        if (dryState) dryState.textContent = "Trocknung: " + dryingLabel(drying, fmt);
        var isPro = ace.model_id === 40001;
        var maxT = isPro ? 55 : 70;
        var tempIn = byId("ctl-dry-temp");
        var durIn = byId("ctl-dry-dur");
        var tempLbl = byId("ctl-dry-temp-label");
        var limitHint = byId("ctl-dry-limit-hint");
        if (tempIn) tempIn.max = String(maxT);
        if (tempLbl) tempLbl.textContent = isPro ? "Temperatur (35–55 °C)" : "Temperatur (35–70 °C, ungetestet)";
        if (limitHint) {
          limitHint.textContent = isPro
            ? "ACE Pro Gen 1: höchstens 55 °C."
            : (ace.model_id === 40002
              ? "ACE 2 Pro: am Kobra S1 im Cloud-Modus nicht bestätigt und hier ungetestet."
              : "ACE-Modell unbekannt; Angaben ungetestet.");
        }
        if (!this._dryTouched && tempIn && durIn) {
          var initTemp = drying && drying.target_temp != null ? Number(drying.target_temp) : 45;
          var initDur = drying && drying.total_min != null && drying.total_min > 0 ? Number(drying.total_min) : 360;
          tempIn.value = String(Math.min(Math.max(35, Math.round(initTemp)), maxT));
          durIn.value = String(Math.min(720, Math.max(1, Math.round(initDur))));
        } else if (tempIn && Number(tempIn.value) > maxT) {
          tempIn.value = String(maxT);
        }
      }

      /* ---------------- Sperren setzen ---------------- */
      var all = function (sel) { return Array.prototype.slice.call(root.querySelectorAll(sel)); };

      all('[data-ctl="print"]').forEach(function (b) {
        var act = b.getAttribute("data-act");
        if (act === "pause") {
          var okP = connected && !busy && status === "printing";
          setDisabled(b, !okP, !connected ? CONN_REASON : (busy ? "Bitte warten …" : "Es läuft gerade kein Druck, der pausiert werden kann."));
        } else if (act === "resume") {
          var okR = connected && !busy && status === "paused";
          setDisabled(b, !okR, !connected ? CONN_REASON : (busy ? "Bitte warten …" : "Der Druck ist nicht pausiert."));
        } else {
          var okC = connected && !busy && (status === "printing" || status === "paused");
          setDisabled(b, !okC, !connected ? CONN_REASON : (busy ? "Bitte warten …" : "Es läuft kein Druck, der abgebrochen werden kann."));
        }
      });

      all('[data-ctl="temp"]').forEach(function (b) {
        setDisabled(b, !connected || busy, !connected ? CONN_REASON : (busy ? "Bitte warten …" : ""));
      });
      [nIn, bIn].forEach(function (inp) {
        if (inp) inp.disabled = !connected || busy;
      });

      all('[data-ctl="fan"]').forEach(function (b) {
        setDisabled(b, !connected || busy, !connected ? CONN_REASON : (busy ? "Bitte warten …" : ""));
      });
      all("input[data-fan-range]").forEach(function (inp) {
        inp.disabled = !connected || busy;
      });

      all('[data-ctl="speed"]').forEach(function (b) {
        var dis = !connected || busy || !canSpeed || !modes;
        var why = !connected ? CONN_REASON : (busy ? "Bitte warten …" : (!canSpeed ? "Nur während eines Drucks verfügbar." : (!modes ? "Der Drucker meldet keine Geschwindigkeitsmodi." : "")));
        setDisabled(b, dis, why);
      });

      setDisabled(lightBtn, !connected || busy, !connected ? CONN_REASON : (busy ? "Bitte warten …" : ""));

      all('[data-ctl="axis-move"]').forEach(function (b) {
        var ax = b.getAttribute("data-axis");
        var zWait = ax === "z" && !this._zHomed;
        var dis = !connected || busy || blockedPrint || zWait;
        var why = !connected ? CONN_REASON : (busy ? "Bitte warten …" : (blockedPrint ? PRINT_REASON : (zWait ? "Z zuerst separat homen." : "")));
        setDisabled(b, dis, why);
      }, this);
      all('[data-ctl="axis-home"]').forEach(function (b) {
        var dis = !connected || busy || blockedPrint;
        var why = !connected ? CONN_REASON : (busy ? "Bitte warten …" : (blockedPrint ? PRINT_REASON : ""));
        setDisabled(b, dis, why);
      });
      all('[data-ctl="disengage"]').forEach(function (b) {
        var dis = !connected || busy || blockedPrint;
        var why = !connected ? CONN_REASON : (busy ? "Bitte warten …" : (blockedPrint ? PRINT_REASON : ""));
        setDisabled(b, dis, why);
      });

      var aceConnDis = !connected || busy || !hasAce;
      var aceConnWhy = !connected ? CONN_REASON : (busy ? "Bitte warten …" : (!hasAce ? "Kein ACE erkannt." : ""));
      var aceFeedDis = aceConnDis || blockedPrint;
      var aceFeedWhy = !connected ? CONN_REASON : (busy ? "Bitte warten …" : (!hasAce ? "Kein ACE erkannt." : (blockedPrint ? "Während eines Drucks gesperrt." : "")));
      all('[data-ctl="ace-feed"]').forEach(function (b) { setDisabled(b, aceFeedDis, aceFeedWhy); });
      all('[data-ctl="ace-finish"], [data-ctl="ace-retract"]').forEach(function (b) { setDisabled(b, aceFeedDis, aceFeedWhy); });

      var cbEl = byId("ctl-autofeed");
      if (cbEl) setDisabled(cbEl, aceConnDis, aceConnWhy);

      var dryInputs = [byId("ctl-dry-material"), byId("ctl-dry-temp"), byId("ctl-dry-dur")];
      dryInputs.forEach(function (inp) { if (inp) inp.disabled = aceConnDis; });
      all('[data-ctl="drying-start"]').forEach(function (b) { setDisabled(b, aceConnDis, aceConnWhy); });
      all('[data-ctl="drying-stop"]').forEach(function (b) {
        var stopBlocked = !(drying == null || drying.active === true);
        setDisabled(b, aceConnDis || stopBlocked, !aceConnDis && stopBlocked ? "Es läuft keine Trocknung." : aceConnWhy);
      });

      all('[data-ctl="step"]').forEach(function (b) { b.disabled = busy; });
    },

    _updateAceSlots: function (ace) {
      var root = this._el;
      var box = root ? root.querySelector("#ctl-ace-slots") : null;
      if (!box) return;
      var slots = Array.isArray(ace.slots) ? ace.slots : [];
      var sig = JSON.stringify({
        m: ace.model_id == null ? null : ace.model_id,
        l: this._lastFeedSlot,
        s: slots.map(function (sl) {
          return sl ? [sl.index, sl.present === true, sl.material || null, sl.color_hex || null, sl.loaded === true] : null;
        })
      });
      if (sig !== this._aceSlotsSig) {
        this._aceSlotsSig = sig;
        var html = "";
        var any = false;
        slots.forEach(function (sl) {
          if (!sl || sl.present !== true) return;
          any = true;
          html +=
            '<div class="ctl-ace-slot">' +
              '<span class="swatch" style="background:' + safeColor(sl.color_hex) + '"></span>' +
              '<span class="ctl-ace-slot-name">Slot ' + esc(sl.index) + ' · ' + esc(sl.material || "Unbekannt") +
                (sl.loaded === true ? ' <em>aktiv</em>' : "") + '</span>' +
              '<button class="btn small" type="button" data-ctl="ace-feed" data-slot="' + esc(sl.index) + '">Zuführen</button>' +
            '</div>';
        });
        box.innerHTML = any ? html : '<p class="na-text">Keine belegten Slots gemeldet.</p>';
      }
      var fin = root.querySelector("#ctl-ace-finish");
      if (fin) fin.textContent = "Zuführen beenden (Slot " + this._lastFeedSlot + ")";
    },

    /* ------------------------------------------------------------ Dialoge */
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
      m.className = "ctl-modal";
      m.innerHTML =
        '<div class="ctl-modal-back" data-modal-cancel></div>' +
        '<div class="ctl-modal-box" role="dialog" aria-modal="true" aria-labelledby="ctl-modal-title" aria-describedby="ctl-modal-text">' +
          '<h3 id="ctl-modal-title"></h3>' +
          '<p id="ctl-modal-text"></p>' +
          '<div class="btn-row ctl-modal-actions">' +
            '<button class="btn" type="button" data-modal-cancel>Abbrechen</button>' +
            '<button class="btn ' + (opts.danger ? "danger" : "primary") + '" type="button" id="ctl-modal-ok"></button>' +
          '</div>' +
        '</div>';
      m.querySelector("#ctl-modal-title").textContent = opts.title || "Bestätigen";
      m.querySelector("#ctl-modal-text").textContent = opts.text || "";
      m.querySelector("#ctl-modal-ok").textContent = opts.okLabel || "Bestätigen";
      m.addEventListener("click", function (ev) {
        var t = ev.target;
        if (t && t.closest) {
          if (t.closest("[data-modal-cancel]")) self._closeModal(false);
          else if (t.closest("#ctl-modal-ok")) self._closeModal(true);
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
      try { m.querySelector("#ctl-modal-ok").focus(); } catch (e) { /* egal */ }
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
    },

    /* ------------------------------------------------------------- Fehler */
    _showError: function (card, msg) {
      var el = this._el ? this._el.querySelector("#ctl-err-" + card) : null;
      if (!el) return;
      el.textContent = msg || "";
      el.hidden = !msg;
    },

    /* ------------------------------------------------------------- Anfragen */
    _run: async function (card, fn) {
      if (this._busy) return false;
      var self = this;
      this._busy = true;
      this._showError(card, "");
      this._updateState();
      try {
        var res = await fn();
        var msg = res && res.message ? res.message : "Befehl gesendet.";
        if (self._ctx) self._ctx.toast(msg);
        return true;
      } catch (err) {
        self._showError(card, (err && err.message) ? err.message : "Befehl fehlgeschlagen.");
        return false;
      } finally {
        self._busy = false;
        if (self._el) self._updateState();
      }
    },

    /* ------------------------------------------------------------- Eingaben */
    _readNozzle: function () {
      var el = this._el.querySelector("#ctl-nozzle");
      var raw = el ? String(el.value).trim() : "";
      if (raw === "") return { error: "Bitte eine Düsentemperatur eingeben.", field: "ctl-nozzle" };
      if (!/^\d+$/.test(raw)) return { error: "Düsentemperatur muss eine ganze Zahl sein.", field: "ctl-nozzle" };
      var n = parseInt(raw, 10);
      if (n < 0 || n > NOZZLE_MAX) return { error: "Düsentemperatur muss zwischen 0 und 320 °C liegen.", field: "ctl-nozzle" };
      return { value: n };
    },

    _readBed: function () {
      var el = this._el.querySelector("#ctl-bed");
      var raw = el ? String(el.value).trim() : "";
      if (raw === "") return { error: "Bitte eine Betttemperatur eingeben.", field: "ctl-bed" };
      if (!/^\d+$/.test(raw)) return { error: "Betttemperatur muss eine ganze Zahl sein.", field: "ctl-bed" };
      var n = parseInt(raw, 10);
      if (n < 0 || n > BED_MAX) return { error: "Betttemperatur muss zwischen 0 und 120 °C liegen.", field: "ctl-bed" };
      return { value: n };
    },

    _readDrying: function () {
      var root = this._el;
      var tIn = root.querySelector("#ctl-dry-temp");
      var dIn = root.querySelector("#ctl-dry-dur");
      var s = this._ctx.state;
      var ace = s.printer ? s.printer.ace : null;
      var isPro = !!(ace && ace.model_id === 40001);
      var rawT = tIn ? String(tIn.value).trim() : "";
      var rawD = dIn ? String(dIn.value).trim() : "";
      if (rawT === "") return { error: "Bitte eine Trocknungstemperatur eingeben.", field: "ctl-dry-temp" };
      if (!/^\d+$/.test(rawT)) return { error: "Trocknungstemperatur muss eine ganze Zahl sein.", field: "ctl-dry-temp" };
      var temp = parseInt(rawT, 10);
      if (isPro && temp > 55) return { error: "ACE Pro Gen 1 erlaubt höchstens 55 °C Trocknungstemperatur.", field: "ctl-dry-temp" };
      if (temp < 35 || temp > 70) return { error: "Trocknungstemperatur muss zwischen 35 und 70 °C liegen.", field: "ctl-dry-temp" };
      if (rawD === "") return { error: "Bitte eine Trocknungsdauer eingeben.", field: "ctl-dry-dur" };
      if (!/^\d+$/.test(rawD)) return { error: "Trocknungsdauer muss eine ganze Zahl sein.", field: "ctl-dry-dur" };
      var dur = parseInt(rawD, 10);
      if (dur < 1 || dur > 720) return { error: "Trocknungsdauer muss zwischen 1 und 720 Minuten liegen.", field: "ctl-dry-dur" };
      return { temp: temp, duration_min: dur };
    },

    _failInput: function (card, res) {
      this._showError(card, res.error);
      var f = res.field ? this._el.querySelector("#" + res.field) : null;
      if (f && f.focus) f.focus();
    },

    _applyDryPreset: function (id) {
      var preset = null;
      DRY_PRESETS.forEach(function (p) { if (p.id === id) preset = p; });
      if (!preset) return;
      var s = this._ctx.state;
      var ace = s.printer ? s.printer.ace : null;
      var maxT = ace && ace.model_id === 40001 ? 55 : 70;
      var tIn = this._el.querySelector("#ctl-dry-temp");
      var dIn = this._el.querySelector("#ctl-dry-dur");
      if (tIn) tIn.value = String(Math.min(preset.temp, maxT));
      if (dIn) dIn.value = String(preset.min);
      this._dryTouched = true;
      this._showError("ace", "");
    },

    _handleInput: function (ev) {
      var t = ev.target;
      if (!t || !t.id && !t.getAttribute) return;
      if (t.getAttribute && t.getAttribute("data-fan-range")) {
        var fan = t.getAttribute("data-fan-range");
        this._fanTouched[fan] = true;
        var out = this._el.querySelector("#ctl-fan-" + fan + "-val");
        if (out) out.textContent = t.value + " %";
        return;
      }
      if (t.id === "ctl-nozzle") this._nozzleDirty = true;
      else if (t.id === "ctl-bed") this._bedDirty = true;
      else if (t.id === "ctl-dry-temp" || t.id === "ctl-dry-dur") this._dryTouched = true;
    },

    _handleChange: function (ev) {
      var t = ev.target;
      if (!t || !t.id) return;
      if (t.id === "ctl-dry-material") {
        this._applyDryPreset(t.value);
      } else if (t.id === "ctl-autofeed") {
        this._onAutoFeedChange(t.checked);
      }
    },

    _onAutoFeedChange: async function (checked) {
      if (this._busy) return;
      var ok = await this._run("ace", () => this._ctx.api.post("/api/control/ace", { action: "auto_feed", enabled: !!checked }));
      if (!ok && this._el) this._updateState();
    },

    /* ------------------------------------------------------------- Aktionen */
    _handleClick: async function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest("[data-ctl]") : null;
      if (!btn || btn.disabled || !this._el) return;
      var ctl = btn.getAttribute("data-ctl");
      var api = this._ctx.api;

      if (ctl === "goto") {
        this._ctx.navigate(btn.getAttribute("data-route"));
        return;
      }
      if (ctl === "retry") {
        this._ctx.reload();
        return;
      }
      if (ctl === "step") {
        var st = parseInt(btn.getAttribute("data-step"), 10);
        if (STEPS.indexOf(st) !== -1) {
          this._step = st;
          this._updateState();
        }
        return;
      }
      if (this._busy) return;

      if (ctl === "print") {
        var act = btn.getAttribute("data-act");
        if (act === "cancel") {
          var okCancel = await this._askConfirm({
            title: "Druck wirklich abbrechen?",
            text: "Der laufende Druck wird beendet. Das lässt sich nicht rückgängig machen.",
            okLabel: "Ja, Druck abbrechen",
            danger: true
          });
          if (!okCancel) return;
          await this._run("print", function () { return api.post("/api/control/print", { action: "cancel", confirm: true }); });
        } else if (act === "pause" || act === "resume") {
          await this._run("print", function () { return api.post("/api/control/print", { action: act }); });
        }
        return;
      }

      if (ctl === "temp") {
        var tact = btn.getAttribute("data-act");
        var self = this;
        if (tact === "off") {
          var okOff = await this._askConfirm({
            title: "Heizung ausschalten?",
            text: "Düse und Bett werden auf 0 °C gesetzt. Der Drucker heizt dann nicht mehr.",
            okLabel: "Heizung aus",
            danger: true
          });
          if (!okOff) return;
          await this._run("temp", function () { return api.post("/api/control/temperature", { nozzle: 0, bed: 0 }); });
          return;
        }
        if (tact === "nozzle") {
          var nr = this._readNozzle();
          if (nr.error) { this._failInput("temp", nr); return; }
          await this._run("temp", function () { return api.post("/api/control/temperature", { nozzle: nr.value, bed: null }); });
        } else if (tact === "bed") {
          var br = this._readBed();
          if (br.error) { this._failInput("temp", br); return; }
          await this._run("temp", function () { return api.post("/api/control/temperature", { nozzle: null, bed: br.value }); });
        } else if (tact === "both") {
          var n2 = this._readNozzle();
          if (n2.error) { this._failInput("temp", n2); return; }
          var b2 = this._readBed();
          if (b2.error) { this._failInput("temp", b2); return; }
          await this._run("temp", function () { return api.post("/api/control/temperature", { nozzle: n2.value, bed: b2.value }); });
        }
        return;
      }

      if (ctl === "fan") {
        var fanKey = btn.getAttribute("data-fan");
        var slider = this._el.querySelector("#ctl-fan-" + fanKey);
        var v = slider ? parseInt(slider.value, 10) : NaN;
        if (isNaN(v) || v < 0 || v > 100) {
          this._showError("fan", "Lüfterleistung muss zwischen 0 und 100 % liegen.");
          return;
        }
        await this._run("fan", () => api.post("/api/control/fan", { fan: fanKey, pct: v }));
        return;
      }

      if (ctl === "speed") {
        var mode = parseInt(btn.getAttribute("data-mode"), 10);
        if (isNaN(mode)) return;
        await this._run("speed", () => api.post("/api/control/speed", { mode: mode }));
        return;
      }

      if (ctl === "light") {
        var cur = this._ctx.state.printer;
        var wantOn = !(cur && cur.light === true);
        await this._run("light", () => api.post("/api/control/light", { on: wantOn }));
        return;
      }

      if (ctl === "axis-move") {
        var axis = btn.getAttribute("data-axis");
        var dir = btn.getAttribute("data-dir");
        if (["x", "y", "z"].indexOf(axis) === -1 || (dir !== "plus" && dir !== "minus")) return;
        var step = this._step;
        if (axis === "z") {
          var okZ = await this._askConfirm({
            title: "Z-Achse bewegen?",
            text: "Z " + (dir === "plus" ? "+" : "−") + " " + step + " mm. Achte auf den Abstand zwischen Düse und Druckbett.",
            okLabel: "Z bewegen"
          });
          if (!okZ) return;
          await this._run("axis", function () {
            return api.post("/api/control/axis", { action: "move", axis: "z", direction: dir, step: step, confirm: true });
          });
        } else {
          await this._run("axis", function () {
            return api.post("/api/control/axis", { action: "move", axis: axis, direction: dir, step: step });
          });
        }
        return;
      }

      if (ctl === "axis-home") {
        var target = btn.getAttribute("data-target");
        if (["xy", "z", "all"].indexOf(target) === -1) return;
        var selfAxis = this;
        if (target === "all") {
          var okAll = await this._askConfirm({
            title: "Alle Achsen homen?",
            text: "Der Drucker homt zuerst X/Y und danach Z. Der Druckkopf fährt dabei in die Endpositionen.",
            okLabel: "Alle Achsen homen"
          });
          if (!okAll) return;
        }
        var okHome = await this._run("axis", function () {
          return api.post("/api/control/axis", { action: "home", target: target });
        });
        if (okHome && (target === "z" || target === "all")) {
          selfAxis._zHomed = true;
          if (selfAxis._el) selfAxis._updateState();
        }
        return;
      }

      if (ctl === "disengage") {
        var okDis = await this._askConfirm({
          title: "Motoren lösen?",
          text: "Die Motoren werden stromlos. Der Druckkopf kann danach von Hand bewegt werden. Vor der nächsten Bewegung sind die Achsen neu zu homen.",
          okLabel: "Motoren lösen",
          danger: true
        });
        if (!okDis) return;
        var selfDis = this;
        var okD = await this._run("axis", function () {
          return api.post("/api/control/axis", { action: "disengage", confirm: true });
        });
        if (okD) {
          selfDis._zHomed = false;
          if (selfDis._el) selfDis._updateState();
        }
        return;
      }

      if (ctl === "ace-feed") {
        var slot = parseInt(btn.getAttribute("data-slot"), 10);
        if (isNaN(slot)) return;
        var okFeed = await this._askConfirm({
          title: "Filament zuführen?",
          text: "Slot " + slot + " wird bis zur Düse zugeführt. Der Drucker muss dafür bereit sein. Währenddessen nicht am Hotend arbeiten.",
          okLabel: "Zuführen"
        });
        if (!okFeed) return;
        var selfFeed = this;
        var okF = await this._run("ace", function () {
          return api.post("/api/control/ace", { action: "feed", slot: slot });
        });
        if (okF) {
          selfFeed._lastFeedSlot = slot;
          if (selfFeed._el) selfFeed._updateState();
        }
        return;
      }

      if (ctl === "ace-finish") {
        var finishSlot = this._lastFeedSlot;
        await this._run("ace", function () {
          return api.post("/api/control/ace", { action: "feed_finish", slot: finishSlot });
        });
        return;
      }

      if (ctl === "ace-retract") {
        var okRet = await this._askConfirm({
          title: "Filament zurückziehen?",
          text: "Das aktuell geladene Filament wird aus dem Hotend zurückgezogen.",
          okLabel: "Zurückziehen"
        });
        if (!okRet) return;
        await this._run("ace", function () { return api.post("/api/control/ace", { action: "retract" }); });
        return;
      }

      if (ctl === "drying-start") {
        var dr = this._readDrying();
        if (dr.error) { this._failInput("ace", dr); return; }
        var fmt = this._ctx.fmt;
        var okStart = await this._askConfirm({
          title: "Trocknung starten?",
          text: "Der ACE trocknet mit " + dr.temp + " °C für " + dr.duration_min + " Minuten (" + fmt.durationMin(dr.duration_min) +
            "). Achte auf ausreichende Belüftung und die Herstellerangaben deines Filaments.",
          okLabel: "Trocknung starten"
        });
        if (!okStart) return;
        await this._run("ace", function () {
          return api.post("/api/control/ace", { action: "drying_start", temp: dr.temp, duration_min: dr.duration_min, confirm: true });
        });
        return;
      }

      if (ctl === "drying-stop") {
        await this._run("ace", function () { return api.post("/api/control/ace", { action: "drying_stop" }); });
        return;
      }
    }
  };

  KOBRA.registerView(view);
})();
