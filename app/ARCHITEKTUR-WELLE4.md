# KOBRA S1 CONTROL CENTER – Architektur Welle 4 (verbindlich)

Welle 4 = Stufe 2 (Alltag) + Düsenverschleiß:
- **Filament**: Spulenlager, IDs, QR-Codes, ACE-Zuordnung, Slot-Überwachung während des Drucks, Verbrauchsberechnung, Restmengen, Kosten, Düsenverschleiß, Warnungen.
- **Dateien und Warteschlange**: Upload, Speicherung, G-Code-Analyse, Prüfung vor Start, Cloud-Bibliothek, Aufträge, Reihenfolge, Statusmaschine, manuelle Plattenfreigabe, Neustart-Sicherheit.

Es gelten alle Regeln aus `app/ARCHITEKTUR.md` und `app/ARCHITEKTUR-WELLE3.md` weiter:
keine erfundenen Funktionen/Endpunkte, keine Dummy-Daten als echte Daten, unbekannte Werte `null` (nie 0),
Demo-Modus standardmäßig AUS und überall klar gekennzeichnet, Token nie in Logs/Antworten/HTML/JS,
kein roher G-Code aus dem Browser, kein automatischer Start des nächsten Drucks ohne ausdrückliche
Bestätigung „Druckplatte gereinigt“, nichts auf dem Pixel installieren.

Lead hat bereits vorbereitet (nicht mehr ändern):
- `db.py`: Migration 2 mit allen Tabellen unten + Helfer `execute(sql, params)->lastrowid`,
  `executemany`, `fetchone -> dict|None`, `fetchall -> list[dict]` (jedes `execute` committet).
- `config.py`: `settings.uploads_dir` = `<data_dir>/uploads`, wird in `ensure_data_dirs` angelegt.
- `schemas.py`: `Job.filament_used_mm: float | None` (mm, aus `project.print_supplies_usage`).
- `telemetry.py`: mappt `print_supplies_usage` auf `filament_used_mm`.
- `demo.py`: Demo-Job setzt `filament_used_mm` (wächst mit Fortschritt).
- `requirements.txt`: `segno>=1.6` (im `.venv` installiert).

## 1. Dateieigentum (exklusiv)

| Besitzer | Dateien |
|---|---|
| Lead | `db.py`, `schemas.py`, `telemetry.py`, `controller.py`, `main.py`, `config.py`, `api/ws.py`, `frontend/index.html`, `frontend/assets/views/manifest.js`, `app/ARCHITEKTUR-WELLE4.md`, `KOBRA-S1-CONTROL-CENTER-PLAN.txt`, `NOTICE.md` |
| Agent 8 (Filament Backend) | `kobra/filament_calc.py`, `kobra/filament.py`, `kobra/api/filament.py`, `tests/test_filament_calc.py`, `tests/test_filament.py`, `tests/test_api_filament.py` |
| Agent 9 (Dateien/Queue Backend) | `kobra/gcode_analysis.py`, `kobra/file_service.py`, `kobra/queue.py`, `kobra/api/files.py`, `kobra/api/queue.py`, `kobra/cloud.py`, `kobra/demo.py`, `tests/test_gcode_analysis.py`, `tests/test_files.py`, `tests/test_queue.py`, `tests/test_cloud_files.py`, `tests/test_demo.py` |
| F1 (Filament Frontend) | `frontend/assets/views/filament.js`, `frontend/assets/views/ace.js`, `frontend/assets/filament.css` |
| F2 (Dateien/Queue Frontend) | `frontend/assets/views/files.js`, `frontend/assets/views/queue.js`, `frontend/assets/library.css` |

Kein Agent ändert Dateien anderer Besitzer. Frontend-Ansichten hängen ihre CSS-Datei selbst per
`<link rel="stylesheet" href="/assets/xxx.css">` in `document.head` ein (falls noch nicht vorhanden),
damit der Lead nur `index.html` ergänzt.

## 2. Datenbank (Migration 2, bereits angelegt)

- `spools`: id, code (`SP-0001`), manufacturer, material, color_name, color_hex, multi_color (0/1),
  color_style, net_weight_g, tare_weight_g, remaining_g, remaining_source (`manual`|`calculated`|NULL),
  diameter_mm (Default 1.75), purchase_price_eur, price_per_kg_eur, purchase_date, vendor,
  storage_location, shelf, lot, notes, last_dried_at, status (`active`|`empty`), created_at, updated_at.
- `spool_dryings`: id, spool_id FK CASCADE, dried_at, temp_c, duration_min, note, created_at.
- `spool_usage`: id, spool_id FK SET NULL, slot_index, grams, cost_eur (NULL wenn Preis unbekannt),
  material, source (`job`|`manual`|`correction`), job_ref, note, created_at.
- `ace_assignments`: slot_index PK (1..4), spool_id FK SET NULL, assigned_at.
- `nozzle_state`: id=1, total_g, abrasive_g, nozzle_type (`brass`|`hardened_steel`|`ruby`|`unknown`),
  diameter_mm, last_changed_at, installed_at, updated_at. Zeile 1 ist mit 0/0/brass/0.4 angelegt.
  **Wichtig:** `total_g`/`abrasive_g` sind eigene Zähler dieser App seit Einrichtung (nicht Gerätewerte);
  das wird in API und UI als Hinweis genannt.
- `nozzle_resets`: id, nozzle_id, reset_at, old_total_g, old_abrasive_g, old_nozzle_type, note.
- `job_tracking`: id, job_ref UNIQUE, source, filename, status (`running`|`finished`|`failed`|`cancelled`|`tracked`),
  progress_pct, started_at, ended_at, supplies_usage_mm, fed_mm_json, loaded_slot, charged (0/1),
  attributed_json, note, updated_at.
- `files`: id, filename, stored_name UNIQUE, size_bytes, sha256, uploaded_at, updated_at,
  analysis_json, analysis_error, preview_name, preview_mime, cloud_file_id, cloud_uploaded_at.
- `cloud_files_cache`: cloud_file_id PK, data_json, fetched_at.
- `queue_items`: id, position, source (`local`|`cloud`), file_id FK SET NULL, cloud_file_id, gcode_id,
  filename, status (`queued`|`printing`|`paused`|`waiting_plate`|`done`|`failed`|`cancelled`),
  slot_map_json, required_json, check_json, error, note, created_at, started_at, ended_at, job_ref, attempts.

Zeitstempel: ISO-8601 UTC mit `datetime.now(timezone.utc).isoformat(timespec="seconds")`.
Einstellungen (Tabelle `settings`): `queue_armed` (`"1"`/`"0"`, Default aus), `queue_paused` (`"0"`/`"1"`,
Default aus), `queue_plate_max_bed_temp_c` (Default `"35"`; Lesen mit Fallback 35.0).

## 3. Filament (Agent 8)

### 3.1 `kobra/filament_calc.py` (rein, ohne DB/Netz)
Aus `reference/hass-anycubic/custom_components/anycubic_cloud/filament.py` übernommene Formeln
(GPL-3.0, Attribution im Modul-Docstring und in `NOTICE.md` durch Lead):
- `FILAMENT_DENSITY_G_CM3`: PLA 1.24, PLA+ 1.24, PLA-SE 1.24, PETG 1.27, ABS 1.04, ASA 1.07, PC 1.20,
  PA 1.14, PAHT-CF 1.30, PACF 1.30, HIPS 1.04, TPU 1.21; Default 1.24.
- `density_for_material(material) -> float`, `mm_to_grams(length_mm, material, diameter_mm=1.75) -> float`,
  `grams_to_mm(grams, material, diameter_mm=1.75) -> float`, `cost_of(grams, price_per_kg) -> float | None`
  (None bei unbekanntem/0-Preis, nie 0 als Ersatz), `is_abrasive(material) -> bool`
  (Marker `CF, GF, CARBON, GLASS, GLOW, GLITTER, WOOD, METAL`), `material_family(material) -> str | None`
  (oberer Teil vor `-`/` `/`+`, z. B. `PAHT-CF` → `PA`? Nein: Kompatibilität nur bei gleicher Familie;
  Regel: bekannte Familien `PLA, PETG, ABS, ASA, PC, PA, HIPS, TPU`; `PLA+`/`PLA-SE` → `PLA`,
  `PAHT-CF`/`PACF` → `PA`, `PETG-CF` → `PETG`, sonst Token vor `-`/` `/`+` in Großschreibung;
  unbekannt/leer → `None`), `same_material_family(a, b) -> bool` (True nur wenn beide bekannt und gleich).
- Trocknungsprofile `DRYING_PROFILES` (Temp °C, Stunden): PLA/PLA+/PLA-SE 45/6, PETG 65/6, ABS 70/4,
  ASA 70/4, PC 70/6, PA 70/12, PAHT-CF 70/12, PACF 70/12, HIPS 65/4, TPU 50/8; Default 45/6.
  `drying_profile(material, model_id=None) -> tuple[int, int]` (Temp, Minuten) mit
  `ACE_MAX_DRYING_TEMPERATURE = {40001: 55}` → Temperatur wird auf 55 begrenzt.
- `NOZZLE_ABRASIVE_SOFT_LIMIT_G = 1000.0`, `NOZZLE_TYPES = ("brass","hardened_steel","ruby","unknown")`.
- `parse_color_hex(value) -> str | None` (nur `#rrggbb`, sonst None), `normalize_material(value) -> str | None`.

