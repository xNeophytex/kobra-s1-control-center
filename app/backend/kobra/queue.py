"""Druck-Warteschlange mit Statusmaschine und manueller Plattenfreigabe (Welle 4).

Der nächste Auftrag startet niemals automatisch nach Druckende. Nach jedem
fertigen Druck wartet die Warteschlange auf die ausdrückliche Bestätigung
„Druckplatte gereinigt“ (``plate_done``). Vor jedem Start wird der aktuelle
Druckerzustand geprüft und die Filament-Prüfung aktualisiert. Zustand und
Einstellungen liegen in der Datenbank (Neustart-Sicherheit).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any

from .cloud import CloudCommandFailed, CloudUnavailable
from .file_service import FileError
from .gcode_analysis import build_requirements, mm_to_grams
from .schemas import PrinterState, empty_state

logger = logging.getLogger("kobra.queue")

UNSET = object()

ACTIVE_STATUSES = ("queued", "printing", "paused", "waiting_plate")
_TERMINAL_STATUSES = ("done", "failed", "cancelled")
_UNREACHABLE_FAIL_SECONDS = 60.0


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json_loads(raw: Any, default: Any) -> Any:
    if raw in (None, ""):
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


class QueueError(Exception):
    """Queue-Fehler mit deutscher Meldung und HTTP-Status."""

    def __init__(self, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _req_keys(requirements: list[dict[str, Any]]) -> list[str]:
    """Slot-Map-Schlüssel je Anforderung (paint_index oder „0“, „1“, ...)."""
    none_count = sum(
        1 for r in requirements if isinstance(r, dict) and r.get("paint_index") is None
    )
    keys: list[str] = []
    none_seen = 0
    for req in requirements:
        if not isinstance(req, dict):
            keys.append(str(none_seen))
            none_seen += 1
            continue
        index = req.get("paint_index")
        if index is None:
            keys.append(str(none_seen) if none_count > 1 else "0")
            none_seen += 1
        else:
            try:
                keys.append(str(int(index)))
            except (TypeError, ValueError):
                keys.append(str(index))
    return keys


def _slot_map_from_json(raw: Any) -> dict[str, int]:
    parsed = _json_loads(raw, {})
    if not isinstance(parsed, dict):
        return {}
    result: dict[str, int] = {}
    for key, value in parsed.items():
        if isinstance(value, bool):
            continue
        try:
            slot = int(value)
        except (TypeError, ValueError):
            continue
        if 1 <= slot <= 4:
            result[str(key)] = slot
    return result


def _normalize_slot_map(raw: Any) -> dict[str, int]:
    """Validiert eine eingehende Slot-Zuordnung; wirft QueueError(400)."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise QueueError("Ungültige Slot-Zuordnung.", 400)
    result: dict[str, int] = {}
    used: set[int] = set()
    for key, value in raw.items():
        text_key = str(key).strip()
        if not text_key:
            raise QueueError("Ungültige Slot-Zuordnung.", 400)
        if isinstance(value, bool):
            raise QueueError("Ungültige Slot-Zuordnung.", 400)
        try:
            slot = int(value)
        except (TypeError, ValueError) as exc:
            raise QueueError("Ungültige Slot-Zuordnung.", 400) from exc
        if slot < 1 or slot > 4:
            raise QueueError("Ungültige Slot-Zuordnung.", 400)
        if slot in used:
            raise QueueError("Jeder Slot darf nur einmal zugeordnet werden.", 400)
        used.add(slot)
        result[text_key] = slot
    return result


def _slot_check(
    requirements: list[dict[str, Any]], slot_map: dict[str, int]
) -> tuple[bool, str | None]:
    keys = _req_keys(requirements)
    used: set[int] = set()
    complete = True
    for key in keys:
        slot = slot_map.get(key)
        if slot is None or not (1 <= int(slot) <= 4):
            complete = False
            continue
        if slot in used:
            return False, "Jeder Slot darf nur einmal zugeordnet werden."
        used.add(slot)
    if not complete:
        return False, "Kein Slot zugeordnet."
    return True, None


def _de_number(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.1f}".replace(".", ",")


