# KOBRA S1 CONTROL CENTER – Architektur Welle 5 (verbindlich)

Welle 5 = Stufe 3 (Komfort) + Rest von Stufe 2 (Historie und Statistik) + Betrieb:
- **Historie und Statistik**: Druckhistorie mit Verbrauch, Kosten, Notizen, Vorschaubild, Druck wiederholen; Statistiken.
- **Komfort**: Benachrichtigungen (In-App, Browser, optional Telegram/E-Mail), Wartungsplaner, Materialprofile, Vorlagen/Favoriten, QR-Codes für Druckdateien, lokales Umbenennen.
- **Betrieb**: Backup (automatisch, manuell, Download, Wiederherstellen), CSV-/JSON-Export, Diagnose mit Log-Ansicht, PWA, Installations-/Start-/Stopp-/Update-Skripte, README.

Es gelten alle Regeln aus `app/ARCHITEKTUR.md`, `app/ARCHITEKTUR-WELLE3.md` und `app/ARCHITEKTUR-WELLE4.md` weiter:
keine erfundenen Funktionen/Endpunkte, keine Dummy-Daten als echte Daten, unbekannte Werte `null` (nie 0),
Demo-Modus standardmäßig AUS und überall klar gekennzeichnet, Tokens/Passwörter nie in Logs/Antworten/HTML/JS/Export/Backup,
kein automatischer Start des nächsten Drucks ohne „Druckplatte gereinigt“, nichts auf dem Pixel installieren.
Veröffentlichung: Das Projekt steht inzwischen als öffentliches Repository auf GitHub; in Welle 5 galt noch „kein GitHub-Push“.
Alle Zeiten ISO-8601 UTC (`datetime.now(timezone.utc).isoformat(timespec="seconds")`). Fehler: `HTTPException(status_code, detail="deutsch")`.
Antworten an das Frontend sind JSON; Ausnahmen sind ausdrücklich als Download/CSV/QR/SVG/PNG/ZIP gekennzeichnet.

## 1. Lead hat vorbereitet (nicht mehr ändern)

- `db.py`: **Migration 3** mit allen Tabellen unten. Geändert: `job_tracking` + `error_code`, `error_message`; `files` + `favorite`, `notes`.
  Neue Tabellen: `print_history`, `notifications`, `maintenance_tasks`, `maintenance_logs`, `material_profiles`.
  9 Standard-Wartungsaufgaben sind per Migration eingefügt (`Düsenwechsel`, `Düse reinigen`, `Druckbett reinigen`,
  `Druckplatte kontrollieren`, `Achsen schmieren`, `Riemen kontrollieren`, `Lüfter reinigen`, `ACE-Einheit reinigen`,
  `Filamentreste entfernen`), alle mit leerem Intervall.
  **Migration 4** (Nachbesserung nach Audit): Tabelle `notification_dedupe(dedupe_key TEXT PRIMARY KEY, created_at TEXT NOT NULL)`
  für Dedupe-Marken getrennt von Meldungszeilen (Backfill aus bestehenden `notifications.dedupe_key`).
- `config.py`: `settings.backups_dir` = `<data_dir>/backups`, wird in `ensure_data_dirs` angelegt.
- `filament.py`: Tracker speichert beim Abschluss eines fehlgeschlagenen Drucks `error_code`/`error_message` in `job_tracking`.
- `tests/test_config_db.py`: erwartet Schemaversion 4 inkl. Tabelle `notification_dedupe` (Lead passt ihn an, Agenten ändern ihn nicht).

## 2. Dateieigentum (exklusiv)

| Besitzer | Dateien |
|---|---|
| Lead | `kobra/db.py`, `kobra/config.py`, `kobra/filament.py`, `kobra/controller.py`, `kobra/schemas.py`, `kobra/main.py`, `kobra/api/ws.py`, `frontend/index.html`, `frontend/assets/app.js`, `frontend/assets/styles.css`, `frontend/assets/views/manifest.js`, `app/ARCHITEKTUR-WELLE5.md`, `NOTICE.md`, `tests/test_config_db.py` |
| Agent 10 (Historie/Statistik Backend) | `kobra/history.py`, `kobra/stats.py`, `kobra/api/history.py`, `kobra/api/stats.py`, `tests/test_history.py`, `tests/test_stats.py`, `tests/test_api_history.py` |
| Agent 11 (Benachrichtigungen Backend) | `kobra/notifications.py`, `kobra/api/notifications.py`, `tests/test_notifications.py`, `tests/test_api_notifications.py` |
| Agent 12 (Wartung/Profile Backend) | `kobra/maintenance.py`, `kobra/profiles.py`, `kobra/api/maintenance.py`, `kobra/api/profiles.py`, `tests/test_maintenance.py`, `tests/test_profiles.py` |
| Agent 13 (Betrieb Backend) | `kobra/backup.py`, `kobra/backup_cli.py`, `kobra/exports.py`, `kobra/logbuffer.py`, `kobra/api/backup.py`, `kobra/api/export.py`, `kobra/api/diagnostics.py`, `tests/test_backup.py`, `tests/test_exports.py`, `tests/test_diagnostics.py`, `README.md`, `.env.example`, `.gitignore`, `scripts/*.sh`, `deploy/**` |
| Agent 14 (Vorlagen/Dateien Backend) | `kobra/templates.py`, `kobra/api/templates.py`, `kobra/file_service.py` (Erweiterung), `kobra/api/files.py` (Erweiterung), `tests/test_templates.py`, `tests/test_files_ext.py` |
| F-H (Historie Frontend) | `frontend/assets/views/history.js`, `frontend/assets/views/stats.js`, `frontend/assets/history.css` |
| F-C (Komfort Frontend) | `frontend/assets/views/maintenance.js`, `frontend/assets/views/notifications.js`, `frontend/assets/comfort.css` |
| F-T (Vorlagen Frontend) | `frontend/assets/views/templates.js`, `frontend/assets/views/profiles.js`, `frontend/assets/views/files.js` (Erweiterung), `frontend/assets/templates.css`, `frontend/assets/library.css` (Ergänzungen) |
| F-D (Diagnose/PWA Frontend) | `frontend/assets/views/diagnostics.js`, `frontend/assets/views/dashboard.js` (Offline-Hinweis), `frontend/assets/diag.css`, `frontend/manifest.webmanifest`, `frontend/sw.js`, `frontend/assets/icons/*` |

Kein Agent ändert Dateien anderer Besitzer. Frontend-Ansichten hängen ihre CSS-Datei selbst per
`<link rel="stylesheet" href="/assets/xxx.css">` in `document.head` ein (falls nicht vorhanden), damit der Lead nur `index.html` ergänzt.
Agenten dürfen nur ihre eigenen neuen Testdateien anlegen; bestehende Tests nicht ändern. Am Ende der Backend-Arbeit
`cd app/backend && ../../.venv/Scripts/python.exe -m pytest tests -q` laufen lassen und Fehler in eigenen Dateien beheben.

## 3. Migration 3 – Tabellen (bereits angelegt)

- `print_history`: id, job_ref UNIQUE, status, source, filename, started_at, ended_at, duration_s, progress_pct,
  supplies_usage_mm, error_code, error_message, note, attributed_json, usage_json, file_id, queue_item_id, created_at, updated_at.
- `notifications`: id, created_at, kind, severity (`info`|`warn`|`error`), title, message, data_json, read (0/1),
  dedupe_key TEXT UNIQUE (NULL erlaubt mehrfach), delivery_json.
- `maintenance_tasks`: id, name UNIQUE, interval_hours REAL, interval_days INTEGER, notes, last_done_at, created_at, updated_at.
- `maintenance_logs`: id, task_id FK CASCADE, done_at, prints_since, hours_since, note, created_at.
- `material_profiles`: id, material UNIQUE, nozzle_temp_c, bed_temp_c, drying_temp_c, drying_hours,
  max_nozzle_temp_c, max_bed_temp_c, notes, is_builtin (0/1), created_at, updated_at.

## 4. Historie und Statistik (Agent 10)

