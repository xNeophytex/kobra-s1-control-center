#!/bin/sh
# Startet den Dienst im Hintergrund mit PID-Datei und Logdatei im Datenverzeichnis.
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
. "$SCRIPT_DIR/common.sh"

if [ ! -x "$ROOT/.venv/bin/python" ]; then
    echo "Fehler: .venv fehlt. Bitte zuerst 'sh scripts/install.sh' ausführen." >&2
    exit 1
fi

DATA_DIR=$(kobra_data_dir)
mkdir -p "$DATA_DIR/logs"
PID_FILE="$DATA_DIR/kobra.pid"
LOG_FILE="$DATA_DIR/logs/kobra.log"

if PID=$(kobra_pid_from_file "$PID_FILE"); then
    echo "Der Dienst läuft bereits (PID $PID)."
    exit 0
fi
rm -f "$PID_FILE"

nohup sh "$ROOT/scripts/run.sh" >> "$LOG_FILE" 2>&1 &
PID=$!
echo "$PID" > "$PID_FILE"
sleep 1

if ! kill -0 "$PID" 2>/dev/null; then
    rm -f "$PID_FILE"
    echo "Fehler: Der Dienst konnte nicht gestartet werden." >&2
    echo "Bitte Log prüfen: $LOG_FILE" >&2
    exit 1
fi

PORT=$(kobra_port)
echo "Kobra S1 Control Center läuft im Hintergrund (PID $PID)."
echo "Adresse: http://127.0.0.1:$PORT"
echo "Log:     $LOG_FILE"
echo "Stoppen: sh scripts/stop.sh"