### 3.2 `kobra/filament.py`
- `class FilamentError(Exception)` mit `.message` (deutsch) und `.status_code` (Default 400).
- `class FilamentService`:
  - `__init__(self, db, settings)`.
  - `async def start(self, controller) -> None`: startet Task `_loop`, der alle 1.0 s
    `await controller.get_state()` holt und `await self.process_state(state)` aufruft; Fehler loggen
    (`logger.debug`), Loop läuft weiter. Beim ersten Lauf nach Neustart: gespeicherte `running`-Zeile laden
    und weiterführen (siehe unten).
  - `async def stop(self) -> None`: Task abbrechen und abwarten.
  - `async def process_state(self, state: PrinterState) -> None`: Slot-Überwachung + Job-Tracking
    (öffentlich, damit Tests sie direkt aufrufen).
  - `ChargingError` nicht nötig; alle Methoden werfen `FilamentError` bei Validierungsfehlern.
- Modul-Funktion `async def check_filament_for_slots(db, state, requirements) -> dict` (von Queue genutzt):
  - `requirements`: Liste `[{material: str|None, grams: float|None, paint_index: int|None, slot_index: int|None}]`.
  - Rückgabe: `{"ok": bool, "checked": bool, "items": [...], "warnings": [str]}`;
    Item: `{slot_index, material, required_g, available_g, spool_id, spool_code, spool_name, ok (bool|None),
    reason (str|None), alternatives: [{spool_id, code, material, color_name, remaining_g, storage_location}]}`.
  - Regeln: Kein ACE / `state` None → `checked False, ok True`, Warnung „Kein ACE erkannt – Materialprüfung
    nicht möglich.“. Pro Anforderung: Slot = `slot_index`; wenn None → versuche Slot mit geladenem Material
    gleicher Familie (aus `state.ace.slots` mit `loaded=True`, sonst einziger Slot mit passender Familie);
    sonst `ok None`, reason „Kein Slot zugeordnet“.
    Verfügbar: zuerst `ace_assignments`-Spool (Restmenge `remaining_g`), sonst Live-Slot (`remaining_g` aus
    Telemetrie) ohne Spool-Bezug. `remaining_g is None` → `ok None`, reason „Restmenge unbekannt“.
    Material passt nicht (beide Familien bekannt und ungleich, Spool-Material gegen Anforderung) →
    `ok False`, reason „Material passt nicht (Slot n: X, benötigt Y)“.
    `required_g is None` → `ok None`, reason „Verbrauch unbekannt“ (remaining bleibt sichtbar).
    Sonst `ok = available_g >= required_g`, reason bei Mangel „Restmenge zu klein: X g vorhanden, Y g nötig“.
    `alternatives`: aktive Spulen gleicher Familie (nicht in einem Slot zugewiesen), mit `remaining_g`
    bekannt und `>= nötig` bzw. `>= grams`, sortiert nach Restmenge absteigend, max 5; leer wenn keine.
  - Gesamt-`ok`: True, wenn kein Item `ok False` ist. `ok None` blockiert nicht (nur Hinweis).