### 4.1 `kobra/history.py`
- `class HistoryError(Exception)` mit `.message` (deutsch), `.status_code` (Default 400).
- `class HistoryService`:
  - `__init__(self, db, settings=None, queue=None)`. `queue` ist `QueueService` oder None (für Tests/Attrappen).
  - `async def start(self, controller=None) -> None`: startet Task `_loop`, der alle 2.0 s `await self.sync()` aufruft
    (Fehler nur `logger.debug`, Loop läuft weiter). `async def stop(self) -> None`: Task abbrechen und abwarten.
  - `async def sync(self) -> int`: übernimmt alle terminalen `job_tracking`-Zeilen (`status IN ('finished','failed','cancelled','tracked')`),
    für die noch keine `print_history`-Zeile mit gleichem `job_ref` existiert. Rückgabe: Anzahl neu angelegter Zeilen.
    - `duration_s`: aus `started_at` und `ended_at` (ISO parsen, Differenz in Sekunden, >= 0, gerundet 1 Dezimale); fehlt etwas → NULL.
    - `usage_json`: Snapshot der gebuchten Verbrauchszeilen: `spool_usage` mit gleichem `job_ref` JOIN `spools` (LEFT JOIN,
      damit gelöschte Spulen mit `spool_id = NULL` nicht verloren gehen). Je Eintrag:
      `{slot_index, spool_id, spool_code, material, color_name, color_hex, manufacturer, grams, cost_eur}`.
      `spool_usage.source` wird nicht gefiltert (Tracker schreibt `job`); `note` der Buchung wird nicht übernommen.
    - `attributed_json`: aus `job_tracking.attributed_json` (ungültig/leer → `"[]"`).
    - `file_id`/`queue_item_id`: zuerst `queue_items` mit `job_ref = job_tracking.job_ref` (neueste Zeile). Wenn
      `source='local'` und `file_id` in `files` existiert → `file_id` übernehmen. Sonst lokale Datei per
      `filename.strip().casefold()` in `files` suchen (höchste id). Cloud-Queue-Items: `file_id = NULL`.
    - `note` bleibt beim Anlegen NULL (Tracker-Notiz steht in `job_tracking.note`; die Historie hat eine eigene Nutzernotiz).
    - `error_code`/`error_message` aus `job_tracking` (Spalten aus Migration 3).
    - Einfügen mit `INSERT OR IGNORE` (job_ref unique); `created_at = updated_at = now`.
    - Idempotent: zweiter Aufruf legt nichts doppelt an; bereits vorhandene Zeilen werden nicht überschrieben.
  - `async def list_entries(self, limit=50, offset=0, status=None, q=None) -> dict`: ruft zuerst `await self.sync()` auf.
    Filter: `status` (nur finished/failed/cancelled/tracked, sonst HistoryError 400 „Ungültiger Status.“), `q` (Teilstring
    in `filename`, case-insensitiv in Python filtern oder SQL LIKE). Sortierung: `COALESCE(ended_at, started_at) DESC, id DESC`.
    Rückgabe `{items, total, limit, offset}`. `limit` 1..200 (Default 50), `offset >= 0`.
    - Eintrag (auch für Detail): `{id, job_ref, filename, status, source, started_at, ended_at, duration_min (float|null),
      progress_pct, filament_mm, error_code, error_message, note, usage: [...], attributed: [...], grams_total: float|null,
      cost_eur: float|null, unknown_cost_count: int, preview_url: str|null, file_id, queue_item_id, repeatable: bool,
      created_at, updated_at}`.
      - `usage`: Liste aus `usage_json` (immer Liste). `attributed`: Liste aus `attributed_json` (immer Liste).
      - `grams_total`: Summe `usage[].grams` (round 2); `null`, wenn `usage` leer ist (nie 0 als Ersatz).
      - `cost_eur`: Summe bekannter `usage[].cost_eur` (round 2); `null`, wenn keine Kosten bekannt sind.
        `unknown_cost_count`: Anzahl `usage`-Einträge mit `cost_eur is None`.
      - `preview_url`: `/api/files/{file_id}/preview`, wenn `file_id` gesetzt und die Datei in `files` eine `preview_name` hat; sonst `null`.
      - `repeatable`: True, wenn `_resolve_repeat_target` eine gültige Datei findet (siehe unten).
  - `_resolve_repeat_target(entry) -> dict|None` (intern): 
    1. Queue-Item mit `job_ref = entry.job_ref` (neueste Zeile): bei `source='local'` und vorhandener Datei mit nicht-leerer
       `analysis_json` → `{source: "local", file_id, slot_map: <slot_map_json geparst oder None>, note: <item.note>}`;
       bei `source='cloud'` und `cloud_files_cache`-Eintrag mit `gcode_id` → `{source: "cloud", cloud_file_id, slot_map, note}`.
    2. Sonst lokale Datei mit gleichem `filename` (casefold, höchste id) und `analysis_json` → `{source:"local", file_id, slot_map: None, note: None}`.
    3. Sonst Cloud-Cache-Eintrag, dessen `data.name` casefold gleich `filename` ist und `gcode_id` hat → `{source:"cloud", cloud_file_id, slot_map: None, note: None}`.
    4. Sonst `None`.
  - `async def get_entry(self, entry_id) -> dict`: 404 „Historie-Eintrag nicht gefunden.“
  - `async def set_note(self, entry_id, note) -> dict`: `note` String (trim, max 2000; leer → NULL; sonst 400 „Notiz ist zu lang (maximal 2000 Zeichen).“);
    speichert `note`, `updated_at`; Rückgabe Detail-Eintrag.
  - `async def repeat(self, entry_id) -> dict`: Eintrag laden (404), `queue` muss vorhanden sein (sonst HistoryError 503 „Die Warteschlange ist nicht eingerichtet.“).
    Ziel über `_resolve_repeat_target`; wenn `None` → HistoryError 409 „Keine passende Datei in der Bibliothek gefunden. Bitte Datei erneut hochladen.“.
    Dann `await queue.add_item(file_id=..., cloud_file_id=..., slot_map=slot_map, note=note)`; `QueueError` in
    `HistoryError(exc.message, exc.status_code)` umwandeln (Duplikat 409 bleibt 409). Rückgabe
    `{ok: True, message: "Auftrag wieder in die Warteschlange aufgenommen.", item, queue}`.
  - `async def stats(self, days=None) -> dict`: ruft `sync()`, dann `stats.build_stats(entries_all, days=days)` (siehe 4.2).
    Wenn `days` nicht None und nicht int 1..3650 → HistoryError 400 „Zeitraum muss zwischen 1 und 3650 Tagen liegen.“.
- Zeitfilter: Einträge mit `reference_at = ended_at or started_at`; enthalten, wenn `reference_at >= now - days*86400`.
  Einträge ohne parsebares `reference_at` zählen nur bei `days is None`.
- `kobra/api/history.py`: Präfix `/api/history`, Service `request.app.state.history`.
  - `GET /api/history?limit=50&offset=0&status=&q=` → `{items, total, limit, offset, demo: bool}`. `demo` = aktueller Demo-Modus
    (wie in `api/files.py`: `controller.demo_mode_enabled()`; ohne Controller False).
  - `GET /api/history/{entry_id:int}` → Detail-Eintrag.
  - `PUT /api/history/{entry_id:int}` Body `{note: str|null}` → Detail-Eintrag (`note` muss im Body sein, sonst 400 „note fehlt.“).
  - `POST /api/history/{entry_id:int}/repeat` → Status **201**, Antwort aus `service.repeat` (bei Queue-Fehler 409/503 deutsch).
  - `HistoryError` → `HTTPException(exc.status_code, exc.detail=exc.message)`.
  Der Router darf die Demo-Erkennung wie `api/files.py` lokal implementieren (Controller kann fehlen).

### 4.2 `kobra/stats.py`
- Reine Funktion `build_stats(entries: list[dict], *, days: int|None = None, now: datetime|None = None) -> dict`.
  Eingabe sind Historie-Einträge wie in 4.1 (mit `usage`, `duration_min`, `status`, `source`, `ended_at`, `started_at`).
  Ausgabe:
  ```json
  {
    "range_days": null,
    "generated_at": "<iso>",
    "print_counts": {"total": 0, "finished": 0, "failed": 0, "cancelled": 0, "tracked": 0},
    "success_rate_pct": null,
    "total_duration_min": null,
    "finished_duration_min": null,
    "avg_duration_min": null,
    "filament": {
      "total_g": null,
      "booked_entries": 0,
      "unknown_cost_entries": 0,
      "by_material": [{"material": "PLA", "grams": 12.5, "cost_eur": 0.25, "unknown_cost_count": 0}],
      "by_color": [{"color_name": "Orange", "color_hex": "#ff7a2f", "grams": 12.5}],
      "by_manufacturer": [{"manufacturer": "Anycubic", "grams": 12.5, "cost_eur": 0.25, "unknown_cost_count": 0}]
    },
    "costs": {
      "material_cost_eur": null,
      "electricity_cost_eur": null,
      "total_cost_eur": null,
      "avg_material_cost_per_print_eur": null,
      "electricity_note": "Stromkosten sind nicht verfügbar: Der Drucker liefert keine Strommessung."
    },
    "notes": [
      "Basis: gebuchte Verbräuche aus der Druckhistorie. Manueller Verbrauch und nicht gebuchte Drucke zählen nicht mit.",
      "Stromkosten sind nicht verfügbar: Der Drucker liefert keine Strommessung."
    ]
  }
  ```
  Regeln: `success_rate_pct = finished / (finished+failed+cancelled) * 100` (round 1), `null` wenn Nenner 0.
  `total_duration_min`: Summe `duration_min` aller Einträge mit bekanntem Wert (round 1), `null` wenn keiner bekannt.
  `finished_duration_min`: nur `finished`; `avg_duration_min`: Mittel `duration_min` der `finished`-Einträge mit Wert (round 1), sonst `null`.
  Verbrauch/Kosten ausschließlich aus `entry["usage"]` (gebuchte Buchungen):
  `booked_entries` = Anzahl usage-Einträge; `total_g` = Summe (round 2), `null` wenn 0 Einträge.
  Gruppierung: `material` = `usage[].material` oder `"Unbekannt"`; `manufacturer` = `usage[].manufacturer` oder `"Unbekannt"`;
  Farbe = Paar `(color_name oder None, color_hex oder None)`. Je Gruppe: `grams` (round 2), bekannte Kosten summieren
  (`cost_eur`: round 2 oder `null`, wenn kein Eintrag der Gruppe Kosten hat), `unknown_cost_count`.
  `material_cost_eur` = Summe bekannter `cost_eur` (round 2), `null` wenn keine bekannt; `total_cost_eur` = `material_cost_eur`
  (Stromkosten bleiben `null`); `avg_material_cost_per_print_eur` = Summe der bekannten Kosten der `finished`-Einträge / Anzahl
  `finished`-Einträge mit mindestens einem usage-Eintrag mit bekannter Kosten (round 2), `null` wenn Nenner 0. Kosten von
  fehlgeschlagenen oder abgebrochenen Drucken zählen nicht in den Durchschnitt. Listen absteigend nach `grams` sortieren.
  Einträge ohne `usage` zählen nicht in den Verbrauch. `source == "demo"` wird nicht herausgefiltert (Historie kennzeichnet Demo selbst).
- `kobra/api/stats.py`: Präfix `/api/stats`; `GET /api/stats?days=` (`days` optional int; ungültig → 400 deutsche Meldung bzw.
  HistoryError) → Statistik-Dict + `"demo": bool` (aktueller Demo-Modus wie in `api/history.py`). Service `request.app.state.history`.

### 4.3 Tests Agent 10
`test_history.py` (Sync aus job_tracking mit Buchungen/ohne Buchungen/Fehlercode, Idempotenz, Notiz, Repeat lokal/Cloud/ohne Datei/Duplikat,
Demo-Einträge), `test_stats.py` (Zählung, Erfolgsquote, Zeiten, Material/Farbe/Hersteller, unbekannte Kosten, leerer Bestand → null statt 0,
Zeitraumfilter), `test_api_history.py` (TestClient mit eigener App und eingehängten Routern, DB/Service-Fixture; Liste, Filter, Detail, Notiz, Repeat 201/409, Stats).
Für UI-/Status-Erkennung keine echten Cloud-Aufrufe.

## 5. Benachrichtigungen (Agent 11)

