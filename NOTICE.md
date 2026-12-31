# Lizenz- und Herkunftshinweise

KOBRA S1 CONTROL CENTER steht unter der GNU General Public License,
Version 3 oder später. Der vollständige Lizenztext liegt in `LICENSE`.

## Übernommener Code

- `app/backend/kobra/camera/agora/` und `app/backend/kobra/camera/kvs/`:
  übernommen aus dem Projekt hass-anycubic (GPL-3.0-or-later),
  Copyright (C) 2024–2026 WaresWichall, Copyright (C) 2026 Nino Bondonno.
  Der Agora-Teil ist adaptiert von Jezza34000/homeassistant_petkit (MIT).
- `app/backend/kobra/filament_calc.py`:
  Formeln und Profile (Dichte, mm/Gramm-Umrechnung, abrasive Materialien,
  Trocknungsprofile) adaptiert aus `filament.py` von hass-anycubic
  (GPL-3.0-or-later), Copyright (C) 2024–2026 WaresWichall,
  Copyright (C) 2026 Nino Bondonno. Änderungen: eigene Struktur und
  zusätzliche Funktionen (Materialfamilien, Farbprüfung).
- Einzelheiten, Änderungen und Herkunft je Datei stehen in
  `app/backend/kobra/camera/NOTICE.md` und in den Kopfzeilen der Dateien.

## Bibliotheken

Die Python-Bibliotheken (u. a. FastAPI, anycubic-cloud-api, aiohttp,
paho-mqtt, segno) werden nicht mitgeliefert, sondern mit `pip` installiert.
Es gelten die jeweiligen Lizenzen der Bibliotheken.
