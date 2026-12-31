#!/bin/sh
# Erstellt ein manuelles Backup über die Backup-Kommandozeile.
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
. "$SCRIPT_DIR/common.sh"

if ! PY=$(kobra_python); then
    echo "Fehler: Kein Python gefunden. Bitte zuerst 'sh scripts/install.sh' ausführen." >&2
    exit 1
fi

cd "$ROOT/app/backend"
exec "$PY" -m kobra.backup_cli create
