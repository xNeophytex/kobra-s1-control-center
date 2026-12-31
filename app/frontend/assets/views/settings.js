/* KOBRA S1 Control Center – Einstellungen (Welle 2)
 * Token-Status, Token speichern/löschen, Demo-Schalter, Verbindung.
 * Der Tokenwert wird nie angezeigt und nie geloggt.
 */
(function () {
  "use strict";
  var KOBRA = window.KOBRA;

  function esc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function tokenInfo(t, fmt) {
    t = t || { present: false, state: "missing" };
    var days = t.days_left != null ? fmt.num(t.days_left, 0) : null;
    switch (t.state) {
      case "valid":
        return {
          cls: "ok", label: "Gültig",
          text: days != null ? "Token ist hinterlegt und noch " + days + " Tage gültig." : "Token ist hinterlegt."
        };
      case "expiring":
        return {
          cls: "warn", label: "Läuft bald ab",
          text: days != null ? "Token läuft in " + days + " Tagen ab. Bitte erneuern." : "Token läuft bald ab. Bitte erneuern."
        };
      case "expired":
        return { cls: "bad", label: "Abgelaufen", text: "Der Token ist abgelaufen. Bitte einen neuen Slicer-Token eingeben." };
      case "invalid":
        return { cls: "bad", label: "Ungültig", text: "Die gespeicherte Datei enthält kein gültiges Token-Format. Bitte neu eingeben." };
      case "missing":
        return { cls: "muted", label: "Kein Token", text: "Noch kein Token gespeichert. Ohne Slicer-Token keine Verbindung zur Anycubic Cloud." };
      default:
        return { cls: "muted", label: "Unbekannt", text: "Der Zustand des Tokens ist unbekannt." };
    }
  }

  var SOURCE_LABEL = { demo: "Demo (simuliert)", live: "Live (Anycubic Cloud)", none: "Keine" };

  function mqttLabel(v) {
    switch (v) {
      case "connected": return "Verbunden";
      case "connecting": return "Verbinde …";
      case "disconnected": return "Getrennt";
      case "off": return "Aus";
      default: return "—";
    }
  }

  var view = {
    id: "settings",
    title: "Einstellungen",
    group: "System",
    stage: 1,

    mount: function (el, ctx) {
      var self = this;
      this._el = el;
      this._ctx = ctx;
      this._busyDemo = false;
      this._busyToken = false;
      this._busyAuth = false;
      this._auth = null;
      this._generatedToken = null;
      this._authErrorText = "";

      el.innerHTML =
        '<div class="page-head"><div><h1>Einstellungen</h1>' +
          '<p>Token für die Anycubic Cloud, Demo-Modus und Verbindungsstatus.</p></div>' +
          '<div class="stamp">Kobra S1 Control Center · Welle 2</div></div>' +
        '<div class="grid">' +
          '<article class="card c7">' +
            '<div class="card-head"><h2>Anycubic Slicer-Token</h2>' +
              '<span class="status-pill muted" id="tk-pill">Lade …</span></div>' +
            '<p class="muted" id="tk-desc">Token-Status wird geladen.</p>' +
            '<div class="meta-list" id="tk-meta" hidden></div>' +
            '<form id="tk-form" class="token-form" autocomplete="off" novalidate>' +
              '<label class="field" for="tk-input"><span>Neuer Slicer-Token</span>' +
                '<input type="password" id="tk-input" name="token" placeholder="eyJ…" ' +
                  'autocomplete="new-password" spellcheck="false" autocapitalize="off" aria-describedby="tk-hint">' +
              '</label>' +
              '<button class="btn primary" type="submit" id="tk-save">Token speichern</button>' +
            '</form>' +
            '<p class="form-error" id="tk-error" role="alert" hidden></p>' +
            '<div class="btn-row" style="margin-top:10px">' +
              '<button class="btn danger" type="button" id="tk-del" hidden>Token löschen</button>' +
            '</div>' +
            '<p class="hint" id="tk-hint">Der Slicer-Token ist ein langer Text, der mit „eyJ“ beginnt, und etwa 90 Tage gültig. ' +
              'Er wird nur lokal auf dem Server gespeichert und nie an den Browser zurückgegeben. ' +
              'Ein Web-Token reicht nicht für MQTT und Steuerung.</p>' +
          '</article>' +
          '<div class="c5 stack">' +
            '<article class="card">' +
              '<div class="card-head"><h2>Demo-Modus</h2><span class="hint">Standardmäßig aus</span></div>' +
              '<label class="toggle"><input type="checkbox" id="demo-toggle">' +
                '<span class="switch" aria-hidden="true"></span>' +
                '<span class="toggle-text"><b>Simulierte Daten anzeigen</b>' +
                '<small>Kein Drucker nötig. Alle Werte sind als Demo gekennzeichnet.</small></span>' +
              '</label>' +
              '<p class="hint">Im Demo-Modus zeigt die Anwendung erfundene Beispieldaten, klar markiert als „Demo“. ' +
                'Schalte ihn aus, bevor du echte Druckerdaten erwartest.</p>' +
            '</article>' +
            '<article class="card">' +
              '<div class="card-head"><h2>Verbindung</h2></div>' +
              '<div class="kv"><span>Quelle</span><b id="conn-source">—</b></div>' +
              '<div class="kv"><span>Cloud-Prüfung</span><b id="conn-cloud">—</b></div>' +
              '<div class="kv"><span>MQTT</span><b id="conn-mqtt">—</b></div>' +
              '<p class="hint" id="conn-note"></p>' +
            '</article>' +
          '</div>' +
        '</div>' +
        '<div class="grid" style="margin-top:14px"><article class="card c12" id="auth-card">' +
          '<div class="card-head"><h2>Zugriffsschutz</h2><span class="status-pill muted" id="auth-pill">Lade …</span></div>' +
          '<p class="muted" id="auth-desc">Status des Zugriffsschutzes wird geladen.</p>' +
          '<div id="auth-token-box" class="auth-token-box" hidden></div>' +
          '<div id="auth-off-view" hidden>' +
            '<div class="auth-cols">' +
              '<form id="auth-pw-form" class="auth-form" autocomplete="off" novalidate>' +
                '<label class="field" for="auth-pw"><span>Passwort setzen (mindestens 8 Zeichen)</span>' +
                  '<input type="password" id="auth-pw" autocomplete="new-password" spellcheck="false">' +
                '</label>' +
                '<div class="auth-actions"><button class="btn primary" type="submit" id="auth-pw-save">Passwort setzen</button></div>' +
              '</form>' +
              '<div class="auth-form">' +
                '<p class="hint">Alternativ einen langen Zugangstoken erzeugen. Er wird nur einmal angezeigt.</p>' +
                '<div class="auth-actions"><button class="btn" type="button" id="auth-token-create">Zugangstoken erzeugen</button></div>' +
              '</div>' +
            '</div>' +
          '</div>' +
          '<div id="auth-on-view" hidden>' +
            '<label class="field" for="auth-current"><span>Aktuelles Passwort oder Zugangstoken (für Änderungen nötig)</span>' +
              '<input type="password" id="auth-current" autocomplete="current-password" spellcheck="false">' +
            '</label>' +
            '<div class="auth-cols">' +
              '<form id="auth-change-form" class="auth-form" autocomplete="off" novalidate>' +
                '<label class="field" for="auth-new-pw"><span>Neues Passwort (mindestens 8 Zeichen)</span>' +
                  '<input type="password" id="auth-new-pw" autocomplete="new-password" spellcheck="false">' +
                '</label>' +
                '<div class="auth-actions"><button class="btn primary" type="submit" id="auth-pw-change">Passwort setzen</button></div>' +
              '</form>' +
              '<div class="auth-form">' +
                '<p class="hint">Ein neuer Token ersetzt den alten. Passwort- oder Token-Wechsel meldet alle anderen Geräte ab.</p>' +
                '<div class="auth-actions">' +
                  '<button class="btn" type="button" id="auth-token-new">Neuen Token erzeugen</button>' +
                  '<button class="btn" type="button" id="auth-logout-all">Alle Geräte abmelden</button>' +
                  '<button class="btn danger" type="button" id="auth-disable">Schutz ausschalten</button>' +
                '</div>' +
              '</div>' +
            '</div>' +
          '</div>' +
          '<p class="form-error" id="auth-error" role="alert" hidden></p>' +
          '<div class="auth-actions" id="auth-session-actions">' +
            '<button class="btn" type="button" id="auth-logout">Abmelden</button>' +
          '</div>' +
          '<p class="hint">Der Schutz ist optional und standardmäßig aus. Ohne HTTPS im LAN sind Passwort und Sitzung nicht verschlüsselt unterwegs. ' +
            'Die Schutzdateien liegen nur unter data/secrets und sind nicht in Backups. Bei vergessenem Passwort: scripts/auth-reset.sh auf dem Server.</p>' +
        '</article></div>';

      this._els = {
        pill: el.querySelector("#tk-pill"),
        desc: el.querySelector("#tk-desc"),
        meta: el.querySelector("#tk-meta"),
        form: el.querySelector("#tk-form"),
        input: el.querySelector("#tk-input"),
        save: el.querySelector("#tk-save"),
        error: el.querySelector("#tk-error"),
        del: el.querySelector("#tk-del"),
        demo: el.querySelector("#demo-toggle"),
        source: el.querySelector("#conn-source"),
        cloud: el.querySelector("#conn-cloud"),
        mqtt: el.querySelector("#conn-mqtt"),
        note: el.querySelector("#conn-note"),
        authPill: el.querySelector("#auth-pill"),
        authDesc: el.querySelector("#auth-desc"),
        authTokenBox: el.querySelector("#auth-token-box"),
        authOff: el.querySelector("#auth-off-view"),
        authOn: el.querySelector("#auth-on-view"),
        authPwForm: el.querySelector("#auth-pw-form"),
        authPw: el.querySelector("#auth-pw"),
        authPwSave: el.querySelector("#auth-pw-save"),
        authTokenCreate: el.querySelector("#auth-token-create"),
        authCurrent: el.querySelector("#auth-current"),
        authChangeForm: el.querySelector("#auth-change-form"),
        authNewPw: el.querySelector("#auth-new-pw"),
        authPwChange: el.querySelector("#auth-pw-change"),
        authTokenNew: el.querySelector("#auth-token-new"),
        authLogoutAll: el.querySelector("#auth-logout-all"),
        authDisable: el.querySelector("#auth-disable"),
        authLogout: el.querySelector("#auth-logout"),
        authError: el.querySelector("#auth-error"),
        authSessionActions: el.querySelector("#auth-session-actions")
      };

      this._onSubmit = function (ev) {
        ev.preventDefault();
        self._saveToken();
      };
      this._onDelete = function () { self._deleteToken(); };
      this._onDemo = function () { self._toggleDemo(); };
      this._onSetup = function () { self._update(); };
      this._onState = function () { self._updateConn(); };
      this._onAuthPw = function (ev) { ev.preventDefault(); self._authPassword(false); };
      this._onAuthChange = function (ev) { ev.preventDefault(); self._authPassword(true); };
      this._onAuthToken = function () { self._authToken(); };
      this._onAuthLogoutAll = function () { self._logoutAll(); };
      this._onAuthDisable = function () { self._disableAuth(); };
      this._onAuthLogout = function () { self._logout(); };
      this._onAuthTokenBox = function (ev) {
        if (ev.target && ev.target.getAttribute && ev.target.getAttribute("data-auth-copy") === "1") {
          self._copyToken();
        }
      };

      this._els.form.addEventListener("submit", this._onSubmit);
      this._els.del.addEventListener("click", this._onDelete);
      this._els.demo.addEventListener("change", this._onDemo);
      this._els.authPwForm.addEventListener("submit", this._onAuthPw);
      this._els.authChangeForm.addEventListener("submit", this._onAuthChange);
      this._els.authTokenCreate.addEventListener("click", this._onAuthToken);
      this._els.authTokenNew.addEventListener("click", this._onAuthToken);
      this._els.authLogoutAll.addEventListener("click", this._onAuthLogoutAll);
      this._els.authDisable.addEventListener("click", this._onAuthDisable);
      this._els.authLogout.addEventListener("click", this._onAuthLogout);
      this._els.authTokenBox.addEventListener("click", this._onAuthTokenBox);
      ctx.onSetup(this._onSetup);
      ctx.onState(this._onState);
      this._update();
      this._loadAuth();
    },

    unmount: function () {
      if (this._ctx) {
        this._ctx.offSetup(this._onSetup);
        this._ctx.offState(this._onState);
      }
      this._el = null;
      this._ctx = null;
      this._els = null;
      this._auth = null;
      this._generatedToken = null;
      this._authErrorText = "";
    },

    _showError: function (msg) {
      if (!this._els) return;
      this._els.error.textContent = msg;
      this._els.error.hidden = !msg;
    },

    _update: function () {
      if (!this._els || !this._ctx) return;
      var setup = this._ctx.state.setup;
      var fmt = this._ctx.fmt;
      if (setup) {
        var info = tokenInfo(setup.token, fmt);
        this._els.pill.className = "status-pill " + info.cls;
        this._els.pill.textContent = info.label;
        this._els.desc.textContent = info.text;

        var metaParts = [];
        if (setup.token && setup.token.expires_at) {
          metaParts.push("Abgelaufen am " + fmt.dateTime(setup.token.expires_at));
        }
        if (setup.token && setup.token.warning) {
          metaParts.push(setup.token.warning);
        }
        if (metaParts.length) {
          this._els.meta.hidden = false;
          this._els.meta.innerHTML = metaParts.map(function (p) {
            return '<div class="meta-line">' + esc(p) + '</div>';
          }).join("");
        } else {
          this._els.meta.hidden = true;
          this._els.meta.innerHTML = "";
        }

        var present = !!(setup.token && setup.token.present);
        this._els.del.hidden = !present;

        if (!this._busyDemo) {
          this._els.demo.checked = setup.demo_mode === true;
        }
        this._els.demo.disabled = this._busyDemo;
      }
      this._updateConn();
    },

    _loadAuth: async function () {
      if (!this._els || !this._ctx) return;
      try {
        var st = await this._ctx.api.get("/api/auth/status");
        this._auth = st;
        this._ctx.state.auth = st;
        this._renderAuth();
      } catch (err) {
        this._auth = { enabled: false, authenticated: true, mode: null, corrupt: false };
        this._setAuthError(err.message || "Zugriffsschutz konnte nicht geladen werden.");
        this._renderAuth();
      }
    },

    _setAuthError: function (msg) {
      this._authErrorText = msg || "";
      if (this._els && this._els.authError) {
        this._els.authError.textContent = this._authErrorText;
        this._els.authError.hidden = !this._authErrorText;
      }
    },

    _renderAuth: function () {
      if (!this._els || !this._ctx) return;
      var a = this._auth || { enabled: false, authenticated: true, mode: null, corrupt: false };
      var pill = "muted";
      var label = "Aus";
      var desc = "Der Zugriffsschutz ist aus. Jeder im Netzwerk kann die Oberfläche ohne Anmeldung bedienen.";
      if (a.corrupt) {
        pill = "bad";
        label = "Beschädigt";
        desc = "Der Zugriffsschutz ist beschädigt. Bitte lokal auf dem Server mit scripts/auth-reset.sh zurücksetzen und neu einrichten.";
      } else if (a.enabled && a.mode === "password") {
        pill = "ok";
        label = "Aktiv · Passwort";
        desc = "Der Zugriffsschutz ist aktiv. Die Anmeldung erfolgt mit dem Passwort.";
      } else if (a.enabled) {
        pill = "ok";
        label = "Aktiv · Zugangstoken";
        desc = "Der Zugriffsschutz ist aktiv. Die Anmeldung erfolgt mit dem Zugangstoken.";
      }
      this._els.authPill.className = "status-pill " + pill;
      this._els.authPill.textContent = label;
      this._els.authDesc.textContent = desc;
      this._els.authOff.hidden = a.enabled || a.corrupt;
      this._els.authOn.hidden = !a.enabled || a.corrupt;
      this._els.authSessionActions.hidden = !a.enabled || a.corrupt;
      if (this._els.authError) {
        this._els.authError.textContent = this._authErrorText;
        this._els.authError.hidden = !this._authErrorText;
      }
      if (this._generatedToken) {
        this._els.authTokenBox.innerHTML =
          '<b>Neuer Zugangstoken – nur jetzt sichtbar:</b>' +
          '<input type="text" class="auth-token-value" readonly value="' + esc(this._generatedToken) + '">' +
          '<div class="auth-actions"><button class="btn small" type="button" data-auth-copy="1">Token kopieren</button></div>' +
          '<p class="hint">Token jetzt notieren. Nach dem Verlassen oder Neuladen der Seite wird er nicht mehr angezeigt.</p>';
        this._els.authTokenBox.hidden = false;
      } else {
        this._els.authTokenBox.hidden = true;
        this._els.authTokenBox.innerHTML = "";
      }
      var disabled = this._busyAuth || a.corrupt;
      [this._els.authPw, this._els.authCurrent, this._els.authNewPw,
        this._els.authPwSave, this._els.authTokenCreate, this._els.authPwChange,
        this._els.authTokenNew, this._els.authLogoutAll, this._els.authDisable].forEach(function (node) {
        if (node) node.disabled = disabled;
      });
      if (this._els.authLogout) this._els.authLogout.disabled = this._busyAuth;
    },

    _copyToken: function () {
      if (!this._els || !this._generatedToken) return;
      var node = this._els.authTokenBox.querySelector(".auth-token-value");
      if (!node) return;
      var self = this;
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(this._generatedToken).then(function () {
            if (self._ctx) self._ctx.toast("Token kopiert.");
          }).catch(function () { node.select(); });
          return;
        }
      } catch (e) { /* Fallback unten */ }
      node.select();
      try {
        document.execCommand("copy");
        this._ctx.toast("Token kopiert.");
      } catch (e) { /* Auswahl bleibt markiert */ }
    },

    _runAuthSetup: async function (payload, successMsg) {
      if (!this._els || this._busyAuth) return;
      this._busyAuth = true;
      this._setAuthError("");
      this._renderAuth();
      try {
        var res = await this._ctx.api.put("/api/auth/setup", payload);
        this._auth = {
          enabled: res.enabled === true,
          authenticated: res.authenticated === true,
          mode: res.mode || null,
          corrupt: res.corrupt === true
        };
        this._ctx.state.auth = this._auth;
        this._generatedToken = res.token || null;
        if (this._els) {
          this._els.authPw.value = "";
          this._els.authNewPw.value = "";
          this._els.authCurrent.value = "";
        }
        this._ctx.toast(successMsg);
      } catch (err) {
        this._setAuthError(err.message || "Zugriffsschutz konnte nicht geändert werden.");
      } finally {
        this._busyAuth = false;
        this._renderAuth();
      }
    },

    _authPassword: function (isChange) {
      if (!this._els || this._busyAuth) return;
      var pwEl = isChange ? this._els.authNewPw : this._els.authPw;
      var pw = pwEl ? pwEl.value : "";
      if (!pw) {
        this._setAuthError("Bitte ein Passwort eingeben.");
        return;
      }
      var payload = { mode: "password", password: pw };
      var wasEnabled = !!(this._auth && this._auth.enabled);
      if (wasEnabled) payload.current_secret = this._els.authCurrent.value;
      this._runAuthSetup(
        payload,
        wasEnabled ? "Passwort gesetzt. Andere Geräte müssen sich neu anmelden." : "Zugriffsschutz mit Passwort aktiviert."
      );
    },

    _authToken: function () {
      if (!this._els || this._busyAuth) return;
      var payload = { mode: "token" };
      if (this._auth && this._auth.enabled) payload.current_secret = this._els.authCurrent.value;
      this._runAuthSetup(payload, "Zugangstoken erzeugt. Er wird nur einmal angezeigt.");
    },

    _disableAuth: function () {
      if (!this._els || this._busyAuth) return;
      if (!window.confirm("Zugriffsschutz wirklich ausschalten? Danach kann jeder im Netzwerk ohne Anmeldung zugreifen.")) return;
      this._runAuthSetup(
        { mode: "off", current_secret: this._els.authCurrent.value },
        "Zugriffsschutz ausgeschaltet."
      );
    },

    _logoutAll: async function () {
      if (!this._els || this._busyAuth) return;
      if (!window.confirm("Alle Geräte abmelden? Auch dieses Gerät muss sich neu anmelden.")) return;
      this._busyAuth = true;
      this._setAuthError("");
      this._renderAuth();
      try {
        await this._ctx.api.post("/api/auth/logout-all", {});
        await this._ctx.logout();
      } catch (err) {
        this._busyAuth = false;
        this._setAuthError(err.message || "Abmelden fehlgeschlagen.");
        this._renderAuth();
      }
    },

    _logout: async function () {
      if (!this._els || this._busyAuth) return;
      try {
        await this._ctx.logout();
      } catch (err) {
        this._setAuthError(err.message || "Abmelden fehlgeschlagen.");
      }
    },

    _updateConn: function () {
      if (!this._els || !this._ctx) return;
      var setup = this._ctx.state.setup;
      var p = this._ctx.state.printer;
      var cloud = (setup && setup.cloud) || { state: "none", message: null };
      this._els.source.textContent = p ? (SOURCE_LABEL[p.source] || "Unbekannt") : "—";
      var cloudText;
      switch (cloud.state) {
        case "ok": cloudText = "Token akzeptiert, Cloud erreichbar"; break;
        case "checking": cloudText = "Token wird geprüft …"; break;
        case "rejected": cloudText = "Anycubic lehnt den Token ab"; break;
        case "error": cloudText = "Cloud-Prüfung fehlgeschlagen"; break;
        default: cloudText = "Keine Prüfung";
      }
      this._els.cloud.textContent = cloudText;
      if (setup && setup.demo_mode) {
        this._els.mqtt.textContent = "Simuliert (Demo)";
      } else {
        this._els.mqtt.textContent = p && p.connection ? mqttLabel(p.connection.mqtt) : "—";
      }
      var note = "";
      if (cloud.message) note = cloud.message;
      else if (setup && setup.demo_mode) note = "Demo-Modus aktiv: Es wird keine Cloud-Verbindung verwendet.";
      else if (setup && setup.token && setup.token.present && cloud.state === "none") {
        note = "Token gespeichert. Die Prüfung startet, sobald der Demo-Modus aus ist.";
      }
      this._els.note.textContent = note;
    },

    _saveToken: async function () {
      if (!this._els || this._busyToken) return;
      var value = this._els.input.value.trim();
      if (!value) {
        this._showError("Bitte einen Token eingeben.");
        this._els.input.focus();
        return;
      }
      this._busyToken = true;
      this._showError("");
      this._els.save.disabled = true;
      try {
        await this._ctx.api.put("/api/setup/token", { token: value });
        this._els.input.value = "";
        this._ctx.toast("Token gespeichert.");
        await this._ctx.refreshSetup();
      } catch (err) {
        this._showError(err.message || "Token konnte nicht gespeichert werden.");
      } finally {
        this._busyToken = false;
        if (this._els) this._els.save.disabled = false;
      }
    },

    _deleteToken: async function () {
      if (!this._els || this._busyToken) return;
      var ok = window.confirm(
        "Slicer-Token wirklich löschen? Die Verbindung zur Anycubic Cloud und MQTT werden beendet. " +
        "Lokale Daten wie Spulenlager und Historie bleiben erhalten."
      );
      if (!ok) return;
      this._busyToken = true;
      this._showError("");
      this._els.del.disabled = true;
      try {
        await this._ctx.api.del("/api/setup/token");
        this._ctx.toast("Token gelöscht.");
        await this._ctx.refreshSetup();
      } catch (err) {
        this._showError(err.message || "Token konnte nicht gelöscht werden.");
      } finally {
        this._busyToken = false;
        if (this._els) this._els.del.disabled = false;
      }
    },

    _toggleDemo: async function () {
      if (!this._els || this._busyDemo) return;
      var wanted = this._els.demo.checked;
      this._busyDemo = true;
      this._els.demo.disabled = true;
      try {
        await this._ctx.api.put("/api/setup/demo", { enabled: wanted });
        this._ctx.toast(wanted ? "Demo-Modus an: simulierte Daten." : "Demo-Modus aus.");
        await this._ctx.refreshSetup();
      } catch (err) {
        this._els.demo.checked = !wanted;
        this._ctx.toast(err.message || "Demo-Modus konnte nicht umgeschaltet werden.");
      } finally {
        this._busyDemo = false;
        if (this._els) this._els.demo.disabled = false;
      }
    }
  };

  KOBRA.registerView(view);
})();
