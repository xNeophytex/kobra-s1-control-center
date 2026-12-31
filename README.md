# KOBRA S1 CONTROL CENTER

Selbst gehostete, quelloffene Weboberfläche für den **Anycubic Kobra S1 Combo mit ACE Pro Gen 1** –
gedacht als lokale Alternative zu SimplyPrint. Die Anwendung läuft auf einem gewöhnlichen Linux-Rechner
oder auf einem Android-Gerät mit **HomeDroid** (Alpine unter proot, ohne Root, ohne Docker).
Sie ist portabel: Adressen, Ports, Pfade und Zugangsdaten stehen nicht im Code, sondern in `.env`
bzw. werden in der Weboberfläche eingegeben.

- **Lizenz:** GPL-3.0-or-later (siehe `LICENSE`)
- **Herkunft / übernommene Teile:** siehe `NOTICE.md`
- **Stand:** Welle 5 (Historie, Statistik, Komfort, Betrieb) umgesetzt; die Abschlussprüfung (Welle 6) ist am 30.12.2026
  abgeschlossen und nachgebessert. Danach wurde der optionale Zugriffsschutz (Passwort oder Zugangstoken) mit Schutz gegen
  fremde Webseiten eingebaut. Auf dem Pixel/HomeDroid wurde nichts installiert oder geändert.

## Ehrlicher Funktionsstatus

| Bereich | Status |
|---|---|
| Backend-Logik (FastAPI, SQLite, Services, API-Routen), Datenbank-Migrationen, Backup/Wiederherstellen, Exporte, Diagnose-Logs | mit `pytest` und Attrappen geprüft |
| Demo-Modus (standardmäßig **aus**, überall als „Demo/simuliert“ gekennzeichnet) | geprüft |
| Frontend-Ansichten (Historie, Statistik, Wartung, Meldungen, Vorlagen, Profile, Dateien, Diagnose/PWA) | JavaScript-Syntaxprüfung und im Browser im Demo-Modus geprüft (inkl. Mobilbreite 390 px, offline „letzter Stand“, Kiosk-Modus); nicht mit echtem Drucker/Cloud |
| Optionaler Zugriffsschutz (Passwort oder Zugangstoken) und Schutz gegen fremde Webseiten | mit `pytest`, `node --check` und im Browser im Demo-Modus geprüft (Anmelden, Abmelden, Token, CSRF-Ablehnung); nicht auf echtem Linux/Alpine/Pixel und nicht hinter einem HTTPS-Reverse-Proxy |
| Echte Anycubic Cloud, MQTT, Druckersteuerung, Datei-Upload/Cloud-Druck, Kamera | **nicht** gegen echte Dienste getestet (nur mit Attrappen/Demo) |
| Telegram- und E-Mail-Benachrichtigungen | implementiert, aber **nicht** gegen echte Dienste getestet |
| Betrieb auf Pixel 7a mit HomeDroid | Anleitung vorbereitet, aber **nicht** auf dem Pixel installiert oder getestet |
| ACE 2 Pro | nicht unterstützt / ungetestet (nur ACE Pro Gen 1) |
| PWA-Installation, Browser-Benachrichtigungen, Kamera im Browser | brauchen HTTPS oder `localhost`; unter reinem HTTP im LAN nicht verfügbar |

### Bewusst nicht gebaut

- **Keine G-Code-Makros** (keine sicher belegte Schnittstelle; es werden keine ungeprüften Befehle gesendet).
- **Keine Stromkostenmessung** – der Drucker liefert keine Energiedaten. Kosten zeigen nur Materialkosten aus
  gebuchten Verbräuchen; Stromkosten bleiben `null` (nie 0).
- **Kein NFC**, **kein Cloud-Umbenennen**, **keine Drucker-/USB-Dateien** (nicht belegt).
- **Keine Druckplanung** (automatischer Start zu einer festen Uhrzeit): in der Spezifikation optional. Nicht gebaut, weil ein
  automatischer Start ohne belastbare Verfügbarkeits-, Datei- und Filamentprüfung und ohne Plattenfreigabe ein Sicherheitsrisiko
  wäre. Die Warteschlange startet weiterhin nie ohne ausdrückliche Bestätigung „Druckplatte gereinigt“.
