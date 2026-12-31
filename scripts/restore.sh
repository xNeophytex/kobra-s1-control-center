#!/bin/sh
# Stellt ein Backup wieder her. Der Dienst muss dafür gestoppt sein.
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
. "$SCRIPT_DIR/common.sh"

if [ "$#" -lt 1 ] || [ -z "${1:-}" ]; then
    echo "Aufruf: sh scripts/restore.sh <backup-name|pfad-zur-zip>" >&2
    exit 1
fi

DATA_DIR=$(kobra_data_dir)
PID_FILE="$DATA_DIR/kobra.pid"
if PID=$(kobra_pid_from_file "$PID_FILE"); then
    echo "Fehler: Der Dienst läuft (PID $PID). Bitte zuerst 'sh scripts/stop.sh' ausführen." >&2
    exit 1
fi

if ! PY=$(kobra_python); then
    echo "Fehler: Kein Python gefunden. Bitte zuerst 'sh scripts/install.sh' ausführen." >&2
    exit 1
fi

cd "$ROOT/app/backend"
exec "$PY" -m kobra.backup_cli restore "$1"