### 5.1 `kobra/notifications.py`
- `class NotificationError(Exception)` `.message`, `.status_code` (Default 400).
- `class NotificationService`:
  - `__init__(self, db, settings, controller=None, maintenance=None, telegram_sender=None, email_sender=None)`.
    - `telegram_sender(config: dict, text: str)` async, `config = {"token", "chat_id"}`; `email_sender(config, text)` async,
      `config = {"host","port","security","username","password","from_addr","to_addr"}`. Tests injizieren Attrappen (kein Netz).
    - Standard-Sender: Telegram per `aiohttp` POST `https://api.telegram.org/bot<token>/sendMessage` mit JSON `{chat_id, text}`,
      Timeout 10 s, Erfolg nur bei HTTP 200 und `ok is True`; E-Mail per `smtplib`/`email.message.EmailMessage` in
      `asyncio.to_thread` (SSL/STARTTLS/keine Verschlüsselung, optional Login, Timeout 15 s). Fehler nie mit Token/Passwort loggen.
  - `async def start(self, controller=None, maintenance=None) -> None` / `async def stop(self) -> None`: Loop alle 1.5 s
    (`self.interval = 1.5` in Tests änderbar), ruft `await self.poll_once()`; Fehler `logger.debug`.
  - `async def poll_once(self, state=None) -> None`: öffentlich für Tests. Holt Zustand über `controller.get_state()` (falls None),
    führt Übergangs- und Dauerprüfungen aus. Erster Aufruf setzt Baselines (kein Alarmflut beim Start), außer bei Dedupe-Schlüsseln (unten).
  - `async def _emit(self, kind, severity, title, message, *, data=None, dedupe_key=None) -> dict|None`:
    fügt Zeile in `notifications` ein (`INSERT OR IGNORE` bei dedupe_key; bei Konflikt `None`), broadcastet
    `{"type": "notification", "data": {"notification": <dict>, "unread": <int>}}` über `controller.bus.broadcast`, falls Bus da ist.
    Startet danach die Zustellung an aktivierte externe Kanäle als Task (nicht blockierend). `notification`-Dict:
    `{id, created_at, kind, severity, title, message, data: {...}, read: bool, delivery: {...}|None}`.
  - Externe Zustellung: nach Einfügen `delivery_json` aktualisieren: `{"telegram": "sent"|"failed"|"disabled"|"not_configured", "email": ...}`.
    Kanal gilt als `disabled`, wenn nicht aktiviert; `not_configured`, wenn aktiviert aber Konfiguration/Secret fehlt (darf nicht vorkommen,
    wenn Validierung beim Speichern greift); sonst Sender aufrufen (`sent`/`failed`, Fehler nur `logger.warning` mit Ausnahmetyp).
    `async def wait_pending(self) -> None`: wartet auf alle Zustell-Tasks (für Tests). Beim `stop()` Tasks abbrechen/abwarten.
  - `async def send_test(self, channel: str) -> dict`: `channel` in `telegram`/`email`, sonst 400 „Unbekannter Kanal.“.
    Nicht konfiguriert → 400 „Telegram ist nicht vollständig eingerichtet.“ / „E-Mail ist nicht vollständig eingerichtet.“.
    Sender mit Text „Kobra S1 Control Center: Testnachricht.“ aufrufen; Fehler → 502 „Testnachricht konnte nicht gesendet werden.“;
    Erfolg → `{ok: True, message: "Testnachricht gesendet."}`. Sendet unabhängig vom enabled-Schalter, wenn Konfiguration vollständig ist.
  - **Ereignisse/Übergänge** (nur wenn `state.source in ("demo","live")`; Demo-Werte sind simuliert, Meldungen tragen
    `data: {"demo": True}`):
    - `print_started` (info, „Druck gestartet“, Nachricht mit Dateiname): Übergang von nicht `printing`/`paused` auf `printing`.
    - `print_finished` (info, „Druck abgeschlossen“): Übergang auf `finished`.
    - `print_failed` (error, „Druck fehlgeschlagen“): Übergang auf `error` (Meldung = Fehlertext, falls vorhanden).
    - `print_paused` (warn, „Druck pausiert“): Übergang `printing` → `paused`.
    - `printer_offline` (warn, „Drucker offline“) / `printer_online` (info, „Drucker wieder online“): `online` wechselt
      (online = `state.online`, sonst False bei Status `offline`, sonst None; nur True↔False).
    - `error_code` (error, „Fehlercode erkannt“): aktiver Fehler (`state.error` und `active is not False`) mit neuer Kombination
      `(code, message)`; Meldung z. B. `Fehlercode 11801: Spaghetti erkannt`. Kein erneuter Alarm, solange derselbe Fehler aktiv bleibt.
    - `ace_error` (error, „ACE meldet einen Fehler“): zusätzlich zu `error_code`, wenn der Code in der bekannten ACE-Code-Liste steht:
      `{10403, 10536, 11503, 11505, 11506, 11509, 11513, 11517, 11520, 11521, 11524, 11525, 11527, 11529, 11530, 11531}`
      (aus der Fehlercodetabelle der Bibliothek; deutsche Meldung „Der ACE meldet einen Fehler (Code X). Bitte ACE prüfen und ggf. neu starten.“).
    - `cloud_lost` (warn, „Cloud-Verbindung verloren“) / `cloud_restored` (info, „Cloud-Verbindung wiederhergestellt“):
      nur wenn nicht Demo, `state.connection.cloud` wechselt connected↔disconnected (bzw. rejected/error).
    - `print_started`/`finished`/`failed`/`paused`/`printer_offline`/`printer_online`/`error_code`/`ace_error`/`cloud_lost`/`cloud_restored`
      nutzen Übergangserkennung mit Baseline beim ersten Poll (kein Alarm für Zustand, der beim Start schon besteht).
  - **Dauerprüfungen** (jeder Poll, mit `dedupe_key`; die Marke steht in `notification_dedupe`, damit eine gelöschte Meldung
    nicht sofort wieder erscheint. Sobald die Bedingung nicht mehr besteht, wird die Marke bereinigt und ein späteres erneutes
    Auftreten meldet sich wieder):
    - Token abgelaufen: wenn nicht Demo und Token-Status `expired` (aus `controller.token_store.status()` oder `controller.get_setup()`):
      `token_expired`, severity warn, Titel „Token abgelaufen“, Text „Der Anycubic Slicer-Token ist abgelaufen. Bitte in den Einstellungen erneuern.“,
      `dedupe_key = f"token_expired:{expires_at or 'unknown'}"`.
    - Warteschlange wartet auf Druckplatte: `queue_items` mit `status='waiting_plate'`:
      `queue_waiting_plate`, severity warn, Titel „Warteschlange wartet auf Druckplattenreinigung“,
      Text „Der Druck ‚<filename>‘ ist fertig. Bitte Druckplatte reinigen und in der Warteschlange freigeben.“,
      `data={"queue_item_id": id, "filename": filename}`, `dedupe_key = f"queue_waiting_plate:{id}:{ended_at}"`.
    - Filamentbestand niedrig: aktive Spulen mit bekannter Restmenge und `remaining_g <= 0.15*net_weight_g` oder `<= 30 g`
      (gleiche Regel wie `filament.py::_is_low`). Übergang nicht-niedrig → niedrig (erster Poll = Baseline):
      `filament_low`, severity warn, Titel „Filamentbestand niedrig“, Text mit Code/Material/Restmenge,
      `data={"spool_id", "code"}`, ohne dedupe_key (In-Memory-Übergang).
    - Filament reicht nicht (Warteschlange): `queue_items` mit `status='queued'` und `check_json` mit `ok is False`:
      `filament_shortage`, severity warn, Titel „Filament reicht nicht“, Text „Auftrag ‚<filename>‘: <Grund>“ (erste Meldung aus
      `check.warnings` oder erstes Item mit `ok False` und `reason`), `data={"queue_item_id", "filename"}`,
      `dedupe_key = f"filament_shortage:{id}:{sha1(signatur)[:12]}"` (Signatur = Warnings/Reasons).
    - Wartung fällig: wenn `maintenance` gesetzt, `await maintenance.due_tasks()`: je fälliger Aufgabe
      `maintenance_due`, severity warn, Titel „Wartung fällig“, Text „Wartung ‚<name>‘ ist fällig: <Gründe>.“,
      `data={"task_id", "name"}` (im Demo-Modus zusätzlich `"demo": True`; ebenso bei `queue_waiting_plate`, `filament_shortage`, `filament_low`),
      `dedupe_key = f"maintenance_due:{id}:{last_done_at or 'never'}:{interval_hours}:{interval_days}"`.
  - `async def list(self, limit=50, offset=0, unread_only=False) -> dict`: `{notifications: [...], unread, total, limit, offset}`.
  - `async def unread_count(self) -> int`.
  - `async def mark_read(self, notification_id) -> dict`: 404 „Meldung nicht gefunden.“; setzt read=1; Rückgabe `{notification, unread}`.
  - `async def mark_all_read(self) -> dict`: `{ok: True, message: "Alle Meldungen als gelesen markiert.", unread: 0}`.
  - `async def delete(self, notification_id) -> dict`: 404 „Meldung nicht gefunden.“; `{ok: True, message: "Meldung gelöscht.", unread}`.
  - `async def delete_all(self) -> dict`: `{ok: True, message: "Meldungen gelöscht.", unread: 0}`.
  - **Einstellungen/Secrets**:
    - Secrets in Dateien: `<data_dir>/secrets/telegram_token.txt` und `<data_dir>/secrets/smtp_password.txt` (Rechte 0600 versuchen,
      Verzeichnis 0700; wie `TokenStore`). Werte niemals zurückgeben oder loggen.
    - Nicht-geheime Einstellungen in Tabelle `settings`: `notify_telegram_enabled` (`"1"`/`"0"`, Default `"0"`),
      `notify_telegram_chat_id`, `notify_smtp_enabled` (Default `"0"`), `notify_smtp_host`, `notify_smtp_port` (Default `"587"`),
      `notify_smtp_security` (Default `"starttls"`), `notify_smtp_username`, `notify_smtp_from`, `notify_smtp_to`.
    - `async def get_settings(self) -> dict`:
      ```json
      {
        "telegram": {"enabled": false, "chat_id": "", "token_configured": false},
        "smtp": {"enabled": false, "host": "", "port": 587, "security": "starttls",
                 "username": "", "from": "", "to": "", "password_configured": false},
        "browser_note": "Browser-Benachrichtigungen werden im Browser aktiviert und funktionieren nur bei geöffneter Seite (kein Hintergrund-Push).",
        "untested_note": "Telegram und E-Mail sind optional und im Projekt nicht gegen echte Dienste getestet."
      }
      ```
    - `async def update_settings(self, payload: dict) -> dict`: Teilfelder (nur übergebene Felder ändern):
      `telegram_enabled` (bool), `telegram_chat_id` (str|null, trim; leer → ""), `telegram_token` (str, leer/None = unverändert),
      `telegram_token_clear` (bool → Datei löschen), `smtp_enabled` (bool), `smtp_host`, `smtp_port` (int 1..65535),
      `smtp_security` (`starttls`|`ssl`|`none`), `smtp_username`, `smtp_from`, `smtp_to`, `smtp_password` (leer/None = unverändert),
      `smtp_password_clear` (bool → Datei löschen). Validierung (deutsch): Typen prüfen (400 „Ungültiger Wert.“/„… muss true oder false sein.“),
      Chat-ID wenn nicht leer: `^@?[A-Za-z0-9_-]{1,64}$` (400 „Chat-ID ist ungültig.“), E-Mail-Adressen wenn nicht leer:
      enthält `@`, keine Leerzeichen, max 255 (400 „E-Mail-Adresse ist ungültig.“). **Beim Aktivieren** prüfen:
      Telegram braucht Chat-ID und Token (400 „Telegram ist nicht vollständig eingerichtet (Bot-Token und Chat-ID nötig).“);
      SMTP braucht Host, gültigen Port, From und To (400 „E-Mail ist nicht vollständig eingerichtet (SMTP-Host, Absender und Empfänger nötig).“);
      ist `smtp_username` gesetzt, muss ein Passwort konfiguriert sein (400 „Für den SMTP-Benutzer fehlt das Passwort.“).
      Rückgabe = `get_settings()`-Objekt. Bei Token/Passwort im Body: Wert speichern, niemals zurückgeben.
  - `_telegram_config()` / `_smtp_config()` intern: liefern `None`, wenn nicht vollständig konfiguriert (Chat-ID+Token bzw. Host+Port+From+To
    und ggf. Passwort bei Benutzername); sonst Dict für Sender. `enabled` wird separat geprüft.

### 5.2 `kobra/api/notifications.py`
Präfix `/api/notifications`, Service `request.app.state.notifications` (503 „Der Benachrichtigungsdienst ist nicht eingerichtet.“).
- `GET ""` Query `limit=50` (1..200), `offset=0` (>=0), `unread_only=0|1` → Liste + `unread, total, limit, offset, demo` (Demo wie in `api/files.py`).
- `POST "/{notification_id:int}/read"` → `{notification, unread}`.
- `POST "/read-all"` → `{ok, message, unread}`.
- `DELETE "/{notification_id:int}"` → `{ok, message, unread}`.
- `DELETE ""` → `{ok, message, unread}` (alle löschen).
- `GET "/settings"` → `get_settings()`.
- `PUT "/settings"` Body dict → `update_settings(body)`.
- `POST "/test"` Body `{channel}` → `send_test(channel)`.
- `NotificationError` → HTTPException(status, message).

