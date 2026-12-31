# KOBRA S1 CONTROL CENTER – Architektur Welle 3 (Gerät: Live-Daten, Steuerung, Kamera)

Stand: 29.12.2026
Ergänzung zum Vertrag aus Welle 2 (`app/ARCHITEKTUR.md`). Alles aus Welle 2
gilt weiter. Dieses Dokument ist der verbindliche Vertrag zwischen Backend,
Frontend und Kamera für Welle 3 (Stufe 1 – Kern).

## Regeln (gelten unverändert)

- Veröffentlichung: Das Projekt steht als öffentliches Repository auf GitHub.
  In Welle 3 galt noch „kein GitHub-Upload“. Nichts auf dem Pixel installieren
  oder ändern.
- Keine Tokens in Logs, Antworten, HTML oder JavaScript. Kamera-Zugangsdaten
  (Agora/KVS) sind kurzlebig und erscheinen nie in Logs oder Antworten an
  andere Clients; sie bleiben im Server.
- Demo-Modus: Standard AUS, nur bewusst einschaltbar, überall klar als „Demo“
  bzw. „simuliert“ gekennzeichnet. Demo-Befehle wirken nur auf die Simulation
  und antworten mit „Demo: … (simuliert).“.
- Nichts erfinden: unbekannte Werte sind `null`, nie 0. Keine nicht
  funktionierenden Bedienelemente. Nicht belegte Funktionen werden nicht
  gebaut (siehe „Nicht in Welle 3“).
- Keine rohen G-Code-Befehle aus dem Browser. Jeder Steuerbefehl ist ein
  fester, geprüfter Befehl mit festen Grenzwerten; Prüfung im Backend.
- Portabel: keine festen IPs, Pfade oder Zugangsdaten. Alles über `KOBRA_*`.
- Sprache Deutsch, 24-h-Zeit, °C, dunkles Design.

## Schema-Erweiterungen `PrinterState` (alle neuen Felder optional, Default `null`)

```jsonc
{
  "job": {
    // bisherige Felder unverändert, zusätzlich:
    "material": "PLA",                 // aus filament_types, sonst null
    "layer_height_mm": 0.2,
    "dimensions_mm": [60.0, 40.0, 28.0],
    "estimated_total_min": 300.0       // geschätzte Gesamtdauer, sonst null
  },
  "speed": {
    "mode": "Standard",
    "pct": 100,
    "available_modes": [               // nur wenn der Drucker/Job sie meldet, sonst null
      {"mode": 0, "title": "Quiet"},
      {"mode": 1, "title": "Standard"},
      {"mode": 2, "title": "Sport"}
    ]
  },
  "ace": {
    // bisherige Felder unverändert, zusätzlich:
    "auto_feed": false,                // null = unbekannt
    "drying": {                        // null = keine Trocknungsdaten
      "active": false,
      "target_temp": 45,
      "remaining_min": 0,
      "total_min": 360
    }
  }
}
```

Pydantic-Modelle in `app/backend/kobra/schemas.py`:
- `SpeedModeOption(mode: int, title: str)`
- `Speed`: + `available_modes: list[SpeedModeOption] | None = None`
- `Drying(active: bool = False, target_temp: int | None = None, remaining_min: int | None = None, total_min: int | None = None)`
- `Ace`: + `auto_feed: bool | None = None`, `drying: Drying | None = None`
- `Job`: + `material`, `layer_height_mm`, `dimensions_mm`, `estimated_total_min` (alle optional)

Die Demo-Datenquelle (`demo.py`) füllt die neuen Felder mit simulierten Werten:
`job.material="PLA"`, `layer_height_mm=0.2`, `dimensions_mm=[60.0, 40.0, 28.0]`,
`estimated_total_min=300`; `speed.available_modes` mit Quiet/Standard/Sport
(Schätzwerte, als Demo gekennzeichnet; Demo-Tempo-Prozente 70/100/130);
`ace.auto_feed=False`; `ace.drying={active:false, target_temp:45, remaining_min:0, total_min:360}`.

## Live-Telemetrie: `app/backend/kobra/telemetry.py` (Agent 6)

Reine Funktion `build_live_state(printer, connection: Connection) -> PrinterState`
(plus kleine Helfer). `printer` ist ein `AnycubicPrinter`-Objekt aus
`anycubic-cloud-api` 0.4.44 (oder `None`). Alle Zugriffe über `getattr(..., default)`
und in try/except je Abschnitt, damit ein fehlendes Feld nie die ganze
Antwort abbricht. Quelle der Feldnamen: `anycubic-cloud-api` (`printer.py`,
`printer_properties.py`, `project.py`).

- `source="live"`, `connection` wie übergeben.
- `printer is None`: `online=None`, `status="unknown"`, alles andere Default/null.
- `online`: `None` wenn `printer.device_status is None`, sonst `bool(printer.printer_online)`.
  `online is False` ⇒ `status="offline"`.
- Projekt: `p = printer.latest_project` (kann `None` sein).
- Fehler: `code = printer.latest_error_code`; `message = printer.latest_error_message or printer.latest_error_description`
  (Beschreibung aus Anycubics Tabelle via Bibliothek; Text ist englisch, wie geliefert).
  `error = None`, wenn `code is None`. `active = True`, wenn ein Code vorliegt
  UND das Projekt pausiert (`print_is_paused`) oder fehlgeschlagen ist
  (`print_failed`); sonst `active = False` („letzter Fehler“). Immer `PrinterError(code=..., message=..., active=...)`.
- `status`:
  1. offline (siehe oben) → `"offline"`
  2. Fehler aktiv → `"error"`
  3. `p.print_is_paused` → `"paused"`
  4. `p.print_in_progress` → `"printing"` (auch Vorheizen/Leveling/Download)
  5. `p.print_failed` und Fehlercode vorhanden → `"error"`
  6. `p.print_complete` → `"finished"`
  7. sonst → `"idle"` (online, kein laufender Job) bzw. `"unknown"` ohne Statusinfos
