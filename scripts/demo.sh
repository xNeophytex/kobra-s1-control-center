#!/bin/sh
# Startet die Oberfläche im Demo-Modus mit simulierten Daten und einem eigenen
# Datenordner. Der normale Datenordner (data/) bleibt unberührt.
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
PY="$ROOT/.venv/bin/python"
if [ ! -x "$PY" ] && [ -x "$ROOT/.venv/Scripts/python.exe" ]; then
    # Git Bash unter Windows: .venv legt python.exe unter Scripts ab.
    PY="$ROOT/.venv/Scripts/python.exe"
fi

if [ ! -x "$PY" ]; then
    echo "Fehler: .venv fehlt oder ist unvollständig. Bitte zuerst 'sh scripts/install.sh' ausführen." >&2
    exit 1
fi

DEMO_PORT="${KOBRA_DEMO_PORT:-8080}"
case "$DEMO_PORT" in
    ''|*[!0-9]*)
        echo "Fehler: KOBRA_DEMO_PORT muss eine Zahl zwischen 1 und 65535 sein (Standard: 8080)." >&2
        exit 1
        ;;
esac
if [ "$DEMO_PORT" -lt 1 ] || [ "$DEMO_PORT" -gt 65535 ]; then
    echo "Fehler: KOBRA_DEMO_PORT muss zwischen 1 und 65535 liegen (Standard: 8080)." >&2
    exit 1
fi

if [ -n "${KOBRA_DEMO_DATA_DIR:-}" ]; then
    DEMO_DATA_DIR="$KOBRA_DEMO_DATA_DIR"
    case "$DEMO_DATA_DIR" in
        "~") DEMO_DATA_DIR="$HOME" ;;
        "~/"*) DEMO_DATA_DIR="$HOME/${DEMO_DATA_DIR#\~/}" ;;
        /*|[A-Za-z]:*) ;;
        *) DEMO_DATA_DIR="$ROOT/$DEMO_DATA_DIR" ;;
    esac
else
    DEMO_DATA_DIR="${TMPDIR:-/tmp}/kobra-s1-demo"
fi
mkdir -p "$DEMO_DATA_DIR"
if command -v cygpath >/dev/null 2>&1; then
    # Git Bash unter Windows: POSIX-Pfad in einen Windows-Pfad umwandeln.
    DEMO_DATA_DIR=$(cygpath -m "$DEMO_DATA_DIR")
fi

echo "Demo-Modus: simulierte Daten, kein Drucker verbunden."
echo "Eigener Datenordner: $DEMO_DATA_DIR"
echo "Adresse: http://127.0.0.1:$DEMO_PORT"
echo "Beenden: Strg+C"
echo ""

export KOBRA_DEMO_MODE=1
export KOBRA_HOST=127.0.0.1
export KOBRA_PORT="$DEMO_PORT"
export KOBRA_DATA_DIR="$DEMO_DATA_DIR"

cd "$ROOT/app/backend"
exec "$PY" -m kobra
