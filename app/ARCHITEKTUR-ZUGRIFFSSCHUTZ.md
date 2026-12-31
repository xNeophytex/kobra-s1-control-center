# KOBRA S1 CONTROL CENTER – Architektur Zugriffsschutz (verbindlich)

Nachtrag zu `app/ARCHITEKTUR.md` und den Wellen-Verträgen. Der optionale Zugriffsschutz ist
**standardmäßig aus**; der Schutz gegen fremde Webseiten ist **immer aktiv**. Bestehende Skripte
(`install.sh`, `run.sh`, `start.sh`, `stop.sh`, `backup.sh`, `restore.sh`, `update.sh`) arbeiten weiter
lokal und unverändert. Nichts auf dem Pixel installieren. Das Projekt steht inzwischen als öffentliches
Repository auf GitHub; beim Einbau des Zugriffsschutzes galt noch „kein Push“.

## 1. Dateien und Geheimnisse

- Alles liegt nur unter `<data_dir>/secrets/` (Verzeichnis 0700, Dateien 0600, soweit POSIX-Rechte verfügbar):
  - `auth.json`: `{version, mode: "password"|"token", created_at, ...}`.
    - Passwort: `salt` (16 Byte hex), `iterations` (Standard 600 000, PBKDF2-HMAC-SHA256), `hash` (hex).
    - Token: `hash` (SHA-256 hex des 32-Byte-Zufallstokens).
  - `session.key`: 32 Zufallsbytes als Hex (Sitzungsschlüssel).
- Schreiben atomar über `.tmp` + `os.replace`; keine Klartext-Passwörter oder -Tokens in `auth.json`, Logs,
  Antworten, Exporten oder Backups. `AuthManager.clear()` löscht `auth.json`, `session.key` und Temp-Reste.
- Beschädigte oder unlesbare `auth.json` fällt sicher zu: `enabled=True`, `corrupt=True`, `authenticated=False`,
  `POST /api/auth/login` antwortet 503 mit Hinweis auf `scripts/auth-reset.sh`; die Einrichtung bleibt durch die
  Middleware gesperrt (401), kein automatisches Zurücksetzen.

## 2. Sitzung und Methoden (`kobra/auth.py`)

- `AuthManager(data_dir, clock=None)`: `set_password(password)` (min. 8, max. 200 Zeichen), `set_token() -> token`
  (nur einmal zurückgegeben), `clear()`, `verify_secret(secret)`, `rotate_session_key()`, `make_session() -> (wert, exp)`,
  `verify_session(cookie)`, `session_remaining(cookie) -> float | None`, `authenticated(cookie)`,
  `status(cookie) -> {enabled, authenticated, mode, corrupt}`, `reload()`. `iterations` ist für Tests überschreibbar.
  `session_remaining()` prüft Signatur und Restlaufzeit für den WS-Ablauf.
- Cookie `kobra_session`: Format `exp.nonce.hmac_sha256_hex`, Gültigkeit 30 Tage, HMAC-SHA256 über `exp.nonce`
  mit `session.key`. `status()` ist ohne Cookie bei ausgeschaltetem Schutz `authenticated=True`.
- `set_password`, `set_token`, `logout-all` rotieren `session.key`; damit werden alle alten Sitzungscookies ungültig.
  Einzelnes `/api/auth/logout` löscht nur das Cookie des Browsers.
- `LoginThrottle`: 5 Fehlversuche je Client (IP) in 60 s Sperre, im Speicher; erfolgreicher Login setzt zurück.
  Auch falsche `current_secret`-Eingaben bei Änderungen zählen.
- `origin_matches_host(origin, host)`: `Origin` muss `http`/`https` mit gleichem Hostnamen und normalisiertem Port
  wie der `Host`-Header sein; `null`, fehlend, fremder Host, Benutzerinfo oder ungültige Werte sind falsch.

## 3. HTTP-Endpunkte (`kobra/api/auth.py`)

Präfix `/api/auth`, alle Antworten `Cache-Control: no-store`.

- `GET /status` (öffentlich): Statusobjekt.
- `POST /login` (öffentlich, CSRF-geschützt): `{secret}`; 400 wenn Schutz aus, 503 bei beschädigt, 401
  „Passwort oder Token ist falsch.“, 429 „Zu viele Fehlversuche. Bitte warte N Sekunden.“ + `Retry-After`; Erfolg setzt
  Cookie (`HttpOnly`, `SameSite=Strict`, `Max-Age=30 Tage`, `Path=/`, `Secure` bei HTTPS oder `X-Forwarded-Proto: https`).