### 5.3 Tests Agent 11
`test_notifications.py`: Übergänge (Start/Finish/Fail/Pause/Offline/Online/Fehler/ACE-Fehler/Cloud), Baseline ohne Alarmflut, Dedupe
(Token abgelaufen, waiting_plate, Filament knapp, Wartung fällig via Fake-Maintenance), Filament niedrig, lesen/löschen/ungelesen,
Settings-Validierung, Secrets nie in Antwort/Log/Datei außer Secret-Datei, Testnachricht mit Fake-Sendern (Erfolg/Fehler/nicht konfiguriert),
Standard-Sender werden ohne Konfiguration nicht aufgerufen (kein Netz in Tests).
`test_api_notifications.py`: TestClient mit eigener App (DB + Service + Fake-Controller/Bus); Endpunkte, deutsche Fehler.

## 6. Wartung und Materialprofile (Agent 12)

### 6.1 `kobra/maintenance.py`
- `class MaintenanceError(Exception)` `.message`, `.status_code` (Default 400).
- `class MaintenanceService`:
  - `__init__(self, db, settings=None)`.
  - `async def overview(self) -> dict`: `{tasks: [...], summary: {total, due_count, configured_count, unconfigured_count},
    counters_note: "Druckstunden und Drucke werden aus der Druckhistorie dieser App gezählt (abgeschlossene, fehlgeschlagene und abgebrochene Drucke mit bekannter Dauer)."}`.
  - Aufgaben-Ansicht:
    `{id, name, interval_hours (float|null), interval_days (int|null), notes, last_done_at, created_at, updated_at,
      prints_since: int, hours_since: float (round 2), due: bool, due_reasons: [str], status: "unconfigured"|"ok"|"due",
      next_due_at: iso|null, hours_remaining: float|null, days_remaining: float|null, last_log: {...}|null}`.
    - Zählung: aus `print_history` mit `status IN ('finished','failed','cancelled')`; Zeitraum `ended_at > last_done_at`,
      wenn `last_done_at` gesetzt, sonst alle Einträge („seit Beginn der Aufzeichnung“). `prints_since` = Anzahl Zeilen;
      `hours_since` = Summe `duration_s` (nur bekannte) / 3600, round 2. Fehlt `duration_s` bei allen → 0.0 Stunden? Nein:
      `hours_since` ist 0.0 nur, wenn keine bekannte Dauer gezählt wurde? Regel: `hours_since = round(sum(duration_s)/3600, 2)`;
      `hours_known` nicht nötig, 0.0 bei keinen bekannten Dauern ist korrekt (keine Druckstunden bekannt/gezählt).
    - Intervalle: `due_reasons` = [] wenn keine Intervalle gesetzt; Stunden erreicht wenn `interval_hours is not None and hours_since >= interval_hours`
      → „Druckstunden-Intervall erreicht“; Zeit erreicht wenn `interval_days is not None` und `now >= next_due_at`
      → „Zeitintervall erreicht“. `due` = len(due_reasons) > 0; `status` = `"unconfigured"` ohne Intervalle, sonst `"due"`/`"ok"`.
    - `next_due_at`: Anker = `last_done_at` oder `created_at` (ISO parsebar); plus `interval_days` Tage; ohne `interval_days` → NULL.
      `hours_remaining = max(0.0, interval_hours - hours_since)` (round 2) oder NULL; `days_remaining = max(0.0, (next_due - now)/86400)` (round 1) oder NULL.
    - `last_log`: neueste `maintenance_logs`-Zeile (id DESC) oder NULL; Log-Dict `{id, task_id, done_at, prints_since, hours_since, note, created_at}`.
  - `async def get_task(self, task_id) -> dict`: Aufgaben-Ansicht + `logs: [Log-Dicts]` (neueste zuerst, max. 50). 404 „Wartungsaufgabe nicht gefunden.“.
  - `async def due_tasks(self) -> list[dict]`: je fälliger Aufgabe `{id, name, last_done_at, interval_hours, interval_days, due_reasons}`.
  - `async def create_task(self, payload: dict) -> dict`: `name` Pflicht, trim, 1..120 Zeichen (400 „Name fehlt.“ / „Name ist zu lang (maximal 120 Zeichen).“),
    eindeutig (409 „Eine Wartung mit diesem Namen existiert bereits.“; case-insensitiv prüfen). `interval_hours` optional > 0
    (400 „Stunden-Intervall muss größer als 0 sein.“), `interval_days` optional ganze Zahl > 0 (400 „Tage-Intervall muss eine ganze Zahl größer als 0 sein.“),
    `notes` optional (max 2000, 400 „Notiz ist zu lang (maximal 2000 Zeichen).“). 201-Ansicht.
  - `async def update_task(self, task_id, payload: dict) -> dict`: Teilfelder `name`, `interval_hours`, `interval_days`, `notes`
    (null löscht Intervall/Notiz); gleiche Validierung; 404; Konfliktname 409. Rückgabe Aufgaben-Ansicht.
  - `async def mark_done(self, task_id, payload: dict|None=None) -> dict`: optional `note` (max 2000), optional `done_at`
    (ISO-Datum/Zeit; `Z` erlaubt; naiv → UTC; Datum ohne Zeit → 12:00 UTC; nicht parsebar → 400 „Datum ist ungültig.“;
    mehr als 5 Minuten in der Zukunft → 400 „Datum darf nicht in der Zukunft liegen.“; Default now). Vor dem Update
    `prints_since`/`hours_since` (Stand vor Abschluss, bezogen auf altes `last_done_at`) berechnen, Log-Zeile einfügen,
    `last_done_at = done_at`, `updated_at = now`. Rückgabe `{task: <Aufgaben-Ansicht>, log: <Log-Dict>}`.
  - `async def delete_task(self, task_id) -> dict`: 404; löscht Aufgabe (Logs per CASCADE); `{ok: True, message: "Wartungsaufgabe gelöscht."}`.
- `kobra/api/maintenance.py`: Präfix `/api/maintenance`, Service `request.app.state.maintenance`:
  `GET ""` → overview; `POST "/tasks"` 201 → Ansicht; `GET "/tasks/{id:int}"` → Detail mit logs; `PUT "/tasks/{id:int}"` → Ansicht;
  `POST "/tasks/{id:int}/done"` Body optional `{}` → `{task, log}`; `DELETE "/tasks/{id:int}"` → Löschantwort.
  Body-Modelle mit `dict` oder Pydantic; fehlende Pflichtfelder deutsche Meldung.

### 6.2 `kobra/profiles.py`
- `class ProfileError(Exception)` `.message`, `.status_code`.
- `BUILTIN_PROFILES`: Liste von Dicts mit `material, nozzle_temp_c, bed_temp_c, drying_temp_c, drying_hours,
  max_nozzle_temp_c, max_bed_temp_c, notes` (deutsche Hinweise):
  | Material | Düse | Bett | Trocknung | Max Düse | Max Bett | Hinweis |
  |---|---|---|---|---|---|---|
  | PLA | 210 | 60 | 45 °C / 6 h | 230 | 70 | Standardmaterial für viele Modelle. Gute Betthaftung; Bauteilkühlung früh einschalten. |
  | PLA+ | 215 | 60 | 45 °C / 6 h | 235 | 70 | Zähflüssiger als PLA, oft etwas temperaturfester. Herstellerangaben prüfen. |
  | PETG | 240 | 80 | 65 °C / 6 h | 260 | 90 | Neigt zu Fäden. Bauteilkühlung gering halten, Betthaftung beachten. |
  | ABS | 250 | 100 | 70 °C / 4 h | 270 | 110 | Verzieht bei Zugluft. Ruhigen, warmen Bauraum nutzen; Dämpfe absaugen. |
  | ASA | 255 | 100 | 70 °C / 4 h | 270 | 110 | Witterungsbeständig. Zugluft und schnelles Abkühlen vermeiden. |
  | TPU | 230 | 50 | 50 °C / 8 h | 250 | 60 | Flexibel. Langsam drucken, Retract klein halten, Bauteilkühlung gering. |
  | PA | 260 | 80 | 70 °C / 12 h | 280 | 100 | Stark hygroskopisch. Trocken verarbeiten; Betthaftung oft mit Kleber verbessern. |
  | PC | 280 | 100 | 70 °C / 6 h | 300 | 110 | Hohe Temperaturen und Verzug. Herstellerangaben prüfen; warmer Bauraum empfohlen. |
  | PAHT-CF | 270 | 90 | 70 °C / 12 h | 290 | 100 | Abrasiv – gehärtete Düse empfohlen. Trocken verarbeiten. |
  | PETG-CF | 250 | 80 | 65 °C / 6 h | 265 | 90 | Abrasiv – gehärtete Düse empfohlen. Neigt zu Fäden. |
  | PLA-CF | 220 | 60 | 45 °C / 6 h | 240 | 70 | Abrasiv – gehärtete Düse empfohlen. Etwas spröder als PLA. |
  | HIPS | 240 | 90 | 65 °C / 4 h | 260 | 100 | Oft als Stützmaterial genutzt; löst sich in Limonen. Gute Betthaftung beachten. |
- `class ProfileService(db)`:
  - `async def ensure_seeded(self) -> None`: fügt fehlende `BUILTIN_PROFILES` mit `is_builtin=1` ein (`INSERT OR IGNORE` nach material;
    created_at/updated_at now). Wird von `list`, `get`, `create`, `reset` zuerst aufgerufen.
  - `async def list_profiles(self) -> dict`: `{profiles: [...], disclaimer: "Allgemeine Richtwerte zur Orientierung – keine Herstellergarantie. Herstellerangaben der Spule prüfen; ACE Pro Gen 1 trocknet höchstens mit 55 °C."}`;
    Profile alphabetisch nach material (case-insensitiv).
  - Ansicht: `{id, material, nozzle_temp_c, bed_temp_c, drying_temp_c, drying_hours, max_nozzle_temp_c, max_bed_temp_c, notes, is_builtin: bool, created_at, updated_at}`.
  - `async def get_profile(id)` (404 „Materialprofil nicht gefunden.“), `create_profile(payload)` (201; `is_builtin=0`),
    `update_profile(id, payload)` (Teilfelder; auch bei Builtin erlaubt; `is_builtin` bleibt unverändert), `delete_profile(id)`
    (nur `is_builtin=0`, sonst 409 „Standardprofil kann nicht gelöscht werden.“; Antwort `{ok: True, message: "Materialprofil gelöscht."}`),
    `reset_profile(id)` (nur Builtin, sonst 409 „Nur Standardprofile können zurückgesetzt werden.“; setzt Werte aus `BUILTIN_PROFILES` + updated_at).
  - Validierung: `material` Pflicht, trim, 1..60 Zeichen, über `filament_calc.normalize_material` normalisieren, case-insensitiv eindeutig
    (409 „Materialprofil existiert bereits.“); Temperaturen optional: int-Zahl 0..500 (400 „Temperatur muss eine Zahl zwischen 0 und 500 sein.“);
    `drying_hours` optional > 0 <= 200 (400 „Trocknungsdauer muss größer als 0 sein.“); Notizen max 2000 (400 „Notiz ist zu lang (maximal 2000 Zeichen).“).
    Unbekannte Felder ignorieren. `null` löscht optionale Werte (außer material).