- **Kein Cloud-Slicer**, keine Gewichtsmessung der Spulen (ACE Pro Gen 1 hat keine Waage).
- **Kein Hintergrund-Push** für Browser-Benachrichtigungen: sie funktionieren nur, solange die Seite offen ist.
- **Keine Benutzerkonten, Rollen oder Mehrbenutzerverwaltung:** Der optionale Zugriffsschutz ist ein gemeinsamer Zugang
  (Passwort oder Zugangstoken), standardmäßig aus. Ohne HTTPS im LAN sind Passwort, Token und Sitzung nicht verschlüsselt
  unterwegs; für Zugriff von außen VPN oder einen abgesicherten HTTPS-Reverse-Proxy verwenden. Keine offenen Ports ins Internet.
- Automatische Backups laufen nur, solange der Server läuft.
- „Standardfilament/Standardeinstellungen“ als Cloud-Vorlage: nicht gebaut; die Vorlagen-Ansicht zeigt
  Favoriten, eigene Notizen sowie zuletzt und am häufigsten gedruckte Dateien.

## Funktionen (Überblick)

- **Kern (Stufe 1):** Token-Eingabe mit Ablaufwarnung (Token nur serverseitig in `data/secrets/`), Cloud-/MQTT-Status,
  Dashboard mit Temperaturen, Fortschritt, Fehlercodes, ACE-Slots; Live-Kamera über WebRTC-Signalisierung
  (sofern die Cloud sie liefert); Steuerung (Pause, Fortsetzen, Abbruch mit Bestätigung, Vorheizen, Lüfter,
  Geschwindigkeit, Licht, Achsen mit Sicherheitsgrenzen, ACE zu-/abführen, Trocknung, Auto-Refill nur wenn belegt).
- **Alltag (Stufe 2):** Filamentlager mit Spulen-IDs, QR-Codes, ACE-Zuordnung, Verbrauch und Kosten,
  Düsenverschleißzähler; Dateibibliothek mit Upload, G-Code-Analyse, Vorschau, Cloud-Upload (live);
  Druckwarteschlange mit Reihenfolge, Überspringen, manueller Druckplattenfreigabe und **keinem automatischen
  Start des nächsten Drucks ohne „Druckplatte gereinigt“**; Druckhistorie mit Verbrauch und Kosten.