- `job`: nur wenn `p` existiert und `p.name` nicht leer; sonst `None`.
  - `filename = p.name`
  - `progress_pct = p.progress_percentage` (0..100)
  - `layer_current = p.print_current_layer` (>0 sonst `None`), `layer_total = p.print_total_layers` (>0 sonst `None`)
  - `z_height_mm`: `axis_position.z` falls eine Achsenposition vorliegt, sonst `None` (keine laufende Z-Position erfinden)
  - `time_elapsed_min = p.print_time_elapsed_minutes`, `time_remaining_min = p.print_time_remaining_minutes`
  - `eta`: `p.print_approximate_completion_time` (Unix-Sekunden) → lokale ISO-Zeit `datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")`; `None` wenn `None`/0
  - `preview_url = printer.latest_project_image_url` (nur http/https-URLs, sonst `None`)
  - Details aus `printer.latest_project_job_details` (Dict, siehe `project.py:job_details_object`):
    `material` = `" / ".join(filament_types)` falls Liste; `layer_height_mm` = `layer_height`;
    `dimensions_mm` = `model_size_mm` (nur wenn Liste mit Zahlen); `estimated_total_min` = `print_total_time_minutes` (>0 sonst `None`).
- Temperaturen:
  - `nozzle.actual = printer.curr_nozzle_temp`, `nozzle.target = printer.latest_project_target_nozzle_temp`
  - `bed.actual = printer.curr_hotbed_temp`, `bed.target = printer.latest_project_target_hotbed_temp`
  - ACE: `box = printer.primary_multi_color_box`; `ace.actual = box.current_temperature` (nur wenn `box` existiert, sonst `None`); `ace.target = box.drying_status.target_temperature` wenn Trocknungsobjekt existiert, sonst `None`.
  - `humidity`: `box.humidity` nur wenn Wert vorhanden und `> 0`; sonst `None` (ACE Pro liefert 0 = kein Sensor).
- Lüfter: `part = printer.fan_speed_pct`, `aux = printer.aux_fan_speed_pct`, `ace = printer.box_fan_level` (jeweils `int` oder `None`; im Leerlauf oft `None`).
- Geschwindigkeit: `mode = printer.latest_project_print_speed_mode_string`;
  `pct = printer.print_speed_pct` (Fallback `printer.latest_project_print_speed_pct`);
  `available_modes` aus `printer.latest_project_available_print_speed_modes_data_object`:
  Liste von `{"description": ..., "mode": ...}` → `SpeedModeOption(mode=int(x["mode"]), title=str(x["description"]))`;
  `None`, wenn Liste leer/fehlt. `speed = None`, wenn `mode`, `pct` und `available_modes` alle `None` sind.
- Licht: `printer.light_is_on` nur wenn `printer.has_controllable_light`, sonst `None`.
- ACE (`printer.primary_multi_color_box`):
  - Modellname über `model_id`: `40001 → "ACE Pro Gen 1"`, `40002 → "ACE 2 Pro"`, sonst `"ACE (Modell unbekannt)"`. `model_id` mit ausgeben.
  - Slots: nur `box.slots` (nichts erfinden). Pro Slot:
    - `index = slot.slot_index + 1`
    - `present = slot.spool_present` (edit_status != 2)
    - nur wenn `present`: `material = slot.material_type`, `color_hex = slot.color_hex`, `multi_color = bool(slot.is_multi_color)`; sonst Material/Farbe `None`, `multi_color=False`.
    - `loaded`: `bool(present)` und `slot_index == printer.primary_multi_color_box_loaded_slot` (0-basierter aktiver Slot der Bibliothek, beachtet S1-Sonderregel und ACE-2-Pro-Regel). Sonst `False`.
    - `color_name = None` (keine erfundenen Farbnamen bei Live-Daten).
    - `remaining_g = None`, `remaining_pct = None`, `remaining_source = None` (Spulenlager/Rechnung kommt in Welle 4).
    - `percent_from_device`: `float(slot.consumables_percent)` nur wenn vorhanden und `> 0`, sonst `None`.
  - `auto_feed = bool(box.auto_feed)` wenn `box` existiert, sonst `None`.
  - `drying`: aus `box.drying_status` (kann `None` sein) → `Drying(active=bool(d.is_drying), target_temp=d.target_temperature, remaining_min=d.remaining_time, total_min=d.total_duration)`; `None` ohne Trocknungsobjekt.
  - Kein ACE (`box is None`) ⇒ `ace = None`.
- Firmware: `Firmware(printer=..., ace=...)`:
  - Drucker: `printer.fw_version.firmware_version` (leer → `None`)
  - ACE: `printer.primary_multi_color_box_fw_firmware_version`
  - Beide `None` ⇒ `firmware = None`.
- `light`: siehe oben.
- `source` bleibt `"live"`.

Tests (`tests/test_telemetry.py`): mindestens mit `SimpleNamespace`-Attrappen für alle Pfade
(offline, idle, printing, paused, Fehler aktiv/letzter, ACE Pro Gen 1 mit 4 Slots und
leerem Slot, ACE 2 Pro mit model_id 40002, kein ACE, Trocknung aktiv, kein Projekt)
und ein Test mit echten Bibliotheksklassen (`AnycubicMultiColorBox`, `AnycubicProject`,
`AnycubicPrinter` aus JSON oder Konstruktor), der die Attributnamen gegen 0.4.44 absichert.

## Cloud-Dienst `app/backend/kobra/cloud.py` (Agent 6)

Bestehende Aufgaben bleiben. Neu:

- `CloudSnapshot` bekommt `epoch: int = 0` (Zähler, der bei jedem `start()` und
  `stop()` hochzählt; für Rücksetzen der Homing-Erinnerung).
- Nach `list_my_printers`: ersten Drucker als `run.printer` merken (Kobra S1).
  Nach jedem MQTT-Update (`mqtt_callback_printer_update`) und nach Verbinden
  (`_subscribed`) den Live-Zustand neu bauen:
  `PrinterState = telemetry.build_live_state(printer, connection)` unter Lock
  in `self._live_state` ablegen. `connection` aus dem aktuellen Snapshot
  (`connected`, mqtt, last_update). Zusätzlich Kamera-Info unter Lock merken:
  `{"available": getattr(printer, "has_peripheral_camera", None),
    "streaming": getattr(printer, "camera_is_streaming", None),
    "push_state": getattr(printer, "camera_push_state", None)}`.
- Einmal nach dem MQTT-Abonnement (nicht bei jeder Nachricht) Abfragen senden:
  `api.send_order_query_peripherals(printer)`, `api.send_order_get_light_status(printer)`,
  `api.multi_color_box_get_info(printer)`; Fehler nur debuggen, ohne Token.
- `snapshot()` unverändert (`state/message/mqtt/last_update/epoch`).
- `live_state() -> PrinterState | None` (letzter gebauter Zustand, unter Lock).
- `camera_info() -> dict[str, Any] | None`.
- `set_on_change` bleibt; `on_change` wird bei Status- UND Telemetrie-Änderungen gerufen.
  Häufigkeit wird im Controller gebündelt (siehe unten), nicht im Cloud-Dienst.