- `kobra/api/profiles.py`: Präfix `/api/profiles`, Service `request.app.state.profiles`:
  `GET ""` → list; `POST ""` 201 → Profil; `GET "/{id:int}"` → Profil; `PUT "/{id:int}"` → Profil; `DELETE "/{id:int}"` → Löschantwort;
  `POST "/{id:int}/reset"` → Profil.

### 6.3 Tests Agent 12
`test_maintenance.py`: Default-Aufgaben aus Migration, Zählung prints/hours seit letzter Wartung (aus print_history), Fälligkeit nach Stunden/Tagen,
Intervall leer → unconfigured, erledigt buchen (Log, Zähler zurück), Backdating, Notiz, CRUD/Validierung/Konflikte, due_tasks.
`test_profiles.py`: Seeding idempotent, Liste/Disclaimer, Builtin nicht löschen, Reset, CRUD/Validierung/Duplikat, API-Endpunkte mit TestClient (eigene App).

## 7. Vorlagen und Dateierweiterung (Agent 14)

### 7.1 `kobra/file_service.py` (nur erweitern, Bestand nicht brechen)
- `_row_to_dict`: zusätzlich `favorite: bool(row.get("favorite"))`, `notes: row.get("notes")`,
  `qr_url: f"/api/files/{int(row['id'])}/qr.svg"`.
- `async def update_file(self, file_id, payload: dict) -> dict`:
  - Datei laden (404 „Datei nicht gefunden.“). Teilfelder:
    - `filename`: mit `_clean_filename` säubern; leer → 400 „Dateiname fehlt.“; Endung nicht `.gcode` (case-insensitiv) → 415 „Nur .gcode-Dateien werden unterstützt.“;
      länger als 200 → 400 „Dateiname ist zu lang (maximal 200 Zeichen).“; speichert neuen Anzeigenamen (gespeicherte Datei `stored_name` bleibt unverändert),
      aktualisiert zusätzlich `queue_items.filename` für `file_id = ? AND status = 'queued'`.
    - `favorite`: muss bool sein → 400 „favorite muss true oder false sein.“.
    - `notes`: str|null; trim; leer → NULL; > 2000 → 400 „Notizen sind zu lang (maximal 2000 Zeichen).“.
  - `updated_at` aktualisieren; Rückgabe `get_file(file_id)`.
- `async def qr_content(self, file_id, base_url: str) -> str`: Datei prüfen (404) und
  `f"{base_url.rstrip('/')}/#/files?file={int(file_id)}"` zurückgeben.

### 7.2 `kobra/api/files.py` (nur erweitern)
- `PUT "/{file_id:int}"` Body dict → `library.update_file(file_id, body)`; `FileError` wie vorhanden behandeln.
- `GET "/{file_id:int}/qr.svg"` und `"/qr.png"`: wie Filament-QR (segno, SVG scale=4 border=2, PNG scale=6 border=2,
  `Cache-Control: no-store`; 404 über `library.qr_content`; 503 „QR-Code-Erzeugung ist nicht verfügbar.“). Route-Reihenfolge beachten
  (`/cloud` bleibt vor `/{file_id:int}`, QR-Routen mit int-Pfad sind eindeutig).

### 7.3 `kobra/templates.py`
- `class TemplateService`:
  - `__init__(self, db, files=None)` (`files` = `FileLibrary` oder None).
  - `async def overview(self) -> dict`:
    - `favorites`: alle Dateien mit `favorite=1` als Datei-Dicts (über `files.list_files()`, sonst eigene minimale Dicts mit denselben Feldern),
      sortiert `updated_at DESC, id DESC`.
    - `noted`: Dateien mit nicht-leerem `notes`, höchstens 20, neueste zuerst (gleiche Dicts).
    - `recent`: letzte 10 verschiedene Dateinamen aus `print_history` (Dateiname nicht NULL/leer), sortiert nach
      `last_printed_at DESC`; je Eintrag `{filename, print_count, last_printed_at, last_status, last_source, last_history_id, file_id, in_library}`.
    - `frequent`: Top 10 nach `print_count DESC, last_printed_at DESC` (gleiche Felder).
    - Berechnung aus `print_history` in Python über alle Zeilen: Gruppierung nach `filename.strip()` (case-insensitiv, Anzeige = letzte Schreibweise),
      `print_count` = Anzahl Zeilen, `last_printed_at` = größtes `COALESCE(ended_at, started_at)`, `last_status`/`last_source`/`last_history_id`
      der neuesten Zeile. `file_id` = höchste `files.id` mit gleichem Dateinamen (casefold) oder NULL; `in_library` = `file_id is not None`.
    - `notes`: `["Meistgedruckt und Zuletzt zählen alle Einträge der Druckhistorie (auch Demo-Drucke)."]`.
- `kobra/api/templates.py`: Präfix `/api/templates`, Service `request.app.state.templates`; `GET ""` → overview + `demo` (aktueller Demo-Modus wie in `api/files.py`).

### 7.4 Tests Agent 14
`test_files_ext.py`: Update filename (Queue-Item wird mitgeändert), favorite, notes, Validierung, QR SVG/PNG, bestehende Dateifunktionen weiter ok.
`test_templates.py`: Favoriten/Notizen, recent/frequent Gruppierung/Zählung/file_id-Zuordnung, leere DB → leere Listen, API mit TestClient.

## 8. Betrieb: Backup, Export, Diagnose, Skripte, README (Agent 13)

### 8.1 `kobra/backup.py`
- `class BackupError(Exception)` `.message`, `.status_code` (Default 400).
- `class BackupService`:
  - `__init__(self, db, settings, version="0.1.0")`. `settings.backups_dir` = `<data_dir>/backups` (anlegen).
  - Einstellungen in `settings`-Tabelle: `backup_auto_enabled` (Default `"1"`), `backup_interval_hours` (Default `"24"`, int 1..8760),
    `backup_keep` (Default `"14"`, int 1..100). `get_settings()`/`update_settings(payload)` mit Validierung
    (400 „Backup-Intervall muss zwischen 1 und 8760 Stunden liegen.“, „Anzahl aufzubewahrender Backups muss zwischen 1 und 100 liegen.“, bool-Prüfung).
  - `async def start(self)` / `async def stop(self)`: Loop alle 30 s (`self.interval = 30`, Test änderbar), ruft `await self.maybe_auto_backup()`,
    Fehler `logger.debug`. `self._lock = asyncio.Lock()` schützt Erstellen/Wiederherstellen.
  - `async def create_backup(self, kind="manual") -> dict`: `kind` in `auto|manual|pre_restore`.
    - Konsistenter SQLite-Snapshot per `sqlite3`-Backup-API in `asyncio.to_thread` (Quelle `db.path`, Ziel temporär).
    - ZIP mit `manifest.json` (`{"format_version": 1, "created_at": iso, "app_version": version, "db_schema_version": int, "uploads_count": int}`),
      `kobra.db` und allen Dateien aus `settings.uploads_dir` (nur Dateien, arcname `uploads/<name>`). Keine `data/secrets`, keine Backups,
      keine Token/Passwörter. Erst in Temp-Datei schreiben, dann `os.replace`.
    - Name: `kobra-backup-<YYYYMMDD-HHMMSS>-<kind>.zip` (UTC); bei Existenz `-2`, `-3`, … anhängen.

      Rückgabe `{name, kind, created_at (iso), size_bytes}`. Retention: nach Auto-Backup älteste `auto`-Backups löschen, bis höchstens `keep` übrig
      (manuelle/pre_restore bleiben).
  - `async def list_backups(self) -> list[dict]`: nur Dateien mit sicherem Namen (`^kobra-backup-\d{8}-\d{6}-(auto|manual|pre_restore)(-\d+)?\.zip$`),
    neueste zuerst; `{name, kind, created_at (aus manifest.json, Fallback mtime), size_bytes}`.
  - `async def overview(self) -> dict`: `{backups, settings: {auto_enabled, interval_hours, keep}, last_backup_at, next_auto_at,
    note: "Backups enthalten Datenbank und Uploads, aber keine Tokens oder Passwörter (data/secrets)."}`.
    `last_backup_at` = created_at des neuesten auto/manual-Backups; `next_auto_at` = last + interval (bzw. None, wenn Auto aus oder kein letztes Backup; wenn kein Backup existiert und Auto an: now + interval? → null bis erstes Auto-Backup, UI zeigt „wird beim nächsten Prüflauf erstellt“).
  - `async def maybe_auto_backup(self) -> dict|None`: wenn Auto aus → None; letztes auto/manual-Backup älter als Intervall oder keines vorhanden
    → `create_backup("auto")`; sonst None.
  - `resolve_backup_path(name) -> Path`: Name gegen Regex prüfen (keine Pfadtrenner, kein `..`), Datei muss in `backups_dir` liegen; sonst
    404 „Backup nicht gefunden.“ (oder 400 „Ungültiger Backup-Name.“ bei formal falschem Namen; beides deutsch).
  - `async def delete_backup(name) -> dict`: löschen (404 wenn nicht da); `{ok: True, message: "Backup gelöscht."}`.
  - `async def restore_backup(name, before_restore=None, after_restore=None) -> dict`:
    - Backup prüfen: ZIP öffnen; nur Einträge `manifest.json`, `kobra.db`, `uploads/<dateiname ohne / oder \ oder ..>` erlaubt, sonst
      400 „Backup-Datei ist ungültig.“; `manifest.json` mit `format_version == 1`; `kobra.db` vorhanden und `PRAGMA integrity_check` == ok;
      `db_schema_version` aus Manifest darf nicht größer als aktuelle App-Schema-Version sein (400 „Backup stammt von einer neueren Version.“).
      Entpacken in temporäres Verzeichnis unter `settings.data_dir` (z. B. `.restore_tmp`), danach aufräumen.
    - Sicherheitsbackup der aktuellen Daten vorher: `await self.create_backup("pre_restore")` (Name in Antwort).
    - Ablauf unter `self._lock`: Hooks aufrufen, wenn übergeben: `await before_restore()` (Lead stoppt Dienste und schließt DB);
      sonst `await self.db.close()`. Dann DB-Datei + `-wal`/`-shm` entfernen, entpackte `kobra.db` nach `db.path` verschieben/kopieren;
      Uploads-Verzeichnis leeren (nur Dateien) und entpackte Uploads hineinkopieren. Dann `after_restore()` (Lead verbindet DB und startet Dienste)
      bzw. `await self.db.connect()`. Hooks auch bei Fehler im `after`-Schritt versuchen; Fehler als BackupError 500 „Wiederherstellung fehlgeschlagen.“
      (Details loggen, keine Secrets).
    - Rückgabe `{ok: True, message: "Backup wiederhergestellt.", restored_from: name, safety_backup: <pre_restore-Name>}`.
