"""Backups: erstellen, auflisten, löschen, wiederherstellen (Welle 5).

Ein Backup ist eine ZIP-Datei mit ``manifest.json``, einem konsistenten
SQLite-Snapshot ``kobra.db`` und den Uploads unter ``uploads/``.
Geheimnisse (``data/secrets``) sind niemals enthalten.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

logger = logging.getLogger("kobra.backup")

BACKUP_KINDS = ("auto", "manual", "pre_restore")
_FORMAT_VERSION = 1
_MAX_MANIFEST_BYTES = 1_000_000
BACKUP_NAME_RE = re.compile(
    r"^kobra-backup-(\d{8})-(\d{6})-(auto|manual|pre_restore)(-\d+)?\.zip$"
)

_SETTING_AUTO = "backup_auto_enabled"
_SETTING_INTERVAL = "backup_interval_hours"
_SETTING_KEEP = "backup_keep"
_DEFAULT_AUTO = True
_DEFAULT_INTERVAL = 24
_DEFAULT_KEEP = 14

OVERVIEW_NOTE = (
    "Backups enthalten Datenbank und Uploads, aber keine Tokens oder "
    "Passwörter (data/secrets)."
)

Hook = Callable[[], Awaitable[None]]


class BackupError(Exception):
    """Fehler mit HTTP-Status und deutscher Meldung."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now().isoformat(timespec="seconds")


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _safe_upload_name(name: str) -> bool:
    if not name or name in (".", ".."):
        return False
    if "/" in name or "\\" in name or ".." in name or "\x00" in name:
        return False
    return True


def _sqlite_snapshot_sync(src_path: Path, dest_path: Path) -> None:
    """Konsistenter Snapshot über die SQLite-Backup-API."""
    src = sqlite3.connect(str(src_path), timeout=10)
    try:
        dest = sqlite3.connect(str(dest_path))
        try:
            src.backup(dest)
        finally:
            dest.close()
    finally:
        src.close()