- Befehlsausführung im Worker-Loop (Bibliothek gehört in ihren Thread):
  ```python
  class CloudUnavailable(Exception): ...      # kein ok/MQTT verbunden
  class CloudCommandFailed(Exception): ...    # Befehl abgelehnt/Fehler; .message deutsch
  async def execute(self, command: str, **params) -> Any
  async def open_camera_credentials(self) -> Any   # Credentials-Objekt der Bibliothek
  ```
  `execute` erlaubt NUR diese internen Befehle (Whitelist, keine freie Auswahl):
  `pause`, `resume`, `cancel`, `set_temperature_idle`, `set_nozzle_temp_print`,
  `set_bed_temp_print`, `set_fan`, `set_speed_mode`, `set_light`, `axis_move`,
  `axis_home`, `axis_home_all`, `disengage`, `ace_feed`, `ace_feed_finish`,
  `ace_retract`, `ace_auto_feed`, `ace_drying_start`, `ace_drying_stop`.
  Zuordnung (Bibliothek 0.4.44, Namen geprüft):
  - `api.pause_print(printer)`, `api.resume_print(printer)`, `api.cancel_print(printer)`
  - `printer.set_target_temperature(target_nozzle_temp=..., target_hotbed_temp=...)`
  - `printer.change_print_setting_target_nozzle_temp(new_temperature)` / `..._hotbed_temp(...)`
  - `printer.set_fan_speed(**{key: pct})` mit `key ∈ fan_speed_pct | aux_fan_speed_pct | box_fan_level`
  - `printer.change_print_setting_speed_mode(new_speed)`
  - `api.set_printer_light(printer, light_on=bool)`
  - `printer.move_axis(axis=1|2|3|4, move_type=0|1|2, distance=...)`, `printer.home_axis(axis=3|4)`
  - `printer.disengage_motors()`
  - `api.multi_color_box_feed_filament(printer, slot_index=slot, box_id=0, finish=False|True)`
  - `api.multi_color_box_retract_filament(printer, box_id=0)`
  - `api.multi_color_box_set_auto_feed(printer, enabled=bool, box_id=0)`
  - `api.multi_color_box_drying_start(printer, duration=min, target_temp=°C, box_id=0)`
  - `api.multi_color_box_drying_stop(printer, box_id=0)`
  - `axis_home_all`: erst `printer.home_axis(axis=4)`, dann warten bis
    `axis_is_moving`/`is_busy` aus ist: bis zu 30 s alle 1 s
    `api.printer_info_for_id(printer.id, update_object=printer)`; danach `printer.home_axis(axis=3)`.
  Rückgabe der Bibliothek: Bei `None` oder Exception → `CloudCommandFailed` mit deutscher
  Meldung („Der Drucker hat den Befehl nicht angenommen.“), Details nur ohne Token geloggt.
  Timeout pro Befehl 15 s (axis_home_all 45 s). `open_camera_credentials` ruft
  `api.send_anycubic_camera_open_order(printer=printer)` im Worker-Loop; `None` ist kein Fehler
  (CameraManager entscheidet die Meldung).
- `stop()` setzt Live-Zustand und Kamera-Info auf `None` zurück.

## Controller `app/backend/kobra/controller.py` (Agent 6)

- `get_state` für Live: `snap.state == "none"` → `empty_state()`;
  sonst `cloud.live_state()` wenn vorhanden (Verbindung darin aktuell halten),
  sonst wie bisher `PrinterState(source="live", status="unknown", connection=...)`.
- `_cloud_changed`: nicht mehr bei jeder MQTT-Nachricht `setup`+`state` senden.
  - `setup` nur senden, wenn sich `(state, message, mqtt)` geändert hat.
  - `state` bündeln: sofort senden, wenn seit letzter Sendung ≥ 0,3 s; sonst einen
    einzelnen verzögerten Broadcast (0,3 s) vormerken. Heartbeat alle 10 s bleibt.
- Steuerung: Methode `async def control(self, group: str, payload: dict[str, Any]) -> str`
  (oder gleichwertig) mit allen Prüfungen und deutschen Fehlermeldungen
  (`ControlError(status_code: int, message: str)` → API antwortet `{"detail": ...}`).
  - Quelle: Demo an → DemoSource; kein Token/`snap.state == "none"` → 409
    „Keine Datenquelle verbunden.“; Live, aber `snap.state != "ok"` oder `snap.mqtt != "connected"` →
    503 „Keine Verbindung zur Anycubic Cloud.“
  - `axes_xy_homed`, `axes_z_homed` (in-memory, pro Cloud-Verbindung): zurücksetzen bei
    `snap.epoch`-Wechsel, Demo-Umschaltung, Token-Löschen und nach `disengage`.
    `home xy`/`all` setzt xy, `home z`/`all` setzt z.
  - Rückgabe: deutsche Erfolgsmeldung (ohne „Demo:“; das Präfix setzt die API-Schicht).
- `attach_camera(self, camera)` merkt sich den CameraManager (für `stop()` und Quellenwechsel).
  Bei `delete_token`, `set_demo(True)`, `stop()`: falls angeschlossen,
  `await camera.stop_session(reason="quelle")` (Fehler ignorieren). CameraManager wird nicht
  im Controller gebaut (Lead verdrahtet in `main.py`).
- Kamera-Info für den CameraManager durchreichen: `cloud.camera_info()` und
  `await cloud.open_camera_credentials()`.

## Steuerungs-API (Agent 6)

Neuer Router `app/backend/kobra/api/control.py`, Präfix `/api/control`, in `main.py`
einbinden. Alle Endpunkte POST, JSON, Antwort bei Erfolg `{"ok": true, "message": "<deutsch>"}`
(im Demo-Modus beginnt `message` mit „Demo: “ und endet mit „ (simuliert).“).
Fehler: `{"detail": "<deutsch>"}` mit Status 409 (Zustand), 422 (Eingabe/Bestätigung),
503 (Cloud nicht verbunden), 502 (Befehl vom Drucker nicht angenommen).