- `POST /logout` (öffentlich, CSRF-geschützt): löscht Cookie, trennt offene WebSockets (siehe 5).
- `POST /logout-all`: braucht gültige Sitzung (Middleware); rotiert Schlüssel, löscht Cookie, trennt WebSockets.
- `PUT /setup` (Middleware: bei aktivem Schutz Sitzung nötig): `{mode: "password"|"token"|"off", password?, current_secret?}`.
  - Bei aktivem Schutz ist `current_secret` Pflicht und muss stimmen, sonst 403 „Aktuelles Passwort oder Token ist falsch.“.
  - `password`: setzt neues Passwort, setzt neues Sitzungscookie; Antwort ohne Token.
  - `token`: erzeugt neuen Token, setzt neues Sitzungscookie; Antwort enthält `token` **nur in dieser Antwort**.
  - `off`: löscht Schutzdateien, löscht Cookie; 400 wenn Schutz nicht aktiv.
  - Bei beschädigtem Zustand bleibt `/setup` durch die Middleware gesperrt (401); `/login` antwortet 503 mit Reset-Hinweis.

## 4. Middleware und Schutz gegen fremde Webseiten (`kobra/main.py`)

- `access_guard` für alle Anfragen:
  1. Ändernde `/api`-Anfragen (`POST`, `PUT`, `PATCH`, `DELETE`) ohne `X-Kobra-Request: 1` oder mit falschem/fehlendem
     `Origin` → 403 `{"detail": "Anfrage von einer fremden Webseite abgelehnt."}` (gilt auch für Login/Logout/Einrichtung).
  2. Alle `/api`-Pfade außer `/api/health`, `/api/auth/status`, `/api/auth/login`, `/api/auth/logout` brauchen bei
     aktivem Schutz eine gültige Sitzung, sonst 401 `{"detail": "Anmeldung erforderlich."}`.
  3. Jede Antwort trägt `X-Frame-Options: DENY` und `Content-Security-Policy: frame-ancestors 'none'`.
  4. Kein CORS; `GET /api/health` bleibt öffentlich; Oberfläche (`/`, Assets) bleibt öffentlich ladbar.
- Fehlerantworten der Middleware sind `Cache-Control: no-store`. Standardfehler bleiben deutsch.

## 5. WebSockets (`kobra/api/ws.py`, `kobra/bus.py`)

- `/ws` prüft vor `accept()`: fehlender/falscher `Origin` → `accept()` + `close(4403)`; sonst bei aktivem Schutz
  fehlende/ungültige Sitzung → `accept()` + `close(4401)`. Kein Eintrag in den Bus bei Ablehnung.
- Der Bus merkt sich je Verbindung das Sitzungscookie. Ein Expiry-Task trennt die Verbindung mit Code 4401,
  sobald die Sitzung abläuft (`session_remaining`), auch wenn sie lange offen bleibt.
- `EventBus.close_session(session, code=4401)` trennt nur Verbindungen dieser Sitzung (Einzel-Abmeldung);
  `EventBus.close_all(code=4401)` trennt alle offenen Verbindungen.
- Nach `/api/auth/logout` wird `close_session` für das aktuelle Cookie ausgeführt; nach `/api/auth/logout-all` und
  jeder erfolgreichen Änderung über `/api/auth/setup` `close_all` – jeweils als BackgroundTask **nach** der
  HTTP-Antwort. Damit prüft der Browser danach den neuen Status; das neue Cookie ist bereits gesetzt.
- `ping`/`pong` und übrige Nachrichten bleiben unverändert.

## 6. Frontend (`app.js`, `api.js`, `views/settings.js`, `index.html`, `styles.css`)

- `api.js`: `credentials: "same-origin"`; bei `POST/PUT/PATCH/DELETE` zusätzlich `X-Kobra-Request: 1`; 401 löst
  `kobra:unauthorized` aus, außer bei `/api/auth/login` und `/api/auth/status`. Der Upload in `views/files.js` sendet
  dieselben Header und löst bei 401 ebenfalls `kobra:unauthorized` aus.
