# KOBRA S1 CONTROL CENTER

[![CI](https://github.com/xNeophytex/kobra-s1-control-center/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/xNeophytex/kobra-s1-control-center/actions/workflows/ci.yml)
[English summary](README.en.md)

Selbst gehostete, quelloffene Weboberfläche für den **Anycubic Kobra S1 Combo mit ACE Pro Gen 1** –
eine lokale Alternative zu SimplyPrint. Sie ist für Linux und für Android mit **HomeDroid**
(Alpine unter proot, ohne Root, ohne Docker) gedacht und wurde unter Windows mit Python 3.14 getestet.
Die Oberfläche ist auf Deutsch und portabel: Adressen, Ports, Pfade und Zugangsdaten stehen nicht im
Code, sondern in `.env` oder werden in der Weboberfläche eingegeben.

- **Lizenz:** GPL-3.0-or-later (siehe [LICENSE](LICENSE))
- **Herkunft / übernommene Teile:** siehe [NOTICE.md](NOTICE.md)
- **Version:** 0.1.0 ([Release v0.1.0](https://github.com/xNeophytex/kobra-s1-control-center/releases/tag/v0.1.0))
- **Stand:** Welle 5 (Historie, Statistik, Komfort, Betrieb) ist umgesetzt; die Abschlussprüfung (Welle 6)
  wurde am 30.12.2026 abgeschlossen und nachgebessert. Danach wurde der optionale Zugriffsschutz (Passwort
  oder Zugangstoken) mit Schutz gegen fremde Webseiten eingebaut. Die „Wellen“ sind die Entwicklungsstufen
  des Projekts. Auf dem Pixel/HomeDroid wurde nichts installiert oder geändert.

## Ansichten (Demo-Modus)

| Dashboard | Druckersteuerung | ACE |
|---|---|---|
| ![Dashboard im Demo-Modus](docs/screenshots/demo-dashboard.png) | ![Druckersteuerung im Demo-Modus](docs/screenshots/demo-control.png) | ![ACE im Demo-Modus](docs/screenshots/demo-ace.png) |

<img src="docs/screenshots/demo-mobil.png" alt="Mobilansicht im Demo-Modus (390 px breit)" width="220">

Alle Bilder zeigen den Demo-Modus mit simulierten Daten (kein Drucker verbunden).

## Schnellstart

Du brauchst Linux (oder HomeDroid) oder Windows, **Python 3.12 oder neuer** (getestet mit 3.14 auf
Windows; Linux/Alpine vorgesehen) und Internetzugang zu PyPI.
Node.js ist nur für die Entwicklung nötig; die Weboberfläche hat keinen Build-Schritt.
Docker, systemd und Root-Rechte sind nicht erforderlich.

```sh
git clone https://github.com/xNeophytex/kobra-s1-control-center.git
cd kobra-s1-control-center
sh scripts/install.sh    # legt .venv an, installiert Abhängigkeiten, kopiert .env.example -> .env
# .env anpassen (Host, Port, Datenverzeichnis)
sh scripts/run.sh        # Vordergrundstart zum Testen; Strg+C beendet
```

Dann `http://127.0.0.1:8000/` öffnen. In **Einstellungen** den Anycubic-Slicer-Token eintragen oder den
Demo-Modus bewusst einschalten (dann sind alle Werte klar als simuliert gekennzeichnet).
„Token gültig“ heißt nur: Format plausibel und nicht abgelaufen; ob Anycubic ihn annimmt, zeigt die
Cloud-Prüfung. Für den Hintergrundbetrieb gibt es `sh scripts/start.sh` und `sh scripts/stop.sh`,
für Updates `sh scripts/update.sh`. Mehr unter [Installation und Start](#installation-und-start).

**Nur ausprobieren:** `sh scripts/demo.sh` startet die Oberfläche mit simulierten Daten im Demo-Modus auf
`http://127.0.0.1:8080/`. Der Demo-Datenordner liegt getrennt unter dem Temp-Verzeichnis (`KOBRA_DEMO_DATA_DIR`
ändert das); dein Datenordner `data/` bleibt unberührt. Anderer Port: `KOBRA_DEMO_PORT=8091 sh scripts/demo.sh`.

**Windows:** `powershell -ExecutionPolicy Bypass -File scripts\run.ps1` (oder `scripts\run.cmd`) legt bei
Bedarf `.venv` an, installiert die Abhängigkeiten, kopiert `.env.example` nach `.env` und startet die App.
Der Dauerbetrieb mit `start.sh`/`stop.sh` ist für Linux und HomeDroid gedacht.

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

Was bewusst nicht gebaut ist (z. B. G-Code-Makros, Stromkostenmessung, Benutzerkonten), steht mit
Begründung in [app/BETRIEB.md](app/BETRIEB.md#bewusst-nicht-gebaut).

## Funktionen

- **Kern (Stufe 1):** Token-Eingabe mit Ablaufwarnung (Token nur serverseitig in `data/secrets/`), Cloud-/MQTT-Status,
  Dashboard mit Temperaturen, Fortschritt, Fehlercodes und ACE-Slots; Live-Kamera über WebRTC-Signalisierung
  (sofern die Cloud sie liefert); Steuerung (Pause, Fortsetzen, Abbruch mit Bestätigung, Vorheizen, Lüfter,
  Geschwindigkeit, Licht, Achsen mit Sicherheitsgrenzen, ACE zu-/abführen, Trocknung, Auto-Refill nur wenn belegt).
- **Alltag (Stufe 2):** Filamentlager mit Spulen-IDs, QR-Codes, ACE-Zuordnung, Verbrauch, Kosten und
  Düsenverschleißzähler; Dateibibliothek mit Upload, G-Code-Analyse, Vorschau und Cloud-Upload; Warteschlange mit
  Reihenfolge, Überspringen und manueller Druckplattenfreigabe (nie automatischer Start ohne „Druckplatte gereinigt“).
- **Komfort und Betrieb (Stufe 3 / Welle 5):**
  - **Historie und Statistik:** Druckhistorie mit Verbrauchs-Snapshot (Spule, Material, Farbe, Gramm, Kosten),
    Fehlercode, Notiz, Vorschau, Details und „Erneut drucken“ (lokal oder Cloud, wenn die Datei noch da ist);
    Statistiken mit Zeitraumfilter (7/30 Tage/alle), Erfolgsquote, Druckzeiten, Verbrauch nach Material, Farbe und
    Hersteller, Materialkosten und Ø Materialkosten je Druck (nur fertige Drucke mit bekanntem Spulenpreis);
    Stromkosten sind ausdrücklich nicht verfügbar.
  - **Meldungen:** In-App-Meldungen mit Glocke und Ungelesen-Zähler für Druckstart/-ende/-fehler/-pause, Drucker
    online/offline, Fehlercodes, ACE-Fehler, Cloud-Verlust, abgelaufenen Token, wartende Druckplatte, knappes
    Filament, fehlendes Filament in der Warteschlange und fällige Wartung. Optional Telegram (Bot-API) und E-Mail
    (SMTP); Zugangsdaten liegen getrennt unter `data/secrets/` (Rechte 0600, nie in Antworten/Logs/Backups/Export).
    Browser-Benachrichtigungen nur bei geöffneter Seite.
  - **Wartung und Material:** Wartungsplaner mit 9 Standardaufgaben ohne vorgegebene Intervalle (keine
    Herstellerintervalle erfunden), eigenen Aufgaben, optionalen Intervallen in Druckstunden und/oder Tagen,
    Zählung aus der Druckhistorie, Verlauf und Fällig-Erkennung. Materialprofile mit 12 Richtwerten (PLA, PLA+,
    PETG, ABS, ASA, TPU, PA, PC, PAHT-CF, PETG-CF, PLA-CF, HIPS), Temperaturen, Trocknung und Hinweisen;
    editier- und zurücksetzbar, eigene Profile möglich (Richtwerte ohne Herstellergarantie; ACE Pro Gen 1 trocknet
    höchstens mit 55 °C).
  - **Vorlagen, Dateien, PWA:** Favoriten, eigene Notizen, zuletzt/am häufigsten gedruckte Dateien, lokales
    Umbenennen (nur Anzeigename in der App; die Datei bleibt unverändert), QR-Code je Druckdatei mit Deep-Link;
    PWA mit App-Shell-Cache (keine API-Daten), Offline-Hinweis „letzter bekannter Stand“ und Kiosk-Modus `?kiosk=1`.
  - **Betrieb:** Backups, Exporte, Diagnose mit Log-Ansicht und optionaler Zugriffsschutz (standardmäßig aus).

## Installation und Start

Die Installation steht im [Schnellstart](#schnellstart). Für den Dauerbetrieb:

```sh
sh scripts/start.sh            # Hintergrundstart mit PID-Datei und Log unter <Daten>/logs/kobra.log
sh scripts/stop.sh             # beendet den Hintergrunddienst
```

Danach `http://127.0.0.1:<Port>/` öffnen (bei `KOBRA_HOST=0.0.0.0` die LAN-Adresse des Servers).

### Update

```sh
sh scripts/update.sh
```

Reihenfolge: Sicherheitsbackup → `git pull --ff-only` (falls `.git` vorhanden, sonst Hinweis) →
Abhängigkeiten aktualisieren → Dienst neu starten, falls er über `scripts/start.sh` läuft. Daten, Uploads und
Backups bleiben unangetastet. Ohne Git-Repository den Quellcode manuell ersetzen und danach
`sh scripts/install.sh` und ggf. Neustart ausführen.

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

## Verzeichnisse

```
app/backend/          FastAPI-Anwendung (python -m kobra)
app/frontend/         statische Weboberfläche (klassische Skripte, kein Build)
scripts/              POSIX-sh-Skripte für Installation und Betrieb, Windows-Helfer run.ps1/run.cmd
docs/                 Screenshots (Demo-Modus) und Social-Preview-Bild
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
Nutzerdaten. `.gitignore` schließt `.env`, `data/`, `backups/`, `uploads/`, `logs/`, `*.db`, `*.db-wal`, `*.db-shm`,
`*.db-journal` und `.venv/` aus.

## Zugriffsschutz (optional, standardmäßig aus)

- Einrichten in der Weboberfläche unter *Einstellungen → Zugriffsschutz*: Passwort (mindestens 8 Zeichen) setzen
  oder Zugangstoken erzeugen; der Token wird nur einmal angezeigt. Änderungen, Ausschalten und „Alle Geräte abmelden“
  brauchen das aktuelle Passwort/den aktuellen Token. Bei aktivem Schutz brauchen alle `/api`-Routen außer
  `/api/health` und den öffentlichen Auth-Endpunkten `status`, `login`, `logout` eine Sitzung, ebenso `/ws`.
- **Passwort vergessen:** Dienst zuerst stoppen (`sh scripts/stop.sh`; bei HomeDroid das Deployment stoppen), dann
  `sh scripts/auth-reset.sh` ausführen. Danach ist der Schutz beim nächsten Start aus und kann neu eingerichtet
  werden. Das Skript prüft nur die PID-Datei von `scripts/start.sh`; bei anderem Startweg den Dienst selbst stoppen.
- **Backups** enthalten `data/secrets/` nicht. Nach einer Wiederherstellung auf einer neuen Installation muss der
  Schutz neu eingerichtet werden; auf derselben Installation bleiben die Schutzdateien erhalten.
- Alle Details zu Sitzungscookie, Schutzdateien und bestehenden Skripten stehen in
  [app/BETRIEB.md](app/BETRIEB.md#zugriffsschutz-und-sicherheit).

## Sicherheit und HTTPS (Kurzfassung)

- Tokens und Passwörter liegen nur unter `<Daten>/secrets/` (Verzeichnis 0700, Dateien 0600, soweit das
  Dateisystem POSIX-Rechte kennt) und werden nie an das Frontend, in Logs, Exporte oder Backups geschrieben.
- Schutz gegen fremde Webseiten ist immer aktiv: ändernde `/api`-Anfragen (`POST`/`PUT`/`PATCH`/`DELETE`) brauchen
  einen zum `Host` passenden `Origin`-Header und `X-Kobra-Request: 1`; `/ws` prüft `Origin` und Sitzung; es gibt kein CORS;
  Antworten tragen `X-Frame-Options: DENY` und `Content-Security-Policy: frame-ancestors 'none'`.
- Der eingebaute Server spricht HTTP. **Kamera (WebRTC)**, **PWA-Installation** und **Browser-Benachrichtigungen**
  verlangen HTTPS oder `localhost`. Ohne HTTPS gehen Passwort, Token und Sitzungscookie im LAN im Klartext über
  die Leitung.
- Für das LAN gedacht; keine offenen Ports ins Internet. Für Zugriff von außen VPN oder einen abgesicherten
  HTTPS-Reverse-Proxy verwenden. Der nächste Druck in der Warteschlange startet nie automatisch, solange nicht
  „Druckplatte gereinigt“ bestätigt wurde.
- Details zu Sitzungscookie, Login-Bremse, Demo-Modus und Reverse-Proxy (inkl. `Host`-Header und WebSockets)
  stehen in [app/BETRIEB.md](app/BETRIEB.md#zugriffsschutz-und-sicherheit) und
  [app/BETRIEB.md](app/BETRIEB.md#https-hinweise).

## Betrieb, Backup und Diagnose (Kurzfassung)

- **Pixel 7a mit HomeDroid:** Schritt-für-Schritt-Anleitung in
  [app/BETRIEB.md](app/BETRIEB.md#betrieb-auf-dem-pixel-7a-mit-homedroid-anleitung-noch-nicht-installiert)
  (vorbereitet, aber nicht auf dem Pixel installiert oder getestet).
- **Backup:** automatisch alle 24 Stunden (höchstens 14 automatische Backups, einstellbar in
  *Diagnose → Backup & Export*) oder manuell über die Oberfläche bzw. `sh scripts/backup.sh`; ZIP mit
  `manifest.json`, SQLite-Snapshot `kobra.db` und `uploads/*`, **ohne** `data/secrets/`. Wiederherstellen in der
  Oberfläche oder mit `sh scripts/restore.sh` bei gestopptem Dienst.
- **Exporte:** `GET /api/export/spools.csv`, `GET /api/export/history.csv` und `GET /api/export/json`
  (ohne Secrets; CSV mit Semikolon, UTF-8 mit BOM, deutschem Dezimalkomma und Formelschutz).
- **Diagnose:** `GET /api/diagnostics` und `GET /api/diagnostics/logs?level=warning|error|info|all&limit=100`
  (Ringpuffer der letzten 400 Meldungen seit Serverstart, Tokens und Passwörter maskiert); dauerhafte Logs
  schreibt `scripts/start.sh` nach `<Daten>/logs/kobra.log`.
- Alle Einzelheiten (Backup-Inhalt, Sicherheitsbackup, Löschen, Exportdetails, Log-Maskierung) stehen in
  [app/BETRIEB.md](app/BETRIEB.md#backup-und-wiederherstellung) und
  [app/BETRIEB.md](app/BETRIEB.md#exporte-diagnose-und-logs).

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
im Browser geprüft. GitHub Actions führt die Backend-Tests auf Ubuntu (Python 3.12) und Windows (Python 3.14)
sowie die JavaScript- und Shell-Syntaxprüfung aus.

## Weitere Dokumentation

- [app/BETRIEB.md](app/BETRIEB.md) – Betrieb, Sicherheit, HTTPS, Backup, Exporte, Diagnose, Pixel/HomeDroid
- [README.en.md](README.en.md) – English summary
- [CONTRIBUTING.md](CONTRIBUTING.md) – Tests, Konventionen und Beiträge
- [SECURITY.md](SECURITY.md) – Sicherheitslücken privat melden
- [app/ARCHITEKTUR.md](app/ARCHITEKTUR.md), [app/ARCHITEKTUR-WELLE3.md](app/ARCHITEKTUR-WELLE3.md),
  [app/ARCHITEKTUR-WELLE4.md](app/ARCHITEKTUR-WELLE4.md), [app/ARCHITEKTUR-WELLE5.md](app/ARCHITEKTUR-WELLE5.md),
  [app/ARCHITEKTUR-ZUGRIFFSSCHUTZ.md](app/ARCHITEKTUR-ZUGRIFFSSCHUTZ.md) – Architektur und Verträge
- [NOTICE.md](NOTICE.md) – Herkunft übernommener Teile und Bibliotheken
- `deploy/systemd/kobra-control-center.service.example` und `deploy/docker/Dockerfile.example` – optionale
  Beispiele (nicht erforderlich, nicht auf dem Pixel getestet); Details und Hinweise in
  [app/BETRIEB.md](app/BETRIEB.md#optionale-beispiele)
- Fehler und Wünsche: [GitHub-Issues](https://github.com/xNeophytex/kobra-s1-control-center/issues)

## Lizenz

KOBRA S1 CONTROL CENTER steht unter der GNU General Public License, Version 3 oder später.
Der vollständige Lizenztext liegt in [LICENSE](LICENSE); Hinweise zu übernommenen Teilen und Bibliotheken
stehen in [NOTICE.md](NOTICE.md).
