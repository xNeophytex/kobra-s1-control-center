#!/bin/sh
# Aktualisiert den Quellcode: erst Backup, dann git pull (falls vorhanden),
# Abhängigkeiten und Neustart, wenn der Dienst läuft. Nutzerdaten bleiben unangetastet.
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
. "$SCRIPT_DIR/common.sh"

echo "Schritt 1/4: Sicherheitsbackup vor dem Update ..."
if ! sh "$ROOT/scripts/backup.sh"; then
    echo "Fehler: Backup fehlgeschlagen. Update abgebrochen." >&2
    exit 1
fi

echo "Schritt 2/4: Quellcode aktualisieren ..."
if [ -d "$ROOT/.git" ]; then
    if command -v git >/dev/null 2>&1; then
        if ! git -C "$ROOT" pull --ff-only; then
            echo "Fehler: 'git pull --ff-only' fehlgeschlagen. Update abgebrochen." >&2
            exit 1
        fi
    else
        echo "Hinweis: git wurde nicht gefunden. Der Quellcode wurde nicht automatisch aktualisiert."
    fi
else
    echo "Hinweis: Kein Git-Repository gefunden. Bitte den Quellcode manuell aktualisieren."
fi

echo "Schritt 3/4: Abhängigkeiten aktualisieren ..."
if [ -x "$ROOT/.venv/bin/python" ]; then
    "$ROOT/.venv/bin/python" -m pip install --disable-pip-version-check -r "$ROOT/app/backend/requirements.txt"
else
    echo "Hinweis: .venv fehlt. Bitte nach dem Update 'sh scripts/install.sh' ausführen."
fi

echo "Schritt 4/4: Dienst neu starten (falls er läuft) ..."
DATA_DIR=$(kobra_data_dir)
PID_FILE="$DATA_DIR/kobra.pid"
if PID=$(kobra_pid_from_file "$PID_FILE"); then
    sh "$ROOT/scripts/stop.sh"
    sh "$ROOT/scripts/start.sh"
else
    echo "Hinweis: Der Dienst läuft nicht (oder wird von HomeDroid verwaltet). Bitte später starten bzw. in HomeDroid neu starten."
fi

echo "Update abgeschlossen. Daten, Uploads und Backups wurden nicht angetastet."