- Boot: zuerst `GET /api/auth/status`. Bei `enabled && !authenticated` zeigt die Anmeldeseite (`#login-gate`,
  `body.auth-locked`) die Oberfläche nicht an; es werden kein letzter Stand geladen, keine Daten abgerufen, kein
  WebSocket verbunden und keine Route geöffnet. Bei ausgeschaltetem Schutz oder gültiger Sitzung startet die App
  wie bisher.
- Anmeldung: `POST /api/auth/login` mit `{secret}`; Fehler werden inline angezeigt; Erfolg startet die App.
  Bei beschädigter `auth.json` ist das Formular deaktiviert und nennt `scripts/auth-reset.sh`.
- `kobra:unauthorized`: WebSocket stoppen, aktive Ansicht unmounten, `localStorage["kobra.lastState"]` löschen,
  Drucker-/Setup-Zustand zurücksetzen, Anmeldeseite zeigen. `ws.onclose` prüft **immer** `/api/auth/status` (auch wenn
  der Schutz in diesem Tab noch als aus gilt) und zeigt bei aktivem Schutz ohne gültige Sitzung die Anmeldeseite;
  sonst normaler Wiederverbindungsversuch.
- Abmelden (`ctx.logout`): `POST /api/auth/logout`, lokalen Stand löschen, Route bereinigen, Seite neu laden.
- Einstellungen → Zugriffsschutz: Statuspille, Passwort setzen/ändern, Token erzeugen (einmalige Anzeige mit
  Kopierknopf), „Alle Geräte abmelden“, „Schutz ausschalten“ (Bestätigung), „Abmelden“, aktuelles Passwort/Token
  für Änderungen, Fehlermeldungen inline. Token werden nie in `localStorage` oder URLs gespeichert.
- Kein CORS, keine Tokens in URLs; Service Worker cached weiterhin nur die App-Shell, keine API-Daten.

## 7. Betrieb und lokaler Notweg

- `python -m kobra.auth_cli status | reset` (ohne Server): `status` zeigt aus/aktiv (Modus)/beschädigt; `reset`
  löscht Schutzdateien (bei bereits aus: Hinweis).
- `scripts/auth-reset.sh`: POSIX-sh, prüft PID-Datei von `scripts/start.sh` (läuft der Dienst, Abbruch mit Hinweis),
  findet Python wie die übrigen Skripte und ruft `kobra.auth_cli reset`. Bei HomeDroid/`run.sh` muss der Dienst
  vorher selbst gestoppt werden. `reset` entfernt auch übrig gebliebene Schutzdateien, wenn der Schutz schon aus ist.
  Ein laufender Server liest die Dateien nicht neu; der Schutz ist nach dem nächsten Start aus.
- Backup/Export/Logs: `data/secrets/` ist von Backups ausgeschlossen; `auth.json` und `session.key` werden nie
  exportiert oder geloggt. Ein Restore auf derselben Installation lässt den Schutz unverändert; auf einer neuen
  Installation muss er neu eingerichtet werden.
- Bestehende Skripte bleiben unverändert nutzbar; `.env` enthält keine Zugangsdaten.

## 8. Tests und Grenzen

- `tests/test_auth.py` (15 Tests): Passwort-/Token-Einrichtung, PBKDF2-Prüfwert, Cookie-Signatur/Ablauf/Manipulation/
  Rotation/Restlaufzeit, beschädigte Datei (fail closed), Login-Bremse, Origin-Prüfung, CSRF/Fremdseiten-Schutz ohne Schutz,
  vollständiger Passwort- und Token-Ablauf, `Secure` unter HTTPS, WebSocket-Ablehnung 4403/4401, Trennen offener
  Sockets bei `logout-all`, Passwortwechsel und Sitzungsablauf, `Cache-Control: no-store` auch auf Auth-Fehlern,
  beschädigte Datei in der API.
- Bestehende `TestClient`-Tests senden Standardheader `Origin: http://testserver` und `X-Kobra-Request: 1`;
  WebSocket-Tests senden `Origin: http://testserver`.
- Grenzen: kein HTTPS im eingebauten Server (Cookie `Secure` nur bei HTTPS/X-Forwarded-Proto); keine
  Benutzerkonten/Rollen; Einzel-Logout macht ein Cookie nur im Browser ungültig (alle alten Sitzungen erst durch
  `logout-all` oder Passwort-/Token-Wechsel); nicht gegen echten Drucker/Cloud, nicht auf Linux/Alpine/Pixel und nicht
  hinter einem echten Reverse-Proxy getestet.
