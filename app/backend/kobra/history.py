"""Druckhistorie und Statistik-Service (Welle 5, Agent 10).

Übernimmt abgeschlossene ``job_tracking``-Zeilen in ``print_history`` und
friert dabei den gebuchten Verbrauch (``usage_json``) als Snapshot ein.
Die Historie ist eine eigene Sicht dieser App; sie ändert keine
Verbrauchsbuchungen und keine Job-Tracking-Daten.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any

from . import stats as stats_mod
from .queue import QueueError

logger = logging.getLogger("kobra.history")

_STATUSES = ("finished", "failed", "cancelled", "tracked")
_SYNC_INTERVAL = 2.0


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _json_loads(raw: Any, default: Any) -> Any:
    if raw in (None, ""):
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        result = float(value)
    else:
        return None
    if result != result or result in (float("inf"), float("-inf")):
        return None
    return result


class HistoryError(Exception):
    """Fehler der Druckhistorie mit deutscher Meldung und HTTP-Status."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class HistoryService:
    def __init__(self, db: Any, settings: Any = None, queue: Any = None) -> None:
        self.db = db
        self.settings = settings
        self.queue = queue
        self._task: asyncio.Task | None = None
        self._sync_lock = asyncio.Lock()

    # ------------------------------------------------------------- Lebenszyklus
    async def start(self, controller: Any = None) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._loop())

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
                await asyncio.sleep(_SYNC_INTERVAL)
                try:
                    await self.sync()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.debug("Historien-Sync übersprungen: %s", type(exc).__name__)
        except asyncio.CancelledError:
            return

    # -------------------------------------------------------------- Sync-Helfer
    @staticmethod
    def _has_analysis(row: dict[str, Any]) -> bool:
        raw = row.get("analysis_json")
        if not raw:
            return False
        if isinstance(raw, dict):
            return True
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return False
        return isinstance(parsed, dict)

    @staticmethod
    def _cloud_gcode_id(cache_row: dict[str, Any]) -> Any:
        data = _json_loads(cache_row.get("data_json"), {})
        if not isinstance(data, dict):
            return None
        return data.get("gcode_id")

    async def _find_local_file(
        self, filename: Any, *, require_analysis: bool = False
    ) -> dict[str, Any] | None:
        if not isinstance(filename, str):
            return None
        key = filename.strip().casefold()
        if not key:
            return None
        rows = await self.db.fetchall(
            "SELECT id, filename, analysis_json, preview_name FROM files ORDER BY id ASC"
        )
        match: dict[str, Any] | None = None
        for row in rows:
            name = str(row.get("filename") or "").strip().casefold()
            if name != key:
                continue
            if require_analysis and not self._has_analysis(row):
                continue
            match = row
        return match

    @staticmethod
    def _slot_map_from_json(raw: Any) -> dict[str, Any] | None:
        if raw in (None, ""):
            return None
        parsed = _json_loads(raw, None)
        return parsed if isinstance(parsed, dict) else None

    # --------------------------------------------------------------------- Sync
    async def sync(self) -> int:
        """Übernimmt terminale Job-Tracking-Zeilen neu in die Historie."""
        async with self._sync_lock:
            rows = await self.db.fetchall(
                "SELECT jt.* FROM job_tracking jt "
                "WHERE jt.status IN ('finished', 'failed', 'cancelled', 'tracked') "
                "AND NOT EXISTS (SELECT 1 FROM print_history ph WHERE ph.job_ref = jt.job_ref) "
                "ORDER BY jt.id ASC"
            )
            created = 0
            for job in rows:
                job_ref = str(job.get("job_ref") or "")
                if not job_ref:
                    continue
                start = _parse_iso(job.get("started_at"))
                end = _parse_iso(job.get("ended_at"))
                duration_s: float | None = None
                if start is not None and end is not None:
                    duration_s = round(max(0.0, (end - start).total_seconds()), 1)

                usage_rows = await self.db.fetchall(
                    "SELECT su.slot_index, su.spool_id, su.grams, su.cost_eur, "
                    "su.material AS usage_material, s.code AS spool_code, "
                    "s.material AS spool_material, s.color_name, s.color_hex, s.manufacturer "
                    "FROM spool_usage su LEFT JOIN spools s ON s.id = su.spool_id "
                    "WHERE su.job_ref = ? ORDER BY su.id ASC",
                    (job_ref,),
                )
                usage: list[dict[str, Any]] = []
                for item in usage_rows:
                    material = item.get("spool_material")
                    if material is None:
                        material = item.get("usage_material")
                    usage.append(
                        {
                            "slot_index": item.get("slot_index"),
                            "spool_id": item.get("spool_id"),
                            "spool_code": item.get("spool_code"),
                            "material": material,
                            "color_name": item.get("color_name"),
                            "color_hex": item.get("color_hex"),
                            "manufacturer": item.get("manufacturer"),
                            "grams": item.get("grams"),
                            "cost_eur": item.get("cost_eur"),
                        }
                    )

                attributed = _json_loads(job.get("attributed_json"), [])
                if not isinstance(attributed, list):
                    attributed = []
                attributed_json = json.dumps(attributed, ensure_ascii=False)

                queue_row = await self.db.fetchone(
                    "SELECT * FROM queue_items WHERE job_ref = ? ORDER BY id DESC LIMIT 1",
                    (job_ref,),
                )
                queue_item_id: int | None = None
                file_id: int | None = None
                cloud_queue_item = False
                if queue_row is not None:
                    queue_item_id = int(queue_row["id"])
                    queue_source = queue_row.get("source")
                    if queue_source == "cloud":
                        cloud_queue_item = True
                    elif queue_source == "local" and queue_row.get("file_id") is not None:
                        file_row = await self.db.fetchone(
                            "SELECT id FROM files WHERE id = ?",
                            (int(queue_row["file_id"]),),
                        )
                        if file_row is not None:
                            file_id = int(file_row["id"])
                if file_id is None and not cloud_queue_item:
                    match = await self._find_local_file(job.get("filename"))
                    if match is not None:
                        file_id = int(match["id"])

                now = _now_iso()
                await self.db.execute(
                    "INSERT OR IGNORE INTO print_history("
                    "job_ref, status, source, filename, started_at, ended_at, duration_s, "
                    "progress_pct, supplies_usage_mm, error_code, error_message, note, "
                    "attributed_json, usage_json, file_id, queue_item_id, created_at, updated_at"
                    ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?)",
                    (
                        job_ref,
                        job.get("status"),
                        job.get("source"),
                        job.get("filename"),
                        job.get("started_at"),
                        job.get("ended_at"),
                        duration_s,
                        job.get("progress_pct"),
                        job.get("supplies_usage_mm"),
                        job.get("error_code"),
                        job.get("error_message"),
                        attributed_json,
                        json.dumps(usage, ensure_ascii=False),
                        file_id,
                        queue_item_id,
                        now,
                        now,
                    ),
                )
                changed = await self.db.fetchone("SELECT changes() AS c")
                if changed is not None and int(changed.get("c") or 0) > 0:
                    created += 1
            return created

    # ------------------------------------------------------------- Eintrag-Sicht
    async def _preview_url(self, file_id: Any) -> str | None:
        if file_id is None:
            return None
        row = await self.db.fetchone(
            "SELECT preview_name FROM files WHERE id = ?", (int(file_id),)
        )
        if row is not None and row.get("preview_name"):
            return f"/api/files/{int(file_id)}/preview"
        return None

    async def _repeat_target(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        """Ermittelt die passende Datei für „Erneut drucken“ (ohne Queue-Aufruf)."""
        job_ref = entry.get("job_ref")
        queue_row: dict[str, Any] | None = None
        if job_ref:
            queue_row = await self.db.fetchone(
                "SELECT * FROM queue_items WHERE job_ref = ? ORDER BY id DESC LIMIT 1",
                (job_ref,),
            )
        if queue_row is not None:
            slot_map = self._slot_map_from_json(queue_row.get("slot_map_json"))
            note = queue_row.get("note")
            if queue_row.get("source") == "local" and queue_row.get("file_id") is not None:
                file_row = await self.db.fetchone(
                    "SELECT * FROM files WHERE id = ?", (int(queue_row["file_id"]),)
                )
                if file_row is not None and self._has_analysis(file_row):
                    return {
                        "source": "local",
                        "file_id": int(file_row["id"]),
                        "slot_map": slot_map,
                        "note": note,
                    }
            elif queue_row.get("source") == "cloud" and queue_row.get("cloud_file_id") is not None:
                cache = await self.db.fetchone(
                    "SELECT * FROM cloud_files_cache WHERE cloud_file_id = ?",
                    (int(queue_row["cloud_file_id"]),),
                )
                if (
                    cache is not None
                    and self._cloud_gcode_id(cache) is not None
                ):
                    return {
                        "source": "cloud",
                        "cloud_file_id": int(cache["cloud_file_id"]),
                        "slot_map": slot_map,
                        "note": note,
                    }

        # Fallback 1: lokale Datei mit gleichem Namen und Analyse.
        match = await self._find_local_file(entry.get("filename"), require_analysis=True)
        if match is not None:
            return {
                "source": "local",
                "file_id": int(match["id"]),
                "slot_map": None,
                "note": None,
            }

        # Fallback 2: Cloud-Datei mit gleichem Namen und Gcode-ID.
        filename = entry.get("filename")
        if isinstance(filename, str) and filename.strip():
            key = filename.strip().casefold()
            cache_rows = await self.db.fetchall(
                "SELECT * FROM cloud_files_cache ORDER BY cloud_file_id ASC"
            )
            cloud_match: dict[str, Any] | None = None
            for cache in cache_rows:
                if self._cloud_gcode_id(cache) is None:
                    continue
                data = _json_loads(cache.get("data_json"), {})
                if not isinstance(data, dict):
                    continue
                name = data.get("name")
                if isinstance(name, str) and name.strip().casefold() == key:
                    cloud_match = cache
            if cloud_match is not None:
                return {
                    "source": "cloud",
                    "cloud_file_id": int(cloud_match["cloud_file_id"]),
                    "slot_map": None,
                    "note": None,
                }
        return None

    async def _entry_from_row(self, row: dict[str, Any]) -> dict[str, Any]:
        usage_raw = _json_loads(row.get("usage_json"), [])
        usage = usage_raw if isinstance(usage_raw, list) else []
        attributed_raw = _json_loads(row.get("attributed_json"), [])
        attributed = attributed_raw if isinstance(attributed_raw, list) else []

        grams_sum = 0.0
        grams_known = False
        cost_sum = 0.0
        cost_known = False
        unknown_cost_count = 0
        for item in usage:
            if not isinstance(item, dict):
                unknown_cost_count += 1
                continue
            grams = _num(item.get("grams"))
            if grams is not None:
                grams_sum += grams
                grams_known = True
            cost = _num(item.get("cost_eur"))
            if cost is None:
                unknown_cost_count += 1
            else:
                cost_sum += cost
                cost_known = True

        grams_total = round(grams_sum, 2) if usage and grams_known else None
        cost_eur = round(cost_sum, 2) if cost_known else None

        duration_s = _num(row.get("duration_s"))
        duration_min = round(duration_s / 60.0, 1) if duration_s is not None else None
        file_id = row.get("file_id")
        entry: dict[str, Any] = {
            "id": int(row["id"]),
            "job_ref": row.get("job_ref"),
            "filename": row.get("filename"),
            "status": row.get("status"),
            "source": row.get("source"),
            "started_at": row.get("started_at"),
            "ended_at": row.get("ended_at"),
            "duration_min": duration_min,
            "progress_pct": row.get("progress_pct"),
            "filament_mm": row.get("supplies_usage_mm"),
            "error_code": row.get("error_code"),
            "error_message": row.get("error_message"),
            "note": row.get("note"),
            "usage": usage,
            "attributed": attributed,
            "grams_total": grams_total,
            "cost_eur": cost_eur,
            "unknown_cost_count": unknown_cost_count,
            "preview_url": await self._preview_url(file_id),
            "file_id": int(file_id) if file_id is not None else None,
            "queue_item_id": (
                int(row["queue_item_id"])
                if row.get("queue_item_id") is not None
                else None
            ),
            "repeatable": False,
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
        }
        entry["repeatable"] = (await self._repeat_target(entry)) is not None
        return entry

    async def _fetch_row(self, entry_id: Any) -> dict[str, Any]:
        if isinstance(entry_id, bool) or not isinstance(entry_id, int):
            raise HistoryError("Historie-Eintrag nicht gefunden.", 404)
        row = await self.db.fetchone(
            "SELECT * FROM print_history WHERE id = ?", (int(entry_id),)
        )
        if row is None:
            raise HistoryError("Historie-Eintrag nicht gefunden.", 404)
        return row

    async def list_entries(
        self,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
        q: str | None = None,
    ) -> dict[str, Any]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not (1 <= limit <= 200):
            raise HistoryError("limit muss zwischen 1 und 200 liegen.", 400)
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise HistoryError("offset darf nicht negativ sein.", 400)
        status_value: str | None = None
        if status not in (None, ""):
            status_value = str(status)
            if status_value not in _STATUSES:
                raise HistoryError("Ungültiger Status.", 400)

        await self.sync()
        rows = await self.db.fetchall(
            "SELECT * FROM print_history "
            "ORDER BY COALESCE(ended_at, started_at) DESC, id DESC"
        )
        if status_value is not None:
            rows = [r for r in rows if r.get("status") == status_value]
        query = str(q).strip().casefold() if q is not None else ""
        if query:
            rows = [
                r for r in rows if query in str(r.get("filename") or "").casefold()
            ]
        total = len(rows)
        page = rows[offset : offset + limit]
        items = [await self._entry_from_row(row) for row in page]
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    async def get_entry(self, entry_id: int) -> dict[str, Any]:
        row = await self._fetch_row(entry_id)
        return await self._entry_from_row(row)

    async def set_note(self, entry_id: int, note: Any) -> dict[str, Any]:
        await self._fetch_row(entry_id)
        if note is None:
            clean: str | None = None
        elif isinstance(note, str):
            clean = note.strip() or None
            if clean is not None and len(clean) > 2000:
                raise HistoryError("Notiz ist zu lang (maximal 2000 Zeichen).", 400)
        else:
            raise HistoryError("Notiz muss ein Text sein.", 400)
        await self.db.execute(
            "UPDATE print_history SET note = ?, updated_at = ? WHERE id = ?",
            (clean, _now_iso(), int(entry_id)),
        )
        return await self.get_entry(entry_id)

    async def repeat(self, entry_id: int) -> dict[str, Any]:
        entry = await self.get_entry(entry_id)
        if self.queue is None:
            raise HistoryError("Die Warteschlange ist nicht eingerichtet.", 503)
        target = await self._repeat_target(entry)
        if target is None:
            raise HistoryError(
                "Keine passende Datei in der Bibliothek gefunden. Bitte Datei erneut hochladen.",
                409,
            )
        try:
            if target["source"] == "cloud":
                result = await self.queue.add_item(
                    file_id=None,
                    cloud_file_id=target["cloud_file_id"],
                    slot_map=target.get("slot_map"),
                    note=target.get("note"),
                )
            else:
                result = await self.queue.add_item(
                    file_id=target["file_id"],
                    cloud_file_id=None,
                    slot_map=target.get("slot_map"),
                    note=target.get("note"),
                )
        except QueueError as exc:
            raise HistoryError(exc.message, exc.status_code) from exc
        result = result if isinstance(result, dict) else {}
        return {
            "ok": True,
            "message": "Auftrag wieder in die Warteschlange aufgenommen.",
            "item": result.get("item"),
            "queue": result.get("queue"),
        }

    async def stats(self, days: int | None = None) -> dict[str, Any]:
        if days is not None:
            if isinstance(days, bool) or not isinstance(days, int) or not (1 <= days <= 3650):
                raise HistoryError(
                    "Zeitraum muss zwischen 1 und 3650 Tagen liegen.", 400
                )
        await self.sync()
        rows = await self.db.fetchall(
            "SELECT * FROM print_history "
            "ORDER BY COALESCE(ended_at, started_at) DESC, id DESC"
        )
        entries = [await self._entry_from_row(row) for row in rows]
        return stats_mod.build_stats(entries, days=days)