| Pfad | Body | Regeln |
|---|---|---|
| `/api/control/print` | `{"action":"pause"}` | nur bei Status `printing`; sonst 409 „Es läuft gerade kein Druck, der pausiert werden kann.“ |
| | `{"action":"resume"}` | nur bei Status `paused`; sonst 409 „Der Druck ist nicht pausiert.“ |
| | `{"action":"cancel","confirm":true}` | nur bei `printing`/`paused`; `confirm` muss `true` sein, sonst 422 „Ein Abbruch braucht eine Bestätigung (confirm=true).“ |
| `/api/control/temperature` | `{"nozzle": int\|null, "bed": int\|null}` | mindestens ein Wert; Düse 0–320 °C, Bett 0–120 °C (Ganzzahlen); 0 = Heizung aus. Bereichsfehler 422: „Düsentemperatur muss zwischen 0 und 320 °C liegen.“ / „Betttemperatur muss zwischen 0 und 120 °C liegen.“ Läuft ein Druck (`printing`/`paused`): für jeden gesetzten Wert `change_print_setting_*`; sonst `set_target_temperature(nozzle, bed)` (nur gesetzte Werte, andere `None`). |
| `/api/control/fan` | `{"fan":"part"\|"aux"\|"ace","pct": 0..100}` | 422 bei ungültigem Lüfter/Wert („Lüfterleistung muss zwischen 0 und 100 % liegen.“); immer `set_fan_speed` mit dem einen Schlüssel (`part→fan_speed_pct`, `aux→aux_fan_speed_pct`, `ace→box_fan_level`). |
| `/api/control/speed` | `{"mode": int}` | nur bei `printing`/`paused`, sonst 409 „Der Geschwindigkeitsmodus geht nur während eines Drucks.“; `mode` muss in `state.speed.available_modes` stehen, sonst 422 „Diesen Geschwindigkeitsmodus bietet der Drucker nicht an.“ |
| `/api/control/light` | `{"on": bool}` | `set_printer_light(printer, on)`; kein Extra-Confirm. |
| `/api/control/axis` | `{"action":"move","axis":"x"\|"y"\|"z","direction":"plus"\|"minus","step":1\|15\|50,"confirm":false}` | Siehe Achsenregeln. |
| | `{"action":"home","target":"xy"\|"z"\|"all"}` | |
| | `{"action":"disengage","confirm":true}` | |
| `/api/control/ace` | `{"action":"feed","slot":1..4}` | nur ohne laufenden Druck (nicht `printing`/`paused`), sonst 409 „Während eines Drucks darf kein Filament zu- oder zurückgeführt werden.“; Slot muss in `state.ace.slots` als `present` gemeldet sein, sonst 422 „Slot N ist nicht belegt.“ |
| | `{"action":"feed_finish","slot":1..4}` | wie feed (Abschlussbefehl); 422 bei ungültigem Slot. |
| | `{"action":"retract"}` | wie feed (nur ohne laufenden Druck); ACE muss vorhanden sein, sonst 409 „Kein ACE erkannt.“ |
| | `{"action":"auto_feed","enabled":bool}` | jederzeit bei vorhandenem ACE; Hinweis: Verhalten ungetestet, UI kennzeichnet es. |
| | `{"action":"drying_start","temp":int,"duration_min":int,"confirm":true}` | ACE nötig; `confirm` true sonst 422 „Trocknung braucht eine Bestätigung (confirm=true).“; `temp` 35–70, bei `model_id == 40001` (ACE Pro Gen 1) höchstens 55: sonst 422 „ACE Pro Gen 1 erlaubt höchstens 55 °C Trocknungstemperatur.“ bzw. „Trocknungstemperatur muss zwischen 35 und 70 °C liegen.“; `duration_min` 1–720 sonst 422 „Trocknungsdauer muss zwischen 1 und 720 Minuten liegen.“ |
| | `{"action":"drying_stop"}` | ACE nötig. |

Achsenregeln (Backend, unabhängig von der Oberfläche):
- Bei Status `printing` oder `paused`: alle Achsenbefehle 409 „Während eines Drucks sind
  Achsenbefehle gesperrt.“
- `move`: `step` nur 1, 15 oder 50 mm, sonst 422 „Nur die Schrittweiten 1, 15 und 50 mm sind erlaubt.“
  Achsencode X=1, Y=2, Z=3; `plus→move_type 1`, `minus→move_type 0`, `distance=step`.
  X/Y nur wenn `axes_xy_homed`, sonst 409 „X/Y zuerst homen.“
  Z nur wenn `axes_z_homed`, sonst 409 „Z zuerst separat homen.“ UND `confirm == true`,
  sonst 422 „Z-Bewegungen brauchen eine Bestätigung (confirm=true).“
- `home`: `xy→home_axis(axis=4)` (homt nur X/Y), `z→home_axis(axis=3)`,
  `all→axis_home_all` (X/Y, warten, Z). Kein Confirm nötig.
- `disengage`: `confirm` true, sonst 422 „Motoren lösen braucht eine Bestätigung (confirm=true).“
  Danach alle Homing-Merker `False`.
- „Alle Achsen homen“ und „Motoren lösen“ sind kritische Aktionen; die Oberfläche fragt
  zusätzlich per Bestätigungsdialog nach.

Demo (`demo.py`, Agent 6): `DemoSource` bekommt veränderbaren Zustand und eine Methode
`apply(group, payload)` (oder gleichwertig), die dieselben Regeln wie oben lokal prüft
(inkl. Modellgrenze 55 °C, Achsensperre während Druck, Z-Homing, Bestätigungen) und den
Zustand simuliert:
- `pause` → Status `paused` (Fortschritt bleibt stehen), `resume` → wieder `printing`,
  `cancel` → Status `idle`, `job=None`, Fortschritt stoppt.
- Temperaturziele setzen, Lüfterprozente setzen, Licht an/aus, Geschwindigkeitsmodus
  aus `available_modes` (Tempo-Prozente 70/100/130), `auto_feed` setzen.
- Trocknung: Start setzt `active=True, target_temp, remaining_min=total_min=duration_min`;
  `tick()` verringert `remaining_min` um 2 s/Minute (auf 0, dann `active=False`);
  Stopp setzt `active=False, remaining_min=0`.
- ACE: `feed` markiert den Slot als geladen (`loaded=True`, andere `False`); `retract`
  setzt alle `loaded=False`; `feed_finish` ändert nichts.
- Achsen: wegen laufendem Demo-Druck immer gesperrt (409), außer nach `cancel`:
  dann Homing/Motoren lösen/Schritte erlaubt, Z-Regel wie live; reine Simulation.
- Alle Demo-Befehle bleiben im Demo-Modus; `source` bleibt `"demo"`.