- **Komfort & Betrieb (Stufe 3 / Welle 5):**
  - **Druckhistorie:** synchronisiert abgeschlossene, fehlgeschlagene und mitprotokollierte Drucke aus dem
    Job-Tracking, mit Verbrauchs-Snapshot (Spule, Material, Farbe, Gramm, Kosten), Fehlercode, Notiz, Vorschau,
    Details und „Erneut drucken“ (lokal oder Cloud, wenn die Datei noch da ist).
  - **Statistiken:** Zeitraumfilter (7/30 Tage/alle), Erfolgsquote, Druckzeiten, Verbrauch nach Material, Farbe,
    Hersteller, Materialkosten, Ø Materialkosten je Druck (nur fertige Drucke mit bekanntem Spulenpreis);
    Stromkosten ausdrücklich nicht verfügbar.
  - **Meldungen:** In-App-Meldungen mit Glocke/Ungelesen-Zähler für Druckstart/-ende/-fehler/-pause,
    Drucker online/offline, Fehlercodes, ACE-Fehler, Cloud-Verlust, abgelaufenen Token, wartende Druckplatte,
    knappes Filament, fehlendes Filament in der Warteschlange und fällige Wartung. Optional Telegram (Bot-API)
    und E-Mail (SMTP); Token/Passwort liegen getrennt in `data/secrets/telegram_token.txt` bzw. `smtp_password.txt`
    (Rechte 0600, nie in Antworten/Logs/Backups/Export). Browser-Benachrichtigungen nur bei geöffneter Seite.
  - **Wartungsplaner:** 9 Standardaufgaben ohne vorgegebene Intervalle (keine Herstellerintervalle erfunden),
    eigene Aufgaben, optionale Intervalle in Druckstunden und/oder Tagen, Zählung aus der Druckhistorie,
    Verlauf, Fällig-Erkennung.
  - **Materialprofile:** 12 Richtwerte (PLA, PLA+, PETG, ABS, ASA, TPU, PA, PC, PAHT-CF, PETG-CF, PLA-CF, HIPS)
    mit Temperaturen, Trocknung und Hinweisen; editier- und zurücksetzbar; eigene Profile möglich.
    Richtwerte ohne Herstellergarantie; ACE Pro Gen 1 trocknet höchstens mit 55 °C.
  - **Vorlagen & Dateien:** Favoriten, eigene Notizen, zuletzt/am häufigsten gedruckte Dateien, lokales Umbenennen
    (nur Anzeigename in der App; die Datei selbst bleibt unverändert), QR-Code je Druckdatei mit Deep-Link.
  - **Backups & Export:** automatische und manuelle ZIP-Backups (SQLite-Snapshot + Uploads + Manifest) unter
    `<Datenverzeichnis>/backups`, Download, Löschen, Wiederherstellen mit Bestätigung und automatischem
    Sicherheitsbackup; Aufbewahrung einstellbar; **keine Secrets im Backup**. CSV-Export für Spulenlager und
    Historie (UTF-8 mit BOM, Semikolon, deutsches Dezimalkomma, Formelschutz) sowie vollständiger JSON-Export.
  - **Diagnose:** Version, Systemwerte (CPU-Last, RAM, Speicher, Uploads), Kamera- und Druckerstatus, letzter
    Datenabruf, letzte Fehler und Log-Ansicht (Ringpuffer seit Serverstart, Tokens/Passwörter maskiert).
  - **PWA:** Manifest, Service Worker (App-Shell-Cache, keine API-Daten), Offline-Hinweis „letzter bekannter Stand“;
    Installation nur unter HTTPS/`localhost`. Kiosk-Modus per `?kiosk=1`.
  - **Zugriffsschutz (optional, standardmäßig aus):** in *Einstellungen → Zugriffsschutz* Passwort (mindestens 8 Zeichen)
    oder erzeugten Zugangstoken einrichten; der Token wird nur einmal angezeigt. Anmeldeseite, Sitzungscookie
    (`HttpOnly`, `SameSite=Strict`, 30 Tage, `Secure` unter HTTPS) mit Schlüssel unter `data/secrets/session.key`;
    Abmelden, „Alle Geräte abmelden“, Passwort-/Token-Wechsel (meldet andere Sitzungen ab), Login-Bremse
    (5 Fehlversuche je 60 s), lokaler Notweg `scripts/auth-reset.sh`. Bei aktivem Schutz brauchen alle `/api`-Routen
    außer `/api/health` und den öffentlichen Auth-Endpunkten `status`, `login`, `logout` eine Sitzung, ebenso `/ws`.
    Schutzdateien liegen nur unter `data/secrets/`
    (Rechte 0600, nicht in Backups/Exporten/Logs). Der Schutz gegen fremde Webseiten ist immer aktiv: ändernde
    `/api`-Anfragen (`POST`/`PUT`/`PATCH`/`DELETE`) brauchen passenden `Origin` und `X-Kobra-Request: 1`; WebSockets prüfen
    `Origin` und Sitzung; kein CORS, `X-Frame-Options: DENY`, `Content-Security-Policy: frame-ancestors 'none'`.

## Voraussetzungen

- **Python 3.12 oder neuer** (getestet mit 3.14 auf Windows; Linux/Alpine vorgesehen)
- Internetzugang zu PyPI für die Installation der Abhängigkeiten
- **Node.js** nur für die Entwicklung (JS-Syntaxprüfung); die Weboberfläche braucht keinen Build-Schritt
- Kein Docker, kein systemd und keine Root-Rechte erforderlich

## Verzeichnisse

```
app/backend/          FastAPI-Anwendung (python -m kobra)
app/frontend/         statische Weboberfläche (klassische Skripte, kein Build)
scripts/              POSIX-sh-Skripte für Installation und Betrieb
deploy/               optionale Beispiele (systemd, Docker) – nicht erforderlich
data/                 standardmäßiges Laufzeit-Datenverzeichnis (nicht im Repository)
  kobra.db            SQLite-Datenbank
  secrets/            anycubic_token.txt, telegram_token.txt, smtp_password.txt, auth.json, session.key (nur hier)
  uploads/            hochgeladene .gcode-Dateien und Vorschauen
  backups/            ZIP-Backups (ohne secrets/)
  logs/               Logdatei bei Start über scripts/start.sh
  kobra.pid           PID-Datei bei Start über scripts/start.sh
```

