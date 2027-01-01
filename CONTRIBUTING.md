# Mitmachen

Danke für dein Interesse an KOBRA S1 CONTROL CENTER. Fehlerberichte, Ideen, Doku-Korrekturen und
Pull Requests sind willkommen. Das Projekt ist ein Freizeitprojekt; Antworten können etwas dauern.

## Voraussetzungen

- Python 3.12 oder neuer (getestet mit 3.14 auf Windows)
- Node.js nur für die JavaScript-Syntaxprüfung nötig
- Kein Build-Schritt: Das Frontend besteht aus klassischen Skripten in `app/frontend/assets/`

## Tests und Prüfungen

```sh
# Abhängigkeiten inkl. Testpakete (Linux; Windows: .venv/Scripts/python.exe)
.venv/bin/python -m pip install -r app/backend/requirements-dev.txt

# Backend-Tests (Attrappen und Demo-Modus, keine echten Cloud- oder Mail-Aufrufe)
cd app/backend && ../../.venv/bin/python -m pytest tests -q

# JavaScript-Syntaxprüfung
cd app/frontend
for f in assets/api.js assets/app.js assets/views/*.js sw.js; do node --check "$f"; done

# Shell-Syntaxprüfung
for f in scripts/*.sh; do sh -n "$f"; done
```

GitHub Actions prüft dasselbe bei jedem Push auf `main` und bei Pull Requests:
Backend-Tests auf Ubuntu (Python 3.12) und Windows (Python 3.14), JavaScript- und Shell-Syntax.

## Demo-Modus

Zum Ausprobieren ohne Drucker und ohne eigene Daten:

```sh
sh scripts/demo.sh
```

Der Demo-Modus nutzt einen eigenen Datenordner unter dem Temp-Verzeichnis. Alle Werte sind simuliert
und in der Oberfläche gekennzeichnet. Der normale Datenordner `data/` bleibt unberührt.

## Konventionen

- Die Oberfläche und die Dokumentation sind auf Deutsch. Neue Texte bitte ebenfalls auf Deutsch.
- Keine neuen Build-Werkzeuge oder Frameworks im Frontend; klassische Skripte und CSS wie bisher.
- Keine Zugangsdaten, Tokens oder Passwörter im Code, in Logs, Tests, Screenshots oder `.env`-Beispielen.
  Secrets liegen nur unter `<Daten>/secrets/`.
- Tests nutzen Attrappen und den Demo-Modus. Sie kontaktieren weder die Anycubic Cloud noch
  Telegram/E-Mail noch einen echten Drucker.
- Ehrlich dokumentieren: Was getestet ist, wird als geprüft beschrieben; was nur mit Attrappen
  geprüft ist, bleibt als „nicht gegen echte Dienste getestet“ gekennzeichnet.
- Bestehende Skripte (`install.sh`, `run.sh`, `start.sh`, `stop.sh`, `backup.sh`, `restore.sh`,
  `update.sh`, `auth-reset.sh`, `demo.sh`) sollen weiter funktionieren.
- Änderungen an Datenbankstruktur, API oder Verhalten gehören in die passende Architekturdatei unter `app/`.

## Fehler melden

- Bitte die [Issue-Vorlagen](https://github.com/xNeophytex/kobra-s1-control-center/issues/new/choose) nutzen.
- Keine Tokens, Passwörter, Sitzungscookies oder Auszüge aus `data/secrets/` in Issues, Logs oder
  Screenshots schreiben. Vorher entfernen oder im Demo-Modus nachstellen.
- Sicherheitslücken bitte privat melden; siehe [SECURITY.md](SECURITY.md).

## Pull Requests

- Klein und fokussiert halten; eine Änderung, ein Thema.
- Beschreiben, was geprüft wurde und was nicht (z. B. nur Demo-Modus, kein echter Drucker).
- Tests für geänderte Logik ergänzen oder anpassen. Bei Frontend-Änderungen `node --check`,
  bei Skript-Änderungen `sh -n` ausführen.
- Keine Dateien aus `data/`, `.env` oder Secrets einchecken.
