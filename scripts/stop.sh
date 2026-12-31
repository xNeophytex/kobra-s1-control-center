#!/bin/sh
# Stoppt den im Hintergrund gestarteten Dienst sauber.
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
. "$SCRIPT_DIR/common.sh"

DATA_DIR=$(kobra_data_dir)
PID_FILE="$DATA_DIR/kobra.pid"

if [ ! -f "$PID_FILE" ]; then
    echo "Keine PID-Datei gefunden ($PID_FILE). Läuft der Dienst?"
    exit 0
fi

PID=$(cat "$PID_FILE" 2>/dev/null || true)
case "$PID" in
    ''|*[!0-9]*)
        rm -f "$PID_FILE"
        echo "PID-Datei war leer oder ungültig und wurde entfernt."
        exit 0
        ;;
esac

if ! kill -0 "$PID" 2>/dev/null; then
    rm -f "$PID_FILE"
    echo "Der Dienst läuft nicht mehr (PID $PID). PID-Datei entfernt."
    exit 0
fi

kill "$PID" 2>/dev/null || true
i=0
while kill -0 "$PID" 2>/dev/null; do
    i=$((i + 1))
    if [ "$i" -ge 10 ]; then
        echo "Fehler: Der Dienst (PID $PID) hat sich nicht innerhalb von 10 Sekunden beendet." >&2
        exit 1
    fi
    sleep 1
done

rm -f "$PID_FILE"
echo "Dienst gestoppt (PID $PID)."