Datenverzeichnis per `KOBRA_DATA_DIR` ändern (z. B. getrennt vom Quellcode). Updates überschreiben niemals
Nutzerdaten. `.gitignore` schließt `.env`, `data/`, `backups/`, `uploads/`, `logs/`, `*.db*` und `.venv/` aus.

## Konfiguration (`.env` im Projektstamm oder Umgebung)

| Variable | Standard | Bedeutung |
|---|---|---|
| `KOBRA_HOST` | `127.0.0.1` | Bind-Adresse. LAN-Zugriff nur bewusst setzen (z. B. `0.0.0.0`) und absichern. |
| `KOBRA_PORT` | `8000` | Port der Weboberfläche und API |
| `KOBRA_DATA_DIR` | `<projektwurzel>/data` | Datenverzeichnis (absolut oder relativ zum Projektstamm) |
| `KOBRA_DEMO_MODE` | `0` | Startwert für den Demo-Modus, falls in der Datenbank nichts gesetzt ist |
| `KOBRA_LOG_LEVEL` | `info` | Log-Stufe: `debug`, `info`, `warning`, `error` |

`.env.example` kopieren nach `.env` und anpassen. **Keine Tokens oder Passwörter in `.env` eintragen** – sie
werden über die Weboberfläche eingegeben und nur unter `<Datenverzeichnis>/secrets/` gespeichert. Das gilt auch für
den optionalen Zugriffsschutz (`auth.json` und `session.key` unter `secrets/`).
Backup-Einstellungen (automatisch an/aus, Intervall, Anzahl) werden in der Weboberfläche verwaltet.

## Installation und Start auf einem Linux-Server

```sh
# Projektordner auf den Server kopieren (z. B. per git clone oder Upload)
cd kobra-s1-control-center
sh scripts/install.sh          # legt .venv an, installiert Abhängigkeiten, kopiert .env.example -> .env
# .env anpassen (Host, Port, Datenverzeichnis)
sh scripts/run.sh              # Vordergrundstart (zum Testen; Strg+C beendet)
# oder:
sh scripts/start.sh            # Hintergrundstart mit PID-Datei und Log unter <Daten>/logs/kobra.log
sh scripts/stop.sh             # beendet den Hintergrunddienst
```

Danach `http://127.0.0.1:<Port>/` öffnen (bei `KOBRA_HOST=0.0.0.0` die LAN-Adresse des Servers).
Der Demo-Modus ist standardmäßig aus. In **Einstellungen** den Anycubic-Slicer-Token eintragen oder den
Demo-Modus bewusst einschalten (dann sind alle Werte klar als simuliert gekennzeichnet).
„Token gültig“ heißt nur: Format plausibel und nicht abgelaufen; ob Anycubic ihn annimmt, zeigt die Cloud-Prüfung.

### Update

```sh
sh scripts/update.sh
```

Reihenfolge: Sicherheitsbackup → `git pull --ff-only` (falls `.git` vorhanden, sonst Hinweis) →
Abhängigkeiten aktualisieren → Dienst neu starten, falls er über `scripts/start.sh` läuft. Daten, Uploads und
Backups bleiben unangetastet. Ohne Git-Repository den Quellcode manuell ersetzen und danach
`sh scripts/install.sh` und ggf. Neustart ausführen.

### Zugriffsschutz einrichten und zurücksetzen

- Der Schutz ist standardmäßig **aus**; bestehende Skripte (`install.sh`, `run.sh`, `start.sh`, `stop.sh`, `backup.sh`,
  `restore.sh`, `update.sh`) arbeiten weiter lokal und unverändert.
- Einrichten in der Weboberfläche unter *Einstellungen → Zugriffsschutz*: Passwort setzen oder Zugangstoken erzeugen.
  Änderungen, Ausschalten und „Alle Geräte abmelden“ brauchen das aktuelle Passwort/den aktuellen Token.
- **Passwort vergessen:** Dienst zuerst stoppen (`sh scripts/stop.sh`; bei HomeDroid das Deployment stoppen), dann
  `sh scripts/auth-reset.sh` ausführen. Danach ist der Schutz beim nächsten Start aus und kann neu eingerichtet werden.
  Das Skript prüft nur die PID-Datei von `scripts/start.sh`; bei anderem Startweg den Dienst selbst stoppen.
- **Backups** enthalten `data/secrets/` nicht. Nach einer Wiederherstellung auf einer neuen Installation muss der Schutz
  neu eingerichtet werden; auf derselben Installation bleiben die Schutzdateien erhalten.