Tests (Agent 6): `tests/test_control.py` (alle Endpunkte: Demo-Fluss pause/resume/cancel,
Temperaturgrenzen 0/320/0/120 und 422, Lüfter, Tempo nur bei Druck, Licht, Achsen
gesperrt bei Druck, Z nur nach Z-Home und mit Confirm, Schrittweiten-Whitelist,
Home-Sequenz `xy`/`z`/`all`, Motoren lösen setzt Homing zurück, ACE feed/retract/finish,
Auto-Feed, Trocknung 55-°C-Grenze ACE Pro vs. 70 °C ACE 2 Pro, Dauer 1–720,
409/503/422/502-Fälle mit Fake-Cloud, kein Token in Antwort/Log).
`tests/test_api.py`: bestehende Tests an neue Zustände anpassen.

## Kamera – Backend (Agent 8)

Vorbild und Beleg: `hass-anycubic` (`custom_components/anycubic_cloud/camera.py`),
`agora/` (740+427+337+278+128+118+50+27 Zeilen) und `kvs/` (371+164+5).
Der Referenzweg ist **Browser als WebRTC-Peer, Server nur Signalisierung**: Der Server
holt pro Sitzung Zugangsdaten (`api.send_anycubic_camera_open_order(printer)`), tritt mit
dem Browser-Angebot (SDP-Offer) dem Agora-Kanal beziehungsweise der Kinesis-Signalisierung
bei und liefert die Antwort-SDP zurück; ICE-Kandidaten werden in beide Richtungen
weitergegeben. Der Videostrom läuft direkt vom Anbieter zum Browser, nie über den Server.
Kein `aiortc`, keine zusätzlichen Pakete außer `aiohttp` und `cryptography` (beide schon da).

Dateien (Agent 8, exklusiv):
```
app/backend/kobra/camera/__init__.py
app/backend/kobra/camera/ice.py          IceCandidate-Dataclass (candidate, sdpMid, sdpMLineIndex) + to_dict()
app/backend/kobra/camera/agora/          aus hass-anycubic übernommen (GPL-3.0-or-later,
                                         Teile adaptiert von Jezza34000/homeassistant_petkit, MIT)
app/backend/kobra/camera/kvs/            aus hass-anycubic übernommen (GPL-3.0-or-later)
app/backend/kobra/camera/manager.py      CameraManager
app/backend/kobra/api/camera.py          Router /api/camera
app/backend/tests/test_camera.py         Tests
```
Übernahme-Regeln: Originaldateien mit Copyright-/Lizenzhinweisen übernehmen, nur Imports
anpassen (`webrtc_models.RTCIceCandidateInit` → `kobra.camera.ice.IceCandidate`; keine
`homeassistant`-Imports — die kommen in agora/ und kvs/ nicht vor). Jede übernommene Datei
bekommt oben einen Hinweis: „Übernommen aus hass-anycubic (GPL-3.0-or-later), Copyright
(C) 2024–2026 WaresWichall, (C) 2026 Nino Bondonno; Agora-Teil adaptiert von
Jezza34000/homeassistant_petkit (MIT)“. In `test_camera.py` die vorhandenen Referenztests
für reine Funktionen (Agora-SDP/Antwort/Verschlüsselung, KVS-SigV4) unter neuem Importpfad
nutzen; HA-abhängige Tests (test_cloud_camera.py) nicht übernehmen, stattdessen eigene
Manager-Tests mit Attrappen.

`CameraManager` (Signatur verbindlich, damit der Lead verdrahten kann):
```python
class CameraManager:
    def __init__(self, *, cloud: Any, demo_mode_enabled: Callable[[], Awaitable[bool]],
                 bus: EventBus, logger: logging.Logger | None = None) -> None: ...
    async def status(self) -> dict[str, Any]
    async def start_session(self, offer_sdp: str, session_id: str) -> dict[str, Any]
    async def add_candidate(self, session_id: str, candidate: dict[str, Any]) -> None
    async def stop_session(self, reason: str | None = None) -> None
    async def shutdown(self) -> None
```
- `cloud` ist der AnycubicService (Agent 6): `cloud.snapshot()`, `cloud.camera_info()`,
  `await cloud.open_camera_credentials()`, `await cloud.stop_session?` nein.
  Fehlerklassen `CloudUnavailable`, `CloudCommandFailed` aus `kobra.cloud` importieren.
- `status()`:
  ```json
  {
    "available": true, "streaming": null, "push_state": "pushStarted",
    "session": {"active": false, "session_id": null, "transport": null,
                "started_at": null, "viewer": null}
  }
  ```
  Werte aus `cloud.camera_info()` (None-Felder, wenn unbekannt). `viewer` = erste 8 Zeichen
  der session_id + „…“ oder null. Im Demo-Modus: `available/streaming/push_state = null`,
  `session.active=false`. `push_state` wird deutsch nur im Frontend beschriftet.
- `start_session(offer_sdp, session_id)`:
  1. Demo an oder Quelle `none` → `CameraError(409, "Die Kamera ist nur mit Live-Verbindung verfügbar.")`
  2. `session.active` → `CameraError(409, "Es ist bereits eine Kamera-Sitzung aktiv. Bitte zuerst stoppen.")`
  3. Snapshot: `state != "ok"` oder `mqtt != "connected"` → `CameraError(503, "Keine Verbindung zur Anycubic Cloud.")`
  4. `camera_info().available is False` → `CameraError(409, "Der Drucker meldet keine Kamera.")`
  5. `credentials = await cloud.open_camera_credentials()`; `None` → `CameraError(502, "Anycubic hat keine Kamerazugangsdaten geliefert. Möglicherweise nutzt der Slicer oder die App gerade die Kamera.")`
  6. `AnycubicShengwangCredentials` (oder Klassenname enthält „Shengwang“) → `AgoraStreamSession(session=http_session, credentials=credentials, logger=log)`; `AnycubicKvsCredentials` → `KvsStreamSession(session=http_session, credentials=credentials, logger=log, on_candidate=self._on_kvs_candidate, push_state=self._push_state)`. Anderer Typ → `CameraError(502, "Unbekannter Kamera-Transport.")`.
  7. `answer_sdp = await stream.async_start(offer_sdp=offer_sdp, session_id=session_id)`. Bei Fehler (AgoraError/KvsError/Exception): Session schließen, `CameraError(502, "Kamera-Sitzung konnte nicht geöffnet werden: <kurze Ursache ohne Zugangsdaten>")`.
  8. Aktive Sitzung merken (`stream`, session_id, transport `"agora"`/`"kvs"`, started_at ISO, task für Zustandsüberwachung optional). WS-Event `{"type":"camera","data":{"kind":"state", ...status...}}` an alle senden.
  9. Rückgabe `{"answer_sdp": ..., "session_id": ..., "transport": "agora"|"kvs"}`.