- `kobra/backup_cli.py`: `python -m kobra.backup_cli create|list|restore <name>`; nutzt `load_settings()`, `Database(settings.db_path)`,
  `BackupService`; funktioniert ohne laufenden Server. `restore` nur, wenn der Dienst nicht läuft (CLI prüft PID-Datei nicht selbst; `scripts/restore.sh` prüft das);
  CLI nutzt Hooks `db.close()`/`db.connect()` + `db.close()` am Ende. Ausgabe deutsch, Exit-Code 0/1. Keine Secrets ausgeben.
- `kobra/api/backup.py`: Präfix `/api/backup`, Service `request.app.state.backup`:
  - `GET ""` → overview.
  - `POST ""` → 201 `{backup, overview}` (manuelles Backup).
  - `PUT "/settings"` Body dict → overview nach `update_settings`.
  - `GET "/{name}/download"` → `FileResponse`/`Response` mit `application/zip`, `Content-Disposition: attachment; filename="<name>"`.
  - `DELETE "/{name}"` → `{ok, message, overview}`.
  - `POST "/{name}/restore"` Body `{confirm: bool}`: `confirm is not True` → 400 „Bitte Wiederherstellung bestätigen.“; ruft
    `restore_backup(name, before_restore=..., after_restore=...)` mit `request.app.state.restore_hooks` (Dict mit `before`/`after` asynchron, vom Lead gesetzt;
    fehlt es, ohne Hooks). `BackupError` → HTTPException; andere Fehler → 500 „Wiederherstellung fehlgeschlagen.“.
- Hooks-Vertrag für Lead (`app.state.restore_hooks = {"before": async fn, "after": async fn}`): `before` stoppt Backup? nein, nur Notifications/History/Queue/Filament/Controller und `db.close()`;
  `after` macht `db.connect()` und startet Controller/Filament/Queue/History/Notifications neu. `BackupService._lock` verhindert parallele Backups.

### 8.2 `kobra/exports.py` und `kobra/api/export.py`
- `build_json_export(db, version="0.1.0") -> dict`: `{export_version: 1, exported_at, app_version, data: {...}}` mit allen Zeilen aus
  `spools`, `spool_usage`, `spool_dryings`, `ace_assignments`, `nozzle_state`, `nozzle_resets`, `job_tracking`, `files` (ohne Dateibytes/Pfade;
  `analysis_json`/`usage` als geparste Werte, `favorite` bool), `cloud_files_cache` (`data` geparst), `queue_items` (JSON-Spalten geparst),
  `print_history` (`usage`/`attributed` geparst), `maintenance_tasks`, `maintenance_logs`, `material_profiles`, `notifications` (ohne `dedupe_key`),
  `settings` (Tabelle settings; enthält keine Secrets, Secrets liegen in `data/secrets`). Keine Token/Passwörter.
- `build_spools_csv(db) -> str`: Semikolon-getrennt, UTF-8-BOM (`\ufeff`), Kopfzeile
  `Code;Hersteller;Material;Farbe;Farbcode;Netto_g;Rest_g;Restquelle;Preis_pro_kg_EUR;Kaufpreis_EUR;Lagerort;Fach;Status;Angelegt`.
  Zahlen mit deutschem Dezimalkomma (2 Dezimalen) oder leer bei NULL. Spalten, die mit `=`, `+`, `-`, `@` beginnen, mit `'` entschärfen.
- `build_history_csv(db) -> str`: Semikolon, UTF-8-BOM, Kopfzeile
  `ID;Dateiname;Status;Quelle;Start;Ende;Dauer_Min;Material;Farbe;Gramm;Kosten_EUR;Spulen;Notiz;Fehlercode;Fehlermeldung`.
  Je Historie-Eintrag eine Zeile (neueste zuerst): Materialien/Farben/Spulen aus `usage_json` mit ` | ` verbinden, `Gramm` = Summe oder leer,
  `Kosten_EUR` = Summe bekannter Kosten oder leer. Zeilenumbrüche in Texten durch Leerzeichen ersetzen, CSV-Formel-Schutz wie oben.
- `kobra/api/export.py`: Präfix `/api/export`: `GET /json`, `GET /spools.csv`, `GET /history.csv`.
  Header `Content-Disposition: attachment; filename="kobra-export-YYYYmmdd-HHMMSS.json"` bzw. `spulen-...csv`/`druckhistorie-...csv`;
  JSON `application/json; charset=utf-8`, CSV `text/csv; charset=utf-8`, `Cache-Control: no-store`.
- Tests: `test_exports.py` (JSON enthält Tabellen, keine Secrets/Token; CSV Kopf/Zeilen/Formatschutz/leere DB; API-Downloads).

### 8.3 `kobra/logbuffer.py` und `kobra/api/diagnostics.py`
- `logbuffer.py`: `RingBufferHandler(logging.Handler)` mit `collections.deque(maxlen=capacity=400)`; `install_log_buffer(level=logging.INFO, capacity=400)`
  idempotent (Root-Logger bekommt genau einen Handler; bei erneutem Aufruf nur Level anpassen), `get_log_buffer()`, `get_entries(limit=100, level="warning") -> list[dict]`,
  `sanitize_log_text(text) -> str`. Eintrag `{time (ISO UTC), level (name), logger, message}` (neueste zuerst, max. 2000 Zeichen je Meldung).
  Sanitizing maskiert JWT-artige Strings (`eyJ...` mit drei Teilen), `Bearer <wert>`, Telegram-Bot-Tokens (`\d{6,}:[A-Za-z0-9_-]{20,}`),
  sowie Werte nach `token=`, `password=`, `passwort=`, `secret=`, `authorization:` mit `***`. Keine Secrets in Buffer/Einträgen.
  Level-Filter: `"warning"` = WARNING+; `"error"` = ERROR+; `"info"` = INFO+; `"all"` = alle. Unbekannt → ValueError.
- `api/diagnostics.py` (ersetzt bisherigen Router; alte Felder bleiben erhalten, `response_model` entfernen):
  `GET /api/diagnostics` → Basis aus `controller.diagnostics().model_dump(mode="json")` plus:
  - `cpu`: `{load_1m, load_5m, load_15m, cores}` (aus `/proc/loadavg` + `os.cpu_count()`; nicht verfügbar → None-Werte, `cores` darf int|None sein).
  - `memory`: `{total_bytes, available_bytes}` (aus `/proc/meminfo`; nicht verfügbar → None-Werte).
  - `disk`: `{total_bytes, used_bytes, free_bytes}` via `shutil.disk_usage(settings.data_dir)`; Fehler → None-Werte.
  - `uploads`: `{file_count, size_bytes}` über Dateien im `settings.uploads_dir` (nur Dateien, rekursiv oder oberste Ebene; Symbole ignorieren).
  - `camera`: `{state: "active"|"idle"|"demo"|"unavailable"|"error", available, streaming, push_state, session_active, transport, started_at, error}`
    aus `await camera.status()` (Fehler abfangen → state "error", error deutsche Meldung); `session_active = bool(session.get("active"))`;
    `state`: Fehler → "error"; `demo_mode` → "demo"; session aktiv → "active"; `available is False` → "unavailable"; sonst "idle".
  - `printer`: `{source, status, online}` aus aktuellem `controller.get_state()`.
  - `last_data_update`: `state.connection.last_update`.
  - `last_errors`: bis zu 5 Einträge aus `get_entries(limit=5, level="warning")`.
  `GET /api/diagnostics/logs?level=warning&limit=100` (Query: level in warning/error/info/all, limit 1..300) →
  `{entries, count, buffer_size, level, note: "Nur Meldungen seit Serverstart. Tokens und Passwörter werden nicht angezeigt."}`; ungültige Stufe → 400 „Ungültige Log-Stufe.“.
  Bestehende Tests (`test_api.py::test_diagnostics`) müssen grün bleiben: alle alten Felder (`version, python, platform, openssl, uptime_s, data_dir, db_size_bytes, demo_mode, connection, token`) bleiben;
  keine Secrets in Antwort. Lead ruft `install_log_buffer()` in `main.py` auf.
- Tests: `test_diagnostics.py` (alte+neue Felder, Logs-Endpunkt, Level-Filter, JWT/Telegram-Token werden maskiert, keine Secrets).

### 8.4 Skripte, `deploy/`, `.env.example`, `.gitignore`, `README.md`
- POSIX-sh (`#!/bin/sh`, `set -eu`, Alpine/ash-kompatibel, keine Bashismen, keine Root-Rechte, Pfade relativ zum Skriptordner, `KOBRA_DATA_DIR`/`.env` beachten):
  - `scripts/install.sh`: Python >= 3.12 prüfen (`$PYTHON` oder `python3`), `.venv` anlegen (falls fehlt), `pip install -r app/backend/requirements.txt`,
    `.env` aus `.env.example` kopieren, falls fehlt (nie überschreiben); Hinweise ausgeben.
  - `scripts/run.sh`: Vordergrundstart für HomeDroid/systemd: `cd app/backend`, `exec <root>/.venv/bin/python -m kobra`; fehlende venv → klare Meldung, Exit 1.
  - `scripts/start.sh`: Hintergrundstart mit `nohup sh scripts/run.sh >> <data>/logs/kobra.log 2>&1 &`, PID-Datei `<data>/kobra.pid`,
    Doppelstart verhindern, Erfolg prüfen (Prozess lebt), PID/Log/URL ausgeben. Datenverzeichnis aus `KOBRA_DATA_DIR` (Umgebung oder `.env`) sonst `<root>/data`.
  - `scripts/stop.sh`: PID lesen, TERM senden, bis 10 s warten, PID-Datei entfernen; klare Meldungen; Exit 1 bei Fehler.
  - `scripts/backup.sh`: `cd app/backend && <python> -m kobra.backup_cli create` (venv-Python, sonst python3).
  - `scripts/restore.sh <name|pfad>`: verweigert bei laufendem Dienst (PID lebt) mit Hinweis auf `scripts/stop.sh`; ruft `python -m kobra.backup_cli restore <arg>`.
  - `scripts/update.sh`: zuerst `scripts/backup.sh` (Abbruch bei Fehler); wenn `.git` vorhanden `git -C <root> pull --ff-only`, sonst Hinweis;
    Abhängigkeiten aktualisieren (`pip install -r ...`); wenn Dienst läuft (`PID` lebt) neu starten (`stop.sh` + `start.sh`), sonst Hinweis. Niemals `data/`, `uploads/`, `backups/` löschen.
  - Ausführbar machen (`chmod +x scripts/*.sh`).
- `deploy/systemd/kobra-control-center.service.example` und `deploy/docker/Dockerfile.example` (mit Kommentar: optional, nicht Pflicht, nicht auf dem Pixel getestet;
  keine echten Secrets; Volume für `/data`; Nutzer ohne Root).