## Betrieb auf dem Pixel 7a mit HomeDroid (Anleitung, noch nicht installiert)

Auf dem Pixel läuft HomeDroid (Alpine unter proot, ohne Root, ohne Docker, ohne systemd). Der natürliche
Startweg ist ein **HomeDroid-Deployment** (Menü *Deployments*):

1. Neues Deployment anlegen (From Git oder Upload des Projektordners).
2. **Runtime:** `python` (HomeDroid installiert python3 und legt `.venv` an).
3. **Port:** freien Port ≥ 1024 eintragen, z. B. `8080`. HomeDroid-eigene Ports sind belegt.
4. **Build-Befehl:** `sh scripts/install.sh`
   (legt `.venv` bei Bedarf an und installiert `app/backend/requirements.txt`; legt beim ersten Mal `.env` an).
5. **Start-Befehl:** `sh scripts/run.sh` (wechselt nach `app/backend` und startet `.venv/bin/python -m kobra`).
6. **Umgebungsvariablen** (bewusst und passend zum Deployment):
   - `KOBRA_PORT=8080` (muss zum Port-Feld passen)
   - `KOBRA_HOST=0.0.0.0` nur, wenn die Oberfläche aus dem LAN erreichbar sein soll; sonst `127.0.0.1`
   - `KOBRA_DATA_DIR=<dauerhafter Pfad>` damit Datenbank, Uploads und Backups ein Update überstehen
   - `KOBRA_DEMO_MODE=0`, `KOBRA_LOG_LEVEL=info`
7. In HomeDroid die **Akku-Optimierung** für HomeDroid erlauben, sonst beendet Android den Dienst.
8. Deployment starten und `http://<Pixel-Adresse>:<Port>/` öffnen. Health-Check: `/api/health`.

Hinweise: Der Pixel ist kein Root-Gerät; es werden keine Systempakete außerhalb der Alpine-Umgebung
verändert. HomeDroid startet das Deployment im Vordergrund und überwacht es. Die Skripte `start.sh`/`stop.sh`
mit PID-Datei sind für den manuellen Linux-Betrieb gedacht und werden von HomeDroid nicht gebraucht.
Bei Zugriff aus dem LAN ist die Oberfläche standardmäßig ohne Anmeldung erreichbar. Für mehr Schutz in
*Einstellungen → Zugriffsschutz* ein Passwort oder einen Zugangstoken setzen; ohne HTTPS im LAN bleiben Passwort,
Token und Sitzung dabei unverschlüsselt. Für Zugriff von außen VPN oder einen HTTPS-Reverse-Proxy verwenden.
Bei vergessenem Passwort das Deployment in HomeDroid stoppen, `sh scripts/auth-reset.sh` ausführen und neu starten.

## HTTPS-Hinweise

Der eingebaute Server spricht HTTP. Für **Kamera (WebRTC)**, **PWA-Installation** und
**Browser-Benachrichtigungen** verlangt der Browser einen sicheren Kontext (HTTPS oder `localhost`).
Unter reinem HTTP im LAN bleibt die Oberfläche nutzbar, diese drei Funktionen stehen dort aber nicht zur
Verfügung. Der eingebaute Zugriffsschutz schützt gegen fremde Webseiten und optional mit Passwort/Token vor
unbefugtem Zugriff, verschlüsselt aber ohne HTTPS nichts: Passwort, Token und Sitzungscookie gehen im LAN im Klartext
über die Leitung. Das Sitzungscookie bekommt `Secure`, wenn der Server direkt HTTPS spricht oder `X-Forwarded-Proto: https`
eines Reverse-Proxys sieht. Ein TLS-Reverse-Proxy ist nicht Teil des Projekts; für externen Zugriff nur VPN oder einen
abgesicherten Reverse-Proxy verwenden. Der Proxy muss den ursprünglichen `Host`-Header erhalten (z. B. nginx
`proxy_set_header Host $host;`, Apache `ProxyPreserveHost On`) und WebSockets weiterleiten, sonst werden ändernde
Anfragen mit 403 abgelehnt und `/ws` mit 4403 getrennt. Für `Secure`-Cookies `X-Forwarded-Proto: https` setzen.

## Backup und Wiederherstellung

