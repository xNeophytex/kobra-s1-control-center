#!/bin/sh
# Installiert die Abhängigkeiten in eine lokale .venv (kein Root, kein systemd).
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
PYTHON_BIN="${PYTHON:-python3}"

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    echo "Fehler: $PYTHON_BIN wurde nicht gefunden. Bitte Python 3.12 oder neuer installieren." >&2
    exit 1
fi
if ! "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)'; then
    echo "Fehler: Python 3.12 oder neuer wird benötigt (gefunden: $PYTHON_BIN)." >&2
    exit 1
fi

cd "$ROOT"
if [ ! -x "$ROOT/.venv/bin/python" ]; then
    echo "Lege virtuelle Umgebung .venv an ..."
    "$PYTHON_BIN" -m venv "$ROOT/.venv"
fi

echo "Installiere Abhängigkeiten aus app/backend/requirements.txt ..."
"$ROOT/.venv/bin/python" -m pip install --disable-pip-version-check -r "$ROOT/app/backend/requirements.txt"

if [ ! -f "$ROOT/.env" ]; then
    cp "$ROOT/.env.example" "$ROOT/.env"
    echo ".env wurde aus .env.example angelegt. Bitte Werte prüfen (Host, Port, Datenverzeichnis)."
else
    echo ".env ist bereits vorhanden und bleibt unverändert."
fi

echo ""
echo "Fertig. Nächste Schritte:"
echo "  1. .env prüfen (KOBRA_HOST, KOBRA_PORT, KOBRA_DATA_DIR)."
echo "  2. Start im Vordergrund: sh scripts/run.sh"
echo "     oder im Hintergrund:  sh scripts/start.sh"
echo "  3. Weboberfläche öffnen und Token in den Einstellungen eintragen."
echo "     Der Demo-Modus ist standardmäßig aus."