- `.env.example`: bestehende Kommentare behalten, Backupverzeichnis erwähnen (`<data>/backups`), keine Secrets; Werte korrekt zu `config.py`.
- `.gitignore`: sicherstellen, dass `.env`, `data/`, `backups/`, `uploads/`, `logs/`, `*.db*`, `.venv/`, `node_modules/`, `reference/` ausgeschlossen sind; ggf. `*.zip` in backups nicht nötig (backups/ ist ausgeschlossen).
- `README.md` auf Deutsch: Projektbeschreibung, Funktionsumfang mit ehrlicher Statusliste (wasgetestet / was nicht gegen echte Cloud/Pixel getestet),
  Voraussetzungen (Python >= 3.12, Node nur für Entwicklung), Installation auf normalem Linux-Server und auf Pixel 7a/HomeDroid
  (Deployment: Runtime python, Build-Befehl `.venv/bin/python -m pip install -r app/backend/requirements.txt` bzw. `sh scripts/install.sh`,
  Start-Befehl `sh scripts/run.sh`, Port >= 1024, `KOBRA_DATA_DIR` für dauerhafte Daten; kein Root, kein Docker, kein systemd nötig; Akku-Optimierung erlauben),
  Konfiguration, Start/Stopp/Update, Backup/Restore (Web & Skripte; Secrets nicht im Backup), Ersteinrichtung/Token, HTTPS-Hinweise für Kamera/PWA/Browser-Benachrichtigungen,
  Sicherheit, Welle-5-Funktionen (Historie, Statistik, Meldungen, Wartung, Profile, Vorlagen, PWA, Diagnose), bewusst nicht gebaute Funktionen,
  Lizenz (GPL-3.0-or-later) und Hinweis auf `NOTICE.md`. Keine erfundenen Befehle oder Funktionen; keine persönlichen Daten/IPs.

## 9. Frontend (Welle 5)

Allgemein: klassisches JS wie Bestand (`(function(){ "use strict"; var KOBRA = window.KOBRA; var view = { id, mount(el, ctx), unmount() }; KOBRA.registerView(view); })();`),
`ctx.api.get/post/put/del`, `ctx.onEvent/offEvent`, `ctx.onState/offState`, `ctx.state`, `ctx.fmt`, `ctx.navigate`, `ctx.toast`.
Alle Texte mit `esc()` maskieren; Farben nur nach Hex-Prüfung (`^#[0-9a-fA-F]{6}$`) als `style`; keine Tokens/Passwörter; Demo-Kennzeichnung überall,
wo Werte simuliert sind (`state.source === "demo"` / `demo`-Flags / Eintrag `source === "demo"`). Keine Bedienelemente ohne Funktion.
Buttons während Anfragen deaktivieren; Fehler als Toast mit deutscher Meldung aus `detail`. Mobiltauglich (< 900 px einspaltig).
Eigene CSS-Datei per `ensureCss()` in `document.head` einhängen (Muster aus `filament.js`/`files.js`). Keine externen Schriften/CDNs.
Alle Ansichten bleiben nach F5 nutzbar und räumen Listener in `unmount()` auf. Dialoge per `_modal(...)`-Muster (nicht `_modal` als Eigenschaft nennen!).

### 9.1 F-H: `views/history.js`, `views/stats.js`, `assets/history.css`
- **history.js** (`id: "history"`, Titel „Druckhistorie“):
  - Kopf, Demo-Hinweis bei `demo`/Demo-Einträgen, Toolbar: Suche (Dateiname), Statusfilter (alle/fertig/fehlgeschlagen/abgebrochen/mitprotokolliert),
    Aktualisieren, Export-Links `CSV` (`/api/export/history.csv`) und `JSON` (`/api/export/json`) als `<a class="btn small" download>`.
  - Liste (`GET /api/history?limit=25&offset=...&status=&q=`): Karten/Zeilen mit Dateiname, Status-Pille (deutsch), Demo-Pille bei `source === "demo"`,
    Datum/Start/Ende (24 h), Dauer (`fmt.durationMin`), Material/Gramm/Kosten aus `usage` (Summe; „nicht gebucht“ wenn `usage` leer), Spulen-Codes,
    Fehlermeldung, Notiz, Vorschaubild (`preview_url`, `onerror` ausblenden), Aktionen: Details, Notiz, Erneut drucken (deaktiviert mit Titel
    „Keine passende Datei in der Bibliothek.“, wenn `!repeatable`; sonst `POST /api/history/{id}/repeat`, Toast Erfolg, Button „Zur Warteschlange“),
    „Mehr laden“ solange `items.length < total` (offset erhöhen, anhängen). Leerer Zustand ehrlich.
  - Details-Dialog (`GET /api/history/{id}`): alle Felder (Dateiname, Status, Quelle, Start, Ende, Dauer, Fortschritt, Filament mm, Fehlercode/-meldung,
    Notiz, Vorschau, Tabelle `usage` mit Slot/Spule/Material/Farbe/Gramm/Kosten oder „unbekannt“, Liste `attributed` mit gebucht/nicht gebucht + Grund).
    Aktionen im Dialog: Notiz bearbeiten (Modal mit Textarea, `PUT /api/history/{id}` `{note}`), Erneut drucken (wenn repeatable).
  - Notiz-Dialog: Textarea, speichern, Serverfehler inline; leere Notiz erlaubt (löscht Notiz).
  - Kein Polling außer Reload nach Aktionen; optional `ctx.onEvent` für `queue`/`notification` nicht nötig.
- **stats.js** (`id: "stats"`, Titel „Statistiken“):
  - Kopf, Zeitraum-Auswahl (Alle / 30 Tage / 7 Tage → `/api/stats?days=30|7`), Aktualisieren, Demo-Hinweis bei `demo`.
  - Kacheln: Drucke gesamt (mit Aufschlüsselung fertig/fehlgeschlagen/abgebrochen/mitprotokolliert), Erfolgsquote („—“ wenn `null`),
    Gesamtdruckzeit, Ø Dauer (fertig), Filament gesamt („keine Buchungen“ wenn `null`), Materialkosten („unbekannt“ wenn `null`),
    Gesamtkosten (mit Hinweis Stromkosten nicht enthalten), Ø Kosten je Druck (Materialkosten fertiger Drucke mit bekanntem
    Spulenpreis, „—“ wenn `null`). Kostenkarte zeigt `electricity_note` und `unknown_cost_entries`-Hinweis.
  - Tabellen: nach Material (Gramm, Kosten), nach Farbe (Farbfeld aus `color_hex`, Name, Gramm), nach Hersteller (Gramm, Kosten);
    jeweils leere Liste ehrlich. Fußnoten aus `notes`.
- CSS: Tabellen/Karten/Pills responsiv, nutzt Tokens aus `styles.css`.

### 9.2 F-C: `views/maintenance.js`, `views/notifications.js`, `assets/comfort.css`
- **maintenance.js** (`id: "maintenance"`, Titel „Wartung“):
  - Kopf, `counters_note` aus API, Summary-Kacheln (Aufgaben, fällig, mit Intervall, ohne Intervall), Button „Neue Wartung“.
  - Aufgabenliste (`GET /api/maintenance`): je Aufgabe Karte: Name, Status-Pille (Fällig/OK/Kein Intervall), letzte Wartung (`last_done_at`,
    „noch nie“ + Hinweis „Zählung seit Beginn der Aufzeichnung“), `prints_since` Drucke / `hours_since` Std. seit letzter Wartung,
    Intervalle, nächster Termin (`next_due_at` oder „kein Zeitintervall“), verbleibend (Std./Tage), `due_reasons`, Notiz, letzte Aktion.
    Aktionen: „Erledigt“ (Modal: optionale Notiz, optionales Datum/Zeit leer = jetzt; `POST .../done`; Toast), „Bearbeiten“ (Modal Name,
    Stunden-Intervall, Tage-Intervall, Notiz; leer = kein Intervall; `PUT`), „Verlauf“ (`GET /api/maintenance/tasks/{id}` → Logs-Dialog),
    „Löschen“ (Bestätigungsdialog, Hinweis Verlauf wird gelöscht; `DELETE`). Formularfehler inline, Serverfehler Toast.
  - Anlegen: Modal Name Pflicht, Intervalle optional positiv, Notiz; `POST /api/maintenance/tasks`.
- **notifications.js** (`id: "notifications"`, Titel „Meldungen“):
  - Kopf, zwei Bereiche: Meldungsliste + Einstellungen (Browser, Telegram, E-Mail).
  - Liste (`GET /api/notifications?limit=50&offset=...&unread_only=`): Filter „nur ungelesene“, „Alle als gelesen“, „Alle löschen“ (Bestätigung),
    Aktualisieren; Einträge mit Titel, Severity-Pille (info/warn/error), Zeit, Nachricht, Zustellstatus aus `delivery` (Telegram/E-Mail:
    gesendet/fehlgeschlagen/aus/nicht eingerichtet), Klick/Button „Gelesen“ (`POST .../read`), „Löschen“ (`DELETE .../{id}`).
    Ungelesene optisch markieren. Nach Aktionen `ctx.refreshUnread()` aufrufen, falls vorhanden. WS `ctx.onEvent`: bei `msg.type === "notification"`
    Liste neu laden und – wenn Browser-Benachrichtigungen auf diesem Gerät aktiv sind und `Notification.permission === "granted"` –
    `new Notification(title, { body: message, tag: "kobra-" + id })` anzeigen (Fehler still ignorieren). Keine Benachrichtigung für alte Einträge beim Öffnen.
  - Browser-Karte: Status `window.Notification` vorhanden? `Notification.permission` (default/granted/denied), Hinweis `window.isSecureContext`
    („Browser-Benachrichtigungen brauchen HTTPS oder localhost.“), Button „Aktivieren“ (`Notification.requestPermission()`, bei granted lokal
    `localStorage["kobra.browserNotify"]="1"`), Schalter „Auf diesem Gerät aktiv“ (localStorage, nur wenn granted), Button „Test anzeigen“;
    Hinweis `browser_note` aus API + ehrlicher Hinweis: funktioniert nur bei geöffneter Seite, kein Hintergrund-Push.
  - Telegram-Karte: Schalter aktiv, Chat-ID, Bot-Token (Passwortfeld; wenn `token_configured`: Platzhalter „gespeichert – leer lassen zum Behalten“),
    Checkbox/Button „Token löschen“ (`telegram_token_clear`), Speichern, „Testnachricht senden“ (`POST /api/notifications/test {channel:"telegram"}`),
    Status „nicht eingerichtet“/„eingerichtet“, Hinweis „optional, ungetestet“. Niemals Tokenwert anzeigen.
  - E-Mail-Karte: Schalter aktiv, SMTP-Host, Port (Zahl), Verschlüsselung (STARTTLS/SSL/Keine), Benutzername, Passwort (Passwortfeld,
    Platzhalter wenn gesetzt, `smtp_password_clear`), Absender, Empfänger, Speichern, Testnachricht (`channel:"email"`), Hinweis „optional, ungetestet“.
    Speichern sendet `PUT /api/notifications/settings` nur mit geänderten/gepflegten Feldern; leeres Passwortfeld = unverändert.
  - CSS in `comfort.css`.
### 9.3 F-T: `views/templates.js`, `views/profiles.js`, `views/files.js`, `assets/templates.css`, `assets/library.css`
- **templates.js** (`id: "templates"`, Titel „Vorlagen“):
  - Kopf, Demo-Hinweis, Abschnitte aus `GET /api/templates`:
    - Favoriten: Karten mit Vorschaubild, Dateiname, Notiz, Aktionen „In Warteschlange“ (`location.hash = "#/queue?add=local:" + id`),
      „Details“ (`location.hash = "#/files?file=" + id`), „Favorit entfernen“ (`PUT /api/files/{id} {favorite:false}`), „Notiz“ (Modal `PUT /api/files/{id} {notes}`).
    - Eigene Notizen: Dateien mit Notiz, gleiche Aktionen + Notiz bearbeiten.
    - Meistgedruckt: Liste `filename`, `print_count`, `last_printed_at`, `last_status`; Button „In Warteschlange“ wenn `file_id` sonst Hinweis
      „Datei nicht in der Bibliothek“; „Historie“ (`ctx.navigate("history")`).
    - Zuletzt gedruckt: gleiche Liste (`recent`).
    - Fußnote `notes` aus API. Leere Zustände ehrlich. Nach Favorit/Notiz-Aktion neu laden.
