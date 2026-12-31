"""Vorlagen-Übersicht: Favoriten, Notizen, zuletzt und häufig gedruckte Dateien (Welle 5)."""

from __future__ import annotations

import json
from typing import Any

from .gcode_analysis import build_requirements

NOTES = [
    "Meistgedruckt und Zuletzt zählen alle Einträge der Druckhistorie (auch Demo-Drucke)."
]


def _fallback_file_dict(row: dict[str, Any]) -> dict[str, Any]:
    """Datei-Dict ohne FileLibrary, mit denselben Feldern wie FileLibrary._row_to_dict."""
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
    file_id = int(row["id"])
    return {
        "id": file_id,
        "filename": row["filename"],
        "size_bytes": int(row["size_bytes"]),
        "sha256": row.get("sha256"),
        "uploaded_at": row["uploaded_at"],
        "updated_at": row["updated_at"],
        "analysis": analysis,
        "analysis_error": row.get("analysis_error"),
        "has_preview": has_preview,
        "preview_url": f"/api/files/{file_id}/preview" if has_preview else None,
        "cloud_file_id": row.get("cloud_file_id"),
        "cloud_uploaded_at": row.get("cloud_uploaded_at"),
        "requirements": build_requirements(analysis) if analysis else [],
        "favorite": bool(row.get("favorite")),
        "notes": row.get("notes"),
        "qr_url": f"/api/files/{file_id}/qr.svg",
    }


class TemplateService:
    def __init__(self, db: Any, files: Any | None = None) -> None:
        self.db = db
        self.files = files

    async def _all_files(self) -> list[dict[str, Any]]:
        if self.files is not None:
            return list(await self.files.list_files())
        rows = await self.db.fetchall(
            "SELECT * FROM files ORDER BY updated_at DESC, id DESC"
        )
        return [_fallback_file_dict(row) for row in rows]

    async def _file_id_map(self) -> dict[str, int]:
        """Dateiname (casefold) → höchste lokale Datei-ID."""
        rows = await self.db.fetchall("SELECT id, filename FROM files ORDER BY id ASC")
        mapping: dict[str, int] = {}
        for row in rows:
            name = str(row.get("filename") or "").strip().casefold()
            if name:
                mapping[name] = int(row["id"])
        return mapping

    async def overview(self) -> dict[str, Any]:
        all_files = await self._all_files()

        def _sort_key(file_dict: dict[str, Any]) -> tuple[str, int]:
            return (str(file_dict.get("updated_at") or ""), int(file_dict.get("id") or 0))

        favorites = sorted(
            [f for f in all_files if f.get("favorite")], key=_sort_key, reverse=True
        )
        noted = sorted(
            [
                f
                for f in all_files
                if isinstance(f.get("notes"), str) and str(f.get("notes")).strip()
            ],
            key=_sort_key,
            reverse=True,
        )[:20]

        rows = await self.db.fetchall(
            "SELECT id, filename, status, source, started_at, ended_at, created_at "
            "FROM print_history"
        )
        groups: dict[str, dict[str, Any]] = {}
        for row in rows:
            raw_name = row.get("filename")
            if not isinstance(raw_name, str) or not raw_name.strip():
                continue
            key = raw_name.strip().casefold()
            when = row.get("ended_at") or row.get("started_at") or row.get("created_at")
            history_id = int(row["id"])
            group = groups.get(key)
            sort_key = (str(when or ""), history_id)
            if group is None:
                groups[key] = {
                    "filename": raw_name.strip(),
                    "print_count": 1,
                    "last_printed_at": when,
                    "last_status": row.get("status"),
                    "last_source": row.get("source"),
                    "last_history_id": history_id,
                    "_sort": sort_key,
                }
            else:
                group["print_count"] += 1
                if sort_key >= group["_sort"]:
                    group["_sort"] = sort_key
                    group["filename"] = raw_name.strip()
                    group["last_printed_at"] = when
                    group["last_status"] = row.get("status")
                    group["last_source"] = row.get("source")
                    group["last_history_id"] = history_id

        file_ids = await self._file_id_map()
        entries: list[dict[str, Any]] = []
        for key, group in groups.items():
            file_id = file_ids.get(key)
            entries.append(
                {
                    "filename": group["filename"],
                    "print_count": group["print_count"],
                    "last_printed_at": group["last_printed_at"],
                    "last_status": group["last_status"],
                    "last_source": group["last_source"],
                    "last_history_id": group["last_history_id"],
                    "file_id": file_id,
                    "in_library": file_id is not None,
                }
            )

        recent = sorted(
            entries,
            key=lambda e: (str(e.get("last_printed_at") or ""), int(e["last_history_id"])),
            reverse=True,
        )[:10]
        frequent = sorted(
            entries,
            key=lambda e: (
                int(e["print_count"]),
                str(e.get("last_printed_at") or ""),
                int(e["last_history_id"]),
            ),
            reverse=True,
        )[:10]

        return {
            "favorites": favorites,
            "noted": noted,
            "recent": recent,
            "frequent": frequent,
            "notes": list(NOTES),
        }
