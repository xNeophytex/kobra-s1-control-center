# KOBRA S1 CONTROL CENTER – Betrieb und Referenz

Ergänzung zur [README](../README.md). Dieses Dokument enthält die ausführlichen Hinweise zu Betrieb,
Sicherheit, HTTPS, Backup, Exporten, Diagnose und der Anleitung für den Pixel 7a mit HomeDroid.
Alle Angaben gelten unverändert.

## Demo-Modus und Windows-Starthelfer

- `sh scripts/demo.sh` startet die Oberfläche im Demo-Modus mit simulierten Daten und einem eigenen
  Datenordner unter `${TMPDIR:-/tmp}/kobra-s1-demo` (Standard-Port `8080`, Bind `127.0.0.1`).
  `KOBRA_DEMO_DATA_DIR` und `KOBRA_DEMO_PORT` überschreiben beides. Die Demo-Werte werden als
  Umgebungsvariablen gesetzt und haben Vorrang vor `.env`; der normale Datenordner `data/` bleibt unberührt.
  Voraussetzung ist eine vorhandene `.venv` (`sh scripts/install.sh`).
- Der Demo-Datenordner ist nur für die Ansicht gedacht und kann jederzeit gelöscht werden; beim nächsten
  Start entsteht eine neue Demo-Datenbank.
- Unter Windows startet `powershell -ExecutionPolicy Bypass -File scripts\run.ps1` (oder `scripts\run.cmd`)
  die App im Vordergrund. Fehlt `.venv`, wird es mit `py -3` bzw. `python` angelegt und
  `app/backend/requirements.txt` installiert; fehlt `.env`, wird sie aus `.env.example` kopiert.
  Die Hintergrundskripte `start.sh`/`stop.sh` und `update.sh` sind POSIX-sh-Skripte für Linux und HomeDroid.

## Bewusst nicht gebaut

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

## Zugriffsschutz und Sicherheit

### Zugriffsschutz einrichten und zurücksetzen

- Der Schutz ist standardmäßig **aus**; bestehende Skripte (`install.sh`, `run.sh`, `start.sh`, `stop.sh`, `backup.sh`,
  `restore.sh`, `update.sh`) arbeiten weiter lokal und unverändert.
- Einrichten in der Weboberfläche unter *Einstellungen → Zugriffsschutz*: Passwort setzen oder Zugangstoken erzeugen.
  Änderungen, Ausschalten und „Alle Geräte abmelden“ brauchen das aktuelle Passwort/den aktuellen Token.
- Sitzungsschlüssel unter `data/secrets/session.key`; bei aktivem Schutz brauchen alle `/api`-Routen außer
  `/api/health` und den öffentlichen Auth-Endpunkten `status`, `login`, `logout` eine Sitzung, ebenso `/ws`.
  Cookie und Login-Bremse: siehe *Sicherheit*.
- **Passwort vergessen:** Dienst zuerst stoppen (`sh scripts/stop.sh`; bei HomeDroid das Deployment stoppen), dann
  `sh scripts/auth-reset.sh` ausführen. Danach ist der Schutz beim nächsten Start aus und kann neu eingerichtet werden.
  Das Skript prüft nur die PID-Datei von `scripts/start.sh`; bei anderem Startweg den Dienst selbst stoppen.
- **Backups** enthalten `data/secrets/` nicht. Nach einer Wiederherstellung auf einer neuen Installation muss der Schutz
  neu eingerichtet werden; auf derselben Installation bleiben die Schutzdateien erhalten.

### Sicherheit

- Tokens und Passwörter liegen nur unter `<Daten>/secrets/` (Verzeichnis 0700, Dateien 0600, soweit das
  Dateisystem POSIX-Rechte kennt) und werden nie an das Frontend, in Logs, Exporte oder Backups geschrieben.
  Der Zugriffsschutz speichert nur einen PBKDF2-SHA256-Prüfwert des Passworts bzw. einen SHA-256-Prüfwert des Tokens
  (`auth.json`) und den Sitzungsschlüssel (`session.key`); Passwort und Token selbst werden nicht gespeichert.
- Schutz gegen fremde Webseiten ist immer aktiv (auch bei ausgeschaltetem Zugriffsschutz): ändernde `/api`-Anfragen
  (`POST`/`PUT`/`PATCH`/`DELETE`) brauchen einen zum `Host` passenden `Origin`-Header und `X-Kobra-Request: 1`; `/ws` prüft `Origin` und Sitzung;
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
  *Diagnose → Backup & Export*); Backups liegen unter `<Daten>/backups`. Automatische Backups laufen nur, solange der Server läuft; beim ersten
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

## Exporte, Diagnose und Logs

Unter *Diagnose → Backup & Export* (und in der Historie verlinkt):

- `GET /api/export/spools.csv` – Spulenlager (Semikolon, UTF-8 mit BOM, deutsches Dezimalkomma, Formelschutz)
- `GET /api/export/history.csv` – Druckhistorie (eine Zeile je Eintrag, Material/Farbe/Spule zusammengefasst)
- `GET /api/export/json` – alle Anwendungstabellen (ohne Secrets; `data/secrets` wird nie gelesen)

CSV-Zellen, die mit `=`, `+`, `-` oder `@` beginnen, werden mit `'` entschärft. Zeilenumbrüche in Texten
werden durch Leerzeichen ersetzt.

### Diagnose und Logs

- `GET /api/diagnostics`: alte Basiswerte (Version, Python, Plattform, OpenSSL, Uptime, Datenverzeichnis,
  DB-Größe, Demo-Modus, Verbindung, Token-Kurzstatus) plus CPU-Last, RAM, Speicherplatz, Uploads, Kamera-Status,
  Drucker-Status, letzter Datenabruf und letzte Fehler (max. 5).
- `GET /api/diagnostics/logs?level=warning|error|info|all&limit=100`: Ringpuffer der letzten 400 Meldungen
  seit Serverstart. JWT-artige Tokens, `Bearer`-Werte, Telegram-Bot-Tokens und Werte nach
  `token=`, `password=`, `passwort=`, `secret=`, `authorization:` sowie JSON-/Quoted-Schlüssel wie `"token": "..."`,
  `"smtp_password": "..."` oder `api_key=...` werden vor dem Speichern durch `***` ersetzt.
  Die Log-Ansicht ist kein dauerhaftes Log-Archiv; dauerhafte Logs schreibt `scripts/start.sh` nach
  `<Daten>/logs/kobra.log`.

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

## Optionale Beispiele

`deploy/systemd/kobra-control-center.service.example` und `deploy/docker/Dockerfile.example` sind
optionale Beispiele (nicht erforderlich, nicht auf dem Pixel getestet). Pfade, Benutzer und Volumes vor
Gebrauch anpassen; keine Zugangsdaten in Beispieledateien eintragen.