class QueueService:
    def __init__(
        self,
        db: Any,
        settings: Any,
        controller: Any,
        cloud: Any | None,
        files: Any | None,
        filament: Any | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.controller = controller
        self.cloud = cloud
        self.files = files
        self.filament = filament
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._unreachable_since: dict[int, float] = {}
        self._last_sig: str | None = None

    # ------------------------------------------------------------- Lebenszyklus
    async def start(self) -> None:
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
                await asyncio.sleep(1.0)
                try:
                    await self.tick()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.debug("Queue-Tick übersprungen: %s", type(exc).__name__)
        except asyncio.CancelledError:
            return

    # ---------------------------------------------------------------- Helfer
    async def _safe_state(self) -> PrinterState:
        try:
            state = await self.controller.get_state()
            if isinstance(state, PrinterState):
                return state
        except Exception as exc:
            logger.debug("Queue-Zustand nicht lesbar: %s", type(exc).__name__)
        return empty_state()

    async def _get_bool(self, key: str) -> bool:
        value = await self.db.get_setting(key)
        return value == "1"

    async def _set_bool(self, key: str, enabled: bool) -> None:
        await self.db.set_setting(key, "1" if enabled else "0")

    async def _plate_max_temp(self) -> float:
        raw = await self.db.get_setting("queue_plate_max_bed_temp_c")
        if raw is not None:
            try:
                return float(raw)
            except (TypeError, ValueError):
                pass
        return 35.0

    async def _broadcast_state(self) -> None:
        fn = getattr(self.controller, "broadcast_state", None)
        if fn is None:
            return
        try:
            result = fn()
            if asyncio.iscoroutine(result):
                await result
        except Exception as exc:
            logger.debug("State-Broadcast fehlgeschlagen: %s", type(exc).__name__)

    @staticmethod
    def _printer_ready(state: PrinterState, demo: bool) -> bool:
        online_ok = demo or state.online is True
        status_ok = state.status in ("idle", "finished")
        # Ein hängen gebliebenes Projekt bei finished/idle ist kein laufender
        # Druck (die Live-Telemetrie liefert latest_project oft weiter).
        job_running = state.status in ("printing", "paused") and state.job is not None
        error_ok = state.error is None or state.error.active is False
        return bool(online_ok and status_ok and not job_running and error_ok)

    async def _check_for(
        self,
        requirements: list[dict[str, Any]],
        slot_map: dict[str, int],
        state: PrinterState,
    ) -> dict[str, Any]:
        keys = _req_keys(requirements)
        prepared: list[dict[str, Any]] = []
        for index, req in enumerate(requirements):
            if not isinstance(req, dict):
                continue
            material = req.get("material")
            grams = req.get("grams")
            if not isinstance(grams, (int, float)) or isinstance(grams, bool):
                grams = None
            if grams is None:
                mm_value = req.get("mm")
                if (
                    isinstance(mm_value, (int, float))
                    and not isinstance(mm_value, bool)
                    and material
                ):
                    try:
                        grams = round(
                            float(mm_to_grams(float(mm_value), str(material))), 2
                        )
                    except Exception:
                        grams = None
            key = keys[index] if index < len(keys) else "0"
            prepared.append(
                {
                    "material": material,
                    "grams": grams,
                    "paint_index": req.get("paint_index"),
                    "slot_index": slot_map.get(key),
                }
            )
        try:
            from .filament import check_filament_for_slots

            result = await check_filament_for_slots(self.db, state, prepared)
            if isinstance(result, dict):
                return result
        except Exception as exc:
            logger.debug("Filament-Prüfung nicht verfügbar: %s", type(exc).__name__)
        return {
            "ok": True,
            "checked": False,
            "items": [],
            "warnings": ["Materialprüfung derzeit nicht verfügbar."],
        }

    async def _requirements_for(
        self, item: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], str | None]:
        if item.get("source") == "local":
            file_id = item.get("file_id")
            if file_id is None:
                return [], "Datei nicht mehr vorhanden."
            row = await self.db.fetchone(
                "SELECT * FROM files WHERE id = ?", (int(file_id),)
            )
            if row is None:
                return [], "Datei nicht mehr vorhanden."
            raw = row.get("analysis_json")
            if not raw:
                return [], "Datei ist noch nicht analysiert."
            try:
                analysis = json.loads(raw)
            except (ValueError, TypeError):
                return [], "Datei ist noch nicht analysiert."
            if not isinstance(analysis, dict):
                return [], "Datei ist noch nicht analysiert."
            return build_requirements(analysis), None
        required = _json_loads(item.get("required_json"), [])
        if not isinstance(required, list):
            required = []
        return [r for r in required if isinstance(r, dict)], None

    def _item_dict(self, row: dict[str, Any]) -> dict[str, Any]:
        slot_map = _slot_map_from_json(row.get("slot_map_json"))
        required = _json_loads(row.get("required_json"), [])
        if not isinstance(required, list):
            required = []
        check = _json_loads(row.get("check_json"), None)
        if not isinstance(check, dict):
            check = None
        complete, _ = _slot_check(required, slot_map)
        return {
            "id": int(row["id"]),
            "position": int(row["position"]),
            "source": row["source"],
            "file_id": row.get("file_id"),
            "cloud_file_id": row.get("cloud_file_id"),
            "gcode_id": row.get("gcode_id"),
            "filename": row["filename"],
            "status": row["status"],
            "slot_map": slot_map,
            "slot_map_complete": complete,
            "required": required,
            "check": check,
            "error": row.get("error"),
            "note": row.get("note"),
            "created_at": row.get("created_at"),
            "started_at": row.get("started_at"),
            "ended_at": row.get("ended_at"),
            "job_ref": row.get("job_ref"),
            "attempts": int(row.get("attempts") or 0),
        }

    async def _fetch_items(self) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            "SELECT * FROM queue_items ORDER BY position ASC, id ASC"
        )

    async def _fetch_item(self, item_id: int) -> dict[str, Any]:
        row = await self.db.fetchone(
            "SELECT * FROM queue_items WHERE id = ?", (int(item_id),)
        )
        if row is None:
            raise QueueError("Auftrag nicht gefunden.", 404)
        return row

    # ------------------------------------------------------------------ Übersicht
    async def overview(self, state: PrinterState | None = None) -> dict[str, Any]:
        if state is None:
            state = await self._safe_state()
        rows = await self._fetch_items()
        items = [self._item_dict(row) for row in rows]
        armed = await self._get_bool("queue_armed")
        paused = await self._get_bool("queue_paused")
        max_temp = await self._plate_max_temp()
        demo = state.source == "demo"
        printing_id: int | None = None
        waiting_plate_id: int | None = None
        next_id: int | None = None
        for item in items:
            if item["status"] in ("printing", "paused") and printing_id is None:
                printing_id = item["id"]
            if item["status"] == "waiting_plate" and waiting_plate_id is None:
                waiting_plate_id = item["id"]
            if item["status"] == "queued" and next_id is None:
                next_id = item["id"]
        printer_error = None
        if state.error is not None:
            printer_error = state.error.message or "Drucker meldet einen Fehler."
        return {
            "armed": armed,
            "paused": paused,
            "printer_ready": self._printer_ready(state, demo),
            "printing_id": printing_id,
            "waiting_plate_id": waiting_plate_id,
            "next_id": next_id,
            "demo": demo,
            "plate_max_bed_temp_c": max_temp,
            "printer": {
                "status": state.status,
                "source": state.source,
                "online": state.online,
                "bed_actual": state.temps.bed.actual,
                "bed_target": state.temps.bed.target,
                "error": printer_error,
            },
            "items": items,
        }

    # ------------------------------------------------------------------ Broadcast
    async def _broadcast_if_changed(
        self, state: PrinterState | None = None, force: bool = False
    ) -> dict[str, Any]:
        ov = await self.overview(state)
        sig = json.dumps(ov, sort_keys=True, ensure_ascii=False, default=str)
        if not force and sig == self._last_sig:
            return ov
        self._last_sig = sig
        bus = getattr(self.controller, "bus", None)
        broadcast = getattr(bus, "broadcast", None)
        if broadcast is not None:
            try:
                result = broadcast({"type": "queue", "data": {"queue": ov}})
                if asyncio.iscoroutine(result):
                    await result
            except Exception as exc:
                logger.debug("Queue-Broadcast fehlgeschlagen: %s", type(exc).__name__)
        return ov

    # --------------------------------------------------------------- Statusmaschine
    async def tick(self, state: PrinterState | None = None) -> None:
        async with self._lock:
            if state is None:
                state = await self._safe_state()
            await self._tick_locked(state)
            await self._broadcast_if_changed(state)

    async def _tick_locked(self, state: PrinterState) -> None:
        rows = await self._fetch_items()
        active = next(
            (r for r in rows if r["status"] in ("printing", "paused")), None
        )
        waiting = next((r for r in rows if r["status"] == "waiting_plate"), None)
        demo = state.source == "demo"

        if active is not None:
            item_id = int(active["id"])
            status = state.status
            if status in ("printing", "paused") and state.job is not None:
                self._unreachable_since.pop(item_id, None)
                new_status = "paused" if status == "paused" else "printing"
                if active["status"] != new_status:
                    await self.db.execute(
                        "UPDATE queue_items SET status = ? WHERE id = ?",
                        (new_status, item_id),
                    )
                return

            if status == "finished":
                self._unreachable_since.pop(item_id, None)
                await self.db.execute(
                    "UPDATE queue_items SET status = 'waiting_plate', ended_at = ?, error = NULL WHERE id = ?",
                    (_now_iso(), item_id),
                )
                return

            if status == "error":
                self._unreachable_since.pop(item_id, None)
                message = "Drucker meldet einen Fehler."
                if state.error is not None and state.error.message:
                    message = state.error.message
                await self.db.execute(
                    "UPDATE queue_items SET status = 'failed', error = ?, ended_at = ? WHERE id = ?",
                    (message, _now_iso(), item_id),
                )
                await self._set_bool("queue_paused", True)
                return

            if status == "idle":
                self._unreachable_since.pop(item_id, None)
                await self.db.execute(
                    "UPDATE queue_items SET status = 'failed', error = ?, ended_at = ? WHERE id = ?",
                    (
                        "Druck wurde abgebrochen oder vom Drucker beendet.",
                        _now_iso(),
                        item_id,
                    ),
                )
                await self._set_bool("queue_paused", True)
                return

            # offline / unknown / none / printing ohne Job: erst nach 60 s werten
            started = self._unreachable_since.setdefault(item_id, time.monotonic())
            if time.monotonic() - started >= _UNREACHABLE_FAIL_SECONDS:
                self._unreachable_since.pop(item_id, None)
                await self.db.execute(
                    "UPDATE queue_items SET status = 'failed', error = ?, ended_at = ? WHERE id = ?",
                    ("Drucker war nicht mehr erreichbar.", _now_iso(), item_id),
                )
                await self._set_bool("queue_paused", True)
            return

        # Kein aktives Item: alte Unreachable-Marker aufräumen
        for key in list(self._unreachable_since):
            self._unreachable_since.pop(key, None)

        if waiting is not None:
            return

        armed = await self._get_bool("queue_armed")
        paused = await self._get_bool("queue_paused")
        if not armed or paused:
            return
        if not self._printer_ready(state, demo):
            return
        queued = [r for r in rows if r["status"] == "queued"]
        if not queued:
            return
        await self._try_start_locked(queued[0], state)

    async def _start_next_locked(self, state: PrinterState) -> int | None:
        demo = state.source == "demo"
        if not self._printer_ready(state, demo):
            return None
        queued = await self.db.fetchall(
            "SELECT * FROM queue_items WHERE status = 'queued' ORDER BY position ASC, id ASC"
        )
        if not queued:
            return None
        item = queued[0]
        started = await self._try_start_locked(item, state)
        return int(item["id"]) if started else None

    async def _set_blocked(
        self,
        item: dict[str, Any],
        check_out: dict[str, Any] | None,
        error: str,
    ) -> None:
        new_check = (
            _json_dumps(check_out) if check_out is not None else item.get("check_json")
        )
        if item.get("error") != error or new_check != item.get("check_json"):
            await self.db.execute(
                "UPDATE queue_items SET error = ?, check_json = ? WHERE id = ?",
                (error, new_check, int(item["id"])),
            )

    async def _try_start_locked(self, item: dict[str, Any], state: PrinterState) -> bool:
        requirements, req_error = await self._requirements_for(item)
        if req_error is not None:
            await self._set_blocked(item, None, req_error)
            return False
        slot_map = _slot_map_from_json(item.get("slot_map_json"))
        _complete, slot_error = _slot_check(requirements, slot_map)
        check = await self._check_for(requirements, slot_map, state)
        if slot_error is not None:
            check_out = dict(check)
            check_out["start_error"] = slot_error
            await self._set_blocked(item, check_out, slot_error)
            return False
        check_out = dict(check)
        check_out.pop("start_error", None)

        keys = _req_keys(requirements)
        slots = [slot_map[key] for key in keys]
        attempts = int(item.get("attempts") or 0) + 1
        job_ref = f"queue:{int(item['id'])}:{attempts}"
        await self.db.execute(
            """
            UPDATE queue_items
               SET status = 'printing', attempts = ?, started_at = ?, ended_at = NULL,
                   job_ref = ?, error = NULL, required_json = ?, check_json = ?
             WHERE id = ?
            """,
            (
                attempts,
                _now_iso(),
                job_ref,
                _json_dumps(requirements),
                _json_dumps(check_out),
                int(item["id"]),
            ),
        )
        demo = state.source == "demo"
        try:
            if demo:
                demo_source = getattr(self.controller, "demo", None)
                if demo_source is None:
                    raise RuntimeError("Demo-Quelle fehlt")
                demo_source.start_queue_job(
                    item["filename"], loaded_slot=slots[0] if slots else None
                )
                await self._broadcast_state()
            else:
                if self.cloud is None:
                    raise CloudUnavailable("Keine Verbindung zur Anycubic Cloud.")
                has_ace = state.ace is not None and bool(state.ace.slots)
                slot_list = [slot - 1 for slot in slots] if has_ace else None
                if item.get("source") == "local":
                    file_id = item.get("file_id")
                    row = (
                        await self.db.fetchone(
                            "SELECT * FROM files WHERE id = ?", (int(file_id),)
                        )
                        if file_id is not None
                        else None
                    )
                    if row is None:
                        raise FileError("Datei nicht mehr vorhanden.", 404)
                    if self.files is None:
                        raise FileError("Dateibibliothek nicht eingerichtet.", 503)
                    path = self.files.file_path(row)
                    exists = await asyncio.to_thread(path.is_file)
                    if not exists:
                        raise FileError("Datei nicht mehr vorhanden.", 409)
                    data = await asyncio.to_thread(path.read_bytes)
                    await self.cloud.start_local_print(
                        item["filename"], data, slot_list
                    )
                else:
                    if item.get("gcode_id") is None:
                        raise CloudCommandFailed("Cloud-Datei hat keine Gcode-ID.")
                    await self.cloud.start_cloud_print(
                        int(item["gcode_id"]), item["filename"], slot_list
                    )
        except Exception as exc:
            if isinstance(exc, (CloudUnavailable, CloudCommandFailed, FileError, QueueError)):
                message = exc.message
            else:
                message = "Druck konnte nicht gestartet werden."
            logger.warning("Queue-Start fehlgeschlagen: %s", type(exc).__name__)
            await self.db.execute(
                "UPDATE queue_items SET status = 'failed', error = ?, ended_at = ? WHERE id = ?",
                (message, _now_iso(), int(item["id"])),
            )
            await self._set_bool("queue_paused", True)
            return False
        return True

    # ------------------------------------------------------------------ Mutationen
    async def add_item(
        self,
        file_id: int | None = None,
        cloud_file_id: int | None = None,
        slot_map: dict[str, Any] | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        if (file_id is None) == (cloud_file_id is None):
            raise QueueError("Bitte Datei oder Cloud-Datei angeben.", 400)
        async with self._lock:
            state = await self._safe_state()
            if file_id is not None:
                row = await self.db.fetchone(
                    "SELECT * FROM files WHERE id = ?", (int(file_id),)
                )
                if row is None:
                    raise QueueError("Datei nicht gefunden.", 404)
                if not row.get("analysis_json"):
                    raise QueueError("Datei ist noch nicht analysiert.", 400)
                try:
                    analysis = json.loads(row["analysis_json"])
                except (ValueError, TypeError) as exc:
                    raise QueueError("Datei ist noch nicht analysiert.", 400) from exc
                if not isinstance(analysis, dict):
                    raise QueueError("Datei ist noch nicht analysiert.", 400)
                required = build_requirements(analysis)
                source = "local"
                filename = row["filename"]
                duplicate = await self.db.fetchone(
                    """
                    SELECT id FROM queue_items
                     WHERE source = 'local' AND file_id = ?
                       AND status IN ('queued', 'printing', 'paused', 'waiting_plate')
                     LIMIT 1
                    """,
                    (int(file_id),),
                )
                gcode_id = None
            else:
                cache_row = await self.db.fetchone(
                    "SELECT * FROM cloud_files_cache WHERE cloud_file_id = ?",
                    (int(cloud_file_id),),
                )
                if cache_row is None:
                    raise QueueError(
                        "Cloud-Datei nicht gefunden. Bitte Cloud-Bibliothek aktualisieren.",
                        404,
                    )
                data = _json_loads(cache_row.get("data_json"), {})
                if not isinstance(data, dict):
                    data = {}
                if data.get("gcode_id") is None:
                    raise QueueError("Cloud-Datei hat keine Gcode-ID.", 400)
                gcode_id = int(data["gcode_id"])
                filename = str(data.get("name") or f"Cloud-Datei {int(cloud_file_id)}")
                material = data.get("material")
                raw_mm = data.get("filament_mm")
                mm_value = (
                    float(raw_mm)
                    if isinstance(raw_mm, (int, float)) and not isinstance(raw_mm, bool)
                    else None
                )
                required = [
                    {
                        "paint_index": None,
                        "material": str(material) if material not in (None, "") else None,
                        "grams": None,
                        "mm": mm_value,
                    }
                ]
                source = "cloud"
                file_id = None
                duplicate = await self.db.fetchone(
                    """
                    SELECT id FROM queue_items
                     WHERE source = 'cloud' AND cloud_file_id = ?
                       AND status IN ('queued', 'printing', 'paused', 'waiting_plate')
                     LIMIT 1
                    """,
                    (int(cloud_file_id),),
                )
            if duplicate is not None:
                raise QueueError("Dieser Auftrag ist bereits in der Warteschlange.", 409)

            normalized = _normalize_slot_map(slot_map)
            if not normalized and len(required) == 1:
                loaded = [
                    int(slot.index)
                    for slot in (state.ace.slots if state.ace is not None else [])
                    if slot.loaded
                ]
                if len(loaded) == 1:
                    normalized = {_req_keys(required)[0]: loaded[0]}

            check = await self._check_for(required, normalized, state)
            max_row = await self.db.fetchone(
                "SELECT COALESCE(MAX(position), 0) AS m FROM queue_items"
            )
            position = int(max_row["m"]) + 1 if max_row else 1
            now = _now_iso()
            clean_note = str(note).strip() if note not in (None, "") else None
            item_id = await self.db.execute(
                """
                INSERT INTO queue_items(
                    position, source, file_id, cloud_file_id, gcode_id, filename,
                    status, slot_map_json, required_json, check_json, error, note,
                    created_at, attempts
                ) VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?, NULL, ?, ?, 0)
                """,
                (
                    position,
                    source,
                    file_id,
                    cloud_file_id,
                    gcode_id,
                    filename,
                    _json_dumps(normalized),
                    _json_dumps(required),
                    _json_dumps(check),
                    clean_note,
                    now,
                ),
            )
            ov = await self._broadcast_if_changed(state, force=True)
            row = await self._fetch_item(item_id)
            return {"item": self._item_dict(row), "queue": ov}

    async def update_item(
        self,
        item_id: int,
        *,
        slot_map: Any = UNSET,
        note: Any = UNSET,
    ) -> dict[str, Any]:
        async with self._lock:
            row = await self._fetch_item(item_id)
            if row["status"] != "queued":
                raise QueueError("Nur wartende Aufträge können geändert werden.", 409)
            state = await self._safe_state()
            slot_map_json = row.get("slot_map_json")
            note_value = row.get("note")
            if slot_map is not UNSET:
                normalized = _normalize_slot_map(slot_map)
                slot_map_json = _json_dumps(normalized)
            if note is not UNSET:
                note_value = (
                    str(note).strip() if note not in (None, "") else None
                )
            requirements = _json_loads(row.get("required_json"), [])
            if not isinstance(requirements, list):
                requirements = []
            normalized_map = _slot_map_from_json(slot_map_json)
            check = await self._check_for(requirements, normalized_map, state)
            await self.db.execute(
                """
                UPDATE queue_items
                   SET slot_map_json = ?, note = ?, error = NULL, check_json = ?
                 WHERE id = ?
                """,
                (slot_map_json, note_value, _json_dumps(check), int(item_id)),
            )
            ov = await self._broadcast_if_changed(state, force=True)
            fresh = await self._fetch_item(item_id)
            return {"item": self._item_dict(fresh), "queue": ov}

    async def reorder(self, ids: list[int]) -> dict[str, Any]:
        async with self._lock:
            queued = await self.db.fetchall(
                "SELECT id FROM queue_items WHERE status = 'queued' ORDER BY position ASC, id ASC"
            )
            queued_ids = [int(r["id"]) for r in queued]
            clean_ids = [int(i) for i in ids]
            if (
                len(clean_ids) != len(set(clean_ids))
                or sorted(clean_ids) != sorted(queued_ids)
            ):
                raise QueueError("Die Reihenfolge passt nicht zur Warteschlange.", 409)
            max_row = await self.db.fetchone(
                "SELECT COALESCE(MAX(position), 0) AS m FROM queue_items"
            )
            base = int(max_row["m"]) if max_row else 0
            for offset, item_id in enumerate(clean_ids, start=1):
                await self.db.execute(
                    "UPDATE queue_items SET position = ? WHERE id = ?",
                    (base + offset, item_id),
                )
            ov = await self._broadcast_if_changed(force=True)
            return {"queue": ov}

    async def skip(self, item_id: int) -> dict[str, Any]:
        async with self._lock:
            row = await self._fetch_item(item_id)
            if row["status"] != "queued":
                raise QueueError("Nur wartende Aufträge können übersprungen werden.", 409)
            max_row = await self.db.fetchone(
                "SELECT COALESCE(MAX(position), 0) AS m FROM queue_items"
            )
            base = int(max_row["m"]) if max_row else 0
            await self.db.execute(
                "UPDATE queue_items SET position = ? WHERE id = ?",
                (base + 1, int(item_id)),
            )
            ov = await self._broadcast_if_changed(force=True)
            fresh = await self._fetch_item(item_id)
            return {"item": self._item_dict(fresh), "queue": ov}

    async def requeue(self, item_id: int) -> dict[str, Any]:
        async with self._lock:
            row = await self._fetch_item(item_id)
            if row["status"] not in _TERMINAL_STATUSES:
                raise QueueError("Dieser Auftrag kann nicht wieder eingereiht werden.", 409)
            requirements, req_error = await self._requirements_for(row)
            if req_error is not None:
                raise QueueError(req_error, 409)
            state = await self._safe_state()
            slot_map = _slot_map_from_json(row.get("slot_map_json"))
            check = await self._check_for(requirements, slot_map, state)
            max_row = await self.db.fetchone(
                "SELECT COALESCE(MAX(position), 0) AS m FROM queue_items"
            )
            base = int(max_row["m"]) if max_row else 0
            await self.db.execute(
                """
                UPDATE queue_items
                   SET status = 'queued', error = NULL, started_at = NULL, ended_at = NULL,
                       job_ref = NULL, position = ?, required_json = ?, check_json = ?
                 WHERE id = ?
                """,
                (base + 1, _json_dumps(requirements), _json_dumps(check), int(item_id)),
            )
            ov = await self._broadcast_if_changed(state, force=True)
            fresh = await self._fetch_item(item_id)
            return {"item": self._item_dict(fresh), "queue": ov}

    async def remove(self, item_id: int) -> dict[str, Any]:
        async with self._lock:
            row = await self._fetch_item(item_id)
            if row["status"] in ("printing", "paused"):
                raise QueueError("Laufender Auftrag kann nicht entfernt werden.", 409)
            was_waiting_plate = row["status"] == "waiting_plate"
            await self.db.execute(
                "DELETE FROM queue_items WHERE id = ?", (int(item_id),)
            )
            self._unreachable_since.pop(int(item_id), None)
            if was_waiting_plate:
                # Ohne Plattenfreigabe darf danach kein Auftrag automatisch starten.
                await self._set_bool("queue_paused", True)
            ov = await self._broadcast_if_changed(force=True)
            message = (
                "Auftrag entfernt. Warteschlange pausiert – nächster Start erst nach Fortsetzen."
                if was_waiting_plate
                else "Auftrag entfernt."
            )
            return {"ok": True, "message": message, "queue": ov}

    async def pause(self) -> dict[str, Any]:
        async with self._lock:
            await self._set_bool("queue_paused", True)
            ov = await self._broadcast_if_changed(force=True)
            return {"queue": ov}

    async def resume(self) -> dict[str, Any]:
        async with self._lock:
            state = await self._safe_state()
            await self._set_bool("queue_paused", False)
            await self._tick_locked(state)
            ov = await self._broadcast_if_changed(state, force=True)
            return {"queue": ov}

    async def arm(self) -> dict[str, Any]:
        async with self._lock:
            queued = await self.db.fetchone(
                "SELECT id FROM queue_items WHERE status = 'queued' LIMIT 1"
            )
            if queued is None:
                raise QueueError("Keine Aufträge in der Warteschlange.", 409)
            state = await self._safe_state()
            await self._set_bool("queue_armed", True)
            await self._set_bool("queue_paused", False)
            await self._tick_locked(state)
            ov = await self._broadcast_if_changed(state, force=True)
            return {"queue": ov}

    async def disarm(self) -> dict[str, Any]:
        async with self._lock:
            await self._set_bool("queue_armed", False)
            ov = await self._broadcast_if_changed(force=True)
            return {"queue": ov}

    async def plate_done(self, confirm: Any) -> dict[str, Any]:
        if confirm is not True:
            raise QueueError(
                "Bitte bestätigen, dass die Druckplatte gereinigt ist.", 400
            )
        async with self._lock:
            state = await self._safe_state()
            demo = state.source == "demo"
            waiting = await self.db.fetchone(
                """
                SELECT * FROM queue_items WHERE status = 'waiting_plate'
                 ORDER BY position ASC, id ASC LIMIT 1
                """
            )
            if waiting is None:
                raise QueueError("Kein Auftrag wartet auf die Druckplatte.", 409)

            reason: str | None = None
            if not demo and state.online is not True:
                reason = "Drucker ist offline."
            elif state.status == "printing" or state.status == "paused":
                reason = "Druck läuft noch."
            elif state.status == "error":
                reason = "Drucker meldet einen Fehler."
            elif state.status not in ("idle", "finished"):
                reason = "Drucker ist nicht bereit."
            elif state.error is not None and state.error.active is not False:
                raw_reason = (state.error.message or "Drucker meldet einen Fehler.").strip()
                reason = raw_reason if raw_reason.endswith(".") else raw_reason + "."
            if reason is not None:
                raise QueueError(f"Drucker ist nicht bereit: {reason}", 409)

            bed_actual = state.temps.bed.actual
            max_temp = await self._plate_max_temp()
            if bed_actual is None:
                raise QueueError(
                    "Bett-Temperatur unbekannt – Freigabe nicht möglich.", 409
                )
            if bed_actual > max_temp:
                raise QueueError(
                    f"Druckplatte noch zu heiß ({_de_number(float(bed_actual))} °C, "
                    f"maximal {_de_number(max_temp)} °C).",
                    409,
                )

            done_id = int(waiting["id"])
            await self.db.execute(
                "UPDATE queue_items SET status = 'done', ended_at = ?, error = NULL WHERE id = ?",
                (_now_iso(), done_id),
            )
            started_id: int | None = None
            armed = await self._get_bool("queue_armed")
            paused = await self._get_bool("queue_paused")
            if armed and not paused:
                started_id = await self._start_next_locked(state)
            ov = await self._broadcast_if_changed(state, force=True)
            return {
                "ok": True,
                "message": "Druckplatte freigegeben.",
                "done_item_id": done_id,
                "started_item_id": started_id,
                "queue": ov,
            }

    async def _simulate(self, item_id: int, finish: bool) -> dict[str, Any]:
        async with self._lock:
            state = await self._safe_state()
            if state.source != "demo":
                raise QueueError("Nur im Demo-Modus verfügbar.", 403)
            row = await self._fetch_item(item_id)
            if row["status"] not in ("printing", "paused"):
                raise QueueError("Dieser Auftrag wird nicht gedruckt.", 409)
            demo_source = getattr(self.controller, "demo", None)
            if demo_source is None:
                raise QueueError("Demo-Quelle nicht verfügbar.", 409)
            if finish:
                demo_source.finish_job()
            else:
                demo_source.fail_job()
            await self._broadcast_state()
            new_state = await self._safe_state()
            await self._tick_locked(new_state)
            ov = await self._broadcast_if_changed(new_state, force=True)
            return {"queue": ov}

    async def simulate_finished(self, item_id: int) -> dict[str, Any]:
        return await self._simulate(item_id, True)

    async def simulate_failed(self, item_id: int) -> dict[str, Any]:
        return await self._simulate(item_id, False)