- **Automatisch:** standardmäßig aktiv, alle 24 Stunden, höchstens 14 automatische Backups (einstellbar in
  *Diagnose → Backup & Export*). Automatische Backups laufen nur, solange der Server läuft; beim ersten
  Prüflauf nach dem Start wird bei Bedarf ein Backup erstellt.
- **Manuell:** „Backup jetzt erstellen“ in der Oberfläche oder `sh scripts/backup.sh`
  (erstellt ein manuelles Backup, auch bei laufendem Dienst).
- **Inhalt:** ZIP mit `manifest.json`, konsistentem SQLite-Snapshot `kobra.db` und `uploads/*`.
  **Nicht enthalten:** `data/secrets/` (Anycubic-Token, Telegram-Token, SMTP-Passwort, Zugriffsschutz `auth.json` und
  `session.key`) sowie Logs/PID.
  Auf derselben Installation bleiben die Secrets erhalten; auf einer neuen Installation müssen sie neu
  eingegeben werden.
- **Download/Löschen:** in der Oberfläche unter *Diagnose → Backup & Export*.
- **Wiederherstellen in der Oberfläche:** Backup auswählen, bestätigen. Vorher wird automatisch ein
  Sicherheitsbackup (`-pre_restore`) angelegt. Die Dienste werden kurz gestoppt, Datenbank und Uploads ersetzt
  und neu gestartet. Schlägt etwas fehl, wird ein Fehler gemeldet und versucht, die Dienste wieder zu starten.
- **Wiederherstellen per Skript** (nur bei gestopptem Dienst):
  ```sh
  sh scripts/stop.sh
  sh scripts/restore.sh kobra-backup-YYYYMMDD-HHMMSS-manual.zip
  sh scripts/start.sh
  ```
  `scripts/restore.sh` verweigert die Arbeit, wenn die PID-Datei auf einen laufenden Dienst zeigt. Alternativ
  ist ein Pfad zu einer ZIP-Datei erlaubt; die Datei wird dann in `<Daten>/backups` übernommen.
- Backups von neueren App-Versionen (höhere Schemaversion) werden abgelehnt. Defekte ZIPs, unerwartete
  Einträge oder manipulierte Pfade werden als ungültig abgelehnt. Vor der Wiederherstellung wird die
  Integrität der enthaltenen Datenbank geprüft (`PRAGMA integrity_check`).

## Exporte

Unter *Diagnose → Backup & Export* (und in der Historie verlinkt):

- `GET /api/export/spools.csv` – Spulenlager (Semikolon, UTF-8 mit BOM, deutsches Dezimalkomma, Formelschutz)
- `GET /api/export/history.csv` – Druckhistorie (eine Zeile je Eintrag, Material/Farbe/Spule zusammengefasst)
- `GET /api/export/json` – alle Anwendungstabellen (ohne Secrets; `data/secrets` wird nie gelesen)

CSV-Zellen, die mit `=`, `+`, `-` oder `@` beginnen, werden mit `'` entschärft. Zeilenumbrüche in Texten
werden durch Leerzeichen ersetzt.

## Diagnose und Logs

- `GET /api/diagnostics`: alte Basiswerte (Version, Python, Plattform, OpenSSL, Uptime, Datenverzeichnis,
  DB-Größe, Demo-Modus, Verbindung, Token-Kurzstatus) plus CPU-Last, RAM, Speicherplatz, Uploads, Kamera-Status,
  Drucker-Status, letzter Datenabruf und letzte Fehler (max. 5).
- `GET /api/diagnostics/logs?level=warning|error|info|all&limit=100`: Ringpuffer der letzten 400 Meldungen
  seit Serverstart. JWT-artige Tokens, `Bearer`-Werte, Telegram-Bot-Tokens und Werte nach
  `token=`, `password=`, `passwort=`, `secret=`, `authorization:` sowie JSON-/Quoted-Schlüssel wie `"token": "..."`,
  `"smtp_password": "..."` oder `api_key=...` werden vor dem Speichern durch `***` ersetzt.
  Die Log-Ansicht ist kein dauerhaftes Log-Archiv; dauerhafte Logs schreibt `scripts/start.sh` nach
  `<Daten>/logs/kobra.log`.

## Sicherheit

