# KOBRA S1 CONTROL CENTER – Architektur Welle 2 (Fundament)

Stand: 29.12.2026
Dieses Dokument ist der verbindliche Vertrag zwischen Backend und
Frontend für Welle 2. Spätere Wellen bauen darauf auf.

Regeln:
- Veröffentlichung: Das Projekt steht als öffentliches Repository auf GitHub
  (https://github.com/xNeophytex/kobra-s1-control-center). In Welle 2 galt noch
  „kein GitHub-Upload“. Keine Tokens, Passwörter oder lokalen Dateien im
  Repository. Keine Installation auf dem Pixel in Welle 2.
- Keine Tokens in Logs, Antworten, HTML oder JavaScript.
- Demo-Modus ist standardmäßig AUS, nur bewusst einschaltbar, überall klar
  als „Demo“ bzw. „simuliert“ gekennzeichnet.
- Nichts erfinden: unbekannte Werte sind `null`, nie 0.
- Sprache Deutsch, dunkles Design, °C, g/kg, €, 24-Stunden-Uhrzeit.
- PORTABEL: keine festen IPs, Hostnames, Pfade oder Zugangsdaten im Code.
  Alles über `.env` (Präfix `KOBRA_`) oder Web-Oberfläche.

## Verzeichnisse

```
app/
  ARCHITEKTUR.md            dieser Vertrag (gehört dem Lead)
  backend/                  Agent 4 (Backend-Kern)
    requirements.txt        Laufzeit-Abhängigkeiten
    requirements-dev.txt    pytest, httpx
    kobra/
      __init__.py           VERSION = "0.1.0"
      main.py               FastAPI-App-Factory, Lifespan, Static-Serving
      config.py             Einstellungen aus Umgebung/.env
      db.py                 SQLite, Schemaversion, Migrationen, Settings-Tabelle
      token_store.py        Token-Datei, JWT-Ablauf, Status (nie Tokenwert ausgeben)
      bus.py                Event-Bus + WebSocket-Verteiler
      demo.py               Demo-Datenquelle (simuliert, deterministisch)
      cloud.py              Anycubic-Service (Token prüfen, MQTT-Task, Status)
      schemas.py            Pydantic-Modelle (PrinterState usw.)
      api/                  Router: system.py, setup.py, diagnostics.py, ws.py
    tests/                  pytest
  frontend/                 Agent 5 (Frontend-Basis)
    index.html              eine Seite, lädt klassische Skripte in fester Reihenfolge
    assets/
      styles.css            Design-Tokens der Oberfläche
      app.js                Kern: Router, Navigation, WS-Client, Statusleiste
      api.js                fetch-Wrapper
      views/manifest.js     Liste der Ansichtsmodule (Integration: Lead)
      views/dashboard.js    echte Basis-Ansicht aus PrinterState
      views/settings.js     Token-Formular + Demo-Schalter
      views/diagnostics.js  Diagnose-Basis
      views/placeholder.js  generische Platzhalter für spätere Stufen
```

Laufzeitdaten liegen NICHT unter `app/`, sondern standardmäßig unter
`<projektwurzel>/data/` (per `KOBRA_DATA_DIR` änderbar):
`data/kobra.db`, `data/secrets/anycubic_token.txt`. Später: `uploads/`,
`backups/`, `logs/`. `.gitignore` schließt alles davon aus.

## Konfiguration (Umgebung oder `.env` im Projektstamm)

| Variable | Standard | Bedeutung |
|---|---|---|
| `KOBRA_HOST` | `127.0.0.1` | Bind-Adresse. LAN-Zugriff nur bewusst (z. B. `0.0.0.0`) |
| `KOBRA_PORT` | `8000` | Port |
| `KOBRA_DATA_DIR` | `<projektwurzel>/data` | Datenverzeichnis |
| `KOBRA_DEMO_MODE` | `0` | Startwert Demo-Modus, wenn in der DB nichts gesetzt ist |
| `KOBRA_LOG_LEVEL` | `info` | Log-Stufe |

Eine kleine `.env`-Datei im Projektstamm wird gelesen (einfacher Parser,
ohne Zusatzpaket). Es gibt eine `.env.example` im Projektstamm.

## Datenbank

SQLite `data/kobra.db`. Beim Start: `PRAGMA journal_mode=WAL`,
`PRAGMA foreign_keys=ON`. Tabelle `schema_migrations(version INTEGER
PRIMARY KEY, applied_at TEXT)`. Migration 1 legt an:

- `settings(key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT)`

Das Settings-Modul kommt in Welle 4/5 dazu (eigene Migrationen 2+).
`demo_mode` wird in `settings` als `"1"`/`"0"` gespeichert; fehlt der
Eintrag, gilt `KOBRA_DEMO_MODE`.

## Token-Speicher

- Datei `data/secrets/anycubic_token.txt` (Verzeichnis `secrets` mit
  Rechten 0700, Datei 0600, auf Windows ohne Wirkung). Kein Token in der
  DB. Token wird nie geloggt und nie an das Frontend zurückgegeben.
- `PUT /api/setup/token` prüft: nicht leer, drei durch `.` getrennte
  JWT-Teile, Kopfteil beginnt mit `eyJ`. Sonst 422 mit deutscher Meldung.
- `TokenStatus` (JSON):
  ```json
  {
    "present": true,
    "state": "in 87 Tagen abgelaufen | expiring | expired | invalid | missing",
    "expires_at": "2027-03-26T12:00:00Z",
    "days_left": 87,
    "warning": null
  }
  ```
  Zustände: `missing` (keine Datei), `invalid` (Dateiinhalt kein JWT),
  `expired` (Ablauf vorbei), `expiring` (<= 14 Tage), `valid` (sonst),
  `unknown` (Ablauf nicht lesbar). `days_left` auf ganze Tage abrunden.
  „valid“ heißt nur: Format ok und nicht abgelaufen. Ob Anycubic den
  Token akzeptiert, zeigt erst die Cloud-Prüfung (`cloud.state`).
- Der Zustand wird bei jedem Abruf frisch aus der Datei gelesen.

## Druckerzustand (Contract für WS und REST, `null` = unbekannt)

```json
{
  "source": "demo | live | none",
  "online": null,
  "status": "idle | printing | paused | finished | error | offline | unknown",
  "job": {
    "filename": "Torso_Benchy_v3.gcode",
    "progress_pct": 61.7,
    "layer_current": 142,
    "layer_total": 230,
    "z_height_mm": 28.4,
    "time_elapsed_min": 108,
    "time_remaining_min": 192,
    "eta": "2026-12-29T17:44:00+01:00",
    "preview_url": null
  },
  "temps": {
    "nozzle": {"actual": 215.2, "target": 215},
    "bed": {"actual": 60.0, "target": 60},
    "ace": {"actual": 33.8, "target": 50},
    "humidity": null
  },
  "fans": {"part": 80, "aux": 60, "ace": 40},
  "speed": {"mode": "Standard", "pct": 100},
  "light": false,
  "ace": {
    "model": "ACE Pro Gen 1",
    "model_id": 40001,
    "slots": [
      {
        "index": 1, "present": true, "material": "PLA",
        "color_hex": "#2f3138", "color_name": "Schwarz",
        "multi_color": false, "loaded": false,
        "remaining_g": 742, "remaining_pct": 74,
        "remaining_source": "calculated", "percent_from_device": null
      }
    ]
  },
  "error": null,
  "firmware": {"printer": "2.6.1", "ace": null},
  "connection": {
    "cloud": "connected | disconnected | connecting | unknown",
    "mqtt": "connected | connecting | disconnected | off",
    "last_update": "2026-12-29T14:32:02+01:00"
  }
}
```

- `job`, `error`, `speed`, `firmware` dürfen `null` sein. In `temps`
  und `fans` sind einzelne Werte `null`, wenn unbekannt.
- `error`: `{"code": 11801, "message": "Spaghetti erkannt", "active": true}`
  oder `null`. `active: false` = letzter Fehler, nicht aktuell.
- `remaining_source`: `"calculated"` (aus Verbrauch), `"manual"`
  (manuell) oder `null`. `remaining_pct` bezieht sich auf eine volle
  Rolle, wenn berechnet. `percent_from_device` bleibt `null`, wenn die
  Hardware keinen Wert liefert (ACE Pro Gen 1).
- `source`: `"demo"` = simulierte Daten, `"live"` = echte Cloud,
  `"none"` = keine Quelle (kein Demo, kein Token / nicht verbunden).
- Demo-Basiswerte (Agent 4): genau das Beispiel oben, Job läuft und
  Fortschritt steigt alle 2 Sekunden leicht; Zeiten sinken passend;
  ACE Pro Gen 1 mit 4 Slots (Schwarz PLA 742 g, Weiß PETG 310 g, Orange
  PLA 480 g aktiv/geladen, Grau PLA 890 g); Düse 215/215, Bett 60/60,
  ACE 33,8/50, Lüfter 80/60/40, Tempo Standard 100 %. Deutsche
  Slot-Farbnamen. Alle 2 Sekunden ein `state`-Event.
- Live (Welle 2): Token prüfen und MQTT verbinden (siehe unten). Die
  Telemetrie-Felder bleiben in Welle 2 `null`/`unknown`; das Füllen ist
  Welle 3. `source: "live"`, `connection.cloud`, `connection.mqtt`
  werden echt gesetzt.

## HTTP-API (Präfix `/api`, JSON, Same-Origin, keine CORS nötig)

| Methode | Pfad | Antwort |
|---|---|---|
| GET | `/api/health` | `{"status":"ok","version":"0.1.0","time":"<iso>"}` |
| GET | `/api/setup` | `{"version":"0.1.0","demo_mode":false,"token":TokenStatus,"cloud":{"state":"none|checking|ok|rejected|error","message":null}}` |
| PUT | `/api/setup/token` | Body `{"token":"eyJ..."}`. Speichert, prüft Cloud neu. Antwort wie `/api/setup`. 422 bei ungültigem Format |
| DELETE | `/api/setup/token` | Löscht Token, stoppt MQTT. Antwort wie `/api/setup` |
| PUT | `/api/setup/demo` | Body `{"enabled": true|false}`. Speichert `demo_mode`, wechselt die Quelle. Antwort wie `/api/setup` |
| GET | `/api/status` | `PrinterState` (aktueller Snapshot) |
| GET | `/api/diagnostics` | `{"version","python","platform","openssl","uptime_s","data_dir","db_size_bytes","demo_mode","connection":{...},"token":{"present","state"}}` (keine Pfade zu Secrets, kein Token) |
| WS | `/ws` | siehe Events |

Fehlerformat: `{"detail":"Deutsche Meldung"}` mit passendem Status (400,
404, 422). `GET /` und `/assets/*` liefern das Frontend (StaticFiles).

### WebSocket-Events (`/ws`)

Server sendet JSON-Objekte:
- `{"type":"hello","data":{"version":"0.1.0","source":"demo|live|none","demo_mode":false,"server_time":"<iso>"}}`
- `{"type":"state","data":{"printer":PrinterState,"timestamp":"<iso>"}}`
  – sofort nach Verbinden, danach bei jeder Änderung (Demo: alle 2 s).
- `{"type":"setup","data":{wie GET /api/setup}}` – nach Token- oder
  Demo-Änderung.
- Ping/Pong: Client darf `{"type":"ping"}` senden, Server antwortet
  `{"type":"pong"}`. Server sendet mindestens alle 30 s ein `state` oder
  `pong`, damit die Verbindung lebt.

## Anycubic-Anbindung (Welle 2)

`cloud.py` kapselt `anycubic-cloud-api` (Version 0.4.44):
- Bibliothek erst bei Bedarf importieren (Demo-Modus und Tests brauchen
  sie nicht). Fehlt das Paket, gibt es eine klare Meldung im Log und
  `cloud.state = "error"`, die App startet trotzdem.
- Token aus dem Token-Speicher setzen
  (`AnycubicMQTTAPI`, `set_authentication(auth_token=..., auth_mode=...Slicer)`).
- Cloud-Prüfung: `check_api_tokens()` mit `aiohttp.ClientSession`.
  Zustände `checking` → `ok` / `rejected` / `error`; bei Fehler keine
  Secrets loggen.
- MQTT: `connect_mqtt()` blockiert (`loop_forever`). In einem eigenen
  Hintergrund-Thread oder Task starten, nicht im Event-Loop blockieren.
  Callback `mqtt_callback_printer_busy`/`mqtt_callback_subscribed` für
  Verbindungsstatus nutzen, falls vorhanden. Reconnect macht paho; bei
  Token-Änderung oder Löschen altes MQTT sauber beenden
  (`disconnect_mqtt` oder Thread beenden) und neu starten.
- Kein Telemetrie-Mapping in Welle 2. Keine Steuerbefehle. Keine
  API-Endpunkte raten. Am echten Token wird das in Welle 3 getestet.
- Auth-Modus: Slicer. Hinweis: Web-Token nur Polling; die App verlangt
  Slicer-Token, weil MQTT gebraucht wird.

## Frontend-Basis (Welle 2)

- Eine statische Seite, kein Build-Schritt, keine externen Schriften/CDNs.
  Design-Sprache: warmes Graphit,
  Orange als Akzent, Bone-Text, Bahnschrift/Segoe/Cascadia-Stacks.
- Aufbau: Demo-Ribbon oben, wenn `demo_mode` an ist („Demo-Modus –
  simulierte Daten“); Seitenleiste mit den 12 Menüpunkten in 4 Gruppen
  (Betrieb, Material & Dateien, Rückblick, System); Kopfzeile mit
  Druckername, Status-Chip, Cloud-/MQTT-Chips, Uhrzeit; Inhalt.
- Responsiv (Rail wird oben zur scrollbaren Leiste).
- Hash-Router. Routen: `/dashboard`, `/control`, `/camera`, `/ace`,
  `/filament`, `/files`, `/queue`, `/history`, `/stats`, `/maintenance`,
  `/settings`, `/diagnostics`.
- `Window.KOBRA.registerView({id, title, group, stage, mount(el, ctx), unmount()})`.
  `manifest.js` listet die Skripte in fester Reihenfolge und definiert
  die Menüstruktur (id, Titel, Gruppe, Stufe). Neue Fachansichten in
  späteren Wellen sind eigene Dateien, die sich nur registrieren; der
  Lead trägt sie in `manifest.js` ein.
- `ctx` für Ansichten: `{api, state, fmt, onState(cb), offState(cb), onSetup(cb), offSetup(cb), toast(msg), navigate(hash), refreshSetup(), reload()}`. Gemeinsame Statusregel: `KOBRA.statusFor(printer)`.
  WS-Client mit automatischer Wiederverbindung (Backoff). Bei
  Verbindungsverlust zeigt die Kopfzeile „Offline – letzter Stand“ und
  die Ansicht zeigt weiter den letzten Stand, klar markiert.
- Ansichten in Welle 2:
  - **Dashboard**: zeigt PrinterState aus WS/REST: Status, Datei,
    Fortschritt, Schichten, Restzeit, ETA, Temperaturen, Lüfter, Tempo,
    ACE-Slots mit „berechnet“-Hinweis, Fehlercode, Firmware. Bei
    `source: "none"` freundlicher Einrichtungs-Hinweis mit Link zu
    Einstellungen. Bei `source: "live"` ohne Telemetrie klare Hinweise
    („verbunden, Telemetrie folgt“ / „nicht verfügbar“) statt 0.
    Demo-Kennzeichnung sichtbar.
  - **Einstellungen**: Token-Status (vorhanden/fehlt/ablaufend mit
    Tagen), Formular zum Speichern/Ersetzen des Slicer-Tokens
    (Passwortfeld, nie Wert zurück angezeigt, Hinweis auf Ablauf),
    Token löschen mit Bestätigung, Demo-Schalter mit klarer Warnung,
    Verbindungsstatus.
  - **Diagnose**: Werte aus `/api/diagnostics` als Karten/Liste.
  - **Platzhalter** für die übrigen 9 Menüpunkte: Titel, „Geplant in
    Stufe X“, kurze Beschreibung.
- Sprache Deutsch, Datum/Zeit 24 h, Zahlen deutsch formatiert.
- Keine Steuerbefehle in Welle 2 (Pause/Abbruch usw. kommen in Welle 3).

## Tests und Prüfung (Welle 2)

- Backend: `pytest` (Tests für DB-Migration/Idempotenz, Token-Speicher
  inkl. Ablauf/ungültig und „kein Token in Antwort/Log“, Setup-Endpunkte,
  Demo-Modus an/aus, /api/status, /api/diagnostics, WebSocket `hello` +
  `state`, ungültige Eingaben).
- Frontend: `node --check` für jede JS-Datei; Integration im Browser
  (Lead): Server im Demo-Modus starten, Dashboard live aktualisieren
  sehen, Einstellungen bedienen, Demo aus → Einrichtungs-Hinweis.
- Kein Test gegen die echte Anycubic Cloud in Welle 2 (kein Token im
  Chat, kein Token nötig). Live-Pfad nur per Unit-Test mit Mocks.

## Dateibesitz (keine Überschneidung)

- Lead: `app/ARCHITEKTUR.md`, `.gitignore`, `.env.example`,
  `app/frontend/assets/views/manifest.js` (nach Integration).
- Agent 4: `app/backend/**` (außer nichts) und `.venv` zum Testen.
- Agent 5: `app/frontend/**` (außer `manifest.js` endgültig; erstellt
  aber die Welle-2-Fassung, Lead erweitert später).
