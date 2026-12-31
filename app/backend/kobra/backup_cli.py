"""Kommandozeile für Backups: python -m kobra.backup_cli create|list|restore.

Läuft ohne Server. Für die Wiederherstellung muss der Dienst gestoppt sein
(``scripts/restore.sh`` prüft das). Ausgaben enthalten keine Geheimnisse.
"""

from __future__ import annotations

import asyncio
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import VERSION
from .backup import BACKUP_NAME_RE, BackupError, BackupService
from .config import ensure_data_dirs, load_settings
from .db import Database

USAGE = "Aufruf: python -m kobra.backup_cli create | list | restore <backup-name|pfad-zur-zip>"


def _format_size(size_bytes: int) -> str:
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes} Bytes"


async def _run(argv: list[str]) -> int:
    if not argv:
        print(USAGE, file=sys.stderr)
        return 1
    command = argv[0]
    if command not in ("create", "list", "restore"):
        print(USAGE, file=sys.stderr)
        return 1
    if command == "restore" and len(argv) < 2:
        print(USAGE, file=sys.stderr)
        return 1

    settings = load_settings()
    ensure_data_dirs(settings)
    db = Database(settings.db_path)
    await db.connect()
    service = BackupService(db=db, settings=settings, version=VERSION)
    try:
        if command == "create":
            backup = await service.create_backup("manual")
            print(
                f"Backup erstellt: {backup['name']} "
                f"({_format_size(int(backup['size_bytes']))})."
            )
            return 0
        if command == "list":
            backups = await service.list_backups()
            if not backups:
                print("Keine Backups vorhanden.")
                return 0
            for item in backups:
                print(
                    f"{item['name']}  {item['kind']}  {item['created_at'] or '?'}  "
                    f"{_format_size(int(item['size_bytes']))}"
                )
            return 0

        # restore
        argument = argv[1]
        target = argument
        if not BACKUP_NAME_RE.match(argument):
            source = Path(argument).expanduser()
            if not source.is_file():
                print("Fehler: Backup nicht gefunden.", file=sys.stderr)
                return 1
            name = source.name if BACKUP_NAME_RE.match(source.name) else None
            if name is None:
                stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
                name = f"kobra-backup-{stamp}-manual.zip"
            backups_dir = Path(settings.backups_dir)
            backups_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, backups_dir / name)
            target = name
        result = await service.restore_backup(target)
        print(
            f"Backup wiederhergestellt: {result['restored_from']}. "
            f"Sicherheitsbackup: {result['safety_backup']}."
        )
        return 0
    except BackupError as exc:
        print(f"Fehler: {exc.message}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Fehler: Unerwarteter Fehler ({type(exc).__name__}).", file=sys.stderr)
        return 1
    finally:
        await db.close()


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(_run(list(sys.argv[1:] if argv is None else argv)))


if __name__ == "__main__":
    raise SystemExit(main())