- Tokens und Passwörter liegen nur unter `<Daten>/secrets/` (Verzeichnis 0700, Dateien 0600, soweit das
  Dateisystem POSIX-Rechte kennt) und werden nie an das Frontend, in Logs, Exporte oder Backups geschrieben.
  Der Zugriffsschutz speichert nur einen PBKDF2-SHA256-Prüfwert des Passworts bzw. einen SHA-256-Prüfwert des Tokens
  (`auth.json`) und den Sitzungsschlüssel (`session.key`); Passwort und Token selbst werden nicht gespeichert.
- Schutz gegen fremde Webseiten ist immer aktiv (auch bei ausgeschaltetem Zugriffsschutz): ändernde `/api`-Anfragen
  brauchen einen zum `Host` passenden `Origin`-Header und `X-Kobra-Request: 1`; `/ws` prüft `Origin` und Sitzung;
  es gibt kein CORS; Antworten tragen `X-Frame-Options: DENY` und `Content-Security-Policy: frame-ancestors 'none'`.
  Eigene API-Clients müssen diese Header mitschicken (und bei aktivem Schutz das Sitzungscookie aus `/api/auth/login`).
  `/api/health` bleibt öffentlich. Token stehen nie in URLs oder `localStorage`; die Oberfläche löscht den lokal
  gespeicherten letzten Stand bei Abmeldung und bei HTTP 401.
- Optionaler Zugriffsschutz (standardmäßig aus): ein gemeinsames Passwort oder ein Zugangstoken, keine Benutzerkonten
  oder Rollen. Sitzungscookie 30 Tage gültig, `HttpOnly`, `SameSite=Strict`, `Secure` unter HTTPS; Login-Bremse
  5 Fehlversuche je 60 s; beschädigte `auth.json` fällt sicher zu (Anmeldung gesperrt bis `scripts/auth-reset.sh`).
- Keine festen IPs, Hostnamen, Pfade oder Zugangsdaten im Code.
- Für das LAN gedacht; keine offenen Ports ins Internet. Bei Bedarf VPN oder einen Reverse-Proxy mit TLS davorschalten.
- Der Demo-Modus ist standardmäßig aus und wird in allen Ansichten und Meldungen als simuliert gekennzeichnet.
- Der nächste Druck in der Warteschlange startet nie automatisch, solange nicht „Druckplatte gereinigt“
  bestätigt wurde.

## Entwicklung und Tests

```sh
# Abhängigkeiten inkl. Testpakete
.venv/bin/python -m pip install -r app/backend/requirements-dev.txt
# Backend-Tests (Windows: .venv/Scripts/python.exe)
cd app/backend && ../../.venv/bin/python -m pytest tests -q

# JavaScript-Syntaxprüfung (Node optional)
cd app/frontend
for f in assets/api.js assets/app.js assets/views/*.js sw.js; do node --check "$f"; done

# Demo-Server für lokale Tests (Demo-Modus nur bewusst, standardmäßig aus)
cd app/backend && KOBRA_DEMO_MODE=1 ../../.venv/bin/python -m kobra
```

Die Tests verwenden Attrappen und den Demo-Modus; sie kontaktieren weder die Anycubic Cloud noch
Telegram/E-Mail. Stand nach dem Zugriffsschutz: 392 Backend-Tests bestanden, 1 übersprungen (POSIX-Rechte-Test unter
Windows); JavaScript-Syntaxprüfung für alle Frontend-Dateien inklusive `sw.js`; Demo-Ansichten und Zugriffsschutz
im Browser geprüft.
Details zu Architektur und Verträgen stehen in `app/ARCHITEKTUR.md`, `app/ARCHITEKTUR-WELLE3.md`,
`app/ARCHITEKTUR-WELLE4.md`, `app/ARCHITEKTUR-WELLE5.md` und `app/ARCHITEKTUR-ZUGRIFFSSCHUTZ.md`.

## Optionale Beispiele

`deploy/systemd/kobra-control-center.service.example` und `deploy/docker/Dockerfile.example` sind
optionale Beispiele (nicht erforderlich, nicht auf dem Pixel getestet). Pfade, Benutzer und Volumes vor
Gebrauch anpassen; keine Zugangsdaten in Beispieledateien eintragen.

## Lizenz

KOBRA S1 CONTROL CENTER steht unter der GNU General Public License, Version 3 oder später.
Der vollständige Lizenztext liegt in `LICENSE`; Hinweise zu übernommenen Teilen und Bibliotheken stehen
in `NOTICE.md`.