- `add_candidate(session_id, candidate)`: nur aktive Sitzung; falsche ID → `CameraError(409, "Keine aktive Kamera-Sitzung.")`; `IceCandidate(candidate=..., sdpMid=..., sdpMLineIndex=...)` an `stream.async_add_candidate(...)`.
- `_on_kvs_candidate(cand)`: WS-Event `{"type":"camera","data":{"kind":"candidate","session_id": <aktiv>, "candidate": {"candidate": ..., "sdpMid": ..., "sdpMLineIndex": ...}}}` über `bus.broadcast`.
- `stop_session(reason=None)`: aktive Sitzung schließen (`await stream.async_close()`), Zustand leeren, WS-State-Event senden (mit optional `"reason"`), nie werfen.
- `shutdown()`: `stop_session()` + eigene aiohttp-Session schließen. Eigene `aiohttp.ClientSession` lazy anlegen (timeout total=None o. ä. wie Referenz), bei Bedarf neu.
- Alle Zugangsdaten (rtc_token, AWS-Keys) werden nie geloggt und nie über die API oder WS
  hinausgegeben. Nur `answer_sdp` und Kandidaten gehen an den Browser.
- Hintergrund-Überwachung: wenn der Stream `is_connected` verliert oder der Task endet,
  Sitzung räumen und State-Event senden (einfacher Watchdog-Task alle 1 s oder Exception aus
  Reader-Task). Fehler dürfen den Server nicht stören.

Router `api/camera.py` (Agent 8; nutzt `request.app.state.camera`, das der Lead setzt):
- `GET /api/camera/status` → `await camera.status()`
- `POST /api/camera/session` Body `{"offer_sdp": str (nicht leer), "session_id": str (8–64 Zeichen, [A-Za-z0-9_-])}` → Antwort von `start_session`; `CameraError` → `HTTPException(status_code=..., detail=...)`; Pydantic-Fehler → globaler 422-Handler.
- `POST /api/camera/candidates` Body `{"session_id": str, "candidate": {"candidate": str, "sdpMid": str|null, "sdpMLineIndex": int|null}}` → `{"ok": true}`
- `DELETE /api/camera/session` → `await camera.stop_session("user")`; Antwort `{"ok": true}`
- Kein Token, keine Credentials in Antworten oder Logs.

Tests (`test_camera.py`): Status in Demo/None/Live; Start abgelehnt in Demo, ohne Quelle, bei
aktiver Sitzung, ohne MQTT, ohne Kamera, ohne Credentials (jeweils deutscher Text und Status);
erfolgreicher Start mit Fake-Agora-Session (Answer + Transport + State-Event), Kandidat wird
weitergereicht (falsche Session-ID → 409), KVS-Kandidat erzeugt WS-Event, Stop schließt und
sendet State-Event, `stop_session` wirft nie, Zugangsdaten tauchen nicht in Events/Antworten/Logs auf.

## Kamera – Frontend (eigener Agent, `views/camera.js` + `assets/camera.css`)

- Ersetzt den Platzhalter für Route `camera` (Manifest bleibt unverändert, `stage: 1`).
- `KOBRA.registerView({id:"camera", title:"Kamera", group:"Betrieb", stage:1, mount, unmount})`.
- Inhalt:
  - Kopf: „Kamera“ + Beschreibung „Live-Kamera über WebRTC. Start und Stopp nur per Klick.“
  - Statuskarte: Kamera laut Drucker („vorhanden“ / „nicht vorhanden“ / „unbekannt“),
    Push-Status (`push_state` deutsch: pushStarted „Stream startet“, initSuccess „initialisiert“,
    pushFailed/initFailed „fehlgeschlagen“, sonst Rohwert oder „—“), Sitzung (aktiv/keine),
    Transport (Agora/Kinesis Video), Betrachter, HTTPS-Hinweis.
  - HTTPS-Hinweis: `window.isSecureContext` prüfen. Ist der Kontext unsicher: deutliche
    Warnung „WebRTC braucht im Browser normalerweise HTTPS. Im Heimnetz ist dafür HTTPS
    nötig (z. B. Reverse-Proxy mit Zertifikat); ohne HTTPS kann das Bild leer bleiben.“
    Auch im sicheren Kontext kurzer Hinweis, dass Snapshots/Aufnahmen über die Anycubic
    Cloud nicht möglich sind.
  - Videoflächen-Karte: `<video autoplay playsinline muted>` in einem Container; Start-Button
    „Kamera starten“ (nur per Klick, niemals automatisch beim Öffnen der Ansicht),
    Stop-Button „Kamera stoppen“, Vollbild-Button (nur aktiv, wenn Video läuft).
  - Demo-Modus (`ctx.state.setup.demo_mode === true` oder `printer.source === "demo"`):
    klarer Hinweis „Demo-Modus: Es gibt keine echte Kamera. Starten ist nur mit
    Live-Verbindung möglich.“ Start deaktiviert.
  - Keine Live-Verbindung/Quelle `none`: Hinweis + Link zu Einstellungen; Start deaktiviert.
- Ablauf Start (nur live):
  1. `session_id` zufällig erzeugen (8–32 Zeichen `[a-z0-9]`).
  2. `pc = new RTCPeerConnection({iceServers: []})` (kein STUN nötig; Server/Browser im
     selben Netz bzw. Anbieter-Edge). `pc.addTransceiver("video", {direction:"recvonly"})`.
     `pc.ontrack` → `video.srcObject = event.streams[0]`.
  3. ICE-Kandidaten: `pc.onicecandidate` → sobald eine Sitzung läuft (`sessionAktiv`),
     `POST /api/camera/candidates` mit `{session_id, candidate}`; Kandidaten vor der Antwort
     in einer Liste puffern und nach Sitzungsstart senden. Die Offer-SDP wird vollständig
     erzeugt (`createOffer`, `setLocalDescription`); auf `iceGatheringState === "complete"`
     warten (max. 2 s), dann Offer an `POST /api/camera/session`. (Der Referenzweg unterstützt
     auch Kandidaten im SDP; vollständiges Sammeln ist für Agora und KVS der einfachste Weg.)
  4. Antwort `answer_sdp` → `pc.setRemoteDescription({type:"answer", sdp: answer_sdp})`.
  5. WS-Events über `ctx.onEvent(cb)`: `msg.type === "camera"` und `data.kind === "candidate"`
     mit passender `session_id` → `pc.addIceCandidate({candidate, sdpMid, sdpMLineIndex})`;
     `data.kind === "state"` → Status neu laden/rendern.
  6. `pc.onconnectionstatechange`: Anzeige „Verbinde …“, „Verbunden“, „Getrennt“, „Fehlgeschlagen“.
     Bei `failed`/`disconnected` länger als ~5 s: Hinweis „Verbindung verloren. Möglicherweise
     hat der Slicer oder die Anycubic-App die Kamera übernommen. Bitte erneut starten.“
  7. Fehler der API (deutsche `detail`-Meldung) im Fehlerfeld der Karte anzeigen.
