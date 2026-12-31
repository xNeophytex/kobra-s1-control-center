"""Lokale G-Code-Dateibibliothek mit Analyse, Vorschau und Cloud-Anbindung (Welle 4).

Dateien werden unverändert unter ``settings.uploads_dir`` gespeichert. Die
Analyse läuft in einem Worker-Thread. Cloud-Funktionen sind nur nutzbar, wenn
ein Cloud-Dienst übergeben wurde und der Aufrufer den Demo-Modus ausschließt.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .cloud import CloudCommandFailed, CloudUnavailable
from .gcode_analysis import analyze_gcode, build_requirements

logger = logging.getLogger("kobra.files")

MAX_UPLOAD_BYTES = 100 * 1024 * 1024
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class FileError(Exception):
    """Validierungs- oder Zugriffsfehler mit deutscher Meldung."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _clean_filename(filename: str | None) -> str:
    if not filename:
        return ""
    name = str(filename).replace("\\", "/").split("/")[-1]
    name = _CONTROL_RE.sub("", name).strip()
    return name


def cloud_error(exc: BaseException) -> tuple[int, str]:
    """Cloud-Ausnahme → (HTTP-Status, deutsche Meldung)."""
    if isinstance(exc, CloudUnavailable):
        return 503, exc.message
    if isinstance(exc, CloudCommandFailed):
        return 502, exc.message
    if isinstance(exc, FileError):
        return exc.status_code, exc.message
    logger.warning("Cloud-Anfrage fehlgeschlagen: %s", type(exc).__name__)
    return 502, "Cloud-Anfrage fehlgeschlagen."


