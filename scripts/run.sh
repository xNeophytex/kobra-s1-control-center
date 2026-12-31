#!/bin/sh
# Startet den Dienst im Vordergrund (für HomeDroid, systemd oder manuellen Start).
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
PY="$ROOT/.venv/bin/python"

if [ ! -x "$PY" ]; then
    echo "Fehler: .venv fehlt oder ist unvollständig. Bitte zuerst 'sh scripts/install.sh' ausführen." >&2
    exit 1
fi

cd "$ROOT/app/backend"
exec "$PY" -m kobra
