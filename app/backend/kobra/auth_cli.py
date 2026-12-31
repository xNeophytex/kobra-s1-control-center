"""Lokaler Notweg für den Zugriffsschutz: Status und Zurücksetzen.

Läuft ohne Server. Für das Zurücksetzen muss der Dienst gestoppt sein
(``scripts/auth-reset.sh`` prüft das). Passwörter oder Tokens werden weder
ausgegeben noch gelöscht protokolliert.
"""

from __future__ import annotations

import sys
from pathlib import Path

from .auth import AuthManager
from .config import load_settings

USAGE = "Aufruf: python -m kobra.auth_cli status | reset"


def _run(argv: list[str]) -> int:
    if not argv or argv[0] not in ("status", "reset"):
        print(USAGE, file=sys.stderr)
        return 1
    settings = load_settings()
    auth = AuthManager(Path(settings.data_dir))
    if argv[0] == "status":
        if auth.corrupt:
            print("Zugriffsschutz: Datei beschädigt (bitte zurücksetzen).")
        elif auth.enabled:
            print(f"Zugriffsschutz: aktiv ({auth.mode}).")
        else:
            print("Zugriffsschutz: aus.")
        return 0
    was_enabled = auth.enabled
    auth.clear()
    if not was_enabled:
        print("Zugriffsschutz ist bereits aus.")
        return 0
    print(
        "Zugriffsschutz zurückgesetzt. Beim nächsten Start ist der Schutz aus; "
        "in den Einstellungen kann er neu eingerichtet werden."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    return _run(list(sys.argv[1:] if argv is None else argv))


if __name__ == "__main__":
    raise SystemExit(main())