- Ablauf Stop (Button, Route verlassen/unmount, Seitenwechsel): `pc.close()`, Video leeren,
  `DELETE /api/camera/session` (Fehler ignorieren), Status zurücksetzen.
- Nur ein aktiver Betrachter: zweiter Start (anderes Gerät) bekommt die 409-Meldung und
  zeigt sie an. Keine Mehrfachansicht vortäuschen. Kurzer Hinweis in der Karte:
  „Nur ein Betrachter gleichzeitig; die neueste Sitzung bei Anycubic gewinnt.“
- Keine Snapshots, keine Aufnahme, kein Auto-Start im Hintergrund.
- Alle Texte Deutsch, responsiv, CSS in `assets/camera.css` mit Präfix `cam-`; nutzt
  bestehende Design-Variablen aus `styles.css` (`--card`, `--line`, `--accent`, `--ink`, `--muted`, `--dim`, `--ok`, `--warn`, `--bad`, `--r-lg`, `--r-m`, `--display`, `--mono`).

## Frontend Dashboard + Druckersteuerung (Agent 7)

Dateien: `app/frontend/assets/views/dashboard.js`, neue `app/frontend/assets/views/control.js`,
Ergänzungen unten in `app/frontend/assets/styles.css` (Präfix `ctl-`). `index.html`,
`manifest.js`, `app.js` gehören dem Lead.

### Dashboard-Ergänzungen (`dashboard.js`)

- Auftragskarte: wenn `job.preview_url` gesetzt ist, Vorschaubild klein anzeigen
  (`<img>` mit `alt`, `loading="lazy"`, `referrerpolicy="no-referrer"`; bei Ladefehler
  ausblenden). Metazeile unter dem Namen, nur für vorhandene Werte: Material, Schichthöhe
  („0,20 mm“), Maße („60 × 40 × 28 mm“), geschätzte Gesamtzeit (`fmt.durationMin`).
  Hinweis „Vorschau aus der Anycubic Cloud“.
- ACE-Karte: wenn `ace.drying` vorhanden: Zeile „Trocknung“ mit „aktiv · 45 °C · noch 85 Min.“
  bzw. „aus“; wenn `ace.auto_feed != null`: „Auto-Refill: An/Aus (ungetestet)“.
- Neue kleine Karte „Kamera“ im Dashboard-Raster: Status aus `ctx.state.printer` (kein
  eigener Kamera-API-Aufruf nötig; `ctx.api.get("/api/camera/status")` beim Rendern ist
  erlaubt, max. 1 Abruf pro Statuswechsel) mit Knopf „Kamera öffnen“ → `ctx.navigate("camera")`.
  Kein automatischer Stream-Start, kein eingebettetes Video.
- Bestehende Null-Behandlung beibehalten (`—`, „nicht verfügbar“); nichts erfinden.
- Welle-2-Stempel „Welle 2“ auf „Welle 3“ ändern (Dashboard und ggf. Seitenkopf).

### Druckersteuerung (`control.js`, Route `control`)

- `KOBRA.registerView({id:"control", title:"Druckersteuerung", group:"Betrieb", stage:1, mount, unmount})`.
- Reagiert auf `ctx.onState` (nicht bei jedem Tick alles neu bauen, Eingabefelder nicht
  zurücksetzen; Zustandskarten aktualisieren; Eingaben nur initialisieren bzw. wenn nicht
  fokussiert/geändert).
- Quelle `none`: Einrichtungs-Hinweis (wie Dashboard) + Link zu Einstellungen, keine
  Bedienelemente.
- Demo-Modus: Hinweisbanner „Demo-Modus: Befehle wirken nur auf die Simulation, nicht auf
  einen Drucker.“ (Demo-Ribbon bleibt ohnehin sichtbar). Keine falsche „echt“-Wirkung.
- Live nicht verbunden (`connection.cloud != connected` oder `mqtt != connected`):
  Bedienelemente deaktiviert mit Hinweis „Keine Verbindung zur Anycubic Cloud.“