class FileLibrary:
    def __init__(self, db: Any, settings: Any, cloud: Any | None = None) -> None:
        self.db = db
        self.settings = settings
        self.cloud = cloud

    # ------------------------------------------------------------- Hilfsmittel
    @property
    def uploads_dir(self) -> Path:
        directory = Path(self.settings.uploads_dir)
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def file_path(self, row: dict[str, Any]) -> Path:
        return Path(self.settings.uploads_dir) / str(row["stored_name"])

    def preview_path(self, row: dict[str, Any]) -> Path | None:
        name = row.get("preview_name")
        if not name:
            return None
        return Path(self.settings.uploads_dir) / str(name)

    def _row_to_dict(self, row: dict[str, Any]) -> dict[str, Any]:
        analysis: dict[str, Any] | None = None
        raw = row.get("analysis_json")
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    analysis = parsed
            except (ValueError, TypeError):
                analysis = None
        has_preview = bool(row.get("preview_name"))
        return {
            "id": int(row["id"]),
            "filename": row["filename"],
            "size_bytes": int(row["size_bytes"]),
            "sha256": row.get("sha256"),
            "uploaded_at": row["uploaded_at"],
            "updated_at": row["updated_at"],
            "analysis": analysis,
            "analysis_error": row.get("analysis_error"),
            "has_preview": has_preview,
            "preview_url": f"/api/files/{int(row['id'])}/preview" if has_preview else None,
            "cloud_file_id": row.get("cloud_file_id"),
            "cloud_uploaded_at": row.get("cloud_uploaded_at"),
            "requirements": build_requirements(analysis) if analysis else [],
            "favorite": bool(row.get("favorite")),
            "notes": row.get("notes"),
            "qr_url": f"/api/files/{int(row['id'])}/qr.svg",
        }

    async def get_row(self, file_id: int) -> dict[str, Any]:
        row = await self.db.fetchone("SELECT * FROM files WHERE id = ?", (int(file_id),))
        if row is None:
            raise FileError("Datei nicht gefunden.", 404)
        return row

    # ------------------------------------------------------------------ Upload
    async def add_upload(self, filename: str | None, data: bytes) -> tuple[dict[str, Any], bool]:
        clean = _clean_filename(filename)
        if not clean:
            raise FileError("Dateiname fehlt.", 400)
        if not clean.lower().endswith(".gcode"):
            raise FileError("Nur .gcode-Dateien werden unterstützt.", 415)
        if len(clean) > 200:
            clean = clean[-200:]
            # Endung erhalten
            if not clean.lower().endswith(".gcode"):
                clean = clean[: -len(".gcode")] + ".gcode" if len(clean) > 6 else clean
        if not data:
            raise FileError("Datei ist leer.", 400)
        if len(data) > MAX_UPLOAD_BYTES:
            raise FileError("Datei ist zu groß (maximal 100 MB).", 413)

        digest = hashlib.sha256(data).hexdigest()
        existing = await self.db.fetchone(
            "SELECT * FROM files WHERE sha256 = ? ORDER BY id LIMIT 1", (digest,)
        )
        if existing is not None:
            return self._row_to_dict(existing), True

        stored_name = f"{uuid.uuid4().hex}.gcode"
        uploaded_dir = self.uploads_dir
        path = uploaded_dir / stored_name
        await asyncio.to_thread(path.write_bytes, data)

        now = _now_iso()
        file_id = await self.db.execute(
            """
            INSERT INTO files(filename, stored_name, size_bytes, sha256, uploaded_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (clean, stored_name, len(data), digest, now, now),
        )

        analysis_json: str | None = None
        analysis_error: str | None = None
        preview_name: str | None = None
        preview_mime: str | None = None
        try:
            analysis, preview, mime = await asyncio.to_thread(analyze_gcode, path)
            analysis_json = json.dumps(analysis, ensure_ascii=False)
            if preview and mime:
                ext = ".png" if mime == "image/png" else ".jpg"
                preview_name = f"{stored_name}.preview{ext}"
                preview_mime = mime
                await asyncio.to_thread(
                    (uploaded_dir / preview_name).write_bytes, preview
                )
        except Exception as exc:
            logger.warning("G-Code-Analyse fehlgeschlagen: %s", type(exc).__name__)
            analysis_error = "Analyse fehlgeschlagen."

        await self.db.execute(
            """
            UPDATE files
               SET analysis_json = ?, analysis_error = ?, preview_name = ?,
                   preview_mime = ?, updated_at = ?
             WHERE id = ?
            """,
            (analysis_json, analysis_error, preview_name, preview_mime, _now_iso(), file_id),
        )
        row = await self.get_row(file_id)
        return self._row_to_dict(row), False

    # ---------------------------------------------------------------- Abfragen
    async def list_files(self) -> list[dict[str, Any]]:
        rows = await self.db.fetchall(
            "SELECT * FROM files ORDER BY updated_at DESC, id DESC"
        )
        return [self._row_to_dict(row) for row in rows]

    async def get_file(self, file_id: int) -> dict[str, Any]:
        row = await self.get_row(file_id)
        return self._row_to_dict(row)

    async def update_file(self, file_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        """Ändert Anzeigename, Favorit und Notiz einer lokalen Datei."""
        await self.get_row(file_id)
        if not isinstance(payload, dict):
            raise FileError("Ungültiger Wert.", 400)

        sets: list[str] = []
        params: list[Any] = []
        new_filename: str | None = None

        if "filename" in payload:
            clean = _clean_filename(payload.get("filename"))
            if not clean:
                raise FileError("Dateiname fehlt.", 400)
            if not clean.lower().endswith(".gcode"):
                raise FileError("Nur .gcode-Dateien werden unterstützt.", 415)
            if len(clean) > 200:
                raise FileError("Dateiname ist zu lang (maximal 200 Zeichen).", 400)
            new_filename = clean
            sets.append("filename = ?")
            params.append(clean)

        if "favorite" in payload:
            favorite = payload.get("favorite")
            if not isinstance(favorite, bool):
                raise FileError("favorite muss true oder false sein.", 400)
            sets.append("favorite = ?")
            params.append(1 if favorite else 0)

        if "notes" in payload:
            notes = payload.get("notes")
            if notes is None:
                clean_notes: str | None = None
            elif isinstance(notes, str):
                clean_notes = notes.strip() or None
                if clean_notes is not None and len(clean_notes) > 2000:
                    raise FileError("Notizen sind zu lang (maximal 2000 Zeichen).", 400)
            else:
                raise FileError("Ungültiger Wert.", 400)
            sets.append("notes = ?")
            params.append(clean_notes)

        sets.append("updated_at = ?")
        params.append(_now_iso())
        params.append(int(file_id))
        await self.db.execute(
            f"UPDATE files SET {', '.join(sets)} WHERE id = ?", tuple(params)
        )
        if new_filename is not None:
            await self.db.execute(
                "UPDATE queue_items SET filename = ? WHERE file_id = ? AND status = 'queued'",
                (new_filename, int(file_id)),
            )
        return await self.get_file(file_id)

    async def qr_content(self, file_id: int, base_url: str) -> str:
        await self.get_row(file_id)
        return f"{base_url.rstrip('/')}/#/files?file={int(file_id)}"

    async def analyze(self, file_id: int) -> dict[str, Any]:
        row = await self.get_row(file_id)
        path = self.file_path(row)
        if not path.is_file():
            await self.db.execute(
                "UPDATE files SET analysis_error = ?, updated_at = ? WHERE id = ?",
                ("Gespeicherte Datei fehlt.", _now_iso(), int(file_id)),
            )
            return await self.get_file(file_id)
        analysis_json: str | None = None
        analysis_error: str | None = None
        preview_name: str | None = None
        preview_mime: str | None = None
        try:
            analysis, preview, mime = await asyncio.to_thread(analyze_gcode, path)
            analysis_json = json.dumps(analysis, ensure_ascii=False)
            if preview and mime:
                ext = ".png" if mime == "image/png" else ".jpg"
                preview_name = f"{row['stored_name']}.preview{ext}"
                preview_mime = mime
                await asyncio.to_thread(
                    (self.uploads_dir / preview_name).write_bytes, preview
                )
        except Exception as exc:
            logger.warning("G-Code-Analyse fehlgeschlagen: %s", type(exc).__name__)
            analysis_error = "Analyse fehlgeschlagen."
        await self.db.execute(
            """
            UPDATE files
               SET analysis_json = ?, analysis_error = ?, preview_name = ?,
                   preview_mime = ?, updated_at = ?
             WHERE id = ?
            """,
            (
                analysis_json,
                analysis_error,
                preview_name,
                preview_mime,
                _now_iso(),
                int(file_id),
            ),
        )
        return await self.get_file(file_id)

    async def delete_file(self, file_id: int) -> None:
        row = await self.get_row(file_id)
        blocking = await self.db.fetchone(
            """
            SELECT id FROM queue_items
             WHERE file_id = ? AND status IN ('queued', 'printing', 'paused', 'waiting_plate')
             LIMIT 1
            """,
            (int(file_id),),
        )
        if blocking is not None:
            raise FileError("Datei ist in der Warteschlange oder wird gedruckt.", 409)
        for candidate in (self.file_path(row), self.preview_path(row)):
            if candidate is None:
                continue
            try:
                await asyncio.to_thread(candidate.unlink, True)
            except OSError:
                pass
        await self.db.execute("DELETE FROM files WHERE id = ?", (int(file_id),))

    # ------------------------------------------------------------------ Cloud
    def _cloud_snapshot_state(self) -> str | None:
        """Cloud-Zustand des Dienstes, falls vorhanden (None = unbekannt)."""
        if self.cloud is None:
            return None
        snap_fn = getattr(self.cloud, "snapshot", None)
        if not callable(snap_fn):
            return None
        try:
            state = getattr(snap_fn(), "state", None)
        except Exception:
            return "error"
        return state if isinstance(state, str) else None

    async def cloud_list(self, refresh: bool = False) -> dict[str, Any]:
        if not refresh:
            cloud_state = self._cloud_snapshot_state()
            rows = await self.db.fetchall(
                "SELECT cloud_file_id, data_json, fetched_at FROM cloud_files_cache "
                "ORDER BY cloud_file_id"
            )
            if rows and cloud_state is not None and cloud_state != "ok":
                # Cache nicht als aktuelle Cloud-Bibliothek ausgeben, wenn die
                # Cloud gerade nicht verbunden ist.
                return {
                    "available": False,
                    "state": "unavailable",
                    "message": "Keine Verbindung zur Anycubic Cloud.",
                    "files": [],
                    "fetched_at": None,
                }
            if rows:
                files: list[dict[str, Any]] = []
                for row in rows:
                    try:
                        parsed = json.loads(row["data_json"])
                        if isinstance(parsed, dict):
                            files.append(parsed)
                    except (ValueError, TypeError):
                        continue
                return {
                    "available": True,
                    "state": "ok",
                    "message": None,
                    "fetched_at": rows[0]["fetched_at"],
                    "files": files,
                }
        if self.cloud is None:
            return {
                "available": False,
                "state": "unavailable",
                "message": "Cloud nicht verfügbar.",
                "files": [],
                "fetched_at": None,
            }
        try:
            entries = await self.cloud.list_cloud_files()
        except (CloudUnavailable, CloudCommandFailed) as exc:
            return {
                "available": False,
                "state": "unavailable",
                "message": exc.message,
                "files": [],
                "fetched_at": None,
            }
        except Exception as exc:
            logger.warning("Cloud-Bibliothek fehlgeschlagen: %s", type(exc).__name__)
            return {
                "available": False,
                "state": "unavailable",
                "message": "Cloud-Bibliothek konnte nicht geladen werden.",
                "files": [],
                "fetched_at": None,
            }
        fetched_at = _now_iso()
        await self.db.execute("DELETE FROM cloud_files_cache")
        clean_entries: list[dict[str, Any]] = []
        for entry in entries or []:
            if not isinstance(entry, dict) or entry.get("cloud_file_id") is None:
                continue
            clean_entries.append(entry)
            await self.db.execute(
                """
                INSERT INTO cloud_files_cache(cloud_file_id, data_json, fetched_at)
                VALUES (?, ?, ?)
                ON CONFLICT(cloud_file_id) DO UPDATE SET
                    data_json = excluded.data_json, fetched_at = excluded.fetched_at
                """,
                (int(entry["cloud_file_id"]), json.dumps(entry, ensure_ascii=False), fetched_at),
            )
        return {
            "available": True,
            "state": "ok",
            "message": None,
            "fetched_at": fetched_at,
            "files": clean_entries,
        }

    async def cloud_delete(self, cloud_file_id: int) -> None:
        if self.cloud is None:
            raise CloudUnavailable("Keine Verbindung zur Anycubic Cloud.")
        await self.cloud.delete_cloud_file(int(cloud_file_id))
        await self.db.execute(
            "DELETE FROM cloud_files_cache WHERE cloud_file_id = ?", (int(cloud_file_id),)
        )
        now = _now_iso()
        await self.db.execute(
            """
            UPDATE files SET cloud_file_id = NULL, cloud_uploaded_at = NULL, updated_at = ?
             WHERE cloud_file_id = ?
            """,
            (now, int(cloud_file_id)),
        )

    async def cloud_upload(self, file_id: int) -> dict[str, Any]:
        row = await self.get_row(file_id)
        if self.cloud is None:
            raise CloudUnavailable("Keine Verbindung zur Anycubic Cloud.")
        path = self.file_path(row)
        if not path.is_file():
            raise FileError("Datei nicht gefunden.", 404)
        data = await asyncio.to_thread(path.read_bytes)
        cloud_file_id = await self.cloud.upload_file_to_cloud(row["filename"], data)
        now = _now_iso()
        await self.db.execute(
            """
            UPDATE files SET cloud_file_id = ?, cloud_uploaded_at = ?, updated_at = ?
             WHERE id = ?
            """,
            (int(cloud_file_id), now, now, int(file_id)),
        )
        return await self.get_file(file_id)