- **Spulenlogik**:
  - Code: nach INSERT `code = f"SP-{id:04d}"` (UPDATE). `remaining_pct` = `remaining_g / net_weight_g * 100`
    (gerundet 1 Dezimale) nur wenn beide bekannt, sonst None. `price_per_kg_effective` =
    `price_per_kg_eur`, sonst `purchase_price_eur / net_weight_g * 1000` (nur wenn beide bekannt); Kosten
    nutzen `price_per_kg_effective`.
  - Restmenge: `remaining_g` Zahl → `remaining_source = 'manual'`; `null` → Restmenge unbekannt
    (`remaining_source = NULL`). Verbrauch (Job/manuell) zieht ab: `remaining_g = max(0.0, remaining_g - grams)`
    und setzt `remaining_source = 'calculated'`; bei <= 0.05 g → `status = 'empty'`.
    Restmenge manuell > 0 bei Status `empty` → wieder `active`.
  - `low`: `remaining_g` bekannt und `net_weight_g` bekannt und `remaining_g <= 0.15 * net_weight_g`
    oder (`remaining_g <= 30`).
  - Validierung (deutsche Meldungen): material Pflicht nicht-leer („Material fehlt.“), `color_hex` wenn
    gesetzt `#rrggbb` („Farbe muss ein Hex-Wert wie #ff7a2f sein.“), Zahlen >= 0, `net_weight_g` > 0 wenn
    gesetzt, `price_per_kg_eur`/`purchase_price_eur` >= 0, `status` in active/empty, `color_style` in
    `normal|gradient|silk` oder NULL, `multi_color` bool. `remaining_g` <= `net_weight_g` nicht erzwingen
    (Waage kann mehr zeigen), aber negativ → Fehler „Restmenge darf nicht negativ sein.“.
  - Löschen: Zeile löschen; DB-FKs setzen `ace_assignments.spool_id` und `spool_usage.spool_id` auf NULL;
    Historie bleibt erhalten. Antwort deutsch „Spool gelöscht.“.
  - Trocknen: `POST .../dry` legt `spool_dryings`-Zeile an und setzt `spools.last_dried_at = dried_at`
    (Default jetzt). Temp/Duration optional (nur > 0 wenn gesetzt).
  - Manueller Verbrauch: `POST .../usage` mit `grams > 0` („Menge muss größer als 0 sein.“); zieht Restmenge
    ab (wenn bekannt), schreibt `spool_usage` mit `source='manual'`, `cost_eur` (wenn Preis bekannt) und
    erhöht Düsenzähler (`total_g += grams`, `abrasive_g += grams` wenn `is_abrasive(material)`).
- **Nozzle-Zähler**: `_add_nozzle_use(db, grams, material)` addiert `total_g`, `abrasive_g` und
  `updated_at`. Nur echte Verbrauchsbuchungen (Job, manueller Verbrauch), keine Korrekturen.
  `PUT /api/filament/nozzle`: Body `{nozzle_type?, diameter_mm?, reset_counters? (Default true)}`.
  Wenn Typ oder Durchmesser sich ändern oder `reset_counters` true: alten Stand in `nozzle_resets`
  archivieren, Zähler auf 0, `installed_at = now`, `last_changed_at = now` (nur bei Typ/Durchmesser-Änderung),
  `nozzle_type`/`diameter_mm` schreiben. `POST /nozzle/reset`: archivieren, Zähler 0, `installed_at = now`.
  Zählerstart 0 ist definiert (eigener Zähler seit Einrichtung), kein erfundenes Messwert-0.
- **Slot-Überwachung / Job-Tracking (`process_state`)**:
  - Aktiv ist ein Job, wenn `state.source in ("demo","live")` und `state.status in ("printing","paused")`
    und `state.job` vorhanden ist. `job_ref` = `f"{state.source}:{int(started_epoch)}:{filename}"`? Nein:
    `f"{source}:{uuid4().hex[:12]}"` beim Anlegen; in DB gespeichert. Beim Start ohne aktive Zeile:
    neueste `running`-Zeile aus DB laden (Neustart-Sicherheit); gibt es keine, neue Zeile anlegen
    (`status='running'`, `started_at=now`, `filename`, `progress_pct`). Gibt es eine gespeicherte
    `running`-Zeile, aber der Drucker druckt nicht mehr → wie Übergang „Druck beendet“ behandeln
    (Ergebnis aus `state.status`: `finished` → finished, `error` → failed, sonst cancelled; Nutzung aus
    gespeicherten Werten).
  - Während des Laufs: `progress_pct` aktualisieren; `usage = state.job.filament_used_mm` (float|None).
    Slot-Zuordnung je Tick: geladener Slot = erster Slot in `state.ace.slots` mit `loaded=True` (Index 1..4),
    sonst `None`. Steigt `usage` gegenüber dem letzten Tick (Delta mm > 0), wird das Delta dem Slot
    gutgeschrieben, der beim **vorigen** Tick geladen war (Retract-Verhalten wie hass-anycubic; kein Delta →
    kein Wechsel). Summen in `fed_mm_json` (`{"1": 123.4, ...}`), `loaded_slot` = Slot mit größter
    gutgeschriebener Menge (Fallback: letzter geladener Slot ungleich None), `supplies_usage_mm` = letzter
    bekannter `usage`-Wert. Alles in DB aktualisieren (nur bei Änderung schreiben).
  - Übergang „Druck beendet“ (vorher aktiv, jetzt Status nicht mehr printing/paused):
    - Ergebnis: `state.status == "finished"` → `finished`; `state.status == "error"` → `failed`
      (note = Fehlermeldung falls vorhanden); sonst → `cancelled`.
    - Gesamtmenge mm = letzter `supplies_usage_mm`-Wert (aus Job oder gespeicherter Zeile).
    - Aufteilung: `fed_mm_json` mit Summe > 0 → Anteile proportional zu fed_mm; sonst, wenn genau ein
      Slot als `loaded_slot` beobachtet wurde → 100 % dieser Slot; sonst keine Zuordnung (nichts buchen,
      note „Keine Slot-Zuordnung beobachtet – nicht gebucht.“).
    - Je Slot: Material = Spool-Material (falls zugewiesen) sonst ACE-Slot-Material der Telemetrie;
      `grams = mm_to_grams(mm_anteil, material, durchmesser des Spools/1.75)`. In `attributed_json`:
      Liste `[{slot_index, mm, grams, material, spool_id, spool_code, booked: bool, reason}]`.
      Buchung nur, wenn Slot einen zugewiesenen Spool hat UND `remaining_g` bekannt ist:
      Restmenge abziehen (Quelle `calculated`), `spool_usage`-Zeile (`source='job'`,
      `slot_index`, `grams`, `material`, `job_ref`, `cost_eur` = `cost_of(grams, price_per_kg_effective)`),
      Düsenzähler erhöhen. Kein zugewiesener Spool oder Restmenge unbekannt → `booked False`,
      reason „Kein Spool zugeordnet“ / „Restmenge unbekannt“ (nichts buchen, nie erfinden).
      Ist die gesamte Restmenge 0/unbekannt, trotzdem Versuch dokumentieren.
    - Zeile: `status` = Ergebnis, `ended_at=now`, `charged = 1` wenn min. eine Buchung, sonst 0.
    - Danach keine aktive Zeile mehr.
    - **Aussetzer (Nachtrag Audit):** Ist der Zustand nicht nutzbar (`state` None, Quelle nicht demo/live
      oder Status `offline`/`unknown`), wird die laufende Zeile nicht sofort beendet. Der Tracker wartet
      60 s (`_UNREACHABLE_GRACE_SECONDS`); kommt der Druck in dieser Zeit zurück, läuft dieselbe Zeile
      weiter. Bleibt der Zustand 60 s unerreichbar, wird die Zeile als `status='tracked'`,
      `charged=0`, `attributed_json=[]` mit Notiz „Drucker war nicht erreichbar – Verbrauch nicht
      gebucht.“ abgeschlossen (nichts buchen, keine Doppelbuchung bei späterer Rückkehr).
- **API** (`kobra/api/filament.py`, Präfix `/api/filament`; Service über `request.app.state.filament`):
  - `GET /overview` → `{spools: [...], slots: [...], nozzle: {...}, active_job: {...}|None, summary: {...}, demo: bool}`
    - Spool-Felder: alle DB-Felder + `multi_color` bool, `remaining_pct`, `price_per_kg_effective`, `low`,
      `used_g` (Summe `spool_usage.grams`, 0.0 wenn keine), `used_cost_eur` (Summe bekannter Kosten,
      `null` wenn keine bekannte Kostenzeile), `drying_count`, `qr_url` (`/api/filament/spools/{id}/qr.svg`).
    - Slots: nur vorhandene Slots aus `state.ace.slots` (Index 1..4) in Reihenfolge:
      `{index, present, material, color_hex, color_name, loaded, remaining_g (Live), remaining_pct, spool: {...}|None,
      assigned_spool_id, mismatch: bool, mismatch_note: str|None}`.
      `mismatch` true, wenn Spool zugewiesen und (Spool-Material und Live-Material beide bekannt und
      Familien ungleich ODER beide Farben bekannt und verschieden); `mismatch_note` z. B.
      „Zuordnung weicht ab: Slot meldet PETG Weiß, Spool ist PLA Orange.“. Keine Automatik.
    - `nozzle`: wie `GET /nozzle`.
    - `active_job`: aktive `job_tracking`-Zeile (running) oder None.
    - `summary`: `{spool_count, active_count, low_count, total_remaining_g (Summe bekannter Restmengen, null wenn keine),
      total_value_eur?}` → nur `spool_count`, `active_count`, `low_count`, `total_remaining_g`.
  - `POST /spools` Body = Spool-Felder (ohne id/code/created_at/updated_at/used_*). 201 mit Spool-Detail.
  - `GET /spools/{id}` → Spool + `usage` (letzte 50 `spool_usage`-Zeilen, neueste zuerst), `dryings` (alle,
    neueste zuerst), `suggested_drying` = `{temp_c, duration_min, clamped: bool}` aus `drying_profile`
    (mit `model_id` aus aktuellem State falls ACE vorhanden, sonst ohne Clamp) oder None ohne Material.
    404 „Spool nicht gefunden.“.
  - `PUT /spools/{id}` Body Teilfelder → aktualisiert; `remaining_g` geändert → Quelle `manual`
    (außer `remaining_source` ausdrücklich `calculated` — nur für Korrekturzwecke erlaubt); updated_at.
  - `DELETE /spools/{id}` → `{ok: true, message: "Spool gelöscht."}`.
  - `POST /spools/{id}/remaining` Body `{remaining_g: float|null}` → Restmenge manuell setzen/leeren,
    Quelle `manual` (bzw. NULL), Status-Regel (0 → empty, >0 → active). Antwort Spool-Detail.
  - `POST /spools/{id}/dry` Body `{temp_c?, duration_min?, note?, dried_at?}` → Spool-Detail.
  - `POST /spools/{id}/usage` Body `{grams, note?}` → `{spool: detail, usage: {...}}` (201).
  - `GET /spools/{id}/qr.svg` und `/qr.png`: Inhalt `f"{str(request.base_url).rstrip('/')}/#/filament?spool={code}"`
    (Slash vor `#` beachten: `http://host:8000/#/filament?spool=SP-0001`). `segno.make(content, error="m")`;
    SVG `image/svg+xml`, PNG `scale=6`, `Cache-Control: no-store`. 503 „QR-Code-Erzeugung ist nicht verfügbar.“
    wenn Import fehlschlägt.
  - `PUT /slots/{slot}` Body `{spool_id: int|null}` → Slot 1..4 (sonst 400 „Slot muss zwischen 1 und 4 liegen.“);
    Spool muss existieren (404 „Spool nicht gefunden.“); Zuordnung ersetzen oder löschen; Antwort = Slot-Objekt
    (wie in `overview.slots`). Zuordnung auch möglich, wenn Slot live leer ist (present false → Slot-Objekt
    trotzdem aus State/Default bauen: `present: false`).
  - `GET /nozzle` → `{nozzle_type, diameter_mm, total_g, abrasive_g, last_changed_at, installed_at, updated_at,
    soft_limit_g: 1000.0, soft_limit_reached: bool (abrasive_g >= 1000), resets: [...], counters_note:
    "Zähler dieser App seit Einrichtung – keine Gerätewerte."}`.
  - `PUT /nozzle` Body `{nozzle_type?, diameter_mm?, reset_counters?}` → Nozzle-Objekt; Validierung
    Typ in `NOZZLE_TYPES`, Durchmesser 0.2..1.2 („Durchmesser muss zwischen 0,2 und 1,2 mm liegen.“).
  - `POST /nozzle/reset` Body `{note?}` → Nozzle-Objekt.
  - `GET /jobs?limit=20` → `{jobs: [job_tracking-Zeilen geparst: fed_mm, attributed]}` (neueste zuerst).
  - `GET /usage?limit=50` → `{usage: [{...spool_usage, spool_code, spool_name}]}` (neueste zuerst, Join spools).
  - Alle Fehler als `HTTPException(status_code, detail=deutsch)`; `FilamentError` im Router fangen.
  - Demo-Verhalten: alles außer echten Druckdaten funktioniert identisch; Live-Slot-Werte kommen aus Demosource.

### 3.3 Tests Agent 8
`test_filament_calc.py` (Dichte/mm↔g/Kosten None/abrasive/Familien/Trocknung inkl. Clamp 40001),
`test_filament.py` (Spool-Code, Restmenge manual/calculated, Job-Tracking mit Fake-State: Verbrauch steigt,
Slot-Wechsel/Retract, Finish bucht Spool + Usage + Nozzle, Abbruch bucht tatsächlichen Verbrauch, kein Slot →
nichts gebucht, Neustart-Resume, `check_filament_for_slots` ok/Mangel/kein ACE/Alternativen),
`test_api_filament.py` (CRUD, Validierung, Slots, QR SVG/PNG, Nozzle, Jobs/Usage; `FakeState`/DB-Fixture aus
`tests/conftest.py` nutzen; Service direkt mit `Database(tmp_path/...)`).

## 4. Dateien (Agent 9)

### 4.1 `kobra/gcode_analysis.py` (rein, ohne DB/Netz; nutzt `filament_calc`)
- `def analyze_gcode(path: Path) -> tuple[dict, bytes | None, str | None]` liefert `(analysis, preview_bytes, preview_mime)`.
- Metadaten: Datei zeilenweise (latin-1) lesen; Headerbereich bis max. 4000 Zeilen / 512 KB scannen.
  Schlüssel-Wert-Zeilen im Format `; key = value` (Regex `^;\s*([A-Za-z0-9_\[\] ()#/.-]+?)\s*=\s*(.*)$`),
  Schlüssel klein schreiben, letzter Wert gewinnt.
  - `filament used [g]`, `filament used [mm]`, `filament used [m]` (→ mm ×1000), `filament used [cm3]`:
    kommagetrennte Zahlen (auch `;` als Trenner erlauben), leere Werte ignorieren.
  - `filament_type`, `filament type`, `material_type`: Liste getrennt durch `,` oder `;`.
  - `nozzle_temperature` (Fallback `first_layer_temperature`, `temperature`), `bed_temperature`
    (Fallback `first_layer_bed_temperature`, `hotbed_temperature`): erste Zahl.
  - `layer_height`; `layer_count` / `total layer number` / `total_layers`.
  - `estimated printing time (normal mode)` / `estimated printing time` / `print_time`:
    Formate `1d 2h 3m 4s`, `2h 3m 4s`, `123s`, `45m`; auch Cura `;TIME:<sekunden>`.
  - `size_x`, `size_y`, `size_z` (alle drei) → `dimensions_mm`; alternativ `dimensions` als Liste.
  - `paint_info`: JSON-Liste (z. B. `[{"paint_index": 1, "material_type": "PLA", "paint_color": "#ff7a2f"}]`);
    ungültiges JSON → `paint_infos None` + Warnung „paint_info konnte nicht gelesen werden.“.
  - `printer_model` / `printer_settings_id` / Kommentar `; generated by ...` → `slicer` (nur als Hinweis).
- Cura-Fallbacks: `;Filament used: 1.234m`, `;TIME:1234`, `;Layer height: 0.2`, `;Generated with Cura_SteamEngine`.
- G-Code-Fallback (nur wenn Metadaten fehlen, max. 300 000 Zeilen / 16 MB, danach `truncated: true`):
  `M104/M109 S<n>` (erster Wert > 0) → Düse, `M140/M190 S<n>` → Bett; Zeilen `;LAYER_CHANGE` oder `;LAYER:`
  zählen → `layer_count` (nur wenn Metadaten fehlen).
- Vorschau: Bereich `; thumbnail begin <w>x<h> <len>` … `; thumbnail end` (auch `; thumbnail begin <len>`):
  Base64-Zeilen dekodieren (max. 1 MB); nur PNG- oder JPEG-Magic akzeptieren, sonst ignorieren.
  Kein Thumbnail → `(None, None)`.
- Abgeleitet: fehlt `filament_used_g` aber `filament_used_mm` vorhanden und genau ein Material bekannt →
  `grams = mm_to_grams(summe, material)`; fehlt beides und `cm3` vorhanden → `cm3 * dichte` (ein Material).
  Fehlt `filament_used_mm` aber `g` vorhanden → `grams_to_mm` (ein Material).
- `filament_by_type`: Liste `[{material, grams, mm}]` nur wenn Materialanzahl == Listenlänge der Gramm- bzw.
  mm-Werte; sonst `None` + Warnung „Materialzuordnung der Mengen unklar.“.
- Rückgabe-Dict (feste Schlüssel, unbekannt = None):
  `{parser_version: 1, slicer, materials: [str]|None, filament_used_g, filament_used_mm, filament_used_cm3,
  filament_by_type, paint_infos: [{paint_index: int, material_type: str|None, filament_used: float|None,
  filament_used_mm: float|None, paint_color: str|None}] | None, nozzle_temp_c, bed_temp_c, layer_height_mm,
  layer_count, estimated_time_min, dimensions_mm: [x,y,z]|None, has_preview: bool,
  warnings: [str], source: {scanned_lines, truncated, keys_found: [str]}}`.
  `paint_infos`-Einträge: `filament_used` = Gramm aus `filament used [g][paint_index]` falls Index gültig,
  sonst Wert aus `paint_info` selbst (wenn Zahl), sonst None; `filament_used_mm` analog aus mm-Liste.
  `estimated_time_min` = gerundet auf 1 Dezimale.
- `def build_requirements(analysis: dict) -> list[dict]`:
  `[{paint_index: int|None, material: str|None, grams: float|None}]`.
  - `paint_infos` vorhanden → je Eintrag `{paint_index, material: material_type, grams: filament_used}`.
  - sonst `filament_by_type` → je Typ `{paint_index: None, material, grams}`.
  - sonst `filament_used_g` vorhanden → ein Eintrag `{paint_index: None, material: materials[0] wenn genau
    ein Material bekannt sonst None, grams: filament_used_g}`.
  - sonst `[]`.
- `def parse_gcode_header_text(text) -> dict` optional für Tests nicht nötig; Tests schreiben kleine
  synthetische `.gcode`-Dateien in `tmp_path`.

### 4.2 `kobra/file_service.py`
- `class FileError(Exception)` mit `.message`, `.status_code`.
- `class FileLibrary`: `__init__(self, db, settings, cloud=None)`; `cloud` darf None sein (Tests/Demo).
  - `MAX_UPLOAD_BYTES = 100 * 1024 * 1024`.
  - `async def add_upload(self, filename: str, data: bytes) -> tuple[dict, bool]` (file-dict, duplicate):
    Dateiname säubern: `os.path.basename` für `/` und `\`, Steuerzeichen entfernen, Länge max 200,
    Endung `.gcode` (case-insensitiv) sonst `FileError("Nur .gcode-Dateien werden unterstützt.", 415)`;
    leer → 400 „Datei ist leer.“; zu groß → 413 „Datei ist zu groß (maximal 100 MB).“.
    `sha256` bilden; existiert Zeile mit gleichem sha256 → `(vorhandene Datei, True)` zurück.
    Sonst `stored_name = uuid4().hex + ".gcode"`, Bytes nach `settings.uploads_dir / stored_name` schreiben,
    Zeile einfügen, Analyse in `asyncio.to_thread(analyze_gcode, path)` ausführen; bei Erfolg
    `analysis_json`, `preview_name` (`stored_name + ".preview.png"` bzw. `.jpg` im uploads-Ordner),
    `preview_mime` schreiben und Vorschau-Bytes ablegen; bei Ausnahme `analysis_error = "Analyse fehlgeschlagen."`
    (Details nur ins Log, keine Pfade/Token), Datei bleibt erhalten. Rückgabe `(file-dict, False)`.
  - `async def analyze(self, file_id) -> dict`: erneut analysieren, `analysis_error` zurücksetzen.
  - `async def delete_file(self, file_id) -> None`: 404 „Datei nicht gefunden.“; 409 „Datei ist in der
    Warteschlange oder wird gedruckt.“ wenn `queue_items` mit `file_id` und Status in
    (queued, printing, paused, waiting_plate) existiert; sonst Zeile + gespeicherte Datei + Vorschau löschen
    (fehlende Dateien ignorieren).
  - `async def list_files(self) -> list[dict]`, `async def get_file(self, file_id) -> dict` (mit Decodierung
    von `analysis_json` als `analysis`), `file_path(row) -> Path`, `preview_path(row) -> Path | None`.
  - Cloud-Teil (nur wenn `cloud` gesetzt und nicht Demo; Aufrufer prüft Demo):
    - `async def cloud_list(self, refresh: bool = False) -> dict`:
      holt `await cloud.list_cloud_files()` (Ausnahmen `CloudUnavailable`/`CloudCommandFailed` →
      `{available: False, state: "unavailable", message: <deutsch>, files: [], fetched_at: None}`),
      speichert/aktualisiert `cloud_files_cache` (nicht mehr vorhandene Einträge entfernen),
      Antwort `{available: True, state: "ok", message: None, fetched_at: <now>, files: [cloud-dicts]}`.
      Bei `refresh=False` und vorhandenem Cache: Cache liefern (mit dessen `fetched_at`), **außer** der
      Cloud-Dienst meldet über `snapshot().state` einen Zustand ungleich `"ok"` (Nachtrag Audit) → dann
      `{available: False, state: "unavailable", message: "Keine Verbindung zur Anycubic Cloud.", files: [],
      fetched_at: None}`. Dienste ohne `snapshot` (Tests/Attrappen) liefern den Cache.
    - `async def cloud_delete(self, cloud_file_id: int) -> None`: `await cloud.delete_cloud_file(...)`,
      Cache-Zeile löschen; Fehler weiterreichen (Router → 503/502 mit deutscher Meldung).
    - `async def cloud_upload(self, file_id: int) -> dict`: lokale Bytes lesen, `await cloud.upload_file_to_cloud(filename, data)`
      → `cloud_file_id`; Spalte `cloud_file_id`, `cloud_uploaded_at` setzen; Datei-Dict zurück.
      Cloud-Fehler weiterreichen.
  - `_cloud_error(exc) -> tuple[int, str]`: `CloudUnavailable` → 503 mit `.message`;
    `CloudCommandFailed` → 502 mit `.message`; andere → 502 „Cloud-Anfrage fehlgeschlagen.“ (Details nur Log).
  - Datei-Dict: `{id, filename, size_bytes, sha256, uploaded_at, updated_at, analysis, analysis_error,
    has_preview: bool, preview_url: "/api/files/{id}/preview"|None, cloud_file_id, cloud_uploaded_at,
    requirements: build_requirements(analysis) (Liste, leer ohne Analyse)}`.

### 4.3 API `/api/files` (`kobra/api/files.py`, Service `request.app.state.files`)
- `GET /api/files` → `{files: [...], cloud: {...}|None, demo: bool}`. `cloud`:
  Demo oder kein Cloud-Dienst → `{available: false, state: "demo"|"unavailable", message: "Demo-Modus: Keine
  Cloud-Bibliothek." bzw. "Cloud nicht verfügbar.", files: [], fetched_at: null}`; sonst `cloud_list(False)`.
- `POST /api/files/upload?filename=<name>`: roher Request-Body, chunkweise über `request.stream()`
  gelesen mit harter 100-MB-Grenze (Abbruch nach Überschreiten → 413; wenn `Content-Length` > 100 MB
  sofort 413). Antwort 201 `{file, duplicate: False}`
  oder 200 `{file, duplicate: True}`. `filename` fehlt → 400 „Dateiname fehlt.“.
- `GET /api/files/{id}` → Datei-Dict (404 „Datei nicht gefunden.“).
- `POST /api/files/{id}/analyze` → Datei-Dict.
- `DELETE /api/files/{id}` → `{ok: true, message: "Datei gelöscht."}`.
- `GET /api/files/{id}/preview` → Bytes mit `media_type=preview_mime`, `Cache-Control: no-store`;
  404 „Keine Vorschau vorhanden.“.
- `POST /api/files/{id}/cloud-upload` → Demo → 403 „Im Demo-Modus nicht verfügbar.“; sonst Datei-Dict;
  keine Cloud verbunden → 503 mit Meldung.
- `GET /api/files/cloud?refresh=1` → Cloud-Antwort wie `cloud_list`; Demo → 403 „Im Demo-Modus nicht verfügbar.“.
- `DELETE /api/files/cloud/{cloud_file_id}` → `{ok: true, message: "Cloud-Datei gelöscht."}`; Demo → 403.
- Route-Reihenfolge: `/files/cloud` vor `/files/{id}` definieren (sonst kollidiert „cloud“ mit int-Pfad → 422).
  `id` als int; ungültige ID → 404/422 Standard.

### 4.4 `cloud.py` – Erweiterung durch Agent 9 (bestehende Welle-3-Funktionen nicht brechen!)
- `_require_cloud() -> _Run`: wie `_require_ready`, aber **ohne** MQTT-Bedingung (nur `run` lebt, `api` da,
  `snap.state == "ok"`); sonst `CloudUnavailable("Keine Verbindung zur Anycubic Cloud.")`.
- Helfer `async def _run_read(self, fn, timeout=20.0)` / `_run_write(self, fn, timeout=45.0)`:
  `asyncio.run_coroutine_threadsafe(fn(run), run.loop)` + `wait_for`; `RuntimeError`/`TimeoutError` →
  `CloudUnavailable`/`CloudCommandFailed("Der Drucker hat nicht rechtzeitig geantwortet.")`.
- Neue Methoden auf `AnycubicService` (Signaturen exakt so, Queue/Files rufen sie):
  - `async def list_cloud_files(self, page: int = 1, limit: int | None = None) -> list[dict]`:
    Bibliotheksaufruf `api.get_user_cloud_files(page=page)`; nur wenn `limit` gesetzt ist, zusätzlich
    `limit=limit` übergeben (Standardlimit der Bibliothek gilt sonst; Nachtrag Audit: kein ungeprüftes
    `limit=100`). Jede Datei → Dict
    `{cloud_file_id: int, name: str, gcode_id: int|None, size_mb: float|None, thumbnail: str|None,
    estimated_seconds: int|None, material: str|None, layer_height: float|None, filament_mm: float|None,
    dimensions: [x,y,z]|None}`. Werte aus den Attributen des Modells lesen (prüfen in `data_models/files.py`:
    `id`, `old_filename` als Name, `gcode_id`, `size_mb`, `thumbnail`, `estimate_seconds`, `material_name`
    oder `material`, `layer_height`, `supplies_usage` als filament_mm, `size_x/y/z`). Fehlt ein Attribut →
    `getattr(..., None)`; nie raten. Fehler der Bibliothek → `CloudCommandFailed("Cloud-Bibliothek konnte
    nicht geladen werden.")`.
  - `async def upload_file_to_cloud(self, filename: str, data: bytes) -> int`: Bibliothek
    `api.upload_file_to_cloud(file_name=filename, file_data=data)`? **Exakte Signatur in `functions.py`
    (Bereich ~2159-2400) und `data_models/files.py` prüfen**; Rückgabe ist ein Dateiobjekt mit `id` →
    `int(id)`. Demo/Rückgabe ohne ID → `CloudCommandFailed("Cloud-Upload fehlgeschlagen.")`.
  - `async def delete_cloud_file(self, cloud_file_id: int) -> None`: `api.delete_file_from_cloud(...)`
    (Signatur prüfen; ggf. `AnycubicCloudFile`/ID übergeben); falscher Rückgabewert →
    `CloudCommandFailed("Cloud-Datei konnte nicht gelöscht werden.")`.
  - `async def start_local_print(self, filename: str, data: bytes, slot_index_list: list[int] | None = None) -> None`:
    Bibliothek `print_and_upload_no_cloud_save(printer, file_bytes=data, file_name=filename,
    slot_index_list=slot_index_list, ...)` (exakte Parameternamen aus `functions.py` prüfen; falls
    `material_list` nötig ist, aus dem G-Code über `AnycubicGcodeFile` bzw. `paint_info`/`filament_used`
    bilden — prüfen, was die Funktion verlangt). `slot_index_list` ist **0-basiert** (ACE-Slot n → n-1),
    Länge = Anzahl Materialien; `None` nur wenn kein ACE vorhanden. Bei `False`/Fehler →
    `CloudCommandFailed("Druck konnte nicht gestartet werden.")`; Bibliotheksfehler mit bekannter Message
    (z. B. `no_slot_list_for_ace`) in deutsche Meldung übersetzen („Für den ACE muss jedem Material ein Slot
    zugeordnet sein.“).
  - `async def start_cloud_print(self, gcode_id: int, filename: str, slot_index_list: list[int] | None = None) -> None`:
    zuerst Projektinfos `await api.fetch_...`? **Prüfen:** In der Bibliothek holt
    `print_with_cloud_gcode_id(printer, gcode_id, slot_index_list=..., file_name=...)` die Materialliste
    selbst über `fetch_project_gcode_info_fdm(gcode_id)`/`slice_material_info_list` (siehe `functions.py`
    ~862-950 und hass `services.py`). Falls die Materialliste vorab gebraucht wird (Länge für
    `slot_index_list`), diese über die Bibliotheksfunktion holen und `slot_index_list` parallel dazu bilden.
    Rückgabe `False` → `CloudCommandFailed("Druck konnte nicht gestartet werden.")`.
  - `_ALLOWED_COMMANDS`/`execute()` bleiben für Steuerbefehle unverändert; neue Methoden nutzen eigene
    Worker-Aufrufe. Timeouts: Lesen 20 s, Schreiben/Start 45 s. Keine Token in Fehlermeldungen/Logs
    (`_safe_error` nutzen). **Vor der Implementierung die echten Signaturen in
    `reference/anycubic-cloud-api` und `reference/hass-anycubic/.../services.py` nachlesen.**
  - Cloud-Datei-Metadaten für den Warteschlangen-Start: `QueueService` liest `gcode_id`, `filename` aus dem
    Queue-Item; `slot_map` → `slot_index_list` in Reihenfolge der Requirement-Liste (paint_index-Sortierung
    aufsteigend; bei einer Anforderung mit `paint_index None` der eine Slot). Länge muss zur Materialliste
    passen; sonst Start blockiert mit deutscher Meldung.

### 4.5 `demo.py` – Erweiterung durch Agent 9 (bestehendes Verhalten erhalten!)
- Bestehende Demo (Start: `printing`, `Torso_Benchy_v3.gcode`, 61,7 %, Slot 3 geladen, Ticks alle 2 s,
  Steuerbefehle) bleibt unverändert.
- Zusätzlich für Warteschlange:
  - `start_queue_job(self, filename: str, loaded_slot: int | None = None) -> None`: setzt Status
    `printing`, `_run_ticks = 0`, `_queue_job = {"filename": filename, "loaded_slot": loaded_slot}`;
    `_error = None`. `build_state` liefert dann Job mit `filename`, Fortschritt `min(98.0, 1.0 + 0.6*t)`
    (t = `_run_ticks`), `filament_used_mm = round(480.0 * progress / 100.0, 1)`, plausible Werte für
    Schicht/Zeit (aus Fortschritt abgeleitet, nie 0 als Ersatz), `material` = Material des geladenen Slots
    falls bekannt. Geladener Slot = `loaded_slot` (wenn gesetzt, sonst bisheriger).
  - `finish_job(self) -> None`: Status `finished`, `_queue_job = None`, `_error = None`; `build_state`:
    Job None, Betttemperatur simuliert abgekühlt (`actual = 30.0`, Ziel 0), Düse 40.0.
  - `fail_job(self) -> None`: Status `error`, `_error = PrinterError(code=None, message="Simulierter
    Druckfehler (Demo).")`, `_queue_job = None`; Job None.
  - `cancel` (bestehend) → Status `idle`, `_queue_job = None`, Job None.
  - `build_state`: `error=self._error` statt immer None.
  - Für den normalen Demo-Startjob bleibt `_job` alt (Torso-Benchy) unverändert; `_error` initial None.
  - Alle Demo-Werte bleiben im Frontend/API klar als Demo erkennbar (`source: "demo"`, `demo: true`).

## 5. Warteschlange (Agent 9)

### 5.1 `kobra/queue.py`
- `class QueueError(Exception)` `.message`, `.status_code` (Default 409).
- `class QueueService`:
  - `__init__(self, db, settings, controller, cloud, files, filament)` (`files: FileLibrary`,
    `filament` nur für `check_filament_for_slots`-Aufruf über Import).
  - `async def start(self) -> None` / `async def stop(self) -> None`: Loop alle 1.0 s `await self.tick()`;
    Fehler loggen, Loop läuft weiter. **Neustart-Sicherheit:** Beim Start `printing`/`paused`-Items prüfen:
    Loop erkennt beim ersten Tick, ob der Drucker noch druckt; ist er idle/fertig, wird gemäß
    Übergangsregeln verarbeitet. Ein `waiting_plate`-Item bleibt bestehen und blockiert weitere Starts,
    bis der Nutzer bestätigt. `queue_armed`/`queue_paused` kommen aus `settings` (Default aus).
  - `async def tick(self, state: PrinterState | None = None) -> None`: eine Runde der Statusmaschine
    (öffentlich für Tests). Alle Änderungen unter `asyncio.Lock`.
  - `async def overview(self) -> dict` (Queue-Objekt, siehe unten).
  - Mutationen (werfen `QueueError`, broadcasten danach):
    `add_item`, `reorder`, `skip`, `requeue`, `remove`, `update_item` (nur `slot_map`/`note` bei Status
    `queued`), `pause`, `resume`, `arm`, `disarm`, `plate_done`, `simulate_finished`, `simulate_failed`.
  - Broadcast: `await controller.bus.broadcast({...})` (`EventBus.broadcast` ist async, siehe `bus.py`).
    Ereignis: `{"type": "queue", "data": {"queue": <overview>}}`. Nur senden, wenn sich die Queue-Ausgabe
    geändert hat (Signaturvergleich) oder nach einer Mutation. Kein Broadcast aus dem Loop, wenn unverändert.
- **Queue-Objekt**:
  `{armed: bool, paused: bool, printer_ready: bool, printing_id: int|None, waiting_plate_id: int|None,
  next_id: int|None, demo: bool, plate_max_bed_temp_c: float, printer: {status, source, online, bed_actual,
  bed_target, error: str|None}, items: [item...]}`.
  Item: `{id, position, source, file_id, cloud_file_id, gcode_id, filename, status, slot_map: {str: int},
  slot_map_complete: bool, required: [...], check: {...}|None, error, note, created_at, started_at, ended_at,
  job_ref, attempts}`.
  `printer.bed_actual`/`bed_target` aus `state.temps.bed`; `printer.error` = `state.error.message` oder None.
- **Statusmaschine (tick)**:
  1. Zustand holen (`state` oder `await controller.get_state()`). Demo = `state.source == "demo"`.
  2. Aktives Item (`status in (printing, paused)`) suchen (aus DB; höchstens eines).
     - Drucker `printing`/`paused` und Job vorhanden: Item-Status = `paused` wenn Drucker pausiert, sonst
       `printing`. Weiter.
     - Drucker `finished`: Item → `waiting_plate`, `ended_at=now`, `error=None`, Broadcast.
       **Kein automatischer Start.** Freigabe nur über `plate-done`.
     - Drucker `error`: Item → `failed`, `error` = `state.error.message` oder „Drucker meldet einen Fehler.“,
       `ended_at=now`; Queue pausieren (`queue_paused = "1"`). Broadcast.
     - Drucker `idle`: Item → `failed`, `error="Druck wurde abgebrochen oder vom Drucker beendet."`,
       `ended_at=now`; Queue pausieren (`queue_paused = "1"`). Broadcast.
     - Drucker `offline`/`unknown` oder Quelle `none`: nicht sofort werten; in-memory Zähler
       (`_unreachable_since` je Item): nach 60 s ohne brauchbaren Status mit laufendem Druck → `failed`,
       `error="Drucker war nicht mehr erreichbar."`, Queue pausieren. Vorher nichts ändern.
  3. Kein aktives Item und kein `waiting_plate`-Item und `armed` und nicht `paused`:
     - Nur starten, wenn Drucker bereit ist: `state.online is True` (oder Demo), `state.status in ("idle",
       "finished")`, kein aktiver Fehler (`state.error` None oder `active is False`). Ein `state.job` bei
       `finished`/`idle` gilt **nicht** als laufender Druck (Nachtrag Audit: die Live-Telemetrie lässt
       `latest_project` oft stehen); als laufend zählt ein Job nur bei Status `printing`/`paused`.
       Sonst warten.
     - Erstes `queued`-Item nach `position` (dann `id`) wählen.
     - Frische Anforderungen:     `required = build_requirements(analysis)` des lokalen Files (für Demo-Queue-Start reicht `slot_map`;
       erster zugeordneter Slot wird geladener Slot) oder
       `required_json` des Cloud-Items (beim Hinzufügen aus Cloud-Metadaten: `[{paint_index: None,
       material, grams: filament_mm umgerechnet? Nein: Cloud liefert filament_mm; grams = None, mm = Wert}]`
       → Cloud-Item `required_json` = `[{paint_index: None, material: <material>, grams: None, mm: <filament_mm>}]`).
     - `check = await check_filament_for_slots(db, state, requirements_fuer_check)` (mm-Werte für
       Preflight in Gramm umrechnen mit `filament_calc.grams_to_mm`-Gegenrichtung, Material bekannt;
       sonst grams None). `check_json` aktualisieren.
     - Slot-Map prüfen: für jede Anforderung (Schlüssel = `str(paint_index)` wenn paint_index nicht None,
       sonst `"0"`; bei mehreren Anforderungen mit paint_index None → Schlüssel `"0"`, `"1"`, ... in
       Listenreihenfolge) muss ein Slot 1..4 in `slot_map` stehen, Duplikate erlaubt? Nein: jeder Slot
       darf nur einmal zugeordnet sein („Jeder Slot darf nur einmal zugeordnet werden.“). Fehlt Zuordnung:
       Item bleibt `queued`, `error = "Kein Slot zugeordnet."`, `check_json["start_error"]` setzen; kein Start,
       andere Items warten (strenge Reihenfolge). `update_item` mit neuer `slot_map` löscht `error` und
       `start_error`.
     - Demo: `controller.demo.start_queue_job(item.filename, loaded_slot=<erster zugeordneter Slot>)`,
       `await controller.broadcast_state()`. Live lokal: Bytes aus `files.file_path`, `slot_index_list` =
       `[slot-1 für jede Anforderung in Reihenfolge]` (nur wenn ACE/Slots vorhanden, sonst None — bei
       Demo immer Liste; live: ACE vorhanden wenn `state.ace` nicht None und Slots vorhanden), Aufruf
       `cloud.start_local_print(filename, data, slot_index_list)`. Live Cloud:
       `cloud.start_cloud_print(gcode_id, filename, slot_index_list)`.
     - Vor dem Aufruf: Item auf `printing`, `attempts += 1`, `started_at=now`, `ended_at=None`,
       `job_ref=f"queue:{id}:{attempts}"`, `error=None`. Schlägt der Start fehl (`CloudUnavailable`,
       `CloudCommandFailed`, `FileError`, andere): Item → `failed`, `error` = deutsche Meldung (bei
       CloudUnavailable „Keine Verbindung zur Anycubic Cloud.“), `ended_at=now`, Queue pausieren. Broadcast.
  4. Kein Start, wenn `waiting_plate` existiert (auch nicht nach `resume`/`arm`).
- **API** (`kobra/api/queue.py`, Präfix `/api/queue`, Service `request.app.state.queue`):
  - `GET /api/queue` → Queue-Objekt.
  - `POST /api/queue/items` Body `{file_id?: int|null, cloud_file_id?: int|null, slot_map?: {str: int}, note?: str}`:
    genau eine Quelle (sonst 400 „Bitte Datei oder Cloud-Datei angeben.“); lokal: Datei muss existieren
    (404 „Datei nicht gefunden.“) und Analyse haben (400 „Datei ist noch nicht analysiert.“); Cloud: Datei
    aus `cloud_files_cache` (sonst 404 „Cloud-Datei nicht gefunden. Bitte Cloud-Bibliothek aktualisieren.“);
    Duplikat aktiver Eintrag (gleiche Quelle+ID, Status queued/printing/paused/waiting_plate) → 409
    „Dieser Auftrag ist bereits in der Warteschlange.“; `filename` aus Datei/Cloud; `slot_map` validieren
    (Schlüssel Strings, Werte int 1..4, keine doppelten Slots → 400 „Ungültige Slot-Zuordnung.“);
    Vorschlag wenn `slot_map` fehlt: eine Anforderung und genau ein geladener Slot → `{key: loaded_slot}`;
    sonst leer. `required_json`, `check_json` (via `check_filament_for_slots` mit aktuellem State)
    berechnen, `position = max(position)+1`, Status `queued`, einfügen; Antwort 201 `{item, queue}`.
  - `PUT /api/queue/items/{id}` Body `{slot_map?, note?}` nur Status `queued` (409 „Nur wartende Aufträge
    können geändert werden.“); setzt `slot_map_json`, löscht `error`/`start_error`; Antwort `{item, queue}`.
  - `PUT /api/queue/order` Body `{ids: [int...]}`: muss exakt die IDs der `queued`-Items (Menge) sein,
    sonst 409 „Die Reihenfolge passt nicht zur Warteschlange.“; Positionen der queued-Items in dieser
    Reihenfolge neu vergeben (aufsteigend, bestehende relative Positionen zu nicht-queued Items erhalten:
    einfachste korrekte Variante: queued-Items erhalten Positionen `max_pos+1, max_pos+2, ...` in neuer
    Reihenfolge); Antwort `{queue}`.
  - `POST /api/queue/items/{id}/skip`: nur `queued` (409 „Nur wartende Aufträge können übersprungen werden.“);
    ans Ende der queued-Liste (Position `max+1`); Antwort `{item, queue}`.
  - `POST /api/queue/items/{id}/requeue`: nur `done|failed|cancelled` (409 „Dieser Auftrag kann nicht
    wieder eingereiht werden.“); auf `queued`, `error=None`, `started_at=None`, `ended_at=None`,
    `job_ref=None`, Position ans Ende, Check neu berechnen; Antwort `{item, queue}`.
  - `DELETE /api/queue/items/{id}`: `printing`/`paused` → 409 „Laufender Auftrag kann nicht entfernt werden.“;
    sonst löschen; Antwort `{ok: true, message: "Auftrag entfernt.", queue}`.
  - `POST /api/queue/pause` → paused=True; `POST /api/queue/resume` → paused=False (löst im nächsten Tick
    Start aus, wenn Bedingungen passen; kein Start bei waiting_plate); jeweils `{queue}`.
  - `POST /api/queue/start` → paused=False, armed=True; ohne queued-Items 409 „Keine Aufträge in der
    Warteschlange.“; Antwort `{queue}`. `POST /api/queue/stop` → armed=False (laufender Druck bleibt);
    Antwort `{queue}`.
  - `POST /api/queue/plate-done` Body `{confirm: true}`: `confirm is not True` → 400 „Bitte bestätigen,
    dass die Druckplatte gereinigt ist.“; kein `waiting_plate`-Item → 409 „Kein Auftrag wartet auf die
    Druckplatte.“; Drucker nicht bereit (online nicht True, Status nicht idle/finished, Status
    printing/paused, aktiver Fehler) → 409 „Drucker ist nicht bereit.“ (mit Grund, z. B. „Drucker meldet
    einen Fehler.“, „Druck läuft noch.“). Ein hängendes `state.job` bei finished/idle blockiert nicht
    (Nachtrag Audit); Betttemperatur: `state.temps.bed.actual` bekannt und > `plate_max_bed_temp_c` →
    409 „Druckplatte noch zu heiß (X °C, maximal Y °C).“; unbekannt (None) → 409 „Bett-Temperatur unbekannt
    – Freigabe nicht möglich.“. Dann: `waiting_plate`-Item → `done`, `ended_at=now`, `error=None`;
    `started_item_id=None`; wenn `armed` und nicht `paused` → im selben Aufruf versuchsweise nächstes
    Item starten (über `tick`-Startlogik; Ergebnis `started_item_id` oder None). Antwort
    `{ok: true, message: "Druckplatte freigegeben.", done_item_id, started_item_id, queue}`.
  - Demo-only: `POST /api/queue/items/{id}/simulate-finished` und `.../simulate-failed`: nur wenn
    `state.source == "demo"`, sonst 403 „Nur im Demo-Modus verfügbar.“; Item muss `printing`/`paused` sein
    (409 „Dieser Auftrag wird nicht gedruckt.“); `controller.demo.finish_job()` bzw. `.fail_job()`,
    `await controller.broadcast_state()`, `await tick()`; Antwort `{queue}`.
  - Deutsche Fehlermeldungen über `QueueError` → `HTTPException(status_code, detail=message)`.
- **Mit dem Filament-Tracker**: Queue-Items senden keinen Verbrauch; der Filament-Tracker bucht anhand der
  Telemetrie (Demo-Job hat `filament_used_mm`, Demo-Loaded-Slot = zugeordneter Slot). Nach `finish_job`
  (Demo: Status `finished`) bzw. Live `finished` bucht der Filament-Tracker den Job als `finished`; der
  Queue-Tick setzt parallel das Item auf `waiting_plate`. Reihenfolge egal, solange `state.status ==
  "finished"` für beide sichtbar bleibt, bis der Nutzer `plate-done` bestätigt. **Wichtig:** `plate-done`
  ändert den Druckerzustand nicht (Demo bleibt `finished` bis zum nächsten Start); erst der Start des
  nächsten Auftrags setzt Demo wieder auf `printing`.

### 5.2 Tests Agent 9
`test_gcode_analysis.py` (Metadaten, paint_info, Cura-Fallback, G-Code-Temperaturen, Thumbnail PNG/JPEG/
ungültig, abgeleitete Gramm, build_requirements, kaputte Datei), `test_cloud_files.py` (neue Methoden mit
Fake-API/Fake-Printer oder gemocktem Worker; `_require_cloud` ohne MQTT; Fehlerfälle; bestehende
Cloud-Tests müssen grün bleiben), `test_demo.py` (Queue-Job-Start/Finish/Fail/Cancel, bisheriges Verhalten),
`test_files.py` (Upload-Validierung, Duplikat, Analyse, Vorschau, Löschen mit Queue-Sperre, Demo-Cloud),
`test_queue.py` (Hinzufügen, Duplikat, Reihenfolge, Skip, Requeue, Entfernen, Statusmaschine mit
Fake-Controller/Demo: Start nur wenn idle, finished → waiting_plate, kein Auto-Start, plate-done mit
confirm/Bett-Temp/Fehler, Cancel → failed + pausiert, Fehler → failed + pausiert, Neustart mit
printing-Item, fehlende Slot-Map blockiert, Cloud-Fehler → failed + pausiert). Für API-Tests
`request.app.state.files/queue/filament` mit Test-App bzw. vorhandene `client`-Fixture in `conftest.py`
prüfen und ggf. lokal in der Testdatei eine App mit eingehängten Routern bauen (Lead verdrahtet `main.py`).

## 6. Frontend

Allgemein: klassisches JS wie bestehende Ansichten (`(function(){ "use strict"; var KOBRA = window.KOBRA;
var view = { id, mount(el, ctx), unmount() }; KOBRA.registerView(view); })();`), `ctx.api.get/post/put/del`,
`ctx.onEvent/offEvent`, `ctx.onState/offState`, `ctx.toast`, `ctx.navigate`, `ctx.fmt`, `ctx.state`.
Alle Nutzertexte mit `esc()` maskieren; Farben nur nach Hex-Prüfung als `style` verwenden; keine
Token/Geheimnisse; Demo-Kennzeichnung „Demo“ überall dort, wo Daten simuliert sind (`source === "demo"`).
Keine Bedienelemente ohne Funktion. Buttons während laufender Anfrage deaktivieren, Fehler als Toast
(deutsche Meldung aus `detail`). F5-freundlich: Ansichten bleiben beim Neuladen nutzbar.

### 6.1 F1: `views/filament.js` (`id: "filament"`), `views/ace.js` (`id: "ace"`), `assets/filament.css`
- **filament.js** („Filamentlager“):
  - Kopf mit Kennzahlen aus `GET /api/filament/overview`: Anzahl Spulen, aktive Spulen, niedrige Restmengen
    (`low`), Summe bekannter Restmengen („unbekannt“, wenn `null`), Demo-Hinweis.
  - Spulenliste (Tabelle/Karten): Code, Farbe (Farbfeld aus `color_hex`), Material, Hersteller, Restmenge
    mit Quelle („manuell“/„berechnet“/„unbekannt“), Prozent, Status, Lagerort, Kosten; Aktionen:
    Bearbeiten, Rest setzen, Trocknen, Verbrauch buchen, Verlauf/Details, QR anzeigen, Löschen
    (mit Bestätigung). „Neue Spule“-Formular (Material Pflicht, Farbe mit Farbwähler + Hex-Feld,
    Netto-Gewicht, Restmenge optional, Preis/kg optional, Kaufpreis, Hersteller, Lagerort, Fach, Charge,
    Notizen, multi_color/color_style). Formularfehler direkt anzeigen, Serverfehler als Toast.
  - Detailbereich (Dialog/Karte): Restmengenverlauf (`usage`), Trocknungen (`dryings`), Vorschlag
    `suggested_drying` („45 °C, 6 h“ + Hinweis bei Clamp „auf 55 °C begrenzt (ACE Pro Gen 1)“), QR-Bild
    (`qr_url`), Code groß, Link der QR-URL als Text. „Trocknen buchen“ mit Temp/Dauer/Notiz.
  - Filter: Suche (Code, Material, Farbe, Hersteller, Lagerort), „nur aktive“, „nur niedrige“.
  - Deep-Link `#/filament?spool=SP-0001`: beim Mounten `location.hash` auf `spool=` prüfen, Filter setzen
    und Spule öffnen, sobald Daten geladen sind.
  - Slots-Kurzübersicht (4 Karten) mit zugewiesenem Spool, Live-Material/Farbe, Restmenge, Warnung bei
    `mismatch` („Zuordnung weicht ab: …“) und Hinweis „Restmenge berechnet – ACE wiegt nicht.“.
  - Düsenverschleiß-Karte: Typ, Durchmesser, Gesamt g, abrasiv g, Fortschritt gegen 1000 g (weich),
    Warnung ab 1000 g abrasiv („Weicher Richtwert erreicht – Düse prüfen.“), Hinweis auf eigene Zähler seit
    Einrichtung, letzte Wechsel (`resets`), Aktionen: Düse wechseln (Typ/Durchmesser, Zähler zurücksetzen)
    und „Zähler zurücksetzen“ mit Bestätigung und optionaler Notiz.
  - Letzte Verbrauchsbuchungen (`GET /api/filament/usage?limit=20`) und letzte Drucke (`/jobs?limit=10`) mit
    Status, Slot-Aufteilung und Hinweis „nicht gebucht“, wenn `charged` false.
  - Aktualisierung nach Aktionen und bei `ctx.onState` (gedrosselt, z. B. max. alle 5 s), nicht bei jedem Tick
    das ganze DOM neu bauen (Eingabefelder nicht verlieren).
- **ace.js** („ACE“): ersetzt Platzhalter. Zeigt 4 Slots aus `GET /api/filament/overview` (Live-Werte aus
  `ctx.state.printer.ace` bevorzugt über WS-State, falls vorhanden): Slot, Live-Material/Farbe, geladen,
  Restmenge (Live + zugewiesener Spool), Zuordnung „Spool wählen“ (Dropdown aktiver Spulen +
  „Keine Zuordnung“, `PUT /api/filament/slots/{n}`), Mismatch-Warnung, Trocknungsstatus aus State
  (`ace.drying`), Hinweis ACE Pro Gen 1 max. 55 °C. Steuerung Zuführen/Zurückziehen/Trocknung/Auto-Refill
  nutzt die bestehenden Endpunkte `/api/control/ace` (Aktionen und Validierung wie in `views/control.js`
  nachsehen: `feed`, `feed_finish`, `retract`, `auto_feed`, `drying_start`, `drying_stop`; Bestätigung vor
  Trocknung; Temperatur auf 55 °C begrenzen und anzeigen; Demo-Kennzeichnung). Keine erfundenen Befehle;
  nicht getestete Funktionen (Auto-Refill) als „ungetestet“ kennzeichnen. Button „Zum Filamentlager“.
- `assets/filament.css`: eigenständige Styles für beide Ansichten (Karten, Tabellen, Farbfelder, Dialoge,
  QR, Düsenbalken), nutzt vorhandene CSS-Variablen aus `styles.css` (Farben/Schrift/Abstände falls
  definiert; sonst neutrale dunkle Werte passend zum Bestand). Mobiltauglich (einspaltig < 900 px).

### 6.2 F2: `views/files.js` (`id: "files"`), `views/queue.js` (`id: "queue"`), `assets/library.css`
- **files.js** („Dateibibliothek“):
  - Upload: Datei wählen (input type=file, `accept=".gcode"`), max. 100 MB Hinweis, Upload per
    `fetch("/api/files/upload?filename=" + encodeURIComponent(file.name), {method:"POST", body: file})`
    (roher Body; `ctx.api` hat evtl. keinen Roh-Upload → `fetch` direkt nutzen, Fehlertext aus `detail`
    auslesen), Fortschritt grob „Wird hochgeladen …“ (kein Fake-Prozentbalken), Ergebnis Toast
    („Datei gespeichert.“ / „Datei ist bereits vorhanden.“).
  - Lokale Dateien: Karten/Liste mit Vorschaubild (`preview_url`, `onerror` ausblenden), Name, Größe
    (`fmt.bytes` falls vorhanden, sonst eigene Formatierung), Upload-Datum, Material(ien), Gramm/mm,
    Druckzeit, Schichten, Temperaturen, Maße, Warnungen der Analyse, Fehler `analysis_error`, Buttons:
    Details (Analyseübersicht + `requirements`), Neu analysieren, In Cloud hochladen (nur live/Cloud
    verfügbar; Demo deaktiviert mit Titel „Im Demo-Modus nicht verfügbar.“), Löschen (Bestätigung),
    „In Warteschlange“ (navigiert zu `#/queue?add=local:<id>`).
  - Cloud-Bibliothek: Button „Aktualisieren“ (`GET /api/files/cloud?refresh=1`), Liste mit Thumbnail
    (nur https-URLs als `img.src` verwenden, sonst Platzhalter), Name, Größe, Material, Schätzdauer,
    Filament mm, Maße, Buttons: „In Warteschlange“ (`#/queue?add=cloud:<cloud_file_id>`), „Löschen“
    (Bestätigung; live). Ist Cloud nicht verfügbar: ehrlicher Hinweis mit Meldung, keine Fake-Daten.
    Demo: Hinweis „Demo-Modus: Keine Cloud-Bibliothek.“.
  - Demo: lokale Dateien/Upload/Analyse funktionieren normal (Kennzeichnung „Demo“ über Header-Ribbon
    und Hinweis in der Ansicht, dass nur Cloud-Aktionen simuliert fehlen). Kein erfundener Cloud-Inhalt.
- **queue.js** („Warteschlange“):
  - Kopf: Status („Bereit“, „Wartet auf Druckplatte“, „Pausiert“, „Läuft: <Datei>“), Schalter
    „Warteschlange starten“ / „Stoppen“ (`/api/queue/start|stop`), „Pausieren“/„Fortsetzen“
    (`/api/queue/pause|resume`), Hinweis „Der nächste Auftrag startet nie automatisch nach Druckende –
    erst nach deiner Freigabe der Druckplatte.“, Druckerstatus-Zeile (Status, Bett-Temperatur, Fehler),
    Demo-Kennzeichnung.
  - Freigabe-Banner, sobald `waiting_plate_id` gesetzt: großer Button „Druckplatte gereinigt – nächsten
    Auftrag starten“ mit Bestätigungsdialog („Nur bestätigen, wenn die Druckplatte sauber und frei ist.“);
    `POST /api/queue/plate-done {confirm:true}`; zeigt Bett-Temperatur und `plate_max_bed_temp_c`; bei
    Fehlermeldung (zu heiß/unbekannt) Toast + Banner bleibt.
  - Auftragsliste in Reihenfolge: Nummer, Dateiname, Quelle („Lokal“/„Cloud“), Status-Pille (deutsch:
    wartet, druckt, pausiert, wartet auf Druckplatte, erledigt, fehlgeschlagen, abgebrochen), Materialbedarf
    mit Slot-Zuordnung (Dropdowns 1–4 je Anforderung, Änderung via `PUT /api/queue/items/{id}` bei
    `queued`), Filament-Prüfung `check.items` (ok/warnung/mangel mit Text, Alternativen anzeigen),
    Fehlertext, Notiz, Versuche. Aktionen je Status: hoch/runter (`PUT /order`), überspringen (`skip`),
    entfernen (nicht bei printing/paused), erneut einreihen (`requeue` bei done/failed/cancelled).
  - Demo-Zusatz bei `printing`/`paused`: Buttons „Demo: Druck beendet“ (`simulate-finished`) und
    „Demo: Druckfehler“ (`simulate-failed`) — nur wenn `queue.demo === true`, klar als Demo markiert.
  - Deep-Link `#/queue?add=local:<id>` bzw. `?add=cloud:<id>`: beim Mounten Auftrag mit Vorschlags-Slot-Map
    hinzufügen (`POST /api/queue/items`), Ergebnis Toast, Hash bereinigen (`#/queue`). Wenn kein Slot
    zugeordnet werden kann, erscheint der Auftrag mit Fehler „Kein Slot zugeordnet.“ und der Nutzer wählt
    den Slot in der Liste.
  - Live-Aktualisierung über `ctx.onEvent` für `msg.type === "queue"` (`msg.data.queue`), zusätzlich beim
    Mounten `GET /api/queue`; Fallback-Polling alle 5 s nur wenn kein WS-Event kam. Beim Neuaufbau keine
    offenen Dropdowns/Toasts zerstören (nur Liste rendern).
- `assets/library.css`: eigenständige Styles für beide Ansichten, gleiche Designsprache wie Bestand
  (dunkle Karten, Pills, Buttons), mobiltauglich.

## 7. Lead-Integration (nach Agenten)
- `main.py`: `FilamentService(db, settings)`, `FileLibrary(db, settings, cloud)`, `QueueService(db,
  settings, controller, cloud, files, filament)`; `app.state.filament/files/queue`; im Lifespan nach
  `controller.start()`: `await filament.start(controller)` (Service holt State selbst), `await queue.start()`;
  beim Beenden zuerst `await queue.stop()`, `await filament.stop()`, dann `controller.stop()`,
  `camera.shutdown()`, `db.close()`. Router `api.filament`, `api.files`, `api.queue` einhängen (vor dem
  Frontend-Mount). Demo-Erkennung: Services fragen `await controller.demo_mode_enabled()` bzw. State.
- `index.html`: CSS-Links `filament.css`, `library.css`; Scripts `views/filament.js`, `views/ace.js`,
  `views/files.js`, `views/queue.js` vor `app.js` laden.
- `NOTICE.md`: Hinweis auf übernommene Formeln aus hass-anycubic (GPL-3.0) in `filament_calc.py`.
- Danach: `pytest tests -q`, `node --check`, Demo-Server starten und Ansichten im Browser prüfen,
  Plan aktualisieren, ein Audit (`freebuff-auditor`).

## 8. Bewusst NICHT gebaut (ehrlich dokumentieren)
- Kein eigener Cloud-Slicer, kein Drucken lokaler Drucker-Dateien/USB-Dateien über die Cloud (ungetestet).
- Kein Umbenennen von Cloud-Dateien (keine Bibliotheksfunktion bekannt), kein Löschen von Dateien auf dem
  Drucker.
- Keine Stromkosten (Drucker liefert keine Messung), kein NFC, keine Benachrichtigungen, kein
  Wartungsplaner, keine Historie-/Statistik-Ansicht (Welle 5).
- Keine automatische Slot-Zuordnung bei Mismatch (nur Warnung), keine automatische Restmengen-Korrektur
  ohne bekannte Slot-Zuordnung.
- Auto-Refill bleibt „ungetestet“ (nur vorhandener Steuerbefehl aus Welle 3).
- ACE 2 Pro: nicht unterstützt/ungetestet (Modellprüfung wie Welle 3).