- Karten:
  1. **Drucksteuerung**: Status-Pille + Datei; Knöpfe „Pause“ (aktiv nur Status `printing`),
     „Fortsetzen“ (nur `paused`), „Abbruch“ (nur `printing`/`paused`; öffnet Bestätigungsdialog
     im Stil der App: „Druck wirklich abbrechen?“, „Abbrechen“/„Ja, Druck abbrechen“, sendet
     `confirm:true`). Inaktive Knöpfe mit `disabled` und `title`-Begründung.
  2. **Temperaturen**: Ist-/Zielwerte Düse und Bett; Eingabefelder Düse (0–320 °C) und Bett
     (0–120 °C) mit `min`/`max`/`step`; Knöpfe „Düse vorheizen“ (sendet nur `nozzle`),
     „Bett vorheizen“ (nur `bed`), „Ziele setzen“ (beide), „Heizung aus“ (0/0, mit
     Bestätigungsdialog). Grenzen am Feld und im Text zeigen. Client-Prüfung mit deutschen
     Meldungen; Server-Meldung wird angezeigt.
  3. **Lüfter**: drei Zeilen Bauteil / Aux / ACE mit Wert („—“, wenn unbekannt), Schieberegler
     oder Zahl 0–100 und Knopf „Setzen“ je Lüfter.
  4. **Geschwindigkeit**: aktuelle Anzeige (`speed.mode`, `speed.pct`); Knöpfe für jeden
     Eintrag in `speed.available_modes` (Titel wie geliefert, z. B. Quiet/Standard/Sport),
     aktiver Modus hervorgehoben; nur aktiv bei Status `printing`/`paused` und wenn
     `available_modes` vorhanden, sonst Hinweis „Nur während eines Drucks verfügbar.“
     (bzw. „Der Drucker meldet keine Geschwindigkeitsmodi.“).
  5. **Licht**: Status An/Aus/unbekannt und Knopf „Licht an“/„Licht aus“ passend zum Zustand
     (bei unbekannt beide bzw. „Licht einschalten“).
  6. **Achsen**: Hinweisblock mit Regeln („Nur im Stillstand. Schrittweiten 1/15/50 mm.
     Z erst nach Z-Homing. Kritische Bewegungen mit Bestätigung.“). Schrittweiten-Auswahl
     1/15/50 mm (Default 15; NICHT 10). Reihen: X −/+, Y −/+, Z −/+, Knöpfe „X/Y homen“,
     „Z homen“, „Alle Achsen homen“, „Motoren lösen“. Deaktiviert bei Status `printing` oder
     `paused` mit Begründung; Z-Knöpfe deaktiviert, solange Z nicht in dieser Sitzung
     gehomed wurde (Frontend merkt sich das nach erfolgreichem „Z homen“/„Alle Achsen homen“,
     Rücksetzen bei Quellenwechsel/Verbindungswechsel/„Motoren lösen“), mit Hinweis
     „Z zuerst separat homen.“. Bestätigungsdialog vor jedem Z-Schritt, vor „Alle Achsen
     homen“ und vor „Motoren lösen“; `confirm:true` mitsenden. Nach „Motoren lösen“
     Z-Homing-Merker im Frontend zurücksetzen.
  7. **ACE**: ACE-Modellname + Hinweis bei ACE 2 Pro/unbekannt („ACE 2 Pro ist am Kobra S1
     im Cloud-Modus nicht bestätigt und hier ungetestet.“); aktiver Slot; Knöpfe je belegtem
     Slot „Zuführen“ (Slot 1–4, sendet `feed` mit `slot`), „Zuführen beenden“ (`feed_finish`
     mit dem zuletzt gestarteten Slot, Standard Slot 1) und „Zurückziehen“ (`retract`);
     Bestätigungsdialog vor Zuführen/Zurückziehen. Hinweis „Während eines Drucks gesperrt.“
     Auto-Refill-Schalter (`auto_feed`): „Auto-Refill“ An/Aus, Hinweis „Verhalten nicht
     dokumentiert, ungetestet.“ — sendet `auto_feed` mit `enabled`.
     Trocknung: Status („aktiv · 45 °C · noch 85 Min.“ / „aus“ / „keine Daten“), Materialauswahl
     mit Presets (Trocknungshinweise, klar als Richtwerte gekennzeichnet):
     PLA 45 °C/6 h, PETG 65 °C/6 h (ACE Pro Gen 1 kappt auf 55 °C), ABS 70 °C/4 h (kappt auf
     55 °C), ASA 70 °C/4 h (kappt auf 55 °C), TPU 50 °C/8 h, PC 70 °C/6 h (kappt auf 55 °C),
     PA 70 °C/12 h (kappt auf 55 °C), „Ohne Material“ 45 °C/6 h. Auswahl füllt Temperatur/Dauer;
     Eingabefelder Temperatur (35–55 bei ACE Pro Gen 1; 35–70 sonst, mit Hinweis „ungetestet“)
     und Dauer (1–720 Minuten). Knopf „Trocknung starten“ (Bestätigungsdialog mit Temperatur
     und Dauer; sendet `confirm:true`), Knopf „Trocknung stoppen“ (nur wenn aktiv oder
     unbekannt; sendet `drying_stop`).
- Jede Aktion: Knopf während der Anfrage deaktivieren, Erfolg → `ctx.toast(message)` und
  Zustand über WS abwarten/aktualisieren, Fehler → deutsche Meldung im Fehlerfeld der Karte
  (bzw. Toast) anzeigen. Keine Optimistik-Anzeige, die den Druckerzustand vortäuscht.
- Bestätigungsdialoge: eigenes Overlay im dunklen Design (Titel, Text, „Abbrechen“,
  „Bestätigen“), per Escape/„Abbrechen“ schließbar; bei Fokus bitte auf Bestätigen-Knopf.
- Alle Texte Deutsch; `node --check` muss bestehen; keine externen Bibliotheken.

## Lead-Integration (gehört dem Lead, nicht ändern)

- `app/frontend/index.html`: Skripte `views/control.js`, `views/camera.js`, Stylesheet
  `assets/camera.css` ergänzen.
- `app/frontend/assets/app.js`: `ctx.onEvent(cb)` / `ctx.offEvent(cb)` für alle WS-Events
  (bereits vorbereitet), `KOBRA.statusFor`.
- `app/backend/kobra/main.py`: CameraManager bauen und an `controller.attach_camera` geben,
  `app.state.camera` setzen, Router `camera` einbinden (`api/control.py` bindet Agent 6 ein).
- `app/backend/kobra/api/ws.py`: keine Änderung nötig; Kamera-Events laufen über den Bus
  als `{"type":"camera", ...}`.

## Nicht in Welle 3 (bewusst)

- KI-Erkennung ein/aus über Cloud (Order 1243): nicht belegt, kein Status über Cloud → nicht bauen.
- Mehrere Kamera-Betrachter gleichzeitig, Snapshots, Aufnahmen: über Cloud nicht belegt/nicht möglich.
- Druck starten, Datei-Upload, Cloud-Dateien, lokale/USB-Dateien: Welle 4.
- Filamentlager, Restmengenberechnung, Kosten: Welle 4 (deshalb bleiben `remaining_*` live `null`).
- Automatische Steuerbefehle ohne Klick, G-Code-Makros, Firmware-Updates.
- HTTPS-Server selbst (Zertifikate/Reverse-Proxy): Betriebsthema; die Kamera zeigt den Hinweis.

## Prüfung (Lead)

- `pytest tests -q` im Backend (alle alten + neuen Tests grün).
- `node --check` für alle Frontend-Dateien.
- Browser im Demo-Modus: Dashboard (neue Felder, Vorschau-Platzhalter, Kamera-Karte),
  Druckersteuerung (Pause/Fortsetzen/Abbruch, Temperatur, Lüfter, Tempo, Licht, ACE,
  Trocknung, Achsen gesperrt bei Druck), Kamera-Ansicht (Demo-Hinweis, HTTPS-Hinweis,
  kein Auto-Start), keine Konsolenfehler, Mobilansicht ohne Überlauf.
- Kein Test gegen echte Anycubic Cloud/Kamera (kein Token im Chat); Live- und Kamera-Pfade
  nur per Unit-Tests mit Attrappen. Auf dem Pixel nichts installiert. Kein Push.
