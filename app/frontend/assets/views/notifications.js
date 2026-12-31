/* KOBRA S1 Control Center – Meldungen (Welle 5)
 * In-App-Meldungen mit Lesen/Löschen, Browser-Benachrichtigungen (nur bei
 * geöffneter Seite, kein Hintergrund-Push) und optionalen Kanälen Telegram
 * und E-Mail. Tokens und Passwörter werden nie angezeigt oder gespeichert.
 */
(function () {
  "use strict";
  var KOBRA = window.KOBRA;
  var CSS_HREF = "/assets/comfort.css";
  var PAGE = 50;
  var LS_KEY = "kobra.browserNotify";

  var SEVERITY = {
    info: { label: "Info", cls: "", dot: "" },
    warn: { label: "Warnung", cls: "warn", dot: "warn" },
    error: { label: "Fehler", cls: "bad", dot: "bad" }
  };
  var DELIVERY = {
    sent: { label: "gesendet", cls: "ok" },
    failed: { label: "fehlgeschlagen", cls: "bad" },
    disabled: { label: "aus", cls: "" },
    not_configured: { label: "nicht eingerichtet", cls: "warn" }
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

  function sevInfo(s) {
    return SEVERITY[s] || { label: s ? String(s) : "Info", cls: "", dot: "" };
  }

  var view = {
    id: "notifications",
    title: "Meldungen",
    group: "Wartung & Komfort",
    stage: 3,

    mount: function (el, ctx) {
      var self = this;
      ensureCss();
      this._el = el;
      this._ctx = ctx;
      this._items = [];
      this._total = 0;
      this._unread = 0;
      this._demo = false;
      this._unreadOnly = false;
      this._listLoaded = false;
      this._listLoading = false;
      this._queuedReset = false;
      this._settings = null;
      this._settingsLoading = false;
      this._busy = false;
      this._reloadTimer = null;
      this._modalEl = null;
      this._modalKey = null;
      this._lastFocus = null;

      this._onClick = function (ev) { self._handleClick(ev); };
      this._onChange = function (ev) { self._handleChange(ev); };
      this._onInput = function (ev) { self._handleInput(ev); };
      this._onSubmit = function (ev) {
        if (!ev.target) return;
        if (ev.target.id !== "nt-tg-form" && ev.target.id !== "nt-em-form") return;
        ev.preventDefault();
        if (ev.target.id === "nt-tg-form") self._saveTelegram(ev.target.querySelector('[data-nt="save-telegram"]'));
        else self._saveEmail(ev.target.querySelector('[data-nt="save-email"]'));
      };
      this._onEvent = function (msg) { self._handleEvent(msg); };

      el.addEventListener("click", this._onClick);
      el.addEventListener("change", this._onChange);
      el.addEventListener("input", this._onInput);
      el.addEventListener("submit", this._onSubmit);
      ctx.onEvent(this._onEvent);

      this._buildSkeleton();
      this._renderBrowserCard();
      this._renderSettingsPlaceholder();
      this._loadList(true, false);
      this._loadSettings();
    },

    unmount: function () {
      this._closeModal();
      if (this._reloadTimer) { clearTimeout(this._reloadTimer); this._reloadTimer = null; }
      if (this._el) {
        this._el.removeEventListener("click", this._onClick);
        this._el.removeEventListener("change", this._onChange);
        this._el.removeEventListener("input", this._onInput);
        this._el.removeEventListener("submit", this._onSubmit);
      }
      if (this._ctx) this._ctx.offEvent(this._onEvent);
      this._el = null;
      this._ctx = null;
      this._items = [];
      this._settings = null;
      this._modalEl = null;
    },

    /* ------------------------------------------------------------ Skeleton */
    _buildSkeleton: function () {
      this._el.innerHTML =
        '<div class="page-head"><div><h1>Meldungen</h1>' +
          '<p>Meldungen zu Druckereignissen, Fehlern, Token, Filament und Wartung. Optional lassen sich Telegram und E-Mail einrichten; beides ist im Projekt nicht gegen echte Dienste getestet.</p></div>' +
          '<div class="stamp">Kobra S1 Control Center · Welle 5</div></div>' +
        '<div id="nt-alert"></div>' +
        '<div class="grid">' +
          '<article class="card c12">' +
            '<div class="cf-head-row">' +
              '<h2 style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">Meldungen ' +
                '<span class="status-pill muted" id="nt-unread-pill">—</span>' +
                '<span id="nt-demo-pill"></span></h2>' +
            '</div>' +
            '<div class="nt-toolbar">' +
              '<label class="cf-check" for="nt-unread-only"><input type="checkbox" id="nt-unread-only"> nur ungelesene</label>' +
              '<span class="spacer"></span>' +
              '<button class="btn small" type="button" data-nt="refresh">Aktualisieren</button>' +
              '<button class="btn small" type="button" data-nt="read-all">Alle als gelesen</button>' +
              '<button class="btn danger small" type="button" data-nt="delete-all">Alle löschen</button>' +
            '</div>' +
            '<div id="nt-list"><p class="hint">Lade Meldungen …</p></div>' +
            '<div class="nt-more" id="nt-more"></div>' +
          '</article>' +
          '<article class="card c12" id="nt-browser-card"></article>' +
          '<article class="card c6" id="nt-telegram-card"></article>' +
          '<article class="card c6" id="nt-email-card"></article>' +
        '</div>' +
        '<div id="nt-modal-root"></div>';
    },

    /* -------------------------------------------------------- Lokale Helfer */
    _lsGet: function (key) {
      try { return window.localStorage.getItem(key); } catch (e) { return null; }
    },
    _lsSet: function (key, value) {
      try { window.localStorage.setItem(key, value); } catch (e) { /* egal */ }
    },
    _refreshUnread: function () {
      if (!this._ctx || typeof this._ctx.refreshUnread !== "function") return;
      try {
        var p = this._ctx.refreshUnread();
        if (p && typeof p.catch === "function") p.catch(function () {});
      } catch (e) { /* egal */ }
    },

    /* --------------------------------------------------------------- Liste */
    _loadList: async function (reset, silent) {
      if (!this._el) return;
      if (this._listLoading) {
        if (reset) this._queuedReset = true;
        return;
      }
      this._listLoading = true;
      try {
        var offset = reset ? 0 : this._items.length;
        var url = "/api/notifications?limit=" + PAGE + "&offset=" + offset +
          "&unread_only=" + (this._unreadOnly ? "1" : "0");
        var res = await this._ctx.api.get(url);
        if (!this._el) return;
        var items = (res && Array.isArray(res.notifications)) ? res.notifications : [];
        this._items = reset ? items : this._items.concat(items);
        this._total = (res && typeof res.total === "number") ? res.total : this._items.length;
        this._unread = (res && typeof res.unread === "number") ? res.unread : this._unread;
        this._demo = !!(res && res.demo === true);
        this._listLoaded = true;
        this._renderList();
        this._refreshUnread();
      } catch (err) {
        if (!this._el) return;
        var msg = errMsg(err, "Meldungen konnten nicht geladen werden.");
        if (!this._listLoaded) this._renderListError(msg);
        else if (!silent) this._ctx.toast(msg);
      } finally {
        this._listLoading = false;
        if (this._queuedReset && this._el) {
          this._queuedReset = false;
          this._loadList(true, true);
        }
      }
    },

    _renderListError: function (msg) {
      if (!this._el) return;
      var alert = this._el.querySelector("#nt-alert");
      if (alert) {
        alert.innerHTML =
          '<div class="alert warn" role="alert"><b>Meldungen nicht verfügbar.</b> ' + esc(msg) +
          ' <button class="btn small" type="button" data-nt="refresh">Erneut versuchen</button></div>';
      }
      var list = this._el.querySelector("#nt-list");
      if (list) list.innerHTML = "";
      var more = this._el.querySelector("#nt-more");
      if (more) more.innerHTML = "";
    },

    _renderList: function () {
      if (!this._el) return;
      var alert = this._el.querySelector("#nt-alert");
      if (alert) alert.innerHTML = "";

      var pill = this._el.querySelector("#nt-unread-pill");
      if (pill) {
        pill.className = "status-pill " + (this._unread > 0 ? "hot" : "muted");
        pill.textContent = this._unread > 0 ? (this._unread + " ungelesen") : "alle gelesen";
      }
      var demoPill = this._el.querySelector("#nt-demo-pill");
      if (demoPill) {
        demoPill.innerHTML = this._demo
          ? '<span class="status-pill warn"><span class="dot warn"></span>Demo-Modus</span>'
          : "";
      }

      var list = this._el.querySelector("#nt-list");
      var more = this._el.querySelector("#nt-more");
      if (!list) return;

      if (!this._items.length) {
        list.innerHTML = this._unreadOnly
          ? '<div class="cf-empty"><b>Keine ungelesenen Meldungen.</b><p>Es gibt derzeit keine ungelesenen Meldungen. Der Filter „nur ungelesene“ ist aktiv.</p></div>'
          : '<div class="cf-empty"><b>Noch keine Meldungen.</b><p>Meldungen erscheinen hier, sobald Ereignisse wie Druckstart, Druckende, Fehler, Token-Ablauf oder fällige Wartung erkannt werden. Im Demo-Modus sind simulierte Meldungen mit einer Demo-Pille markiert.</p></div>';
      } else {
        var html = '<div class="nt-list">';
        for (var i = 0; i < this._items.length; i++) {
          html += this._itemHtml(this._items[i]);
        }
        html += '</div>';
        list.innerHTML = html;
      }

      if (more) {
        var remaining = this._total - this._items.length;
        more.innerHTML = remaining > 0
          ? '<button class="btn small" type="button" data-nt="more">Mehr laden (' + remaining + ' weitere)</button>'
          : "";
      }

      var readAll = this._el.querySelector('[data-nt="read-all"]');
      if (readAll) readAll.disabled = this._total === 0;
      var delAll = this._el.querySelector('[data-nt="delete-all"]');
      if (delAll) delAll.disabled = this._total === 0;
    },

    _itemHtml: function (n) {
      if (!n || typeof n !== "object") return "";
      var sev = sevInfo(n.severity);
      var data = (n.data && typeof n.data === "object") ? n.data : {};
      var isDemo = data.demo === true;
      var isUnread = !n.read;
      var id = esc(String(n.id == null ? "" : n.id));

      var tags = [];
      if (isDemo) tags.push('<span class="nt-tag warn">Demo (simuliert)</span>');
      var deliveryTags = [];
      if (n.delivery && typeof n.delivery === "object") {
        ["telegram", "email"].forEach(function (key) {
          if (!Object.prototype.hasOwnProperty.call(n.delivery, key)) return;
          var st = n.delivery[key];
          var info = DELIVERY[st] || { label: "unbekannt", cls: "" };
          deliveryTags.push('<span class="nt-tag ' + info.cls + '">' +
            (key === "telegram" ? "Telegram" : "E-Mail") + ': ' + esc(info.label) + '</span>');
        });
      }
      if (!deliveryTags.length) deliveryTags.push('<span class="nt-tag">Zustellung: unbekannt</span>');

      var html =
        '<div class="nt-item' + (isUnread ? " unread" : "") + '">' +
          '<div class="nt-item-head">' +
            '<span class="status-pill ' + sev.cls + '">' +
              (sev.dot ? '<span class="dot ' + sev.dot + '"></span>' : '') + esc(sev.label) +
            '</span>' +
            '<span class="nt-item-title">' + esc(n.title || "Meldung") + '</span>' +
            '<span class="spacer"></span>' +
            (isUnread ? '<span class="status-pill hot">neu</span>' : '') +
            '<span class="nt-item-time">' + esc(this._ctx.fmt.dateTime(n.created_at)) + '</span>' +
          '</div>' +
          (n.message ? '<p class="nt-item-msg">' + esc(n.message) + '</p>' : '') +
          '<div class="nt-item-meta">' + tags.join("") + deliveryTags.join("") + '</div>' +
          '<div class="nt-item-actions">' +
            (isUnread ? '<button class="btn small" type="button" data-nt="read" data-id="' + id + '">Gelesen</button>' : '') +
            '<button class="btn danger small" type="button" data-nt="delete" data-id="' + id + '">Löschen</button>' +
          '</div>' +
        '</div>';
      return html;
    },

    /* ---------------------------------------------------------- Einstellungen */
    _renderSettingsPlaceholder: function () {
      if (!this._el) return;
      ["#nt-telegram-card", "#nt-email-card"].forEach(function (sel) {
        var box = this._el.querySelector(sel);
        if (box) box.innerHTML = '<p class="hint">Lade Einstellungen …</p>';
      }, this);
    },

    _loadSettings: async function () {
      if (!this._el || this._settingsLoading) return;
      this._settingsLoading = true;
      try {
        var res = await this._ctx.api.get("/api/notifications/settings");
        if (!this._el) return;
        this._settings = (res && typeof res === "object" && res.telegram && res.smtp) ? res : null;
        if (this._settings) this._renderSettings();
        else this._renderSettingsError("Die Einstellungen haben ein unerwartetes Format.");
      } catch (err) {
        if (!this._el) return;
        this._settings = null;
        this._renderSettingsError(errMsg(err, "Einstellungen konnten nicht geladen werden."));
      } finally {
        this._settingsLoading = false;
      }
    },

    _renderSettings: function () {
      this._renderBrowserCard();
      this._renderTelegramCard();
      this._renderEmailCard();
    },

    _renderSettingsError: function (msg) {
      if (!this._el) return;
      this._renderBrowserCard();
      var cards = [
        { sel: "#nt-telegram-card", title: "Telegram" },
        { sel: "#nt-email-card", title: "E-Mail" }
      ];
      cards.forEach(function (c) {
        var box = this._el.querySelector(c.sel);
        if (!box) return;
        box.innerHTML =
          '<div class="nt-card-head"><h2>' + esc(c.title) + '</h2></div>' +
          '<div class="alert warn" role="alert"><b>Einstellungen nicht verfügbar.</b> ' + esc(msg) +
            ' <button class="btn small" type="button" data-nt="refresh-settings">Erneut versuchen</button></div>';
      }, this);
    },

    /* ------------------------------------------------------ Browser-Karte */
    _renderBrowserCard: function () {
      var box = this._el ? this._el.querySelector("#nt-browser-card") : null;
      if (!box) return;
      var hasNotify = (typeof window.Notification !== "undefined");
      var secure = (typeof window.isSecureContext === "boolean") ? window.isSecureContext : false;
      var perm = hasNotify ? window.Notification.permission : "unsupported";
      var storedActive = this._lsGet(LS_KEY) === "1";
      var active = hasNotify && perm === "granted" && storedActive;
      var note = (this._settings && this._settings.browser_note)
        ? String(this._settings.browser_note)
        : "Browser-Benachrichtigungen werden im Browser aktiviert und funktionieren nur bei geöffneter Seite (kein Hintergrund-Push).";

      var permCls = "muted";
      var permLabel = "noch nicht erteilt";
      if (!hasNotify) { permCls = "muted"; permLabel = "nicht unterstützt"; }
      else if (perm === "granted") { permCls = active ? "ok" : "warn"; permLabel = active ? "aktiv" : "erlaubt, nicht aktiv"; }
      else if (perm === "denied") { permCls = "bad"; permLabel = "verweigert"; }

      var canRequest = hasNotify && secure && perm !== "denied" && perm !== "granted";
      var canTest = hasNotify && secure && perm === "granted";
      var cbDisabled = !(hasNotify && perm === "granted");
      var addr = "";
      try { addr = location.protocol + "//" + location.host; } catch (e) { addr = ""; }

      box.innerHTML =
        '<div class="nt-card-head"><h2>Browser-Benachrichtigungen</h2><span class="spacer"></span>' +
          '<span class="status-pill ' + permCls + '">' + esc(permLabel) + '</span></div>' +
        '<p class="hint" style="margin:0 0 10px">' + esc(note) + '</p>' +
        (!secure
          ? '<div class="alert warn" role="note" style="margin-bottom:12px">Browser-Benachrichtigungen brauchen HTTPS oder localhost. Über diese Adresse (' +
            esc(addr) + ') ist die Funktion nicht verfügbar.</div>'
          : '') +
        '<label class="cf-check' + (cbDisabled ? " off" : "") + '" for="nt-browser-active">' +
          '<input type="checkbox" id="nt-browser-active"' + (active ? " checked" : "") + (cbDisabled ? " disabled" : "") + '>' +
          '<span>Auf diesem Gerät aktiv</span></label>' +
        '<div class="cf-actions-row" style="margin-top:12px">' +
          '<button class="btn primary small" type="button" data-nt="browser-request"' + (canRequest ? "" : " disabled") + '>Aktivieren</button>' +
          '<button class="btn small" type="button" data-nt="browser-test"' + (canTest ? "" : " disabled") + '>Test anzeigen</button>' +
        '</div>' +
        '<ul class="nt-notes">' +
          '<li>Benachrichtigungen erscheinen nur, solange diese Seite geöffnet ist. Es gibt keinen Hintergrund-Push.</li>' +
          '<li>Die Erlaubnis erteilt der Browser; der Schalter „Auf diesem Gerät aktiv“ wird nur lokal im Browser gespeichert.</li>' +
          (perm === "denied" ? '<li>Die Erlaubnis wurde im Browser verweigert. Erlaube Benachrichtigungen in den Seiteneinstellungen des Browsers.</li>' : '') +
          (!hasNotify ? '<li>Dieser Browser unterstützt keine Benachrichtigungen (Notification-API fehlt).</li>' : '') +
        '</ul>';
    },

    /* ----------------------------------------------------- Telegram-Karte */
    _renderTelegramCard: function () {
      var box = this._el ? this._el.querySelector("#nt-telegram-card") : null;
      if (!box) return;
      var s = (this._settings && this._settings.telegram && typeof this._settings.telegram === "object")
        ? this._settings.telegram : {};
      var enabled = s.enabled === true;
      var chat = s.chat_id ? String(s.chat_id) : "";
      var hasToken = s.token_configured === true;
      var configured = hasToken && chat.trim() !== "";
      var pillCls = !configured ? "muted" : (enabled ? "ok" : "warn");
      var pillLabel = !configured ? "nicht eingerichtet" : (enabled ? "aktiv" : "aus");

      box.innerHTML =
        '<div class="nt-card-head"><h2>Telegram</h2><span class="spacer"></span>' +
          '<span class="status-pill ' + pillCls + '">' + esc(pillLabel) + '</span></div>' +
        '<div class="nt-status-row">' +
          '<span class="nt-tag ' + (hasToken ? "ok" : "") + '">' +
            (hasToken ? "Bot-Token gespeichert" : "Kein Bot-Token gespeichert") + '</span>' +
          '<span class="nt-tag ' + (chat ? "ok" : "") + '">' + (chat ? "Chat-ID gesetzt" : "Keine Chat-ID") + '</span>' +
        '</div>' +
        '<form class="cf-form" id="nt-tg-form" novalidate autocomplete="off">' +
          '<label class="cf-check" for="nt-tg-enabled"><input type="checkbox" id="nt-tg-enabled"' + (enabled ? " checked" : "") + '>' +
            '<span>Telegram-Benachrichtigungen senden</span></label>' +
          '<label class="cf-field" for="nt-tg-chat"><span>Chat-ID</span>' +
            '<input class="cf-input" id="nt-tg-chat" type="text" maxlength="64" autocomplete="off" value="' + esc(chat) + '" placeholder="z. B. 123456789"></label>' +
          '<label class="cf-field" for="nt-tg-token"><span>Bot-Token</span>' +
            '<input class="cf-input" id="nt-tg-token" type="password" maxlength="512" autocomplete="new-password" value="" placeholder="' +
              (hasToken ? "gespeichert – leer lassen zum Behalten" : "Bot-Token von @BotFather") + '"></label>' +
          (hasToken
            ? '<label class="cf-check" for="nt-tg-clear"><input type="checkbox" id="nt-tg-clear"><span>Gespeicherten Bot-Token löschen</span></label>'
            : '') +
        '</form>' +
        '<div class="nt-form-actions">' +
          '<button class="btn primary small" type="button" data-nt="save-telegram">Speichern</button>' +
          '<button class="btn small" type="button" data-nt="test" data-channel="telegram">Testnachricht senden</button>' +
        '</div>' +
        '<p class="cf-inline-error" id="nt-tg-error" role="alert" hidden></p>' +
        '<p class="nt-note">Der Bot-Token wird nur auf dem Server in einer geschützten Datei gespeichert und nie wieder angezeigt. Optional und im Projekt nicht gegen echte Dienste getestet.</p>';
    },

    /* -------------------------------------------------------- E-Mail-Karte */
    _renderEmailCard: function () {
      var box = this._el ? this._el.querySelector("#nt-email-card") : null;
      if (!box) return;
      var s = (this._settings && this._settings.smtp && typeof this._settings.smtp === "object")
        ? this._settings.smtp : {};
      var enabled = s.enabled === true;
      var host = s.host ? String(s.host) : "";
      var port = (typeof s.port === "number" && isFinite(s.port)) ? String(s.port) : "587";
      var security = (s.security === "ssl" || s.security === "none") ? s.security : "starttls";
      var username = s.username ? String(s.username) : "";
      var from = s.from ? String(s.from) : "";
      var to = s.to ? String(s.to) : "";
      var hasPw = s.password_configured === true;
      var configured = host.trim() !== "" && from.trim() !== "" && to.trim() !== "";
      var pillCls = !configured ? "muted" : (enabled ? "ok" : "warn");
      var pillLabel = !configured ? "nicht eingerichtet" : (enabled ? "aktiv" : "aus");

      box.innerHTML =
        '<div class="nt-card-head"><h2>E-Mail (SMTP)</h2><span class="spacer"></span>' +
          '<span class="status-pill ' + pillCls + '">' + esc(pillLabel) + '</span></div>' +
        '<div class="nt-status-row">' +
          '<span class="nt-tag ' + (hasPw ? "ok" : "") + '">' +
            (hasPw ? "Passwort gespeichert" : "Kein Passwort gespeichert") + '</span>' +
          '<span class="nt-tag">' + esc(security === "ssl" ? "SSL/TLS" : security === "none" ? "Keine Verschlüsselung" : "STARTTLS") + '</span>' +
        '</div>' +
        '<form class="cf-form" id="nt-em-form" novalidate autocomplete="off">' +
          '<label class="cf-check" for="nt-em-enabled"><input type="checkbox" id="nt-em-enabled"' + (enabled ? " checked" : "") + '>' +
            '<span>E-Mail-Benachrichtigungen senden</span></label>' +
          '<label class="cf-field" for="nt-em-host"><span>SMTP-Host</span>' +
            '<input class="cf-input" id="nt-em-host" type="text" maxlength="255" autocomplete="off" value="' + esc(host) + '" placeholder="z. B. smtp.example.org"></label>' +
          '<div class="cf-form-grid">' +
            '<label class="cf-field" for="nt-em-port"><span>Port</span>' +
              '<input class="cf-input" id="nt-em-port" type="number" min="1" max="65535" step="1" inputmode="numeric" value="' + esc(port) + '"></label>' +
            '<label class="cf-field" for="nt-em-security"><span>Verschlüsselung</span>' +
              '<select class="cf-input" id="nt-em-security">' +
                '<option value="starttls"' + (security === "starttls" ? " selected" : "") + '>STARTTLS</option>' +
                '<option value="ssl"' + (security === "ssl" ? " selected" : "") + '>SSL/TLS</option>' +
                '<option value="none"' + (security === "none" ? " selected" : "") + '>Keine</option>' +
              '</select></label>' +
          '</div>' +
          '<div class="cf-form-grid">' +
            '<label class="cf-field" for="nt-em-username"><span>Benutzername (optional)</span>' +
              '<input class="cf-input" id="nt-em-username" type="text" maxlength="255" autocomplete="off" value="' + esc(username) + '"></label>' +
            '<label class="cf-field" for="nt-em-password"><span>Passwort</span>' +
              '<input class="cf-input" id="nt-em-password" type="password" maxlength="512" autocomplete="new-password" value="" placeholder="' +
                (hasPw ? "gespeichert – leer lassen" : "nur bei Benutzername nötig") + '"></label>' +
          '</div>' +
          (hasPw
            ? '<label class="cf-check" for="nt-em-clear"><input type="checkbox" id="nt-em-clear"><span>Gespeichertes Passwort löschen</span></label>'
            : '') +
          '<label class="cf-field" for="nt-em-from"><span>Absender</span>' +
            '<input class="cf-input" id="nt-em-from" type="text" maxlength="255" inputmode="email" autocomplete="off" value="' + esc(from) + '" placeholder="kobra@example.org"></label>' +
          '<label class="cf-field" for="nt-em-to"><span>Empfänger</span>' +
            '<input class="cf-input" id="nt-em-to" type="text" maxlength="255" inputmode="email" autocomplete="off" value="' + esc(to) + '" placeholder="du@example.org"></label>' +
        '</form>' +
        '<div class="nt-form-actions">' +
          '<button class="btn primary small" type="button" data-nt="save-email">Speichern</button>' +
          '<button class="btn small" type="button" data-nt="test" data-channel="email">Testnachricht senden</button>' +
        '</div>' +
        '<p class="cf-inline-error" id="nt-em-error" role="alert" hidden></p>' +
        '<p class="nt-note">Das SMTP-Passwort wird nur auf dem Server in einer geschützten Datei gespeichert und nie wieder angezeigt. Optional und im Projekt nicht gegen echte Dienste getestet.</p>';
    },

    _setInlineError: function (el, msg) {
      if (!el) return;
      if (msg) { el.textContent = msg; el.hidden = false; }
      else { el.textContent = ""; el.hidden = true; }
    },

    _setBusy: function (btn, on) {
      this._busy = !!on;
      if (btn) {
        try { btn.disabled = !!on; } catch (e) { /* egal */ }
      }
    },

    _mergeSettings: function (res) {
      if (res && typeof res === "object" && res.telegram && res.smtp) return res;
      return this._settings;
    },

    _saveTelegram: async function (btn) {
      if (!this._el || !this._ctx || this._busy) return;
      var enabled = this._el.querySelector("#nt-tg-enabled");
      var chat = this._el.querySelector("#nt-tg-chat");
      var token = this._el.querySelector("#nt-tg-token");
      var clear = this._el.querySelector("#nt-tg-clear");
      if (!enabled || !chat || !token) return;
      this._setInlineError(this._el.querySelector("#nt-tg-error"), "");
      var payload = {
        telegram_enabled: enabled.checked === true,
        telegram_chat_id: chat.value.trim()
      };
      if (clear && clear.checked) payload.telegram_token_clear = true;
      var tokenVal = token.value.trim();
      if (tokenVal) payload.telegram_token = tokenVal;
      this._setBusy(btn, true);
      try {
        var res = await this._ctx.api.put("/api/notifications/settings", payload);
        if (!this._el) return;
        var next = this._mergeSettings(res);
        if (next) this._settings = next;
        this._renderTelegramCard();
        this._ctx.toast("Telegram-Einstellungen gespeichert.");
      } catch (err) {
        if (!this._el) return;
        this._setInlineError(this._el.querySelector("#nt-tg-error"), errMsg(err, "Speichern fehlgeschlagen."));
      } finally {
        this._busy = false;
        if (btn) { try { btn.disabled = false; } catch (e) {} }
      }
    },

    _saveEmail: async function (btn) {
      if (!this._el || !this._ctx || this._busy) return;
      var enabled = this._el.querySelector("#nt-em-enabled");
      var host = this._el.querySelector("#nt-em-host");
      var portEl = this._el.querySelector("#nt-em-port");
      var security = this._el.querySelector("#nt-em-security");
      var username = this._el.querySelector("#nt-em-username");
      var pw = this._el.querySelector("#nt-em-password");
      var clearPw = this._el.querySelector("#nt-em-clear");
      var from = this._el.querySelector("#nt-em-from");
      var to = this._el.querySelector("#nt-em-to");
      var errBox = this._el.querySelector("#nt-em-error");
      if (!enabled || !host || !portEl || !security || !username || !pw || !from || !to) return;
      this._setInlineError(errBox, "");
      var portRaw = portEl.value.trim();
      var port = parseInt(portRaw, 10);
      if (!/^\d+$/.test(portRaw) || isNaN(port) || port < 1 || port > 65535) {
        this._setInlineError(errBox, "SMTP-Port muss zwischen 1 und 65535 liegen.");
        return;
      }
      var payload = {
        smtp_enabled: enabled.checked === true,
        smtp_host: host.value.trim(),
        smtp_port: port,
        smtp_security: security.value,
        smtp_username: username.value.trim(),
        smtp_from: from.value.trim(),
        smtp_to: to.value.trim()
      };
      if (clearPw && clearPw.checked) payload.smtp_password_clear = true;
      var pwVal = pw.value;
      if (pwVal.trim()) payload.smtp_password = pwVal;
      this._setBusy(btn, true);
      try {
        var res = await this._ctx.api.put("/api/notifications/settings", payload);
        if (!this._el) return;
        var next = this._mergeSettings(res);
        if (next) this._settings = next;
        this._renderEmailCard();
        this._ctx.toast("E-Mail-Einstellungen gespeichert.");
      } catch (err) {
        if (!this._el) return;
        this._setInlineError(this._el.querySelector("#nt-em-error"), errMsg(err, "Speichern fehlgeschlagen."));
      } finally {
        this._busy = false;
        if (btn) { try { btn.disabled = false; } catch (e) {} }
      }
    },

    _sendTest: async function (channel, btn) {
      if (!this._el || !this._ctx || this._busy) return;
      if (channel !== "telegram" && channel !== "email") return;
      this._setInlineError(this._el.querySelector(channel === "telegram" ? "#nt-tg-error" : "#nt-em-error"), "");
      this._setBusy(btn, true);
      try {
        var res = await this._ctx.api.post("/api/notifications/test", { channel: channel });
        if (!this._el) return;
        this._ctx.toast((res && res.message) ? res.message : "Testnachricht gesendet.");
      } catch (err) {
        if (!this._el) return;
        this._ctx.toast(errMsg(err, "Testnachricht fehlgeschlagen."));
      } finally {
        this._setBusy(btn, false);
      }
    },

    /* -------------------------------------------------------- Meldungsaktionen */
    _markRead: async function (id, btn) {
      if (!this._el || !this._ctx || this._busy) return;
      this._setBusy(btn, true);
      try {
        var res = await this._ctx.api.post("/api/notifications/" + id + "/read");
        if (!this._el) return;
        if (res && typeof res.unread === "number") this._unread = res.unread;
        this._ctx.toast("Als gelesen markiert.");
        await this._loadList(true, true);
        this._refreshUnread();
      } catch (err) {
        if (this._el) this._ctx.toast(errMsg(err, "Aktion fehlgeschlagen."));
      } finally {
        this._setBusy(btn, false);
      }
    },

    _deleteOne: async function (id, btn) {
      if (!this._el || !this._ctx || this._busy) return;
      this._setBusy(btn, true);
      try {
        var res = await this._ctx.api.del("/api/notifications/" + id);
        if (!this._el) return;
        if (res && typeof res.unread === "number") this._unread = res.unread;
        this._ctx.toast((res && res.message) ? res.message : "Meldung gelöscht.");
        await this._loadList(true, true);
        this._refreshUnread();
      } catch (err) {
        if (this._el) this._ctx.toast(errMsg(err, "Aktion fehlgeschlagen."));
      } finally {
        this._setBusy(btn, false);
      }
    },

    _markAllRead: async function (btn) {
      if (!this._el || !this._ctx || this._busy) return;
      this._setBusy(btn, true);
      try {
        var res = await this._ctx.api.post("/api/notifications/read-all");
        if (!this._el) return;
        this._unread = 0;
        this._ctx.toast((res && res.message) ? res.message : "Alle Meldungen als gelesen markiert.");
        await this._loadList(true, true);
        this._refreshUnread();
      } catch (err) {
        if (this._el) this._ctx.toast(errMsg(err, "Aktion fehlgeschlagen."));
      } finally {
        this._setBusy(btn, false);
      }
    },

    _openDeleteAll: function () {
      var self = this;
      if (!this._total) return;
      this._modal({
        title: "Alle Meldungen löschen?",
        bodyHtml: '<p>Alle <b>' + esc(String(this._total)) + '</b> Meldungen werden gelöscht.</p>' +
          '<p class="hint">Das lässt sich nicht rückgängig machen. Einstellungen, Zugangsdaten, Wartungsdaten und die Druckhistorie bleiben erhalten.</p>',
        okLabel: "Alle löschen",
        danger: true,
        onOk: async function () {
          var res = await self._ctx.api.del("/api/notifications");
          if (!self._el) return true;
          self._unread = 0;
          self._ctx.toast((res && res.message) ? res.message : "Meldungen gelöscht.");
          await self._loadList(true, true);
          self._refreshUnread();
          return true;
        }
      });
    },

    /* ---------------------------------------------------------- Browser-Aktionen */
    _requestBrowserPermission: function () {
      if (!this._el || !this._ctx) return;
      if (typeof window.Notification === "undefined") {
        this._ctx.toast("Dieser Browser unterstützt keine Benachrichtigungen.");
        return;
      }
      if (!window.isSecureContext) {
        this._ctx.toast("Browser-Benachrichtigungen brauchen HTTPS oder localhost.");
        return;
      }
      var self = this;
      var done = false;
      function finish(perm) {
        if (done) return;
        done = true;
        if (!self._el) return;
        if (perm === "granted") {
          self._lsSet(LS_KEY, "1");
          self._ctx.toast("Browser-Benachrichtigungen auf diesem Gerät aktiviert.");
        } else if (perm === "denied") {
          self._ctx.toast("Die Erlaubnis wurde im Browser verweigert.");
        } else {
          self._ctx.toast("Die Erlaubnis wurde nicht erteilt.");
        }
        self._renderBrowserCard();
      }
      try {
        var p = window.Notification.requestPermission(finish);
        if (p && typeof p.then === "function") {
          p.then(finish, function () { finish("default"); });
        }
      } catch (e) {
        finish("default");
      }
    },

    _testBrowserNotification: function () {
      if (!this._el || !this._ctx) return;
      if (typeof window.Notification === "undefined" || window.Notification.permission !== "granted") {
        this._ctx.toast("Zuerst Browser-Benachrichtigungen aktivieren.");
        return;
      }
      try {
        new window.Notification("Kobra S1 Control Center", {
          body: "Testbenachrichtigung. Browser-Benachrichtigungen funktionieren nur bei geöffneter Seite.",
          tag: "kobra-test"
        });
        this._ctx.toast("Testbenachrichtigung ausgelöst.");
      } catch (e) {
        this._ctx.toast("Testbenachrichtigung konnte nicht angezeigt werden.");
      }
    },

    /* -------------------------------------------------------------- Ereignisse */
    _handleClick: function (ev) {
      var t = ev.target && ev.target.closest ? ev.target.closest("[data-nt]") : null;
      if (!t || !this._el || !this._el.contains(t)) return;
      var act = t.getAttribute("data-nt");
      if (act === "refresh") {
        this._loadList(true, false);
        this._renderSettingsPlaceholder();
        this._loadSettings();
        return;
      }
      if (act === "refresh-settings") {
        this._renderSettingsPlaceholder();
        this._loadSettings();
        return;
      }
      if (act === "more") {
        t.disabled = true;
        var self = this;
        this._loadList(false, false).then(function () {
          if (t && t.parentNode) t.disabled = false;
        }, function () {
          if (t && t.parentNode) t.disabled = false;
        });
        return;
      }
      if (act === "read") {
        var id = parseInt(t.getAttribute("data-id"), 10);
        if (!isNaN(id) && id > 0) this._markRead(id, t);
        return;
      }
      if (act === "delete") {
        var did = parseInt(t.getAttribute("data-id"), 10);
        if (!isNaN(did) && did > 0) this._deleteOne(did, t);
        return;
      }
      if (act === "read-all") { this._markAllRead(t); return; }
      if (act === "delete-all") { this._openDeleteAll(); return; }
      if (act === "save-telegram") { this._saveTelegram(t); return; }
      if (act === "save-email") { this._saveEmail(t); return; }
      if (act === "test") { this._sendTest(t.getAttribute("data-channel"), t); return; }
      if (act === "browser-request") { this._requestBrowserPermission(); return; }
      if (act === "browser-test") { this._testBrowserNotification(); return; }
    },

    _handleChange: function (ev) {
      var t = ev.target;
      if (!t || !this._el) return;
      if (t.id === "nt-unread-only") {
        this._unreadOnly = t.checked === true;
        this._loadList(true, false);
        return;
      }
      if (t.id === "nt-browser-active") {
        var on = t.checked === true;
        var granted = typeof window.Notification !== "undefined" && window.Notification.permission === "granted";
        if (on && !granted) {
          // Erlaubnis fehlt: Schalter bleibt aus.
          this._lsSet(LS_KEY, "0");
          this._ctx.toast("Zuerst Browser-Benachrichtigungen aktivieren.");
        } else {
          this._lsSet(LS_KEY, on ? "1" : "0");
          this._ctx.toast(on ? "Browser-Benachrichtigungen auf diesem Gerät aktiv." : "Browser-Benachrichtigungen auf diesem Gerät aus.");
        }
        this._renderBrowserCard();
        return;
      }
      if (t.id === "nt-tg-clear") {
        var tok = this._el.querySelector("#nt-tg-token");
        if (tok) {
          if (t.checked) { tok.value = ""; tok.disabled = true; }
          else tok.disabled = false;
        }
        return;
      }
      if (t.id === "nt-em-clear") {
        var pw = this._el.querySelector("#nt-em-password");
        if (pw) {
          if (t.checked) { pw.value = ""; pw.disabled = true; }
          else pw.disabled = false;
        }
        return;
      }
    },

    _handleInput: function (ev) {
      var t = ev.target;
      if (!t || !this._el) return;
      if (t.id === "nt-tg-token") {
        var clearTok = this._el.querySelector("#nt-tg-clear");
        if (clearTok && clearTok.checked && t.value) clearTok.checked = false;
        return;
      }
      if (t.id === "nt-em-password") {
        var clearPw = this._el.querySelector("#nt-em-clear");
        if (clearPw && clearPw.checked && t.value) clearPw.checked = false;
        return;
      }
    },

    _handleEvent: function (msg) {
      if (!this._el || !this._ctx || !msg || msg.type !== "notification") return;
      // Browser-Benachrichtigungen löst zentral app.js aus (auch außerhalb
      // dieser Ansicht); hier wird nur die Liste aktualisiert.
      this._refreshUnread();
      var self = this;
      if (this._reloadTimer) clearTimeout(this._reloadTimer);
      this._reloadTimer = setTimeout(function () {
        self._reloadTimer = null;
        if (self._el) self._loadList(true, true);
      }, 250);
    },

    /* --------------------------------------------------------------- Dialog */
    _modal: function (opts) {
      var self = this;
      this._closeModal();
      var root = this._el ? this._el.querySelector("#nt-modal-root") : null;
      if (!root) return null;
      var m = document.createElement("div");
      m.className = "cf-modal";
      m.innerHTML =
        '<div class="cf-modal-back" data-nt-cancel></div>' +
        '<div class="cf-modal-box' + (opts.wide ? " wide" : "") + '" role="dialog" aria-modal="true" aria-labelledby="nt-modal-title">' +
          '<div class="cf-modal-head"><h3 id="nt-modal-title">' + esc(opts.title || "Meldungen") + '</h3>' +
            '<button class="btn ghost small" type="button" data-nt-cancel aria-label="Schließen">✕</button></div>' +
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
        okBtn.setAttribute("data-nt-ok", "1");
        okBtn.addEventListener("click", async function () {
          if (!opts.onOk || okBtn.disabled) return;
          okBtn.disabled = true;
          var errBox = box.querySelector(".cf-form-error");
          if (errBox) { errBox.hidden = true; errBox.textContent = ""; }
          try {
            var res = await opts.onOk(box, close);
            if (res !== false) close();
          } catch (err) {
            if (errBox) { errBox.textContent = errMsg(err, "Aktion fehlgeschlagen."); errBox.hidden = false; }
            else if (self._ctx) self._ctx.toast(errMsg(err, "Aktion fehlgeschlagen."));
          } finally {
            okBtn.disabled = false;
          }
        });
        actions.appendChild(okBtn);
      }

      m.addEventListener("click", function (ev) {
        var t = ev.target && ev.target.closest ? ev.target.closest("[data-nt-cancel]") : null;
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