- **profiles.js** (`id: "profiles"`, Titel „Materialprofile“):
  - Kopf, Disclaimer aus API, Button „Neues Profil“; Karten/Tabelle: Material, Düse (°C), Bett (°C), Trocknung (°C/Std.), Maximalwerte,
    Notiz, Pille „Standard“ bei `is_builtin`; Aktionen „Bearbeiten“ (Modal; Felder Material, Düse, Bett, Trocknung °C + Std., Max Düse/Bett, Notiz;
    `PUT`), „Zurücksetzen“ nur Builtin (`POST .../reset`, Bestätigung), „Löschen“ nur eigene (`DELETE`, Bestätigung).
    Formularfelder leer = unbekannt/nicht gesetzt; Zahlenvalidierung clientseitig grob, Serverfehler inline anzeigen.
- **files.js** (Erweiterung; Bestand erhalten):
  - Favoriten-Stern/Umschalter je lokaler Datei (`PUT /api/files/{id} {favorite: true|false}`), Pille „Favorit“; Notizen anzeigen und
    „Notiz“-Button (Modal Textarea, `PUT {notes}`); „Umbenennen“-Button (Modal Dateiname, `PUT {filename}`, Hinweis Endung .gcode);
    „QR“-Button (Modal mit `<img src="/api/files/{id}/qr.svg">`, PNG-Link `/api/files/{id}/qr.png`, Linktext `location.origin + "/#/files?file=" + id`).
    Alle Aktionen mit Busy-Schutz, Toast, danach Liste neu laden.
  - Deep-Link `#/files?file=<id>`: beim Laden Datei finden, Details-Dialog öffnen, Hash auf `#/files` bereinigen (Muster filament.js `spool=`).
  - `analysis`/Details-Dialog unverändert lassen; neue Felder `favorite`, `notes`, `qr_url` nutzen.
- `templates.css` für templates/profiles; Ergänzungen für files.js (Stern, Aktionen, QR) in `library.css` (Agent F-T besitzt die Datei für Ergänzungen).

### 9.4 F-D: `views/diagnostics.js`, `views/dashboard.js`, `assets/diag.css`, PWA
- **diagnostics.js** (bestehende Karten behalten/erweitern):
  - Karten: Anwendung, Daten, Verbindungen, System (CPU-Last/Cores, RAM, Speicher `disk`, Uploads `uploads`), Kamera (`camera.state` etc.),
    Drucker (`printer`), Letzter Datenabruf (`last_data_update`), Letzte Fehler (`last_errors`), Log-Ansicht (Stufe wählen warning/error/info/all,
    Limit 100, Aktualisieren; Tabelle Zeit/Stufe/Logger/Meldung; `GET /api/diagnostics/logs?level=...&limit=100`; Hinweis aus `note`; leere Liste ehrlich).
  - Backup & Export-Karte: Übersicht `GET /api/backup` (Liste Name, Art, Datum, Größe, Buttons Download `/api/backup/{name}/download`,
    „Wiederherstellen“ mit Bestätigungsdialog: „Alle aktuellen Daten (Datenbank und Uploads) werden durch dieses Backup ersetzt. Ein Sicherheitsbackup
    wird vorher angelegt. Tokens und Passwörter sind nicht im Backup und müssen ggf. neu eingegeben werden.“ → `POST /api/backup/{name}/restore {confirm:true}`,
    danach Toast und `ctx.reload()`; „Löschen“ mit Bestätigung), „Backup jetzt erstellen“ (`POST /api/backup`), Einstellungen
    (Automatisch an/aus, Intervall Stunden, Anzahl behalten → `PUT /api/backup/settings`), Hinweis `note`.
    Export-Links: `/api/export/spools.csv` („Spulenlager als CSV“), `/api/export/history.csv` („Druckhistorie als CSV“),
    `/api/export/json` („Alle Daten als JSON“) als `<a class="btn small" download>`.
  - Keine Secrets anzeigen; Fehler als Toast/Alert.
- **dashboard.js**: wenn `ctx.state.hadConnection && !ctx.state.wsConnected` (oder `ctx.state.cached`), oben einen deutlichen Hinweis zeigen:
  „Offline – angezeigt wird der letzte bekannte Stand“ (keine Live-Daten). Restliches Dashboard unverändert lassen.
- **PWA**:
  - `frontend/manifest.webmanifest`: name „Kobra S1 Control Center“, short_name „Kobra S1“, description deutsch, `start_url: "/"`,
    `scope: "/"`, `display: "standalone"`, `background_color: "#12100e"`, `theme_color: "#ff7a2f"`, `lang: "de"`,
    icons 192×192 und 512×512 PNG unter `/assets/icons/icon-192.png` und `/assets/icons/icon-512.png` (plus optional `icon.svg`, `purpose: "any maskable"`).
  - Icons: eigene einfache Grafik (dunkler/oranger Hintergrund, „K“/Druckermotiv) als PNG erzeugen (Python-Stdlib-Skript temporär, nicht im Projekt lassen;
    keine fremden Logos). Dateien müssen als PNG lesbar sein (192/512 px).
  - `frontend/sw.js`: Cache-Name mit Version (`kobra-shell-v1`); Precache der App-Shell (index.html, alle CSS/JS/views, manifest, Icons; Liste vollständig);
    `install` → `cache.addAll`, `activate` → alte Caches löschen + `clients.claim()`; `fetch`: nur GET same-origin; `/api/`, `/ws` und alles andere
    nicht abfangen/cachen; Navigationen network-first mit Fallback auf gecachtes `/index.html`; statische Dateien network-first mit Cache-Fallback.
    Keine API-Daten cachen (Offline-Anzeige erfolgt über den App-Zustand, klar als letzter Stand markiert).
  - `assets/diag.css` für neue Diagnose-/Backup-/Log-Styles.
  - Lead ergänzt `index.html` (manifest-Link, Icons, theme-color), `app.js` (SW-Registrierung, Kiosk `?kiosk=1`, letzter Stand in `localStorage`,
    Glocke/Ungelesen-Zähler) und `styles.css`.

## 10. Lead-Integration (nach Agenten)
- `main.py`: `HistoryService(db, settings, queue)`, `NotificationService(db, settings, controller=controller, maintenance=maintenance)`,
  `MaintenanceService(db, settings)`, `ProfileService(db)`, `TemplateService(db, files)`, `BackupService(db, settings, version=VERSION)`,
  `install_log_buffer()` beim Start; `app.state.history/stats?` (nur `history`, `api/stats` nutzt `app.state.history`), `notifications`, `maintenance`,
  `profiles`, `templates`, `backup`, `restore_hooks`. Start: controller → filament.start(controller) → queue.start() → history.start() →
  notifications.start(controller, maintenance=maintenance) → backup.start(). Stop umgekehrt: backup → notifications → history → queue → filament →
  controller → camera.shutdown() → db.close(). `restore_hooks`: before stoppt notifications/history/queue/filament/controller und schließt DB;
  after verbindet DB und startet controller/filament/queue/history/notifications neu. Router: history, stats, notifications, maintenance, profiles,
  templates, backup, export, diagnostics einhängen (vor Frontend-Mount).
- `index.html`: CSS `history.css`, `comfort.css`, `templates.css`, `diag.css`; Manifest/Theme/Apple-Touch-Icon; Scripts `views/history.js`,
  `views/stats.js`, `views/maintenance.js`, `views/notifications.js`, `views/templates.js`, `views/profiles.js` vor `settings.js`/`app.js`.
- `views/manifest.js`: neue Ansichten `templates` („Vorlagen“, Gruppe „Material & Dateien“), `profiles` („Materialprofile“, Gruppe „Material & Dateien“),
  `notifications` („Meldungen“, Gruppe „System“); `history`/`stats`/`maintenance` bleiben.
- `app.js`: Icons für templates/profiles/notifications; Glocke in der Kopfzeile mit Ungelesen-Zähler (Klick → `notifications`), `ctx.refreshUnread()`;
  letzter Druckerzustand in `localStorage` (bei fehlendem Server als „letzter Stand“ laden, `hadConnection=true`); SW-Registrierung (nur https/localhost,
  Fehler still); Kiosk (`?kiosk=1` → `document.body.classList.add("kiosk")`).
- Danach: `pytest tests -q`, `node --check`, Demo-Server starten, Ansichten im Browser prüfen (Historie/Statistik mit Demo-Druck, Wartung erledigt,
  Meldungen + Einstellungen, Vorlagen/Favoriten/Notiz/QR, Dateien-Umbenennen, Profile, Diagnose/Logs/Backup/Export/Restore, PWA-Dateien),
  ein Audit (`freebuff-auditor`), Befunde selbst beheben.

## 11. Bewusst NICHT gebaut (ehrlich dokumentieren)
- Keine G-Code-Makros (keine sichere, belegte Schnittstelle; keine ungeprüften Befehle).
- Keine externen Energiedaten/Stromkosten (Drucker liefert keine Messung; Werte bleiben `null`, nie 0).
- Kein NFC, kein Cloud-Umbenennen, keine Drucker-/USB-Dateien (weiterhin nicht belegt).
- Benachrichtigungen: In-App und Browser (nur bei geöffneter Seite; kein Web-Push mit Server-Schlüsseln). Die Browser-Meldung
  wird zentral in `app.js` beim WS-Ereignis `notification` ausgelöst (auf jeder Ansicht, wenn lokal aktiviert und erlaubt).
  Telegram/E-Mail optional, implementiert, aber nicht gegen echte Dienste getestet (klar gekennzeichnet).
- **Keine Druckplanung** (geplanter Start zu einer Uhrzeit): in der Spezifikation optional; nicht gebaut, weil ein automatischer
  Start ohne belastbare Verfügbarkeits-/Datei-/Filamentprüfung und ohne Plattenfreigabe ein Sicherheitsrisiko wäre. Die Warteschlange
  startet weiterhin nie ohne ausdrückliche Plattenfreigabe „Druckplatte gereinigt“.
- PWA: installierbar unter HTTPS/localhost; unter reinem HTTP im LAN (z. B. Pixel) nicht installierbar, App bleibt normal nutzbar; kein Offline-Schreibbetrieb.
- „Standardfilament/Standarddruckeinstellungen“: keine belegte Cloud-Funktion → nicht gebaut; Vorlagen zeigen Favoriten, letzte und häufig gedruckte Dateien.
- Automatische Backups laufen nur, solange der Server läuft (kein systemd-Timer auf dem Pixel/HomeDroid nötig; optionales Beispiel).
- ACE 2 Pro bleibt ungetestet; alle echten Cloud-/Drucker-Funktionen bleiben ohne Token ungetestet.