class BackupService:
    def __init__(self, db: Any, settings: Any, version: str = "0.1.0") -> None:
        self.db = db
        self.settings = settings
        self.version = version
        self.interval: float = 30.0
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None

    # -------------------------------------------------------------- Lebenszyklus
    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._loop(), name="kobra-backup-loop")

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    async def _loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(self.interval)
                try:
                    await self.maybe_auto_backup()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.debug("Automatisches Backup übersprungen: %s", type(exc).__name__)
        except asyncio.CancelledError:
            return

    # -------------------------------------------------------------- Einstellungen
    async def get_settings(self) -> dict[str, Any]:
        raw_auto = await self.db.get_setting(_SETTING_AUTO)
        auto_enabled = _DEFAULT_AUTO if raw_auto is None else raw_auto == "1"
        raw_interval = await self.db.get_setting(_SETTING_INTERVAL)
        try:
            interval = int(raw_interval) if raw_interval is not None else _DEFAULT_INTERVAL
        except (TypeError, ValueError):
            interval = _DEFAULT_INTERVAL
        if not 1 <= interval <= 8760:
            interval = _DEFAULT_INTERVAL
        raw_keep = await self.db.get_setting(_SETTING_KEEP)
        try:
            keep = int(raw_keep) if raw_keep is not None else _DEFAULT_KEEP
        except (TypeError, ValueError):
            keep = _DEFAULT_KEEP
        if not 1 <= keep <= 100:
            keep = _DEFAULT_KEEP
        return {"auto_enabled": auto_enabled, "interval_hours": interval, "keep": keep}

    async def update_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise BackupError("Ungültige Einstellungen.")
        # Erst alle Felder prüfen, dann schreiben (keine halben Änderungen).
        updates: dict[str, str] = {}
        if "auto_enabled" in payload:
            value = payload["auto_enabled"]
            if not isinstance(value, bool):
                raise BackupError("auto_enabled muss true oder false sein.")
            updates[_SETTING_AUTO] = "1" if value else "0"
        if "interval_hours" in payload:
            value = payload["interval_hours"]
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not 1 <= value <= 8760
            ):
                raise BackupError("Backup-Intervall muss zwischen 1 und 8760 Stunden liegen.")
            updates[_SETTING_INTERVAL] = str(value)
        if "keep" in payload:
            value = payload["keep"]
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not 1 <= value <= 100
            ):
                raise BackupError(
                    "Anzahl aufzubewahrender Backups muss zwischen 1 und 100 liegen."
                )
            updates[_SETTING_KEEP] = str(value)
        await self.db.set_settings(updates)
        return await self.get_settings()

    # ------------------------------------------------------------------- Helfer
    def _backups_dir(self) -> Path:
        directory = Path(self.settings.backups_dir)
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def _upload_files(self) -> list[Path]:
        uploads_dir = Path(self.settings.uploads_dir)
        try:
            entries = list(uploads_dir.iterdir())
        except OSError:
            return []
        files: list[Path] = []
        for entry in entries:
            try:
                if entry.is_symlink() or not entry.is_file():
                    continue
            except OSError:
                continue
            files.append(entry)
        files.sort(key=lambda path: path.name)
        return files

    @staticmethod
    def _kind_from_name(name: str) -> str | None:
        match = BACKUP_NAME_RE.match(name)
        return match.group(3) if match else None

    def _backup_info(self, path: Path) -> dict[str, Any]:
        kind = self._kind_from_name(path.name) or "manual"
        created_at: str | None = None
        try:
            with zipfile.ZipFile(path, "r") as archive:
                info = archive.getinfo("manifest.json")
                if info.file_size <= _MAX_MANIFEST_BYTES:
                    with archive.open(info, "r") as handle:
                        manifest = json.loads(handle.read().decode("utf-8"))
                    if isinstance(manifest, dict) and isinstance(manifest.get("created_at"), str):
                        created_at = manifest["created_at"]
        except Exception:
            created_at = None
        if created_at is None:
            try:
                created_at = datetime.fromtimestamp(
                    path.stat().st_mtime, tz=timezone.utc
                ).isoformat(timespec="seconds")
            except OSError:
                created_at = None
        try:
            size_bytes = path.stat().st_size
        except OSError:
            size_bytes = 0
        return {
            "name": path.name,
            "kind": kind,
            "created_at": created_at,
            "size_bytes": size_bytes,
        }

    def _sorted_backups(self) -> list[dict[str, Any]]:
        directory = Path(self.settings.backups_dir)
        if not directory.is_dir():
            return []
        entries: list[tuple[tuple[str, int, str], dict[str, Any]]] = []
        try:
            paths = list(directory.iterdir())
        except OSError:
            return []
        for path in paths:
            if not BACKUP_NAME_RE.match(path.name):
                continue
            try:
                if not path.is_file():
                    continue
                mtime_ns = path.stat().st_mtime_ns
            except OSError:
                continue
            info = self._backup_info(path)
            key = (str(info.get("created_at") or ""), mtime_ns, path.name)
            entries.append((key, info))
        entries.sort(key=lambda item: item[0], reverse=True)
        return [info for _, info in entries]

    async def list_backups(self) -> list[dict[str, Any]]:
        return self._sorted_backups()

    def _last_regular_backup(
        self, backups: list[dict[str, Any]] | None = None
    ) -> dict[str, Any] | None:
        items = backups if backups is not None else self._sorted_backups()
        for item in items:
            if item.get("kind") in ("auto", "manual"):
                return item
        return None

    # ---------------------------------------------------------------- Erstellen
    async def create_backup(self, kind: str = "manual") -> dict[str, Any]:
        if kind not in BACKUP_KINDS:
            raise BackupError("Ungültige Backup-Art.")
        async with self._lock:
            return await self._create_backup_locked(kind)

    async def _create_backup_locked(self, kind: str) -> dict[str, Any]:
        backups_dir = self._backups_dir()
        data_dir = Path(self.settings.data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        schema_version = await self.db.schema_version()
        created_at = _now_iso()
        uploads = self._upload_files()

        snapshot_fd, snapshot_name = tempfile.mkstemp(
            dir=str(data_dir), prefix=".tmp-backup-", suffix=".db"
        )
        os.close(snapshot_fd)
        zip_fd, zip_name = tempfile.mkstemp(
            dir=str(backups_dir), prefix=".tmp-backup-", suffix=".zip"
        )
        os.close(zip_fd)
        snapshot_path = Path(snapshot_name)
        temp_zip = Path(zip_name)
        try:
            await asyncio.to_thread(_sqlite_snapshot_sync, Path(self.db.path), snapshot_path)
            manifest = {
                "format_version": _FORMAT_VERSION,
                "created_at": created_at,
                "app_version": self.version,
                "db_schema_version": int(schema_version),
                "uploads_count": len(uploads),
            }
            with zipfile.ZipFile(temp_zip, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(
                    "manifest.json",
                    json.dumps(manifest, ensure_ascii=False, indent=2),
                )
                archive.write(snapshot_path, arcname="kobra.db")
                for upload in uploads:
                    archive.write(upload, arcname=f"uploads/{upload.name}")

            stamp = _now().strftime("%Y%m%d-%H%M%S")
            base = f"kobra-backup-{stamp}-{kind}"
            name = self._next_backup_name(backups_dir, base)
            target = backups_dir / name
            os.replace(temp_zip, target)
            size_bytes = target.stat().st_size
        finally:
            for leftover in (snapshot_path, temp_zip):
                try:
                    leftover.unlink(missing_ok=True)
                except OSError:
                    pass

        if kind == "auto":
            try:
                keep = (await self.get_settings())["keep"]
                self._apply_retention(keep)
            except Exception as exc:
                logger.warning("Backup-Aufräumen fehlgeschlagen: %s", type(exc).__name__)

        return {
            "name": name,
            "kind": kind,
            "created_at": created_at,
            "size_bytes": size_bytes,
        }

    @staticmethod
    def _next_backup_name(backups_dir: Path, base: str) -> str:
        """Wählt einen freien Namen fortlaufend, ohne gelöschte Namen wiederzuverwenden."""
        pattern = re.compile(r"^" + re.escape(base) + r"(?:-(\d+))?\.zip$")
        base_taken = False
        suffixes: list[int] = []
        try:
            names = [entry.name for entry in backups_dir.iterdir()]
        except OSError:
            names = []
        for existing in names:
            match = pattern.match(existing)
            if not match:
                continue
            if match.group(1) is None:
                base_taken = True
            else:
                suffixes.append(int(match.group(1)))
        if not base_taken and not suffixes:
            return f"{base}.zip"
        next_suffix = max(suffixes) + 1 if suffixes else 2
        if base_taken and next_suffix < 2:
            next_suffix = 2
        return f"{base}-{next_suffix}.zip"

    def _apply_retention(self, keep: int) -> None:
        backups_dir = self._backups_dir()
        backups = list(reversed(self._sorted_backups()))
        autos = [item for item in backups if item.get("kind") == "auto"]
        while len(autos) > max(1, int(keep)):
            oldest = autos.pop(0)
            try:
                (backups_dir / oldest["name"]).unlink(missing_ok=True)
            except OSError:
                logger.debug("Altes Backup konnte nicht gelöscht werden: %s", oldest["name"])

    async def maybe_auto_backup(self) -> dict[str, Any] | None:
        settings = await self.get_settings()
        if not settings["auto_enabled"]:
            return None
        last = self._last_regular_backup()
        if last is None:
            return await self.create_backup("auto")
        created = _parse_iso(last.get("created_at"))
        if created is None:
            return await self.create_backup("auto")
        elapsed = (_now() - created).total_seconds()
        if elapsed >= settings["interval_hours"] * 3600:
            return await self.create_backup("auto")
        return None

    # ---------------------------------------------------------------- Übersicht
    async def overview(self) -> dict[str, Any]:
        settings = await self.get_settings()
        backups = await self.list_backups()
        last = self._last_regular_backup(backups)
        last_backup_at = last.get("created_at") if last else None
        next_auto_at: str | None = None
        if settings["auto_enabled"] and last_backup_at:
            created = _parse_iso(last_backup_at)
            if created is not None:
                next_auto_at = (
                    created + timedelta(hours=settings["interval_hours"])
                ).isoformat(timespec="seconds")
        return {
            "backups": backups,
            "settings": settings,
            "last_backup_at": last_backup_at,
            "next_auto_at": next_auto_at,
            "note": OVERVIEW_NOTE,
        }

    # ------------------------------------------------------------ Pfad / Löschen
    def resolve_backup_path(self, name: str) -> Path:
        if not isinstance(name, str) or not BACKUP_NAME_RE.match(name):
            raise BackupError("Ungültiger Backup-Name.")
        backups_dir = Path(self.settings.backups_dir)
        path = backups_dir / name
        try:
            if path.parent.resolve() != backups_dir.resolve():
                raise BackupError("Ungültiger Backup-Name.")
            if not path.is_file():
                raise BackupError("Backup nicht gefunden.", 404)
        except BackupError:
            raise
        except OSError as exc:
            raise BackupError("Backup nicht gefunden.", 404) from exc
        return path

    async def delete_backup(self, name: str) -> dict[str, Any]:
        path = self.resolve_backup_path(name)
        try:
            path.unlink()
        except OSError as exc:
            raise BackupError("Backup konnte nicht gelöscht werden.", 500) from exc
        return {"ok": True, "message": "Backup gelöscht."}

    # ------------------------------------------------------------- Wiederherstellen
    def _validate_and_extract(
        self, backup_path: Path, work_dir: Path
    ) -> tuple[Path, list[Path], int, int]:
        """Prüft das ZIP und entpackt es sicher in work_dir."""
        invalid = BackupError("Backup-Datei ist ungültig.")
        extracted_db = work_dir / "kobra.db"
        extracted_uploads_dir = work_dir / "uploads"
        extracted_uploads_dir.mkdir(parents=True, exist_ok=True)
        extracted_uploads: list[Path] = []
        try:
            archive = zipfile.ZipFile(backup_path, "r")
        except (zipfile.BadZipFile, OSError) as exc:
            raise invalid from exc

        with archive:
            try:
                infos = archive.infolist()
                names = [info.filename for info in infos]
                if len(names) != len(set(names)):
                    raise invalid
                if "manifest.json" not in names or "kobra.db" not in names:
                    raise invalid
                manifest_info = archive.getinfo("manifest.json")
                if manifest_info.file_size > _MAX_MANIFEST_BYTES:
                    raise invalid
                with archive.open(manifest_info, "r") as handle:
                    manifest = json.loads(handle.read().decode("utf-8"))
                if not isinstance(manifest, dict):
                    raise invalid
                if manifest.get("format_version") != _FORMAT_VERSION:
                    raise invalid
                manifest_schema = manifest.get("db_schema_version")
                if isinstance(manifest_schema, bool) or not isinstance(manifest_schema, int):
                    raise invalid

                seen_uploads: set[str] = set()
                upload_entries: list[zipfile.ZipInfo] = []
                for info in infos:
                    name = info.filename
                    if name in ("manifest.json", "kobra.db"):
                        if info.is_dir():
                            raise invalid
                        continue
                    if name == "uploads/":
                        continue
                    if name.startswith("uploads/"):
                        upload_name = name[len("uploads/"):]
                        if not _safe_upload_name(upload_name):
                            raise invalid
                        if upload_name in seen_uploads:
                            raise invalid
                        seen_uploads.add(upload_name)
                        upload_entries.append(info)
                        continue
                    raise invalid

                with archive.open("kobra.db", "r") as src:
                    with open(extracted_db, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                for info in upload_entries:
                    upload_name = info.filename[len("uploads/"):]
                    target = extracted_uploads_dir / upload_name
                    with archive.open(info, "r") as src:
                        with open(target, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                    extracted_uploads.append(target)
            except BackupError:
                raise
            except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError, KeyError) as exc:
                raise invalid from exc

        # Integrität der entpackten Datenbank prüfen.
        try:
            conn = sqlite3.connect(str(extracted_db))
            try:
                row = conn.execute("PRAGMA integrity_check").fetchone()
                if not row or str(row[0]).lower() != "ok":
                    raise invalid
                row = conn.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
                ).fetchone()
                extracted_schema = int(row[0]) if row else 0
            finally:
                conn.close()
        except BackupError:
            raise
        except (sqlite3.Error, ValueError, TypeError) as exc:
            raise invalid from exc
        if extracted_schema < 1:
            raise invalid
        return extracted_db, extracted_uploads, manifest_schema, extracted_schema

    async def restore_backup(
        self,
        name: str,
        before_restore: Hook | None = None,
        after_restore: Hook | None = None,
    ) -> dict[str, Any]:
        backup_path = self.resolve_backup_path(name)
        data_dir = Path(self.settings.data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        work_dir = Path(tempfile.mkdtemp(prefix=".restore_tmp-", dir=str(data_dir)))
        try:
            result = await asyncio.to_thread(self._validate_and_extract, backup_path, work_dir)
            extracted_db, extracted_uploads, manifest_schema, extracted_schema = result
            try:
                current_schema = int(await self.db.schema_version())
            except Exception as exc:
                raise BackupError("Wiederherstellung fehlgeschlagen.", 500) from exc
            if manifest_schema > current_schema or extracted_schema > current_schema:
                raise BackupError("Backup stammt von einer neueren Version.")

            try:
                safety = await self.create_backup("pre_restore")
            except BackupError:
                raise
            except Exception as exc:
                logger.error("Sicherheitsbackup fehlgeschlagen: %s", type(exc).__name__)
                raise BackupError(
                    "Sicherheitsbackup vor der Wiederherstellung fehlgeschlagen.", 500
                ) from exc

            async with self._lock:
                # Auch wenn der Vorher-Hook abbricht, wird der Nachher-Hook
                # versucht, damit Dienste und Datenbank nicht halb gestoppt bleiben.
                before_started = False
                after_done = False
                try:
                    before_started = True
                    if before_restore is not None:
                        await before_restore()
                    else:
                        await self.db.close()

                    db_path = Path(self.db.path)
                    for suffix in ("", "-wal", "-shm"):
                        candidate = Path(str(db_path) + suffix)
                        try:
                            candidate.unlink(missing_ok=True)
                        except OSError as exc:
                            raise BackupError(
                                "Wiederherstellung fehlgeschlagen.", 500
                            ) from exc
                    db_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(extracted_db, db_path)

                    uploads_dir = Path(self.settings.uploads_dir)
                    uploads_dir.mkdir(parents=True, exist_ok=True)
                    for entry in list(uploads_dir.iterdir()):
                        try:
                            if entry.is_file() or entry.is_symlink():
                                entry.unlink()
                        except OSError:
                            pass
                    for upload in extracted_uploads:
                        shutil.copyfile(upload, uploads_dir / upload.name)

                    if after_restore is not None:
                        await after_restore()
                    else:
                        await self.db.connect()
                    after_done = True
                except Exception as exc:
                    if isinstance(exc, BackupError):
                        wrapped: Exception = exc
                    else:
                        logger.error(
                            "Wiederherstellung fehlgeschlagen: %s", type(exc).__name__
                        )
                        wrapped = BackupError("Wiederherstellung fehlgeschlagen.", 500)
                    if before_started and not after_done:
                        try:
                            if after_restore is not None:
                                await after_restore()
                            else:
                                await self.db.connect()
                        except Exception as exc2:
                            logger.error(
                                "Dienste nach Fehler nicht gestartet: %s",
                                type(exc2).__name__,
                            )
                    raise wrapped from exc

            return {
                "ok": True,
                "message": "Backup wiederhergestellt.",
                "restored_from": name,
                "safety_backup": safety["name"],
            }
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
