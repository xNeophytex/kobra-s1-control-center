"""Filament-Service (Welle 4).

Spulenlager, ACE-Zuordnung, Restmengen, Kosten, Düsenverschleiß und
Verbrauchsbuchung über die Telemetrie (Slot-Überwachung während des Drucks).

Regeln:
- Unbekannte Werte sind None, niemals 0 als Ersatz.
- Verbrauch wird nur gebucht, wenn Slot, Spool und Restmenge bekannt sind.
- Zähler der Düse sind eigene Zähler dieser App seit Einrichtung.
- Formeln aus hass-anycubic (GPL-3.0), siehe NOTICE.md und filament_calc.py.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from . import filament_calc
from .db import Database
from .schemas import PrinterState

logger = logging.getLogger("kobra.filament")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_COLOR_STYLES = ("normal", "gradient", "silk")
_STATUSES = ("active", "empty")
_SOURCES = ("manual", "calculated")
# Kurze Verbindungsaussetzer beenden keinen laufenden Druck.
_UNREACHABLE_GRACE_SECONDS = 60.0

_TEXT_FIELDS = (
    "manufacturer",
    "material",
    "color_name",
    "color_hex",
    "color_style",
    "purchase_date",
    "vendor",
    "storage_location",
    "shelf",
    "lot",
    "notes",
)
_NUM_FIELDS = (
    "net_weight_g",
    "tare_weight_g",
    "remaining_g",
    "diameter_mm",
    "purchase_price_eur",
    "price_per_kg_eur",
)

NOZZLE_NOTE = "Zähler dieser App seit Einrichtung – keine Gerätewerte."


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _num(value: Any) -> float | None:
    """Zahl oder None. Booleans und Nicht-Zahlen zählen nicht als Zahl."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        result = float(value)
    elif isinstance(value, str):
        text = value.strip().replace(",", ".")
        if not text:
            return None
        try:
            result = float(text)
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(result):
        return None
    return result


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


class FilamentError(Exception):
    """Validierungs- oder Anwendungsfehler mit deutscher Meldung."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


# --------------------------------------------------------------- Reine Helfer
def _remaining_pct(row: dict[str, Any]) -> float | None:
    remaining = _num(row.get("remaining_g"))
    net = _num(row.get("net_weight_g"))
    if remaining is None or net is None or net <= 0:
        return None
    return round(remaining / net * 100, 1)


def _is_low(row: dict[str, Any]) -> bool:
    remaining = _num(row.get("remaining_g"))
    if remaining is None:
        return False
    net = _num(row.get("net_weight_g"))
    if net is not None and net > 0 and remaining <= 0.15 * net:
        return True
    return remaining <= 30.0


def _spool_dict(
    row: dict[str, Any],
    *,
    used_g: float = 0.0,
    used_cost_eur: float | None = None,
    drying_count: int = 0,
) -> dict[str, Any]:
    data = dict(row)
    data["multi_color"] = bool(row.get("multi_color"))
    data["remaining_pct"] = _remaining_pct(row)
    data["price_per_kg_effective"] = filament_calc.price_per_kg_effective(
        _num(row.get("price_per_kg_eur")),
        _num(row.get("purchase_price_eur")),
        _num(row.get("net_weight_g")),
    )
    data["low"] = _is_low(row)
    data["used_g"] = round(float(used_g or 0.0), 2)
    data["used_cost_eur"] = (
        round(float(used_cost_eur), 2) if used_cost_eur is not None else None
    )
    data["drying_count"] = int(drying_count or 0)
    data["qr_url"] = f"/api/filament/spools/{row.get('id')}/qr.svg"
    return data


def _spool_display_name(spool: dict[str, Any] | None) -> str | None:
    if spool is None:
        return None
    parts = [
        part
        for part in (
            spool.get("material"),
            spool.get("color_name") or spool.get("color_hex"),
        )
        if part
    ]
    if parts:
        return " ".join(parts)
    return spool.get("code")


def _decode_json(raw: Any, fallback: Any = None) -> Any:
    if raw in (None, ""):
        return fallback
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return fallback


def _job_dict(row: dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    data["fed_mm"] = _decode_json(row.get("fed_mm_json"), {}) or {}
    data["attributed"] = _decode_json(row.get("attributed_json"), None)
    data["charged"] = bool(row.get("charged"))
    data.pop("fed_mm_json", None)
    data.pop("attributed_json", None)
    return data


# ------------------------------------------------------------------ Düsenzähler
async def add_nozzle_use(db: Database, grams: float, material: str | None) -> None:
    """Eigene Düsenzähler um eine echte Verbrauchsbuchung erhöhen."""
    if grams is None or grams <= 0:
        return
    abrasive = grams if filament_calc.is_abrasive(material) else 0.0
    now = _now_iso()
    row = await db.fetchone("SELECT id FROM nozzle_state WHERE id = 1")
    if row is None:
        await db.execute(
            "INSERT OR IGNORE INTO nozzle_state(id, total_g, abrasive_g, nozzle_type, diameter_mm, updated_at) "
            "VALUES (1, 0, 0, 'brass', 0.4, ?)",
            (now,),
        )
    await db.execute(
        "UPDATE nozzle_state SET total_g = total_g + ?, abrasive_g = abrasive_g + ?, updated_at = ? WHERE id = 1",
        (round(grams, 2), round(abrasive, 2), now),
    )


# ------------------------------------------------------- Prüfung vor dem Start
async def check_filament_for_slots(
    db: Database,
    state: PrinterState | None,
    requirements: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """Prüft je Anforderung, ob Material und Restmenge im zugeordneten Slot reichen.

    Blockiert nie den Start (nur Hinweis); ``ok`` ist False nur bei erkanntem
    Mangel oder Materialkonflikt, None bei unbekannter Lage.
    """
    warnings: list[str] = []
    reqs = list(requirements or [])
    if state is None or state.ace is None or not state.ace.slots:
        return {
            "ok": True,
            "checked": False,
            "items": [],
            "warnings": ["Kein ACE erkannt – Materialprüfung nicht möglich."],
        }

    slots_by_index: dict[int, Any] = {}
    for slot in state.ace.slots:
        if 1 <= slot.index <= 4:
            slots_by_index[slot.index] = slot

    assigned_rows = await db.fetchall(
        "SELECT a.slot_index AS slot_index, s.* FROM ace_assignments a "
        "JOIN spools s ON s.id = a.spool_id"
    )
    assigned: dict[int, dict[str, Any]] = {}
    for row in assigned_rows:
        assigned[int(row["slot_index"])] = row
    assigned_ids = {int(row["id"]) for row in assigned.values()}
    all_spools = await db.fetchall("SELECT * FROM spools ORDER BY id")

    def _slot_material(index: int) -> str | None:
        spool = assigned.get(index)
        if spool is not None and spool.get("material"):
            return str(spool["material"])
        live = slots_by_index.get(index)
        if live is not None and live.material:
            return str(live.material)
        return None

    items: list[dict[str, Any]] = []
    for req in reqs:
        req = req or {}
        req_material = _clean_text(req.get("material"))
        required_g = _num(req.get("grams"))
        if required_g is not None and required_g < 0:
            required_g = None
        raw_slot = req.get("slot_index")
        slot_index: int | None = None
        if isinstance(raw_slot, int) and not isinstance(raw_slot, bool) and 1 <= raw_slot <= 4:
            slot_index = raw_slot
        elif req_material:
            # 1) geladener Slot mit passender Familie
            for idx in sorted(slots_by_index):
                live = slots_by_index[idx]
                if live.loaded and filament_calc.same_material_family(
                    _slot_material(idx), req_material
                ):
                    slot_index = idx
                    break
            # 2) einziger Slot mit passender Familie
            if slot_index is None:
                matches = [
                    idx
                    for idx in sorted(slots_by_index)
                    if filament_calc.same_material_family(_slot_material(idx), req_material)
                ]
                if len(matches) == 1:
                    slot_index = matches[0]

        alternatives = _alternatives(
            all_spools, assigned_ids, req_material, required_g
        )

        if slot_index is None:
            items.append(
                {
                    "slot_index": None,
                    "material": req_material,
                    "required_g": required_g,
                    "available_g": None,
                    "spool_id": None,
                    "spool_code": None,
                    "spool_name": None,
                    "ok": None,
                    "reason": "Kein Slot zugeordnet",
                    "alternatives": alternatives,
                }
            )
            continue

        live = slots_by_index.get(slot_index)
        spool = assigned.get(slot_index)
        available_g = (
            _num(spool.get("remaining_g"))
            if spool is not None
            else (_num(live.remaining_g) if live is not None else None)
        )
        slot_material = _slot_material(slot_index)

        item: dict[str, Any] = {
            "slot_index": slot_index,
            "material": req_material,
            "required_g": required_g,
            "available_g": available_g,
            "spool_id": int(spool["id"]) if spool is not None else None,
            "spool_code": spool.get("code") if spool is not None else None,
            "spool_name": _spool_display_name(spool),
            "ok": None,
            "reason": None,
            "alternatives": alternatives,
        }

        req_family = filament_calc.material_family(req_material)
        slot_family = filament_calc.material_family(slot_material)
        if (
            req_material
            and slot_material
            and req_family
            and slot_family
            and req_family != slot_family
        ):
            item["ok"] = False
            item["reason"] = (
                f"Material passt nicht (Slot {slot_index}: {slot_material}, "
                f"benötigt {req_material})"
            )
        elif available_g is None:
            item["reason"] = "Restmenge unbekannt"
        elif required_g is None:
            item["reason"] = "Verbrauch unbekannt"
        else:
            item["ok"] = available_g >= required_g
            if not item["ok"]:
                item["reason"] = (
                    f"Restmenge zu klein: {available_g:g} g vorhanden, "
                    f"{required_g:g} g nötig"
                )
        if item["ok"] is False and item["reason"]:
            warnings.append(item["reason"])
        items.append(item)

    overall_ok = all(item["ok"] is not False for item in items)
    return {"ok": overall_ok, "checked": True, "items": items, "warnings": warnings}


def _alternatives(
    all_spools: list[dict[str, Any]],
    assigned_ids: set[int],
    material: str | None,
    required_g: float | None,
) -> list[dict[str, Any]]:
    family = filament_calc.material_family(material)
    if not family:
        return []
    threshold = required_g if required_g is not None else 0.0
    matches: list[dict[str, Any]] = []
    for spool in all_spools:
        if spool.get("status") != "active":
            continue
        if int(spool["id"]) in assigned_ids:
            continue
        if filament_calc.material_family(spool.get("material")) != family:
            continue
        remaining = _num(spool.get("remaining_g"))
        if remaining is None or remaining < threshold:
            continue
        matches.append(
            {
                "spool_id": int(spool["id"]),
                "code": spool.get("code"),
                "material": spool.get("material"),
                "color_name": spool.get("color_name"),
                "remaining_g": remaining,
                "storage_location": spool.get("storage_location"),
            }
        )
    matches.sort(key=lambda entry: entry["remaining_g"] or 0.0, reverse=True)
    return matches[:5]


# ------------------------------------------------------------------- Service
class FilamentService:
    """Spulenlager, Slots, Verbrauchs-Tracker und Düsenzähler."""

    def __init__(self, db: Database, settings: Any = None) -> None:
        self.db = db
        self.settings = settings
        self._controller: Any | None = None
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        # Laufender Job (in-memory, aus DB gespiegelt)
        self._active_ref: str | None = None
        self._prev_usage: float | None = None
        self._prev_slot: int | None = None
        self._fed: dict[int, float] = {}
        self._last_loaded: int | None = None
        self._unreachable_since: float | None = None

    # ------------------------------------------------------------ Lebenszyklus
    async def start(self, controller: Any) -> None:
        """Hintergrund-Schleife starten (1 s Takt)."""
        self._controller = controller
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._loop(controller))

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        # Beim nächsten Start wird ein laufender Job frisch aus der DB geladen.
        # Das verhindert veraltete Speicherwerte nach einem Restore.
        self._reset_memory()

    async def _loop(self, controller: Any) -> None:
        try:
            while True:
                await asyncio.sleep(1.0)
                try:
                    state = await controller.get_state()
                    await self.process_state(state)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - Zähler darf App nie stören
                    logger.debug("Filament-Tracker übersprungen: %s", type(exc).__name__)
        except asyncio.CancelledError:
            return

    async def _state(self) -> PrinterState | None:
        controller = self._controller
        if controller is None:
            return None
        try:
            return await controller.get_state()
        except Exception:  # noqa: BLE001
            return None

    # ---------------------------------------------------------------- Tracker
    @staticmethod
    def _is_active(state: PrinterState | None) -> bool:
        return bool(
            state is not None
            and state.source in ("demo", "live")
            and state.status in ("printing", "paused")
            and state.job is not None
        )

    @staticmethod
    def _loaded_slot(state: PrinterState | None) -> int | None:
        if state is None or state.ace is None:
            return None
        for slot in state.ace.slots:
            if slot.loaded and 1 <= slot.index <= 4:
                return int(slot.index)
        return None

    @staticmethod
    def _slot_material(state: PrinterState | None, slot_index: int) -> str | None:
        if state is None or state.ace is None:
            return None
        for slot in state.ace.slots:
            if slot.index == slot_index and slot.material:
                return slot.material
        return None

    def _reset_memory(self) -> None:
        self._active_ref = None
        self._prev_usage = None
        self._prev_slot = None
        self._fed = {}
        self._last_loaded = None
        self._unreachable_since = None

    @staticmethod
    def _is_unreachable(state: PrinterState | None) -> bool:
        return bool(
            state is None
            or state.source not in ("demo", "live")
            or state.status in ("offline", "unknown")
        )

    def _load_memory(self, row: dict[str, Any]) -> None:
        self._active_ref = row["job_ref"]
        self._prev_usage = _num(row.get("supplies_usage_mm"))
        self._prev_slot = None
        raw_fed = _decode_json(row.get("fed_mm_json"), {}) or {}
        fed: dict[int, float] = {}
        if isinstance(raw_fed, dict):
            for key, value in raw_fed.items():
                try:
                    slot = int(key)
                except (TypeError, ValueError):
                    continue
                amount = _num(value)
                if 1 <= slot <= 4 and amount is not None and amount > 0:
                    fed[slot] = float(amount)
        self._fed = fed
        loaded = row.get("loaded_slot")
        self._last_loaded = int(loaded) if isinstance(loaded, int) and 1 <= loaded <= 4 else None

    async def process_state(self, state: PrinterState | None) -> None:
        """Eine Runde Slot-Überwachung und Job-Tracking."""
        async with self._lock:
            active = self._is_active(state)
            row = await self.db.fetchone(
                "SELECT * FROM job_tracking WHERE status = 'running' ORDER BY id DESC LIMIT 1"
            )
            if row is not None and self._active_ref != row["job_ref"]:
                self._load_memory(row)

            if active:
                self._unreachable_since = None
                if row is None:
                    await self._start_tracking(state)
                else:
                    await self._tick_tracking(row, state)
                return

            if row is None:
                self._unreachable_since = None
                return

            if self._is_unreachable(state):
                # offline/unbekannt/keine Quelle: Karenz abwarten, nichts buchen.
                now_mono = time.monotonic()
                if self._unreachable_since is None:
                    self._unreachable_since = now_mono
                if now_mono - self._unreachable_since < _UNREACHABLE_GRACE_SECONDS:
                    return
                await self._finalize(row, state, unreachable=True)
                self._reset_memory()
                return

            self._unreachable_since = None
            await self._finalize(row, state)
            self._reset_memory()

    async def _start_tracking(self, state: PrinterState) -> None:
        now = _now_iso()
        job = state.job
        filename = job.filename if job is not None else None
        progress = _num(job.progress_pct) if job is not None else None
        usage = _num(job.filament_used_mm) if job is not None else None
        loaded = self._loaded_slot(state)
        source = state.source if state.source in ("demo", "live") else "live"
        job_ref = f"{source}:{uuid.uuid4().hex[:12]}"
        await self.db.execute(
            "INSERT INTO job_tracking(job_ref, source, filename, status, progress_pct, started_at, "
            "supplies_usage_mm, fed_mm_json, loaded_slot, charged, updated_at) "
            "VALUES (?, ?, ?, 'running', ?, ?, ?, ?, ?, 0, ?)",
            (
                job_ref,
                source,
                filename,
                progress,
                now,
                usage,
                json.dumps({}),
                loaded,
                now,
            ),
        )
        self._active_ref = job_ref
        self._prev_usage = usage
        self._prev_slot = loaded
        self._fed = {}
        self._last_loaded = loaded

    async def _tick_tracking(self, row: dict[str, Any], state: PrinterState) -> None:
        job = state.job
        progress = _num(job.progress_pct) if job is not None else None
        usage = _num(job.filament_used_mm) if job is not None else None
        slot = self._loaded_slot(state)

        changed = False
        if usage is not None:
            if (
                self._prev_usage is not None
                and usage > self._prev_usage
                and self._prev_slot is not None
            ):
                delta = usage - self._prev_usage
                self._fed[self._prev_slot] = round(
                    self._fed.get(self._prev_slot, 0.0) + delta, 2
                )
                changed = True
            if self._prev_usage is None or usage != self._prev_usage:
                changed = True
            self._prev_usage = usage
        if slot != self._prev_slot:
            self._prev_slot = slot
        if slot is not None and slot != self._last_loaded:
            self._last_loaded = slot
            changed = True

        chosen_loaded = self._chosen_loaded()
        fed_json = json.dumps({str(k): v for k, v in sorted(self._fed.items())})

        stored_progress = _num(row.get("progress_pct"))
        stored_usage = _num(row.get("supplies_usage_mm"))
        stored_fed = _decode_json(row.get("fed_mm_json"), {}) or {}
        stored_loaded = row.get("loaded_slot")

        progress_changed = (progress is not None) and (
            stored_progress is None or abs(progress - stored_progress) > 1e-9
        )
        usage_changed = (usage is not None) and (
            stored_usage is None or abs(usage - stored_usage) > 1e-9
        )
        fed_changed = stored_fed != {str(k): v for k, v in sorted(self._fed.items())}
        loaded_changed = chosen_loaded != stored_loaded

        if not (progress_changed or usage_changed or fed_changed or loaded_changed):
            return

        await self.db.execute(
            "UPDATE job_tracking SET progress_pct = ?, supplies_usage_mm = ?, fed_mm_json = ?, "
            "loaded_slot = ?, updated_at = ? WHERE id = ?",
            (
                progress if progress is not None else stored_progress,
                usage if usage is not None else stored_usage,
                fed_json if fed_changed or changed else row.get("fed_mm_json") or "{}",
                chosen_loaded if chosen_loaded is not None else stored_loaded,
                _now_iso(),
                row["id"],
            ),
        )

    def _chosen_loaded(self) -> int | None:
        positive = {k: v for k, v in self._fed.items() if v > 0}
        if positive:
            return max(positive, key=lambda k: positive[k])
        return self._last_loaded

    async def _finalize(
        self, row: dict[str, Any], state: PrinterState | None, unreachable: bool = False
    ) -> None:
        now = _now_iso()
        if unreachable:
            # Verbindung blieb weg: nichts buchen, den beobachteten Stand ehrlich
            # als "tracked" (nicht gebucht) dokumentieren.
            usage_guess = self._prev_usage
            if usage_guess is None:
                usage_guess = _num(row.get("supplies_usage_mm"))
            fed_guess = {k: v for k, v in self._fed.items() if v > 0}
            await self.db.execute(
                "UPDATE job_tracking SET status = 'tracked', ended_at = ?, supplies_usage_mm = ?, "
                "fed_mm_json = ?, charged = 0, attributed_json = ?, note = ?, updated_at = ? WHERE id = ?",
                (
                    now,
                    usage_guess if usage_guess is not None else _num(row.get("supplies_usage_mm")),
                    json.dumps({str(k): v for k, v in sorted(fed_guess.items())}),
                    json.dumps([]),
                    "Drucker war nicht erreichbar – Verbrauch nicht gebucht.",
                    now,
                    row["id"],
                ),
            )
            return
        status = "cancelled"
        note: str | None = None
        error_code: int | None = None
        error_message: str | None = None
        if state is not None:
            if state.status == "finished":
                status = "finished"
            elif state.status == "error":
                status = "failed"
                if state.error is not None:
                    error_code = state.error.code
                    error_message = state.error.message
                    if state.error.message:
                        note = state.error.message
            else:
                status = "cancelled"

        usage_mm = self._prev_usage
        if usage_mm is None:
            usage_mm = _num(row.get("supplies_usage_mm"))
        total_mm = usage_mm if usage_mm is not None and usage_mm > 0 else None

        fed = {k: v for k, v in self._fed.items() if v > 0}
        fed_sum = sum(fed.values())
        slots_mm: list[tuple[int, float]] = []
        if total_mm is not None:
            if fed_sum > 0:
                for slot in sorted(fed):
                    slots_mm.append((slot, total_mm * (fed[slot] / fed_sum)))
            elif self._last_loaded is not None and 1 <= self._last_loaded <= 4:
                slots_mm.append((self._last_loaded, total_mm))
            else:
                note = note or "Keine Slot-Zuordnung beobachtet – nicht gebucht."
        elif usage_mm is None:
            note = note or "Verbrauch unbekannt – nicht gebucht."

        attributed: list[dict[str, Any]] = []
        charged = False
        for slot_index, mm in slots_mm:
            assignment = await self.db.fetchone(
                "SELECT spool_id FROM ace_assignments WHERE slot_index = ?",
                (slot_index,),
            )
            spool: dict[str, Any] | None = None
            if assignment is not None and assignment.get("spool_id") is not None:
                spool = await self.db.fetchone(
                    "SELECT * FROM spools WHERE id = ?", (assignment["spool_id"],)
                )
            live_material = self._slot_material(state, slot_index)
            material = None
            if spool is not None and spool.get("material"):
                material = str(spool["material"])
            elif live_material:
                material = live_material
            diameter = _num(spool.get("diameter_mm")) if spool is not None else None
            grams = round(
                filament_calc.mm_to_grams(mm, material, diameter or 1.75), 2
            )
            entry: dict[str, Any] = {
                "slot_index": slot_index,
                "mm": round(mm, 2),
                "grams": grams,
                "material": material,
                "spool_id": int(spool["id"]) if spool is not None else None,
                "spool_code": spool.get("code") if spool is not None else None,
                "booked": False,
                "reason": None,
            }
            if spool is None:
                entry["reason"] = "Kein Spool zugeordnet"
            elif grams <= 0:
                entry["reason"] = "Menge 0"
            elif _num(spool.get("remaining_g")) is None:
                entry["reason"] = "Restmenge unbekannt"
            else:
                remaining = float(spool["remaining_g"])
                new_remaining = round(max(0.0, remaining - grams), 2)
                new_status = spool.get("status") or "active"
                if new_remaining <= 0.05:
                    new_status = "empty"
                price = filament_calc.price_per_kg_effective(
                    _num(spool.get("price_per_kg_eur")),
                    _num(spool.get("purchase_price_eur")),
                    _num(spool.get("net_weight_g")),
                )
                cost = filament_calc.cost_of(grams, price)
                await self.db.execute(
                    "UPDATE spools SET remaining_g = ?, remaining_source = 'calculated', "
                    "status = ?, updated_at = ? WHERE id = ?",
                    (new_remaining, new_status, now, spool["id"]),
                )
                await self.db.execute(
                    "INSERT INTO spool_usage(spool_id, slot_index, grams, cost_eur, material, "
                    "source, job_ref, note, created_at) VALUES (?, ?, ?, ?, ?, 'job', ?, NULL, ?)",
                    (
                        spool["id"],
                        slot_index,
                        grams,
                        cost,
                        material,
                        row["job_ref"],
                        now,
                    ),
                )
                await add_nozzle_use(self.db, grams, material)
                entry["booked"] = True
                charged = True
            attributed.append(entry)

        chosen_loaded = self._chosen_loaded()
        fed_json = json.dumps({str(k): v for k, v in sorted(self._fed.items())})
        await self.db.execute(
            "UPDATE job_tracking SET status = ?, ended_at = ?, supplies_usage_mm = ?, fed_mm_json = ?, "
            "loaded_slot = ?, charged = ?, attributed_json = ?, note = ?, error_code = ?, "
            "error_message = ?, updated_at = ? WHERE id = ?",
            (
                status,
                now,
                usage_mm if usage_mm is not None else _num(row.get("supplies_usage_mm")),
                fed_json,
                chosen_loaded if chosen_loaded is not None else row.get("loaded_slot"),
                1 if charged else 0,
                json.dumps(attributed),
                note,
                error_code,
                error_message,
                now,
                row["id"],
            ),
        )

    # ----------------------------------------------------------- Spulen-Helfer
    async def _spool_views(self) -> list[dict[str, Any]]:
        rows = await self.db.fetchall(
            "SELECT * FROM spools ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END, code, id"
        )
        usage_rows = await self.db.fetchall(
            "SELECT spool_id, SUM(grams) AS used_g, SUM(cost_eur) AS used_cost "
            "FROM spool_usage WHERE spool_id IS NOT NULL GROUP BY spool_id"
        )
        dry_rows = await self.db.fetchall(
            "SELECT spool_id, COUNT(*) AS c FROM spool_dryings GROUP BY spool_id"
        )
        usage_map = {int(r["spool_id"]): r for r in usage_rows}
        dry_map = {int(r["spool_id"]): int(r["c"]) for r in dry_rows}
        views: list[dict[str, Any]] = []
        for row in rows:
            sid = int(row["id"])
            stats = usage_map.get(sid, {})
            views.append(
                _spool_dict(
                    row,
                    used_g=_num(stats.get("used_g")) or 0.0,
                    used_cost_eur=_num(stats.get("used_cost")),
                    drying_count=dry_map.get(sid, 0),
                )
            )
        return views

    async def _require_spool(self, spool_id: int) -> dict[str, Any]:
        row = await self.db.fetchone("SELECT * FROM spools WHERE id = ?", (spool_id,))
        if row is None:
            raise FilamentError("Spool nicht gefunden.", 404)
        return row

    # ------------------------------------------------------------- Validierung
    def _validate_spool_payload(
        self,
        payload: dict[str, Any],
        *,
        creating: bool,
        current: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise FilamentError("Ungültige Anfrage.")
        data: dict[str, Any] = {}

        for field in _TEXT_FIELDS:
            if field not in payload:
                continue
            value = payload[field]
            if field == "material":
                if creating and _clean_text(value) is None:
                    raise FilamentError("Material fehlt.")
                text = filament_calc.normalize_material(value)
                if text is None:
                    if creating:
                        raise FilamentError("Material fehlt.")
                    raise FilamentError("Material fehlt.")
                data[field] = text
            elif field == "color_hex":
                text = _clean_text(value)
                if text is None:
                    data[field] = None
                else:
                    parsed = filament_calc.parse_color_hex(text)
                    if parsed is None:
                        raise FilamentError("Farbe muss ein Hex-Wert wie #ff7a2f sein.")
                    data[field] = parsed
            elif field == "color_style":
                text = _clean_text(value)
                if text is None:
                    data[field] = None
                else:
                    style = text.lower()
                    if style not in _COLOR_STYLES:
                        raise FilamentError("Farbe-Stil muss normal, gradient oder silk sein.")
                    data[field] = style
            elif field == "purchase_date":
                text = _clean_text(value)
                if text is None:
                    data[field] = None
                else:
                    if not _DATE_RE.match(text):
                        raise FilamentError("Kaufdatum muss im Format JJJJ-MM-TT sein.")
                    data[field] = text
            else:
                data[field] = _clean_text(value)

        for field in _NUM_FIELDS:
            if field not in payload:
                continue
            value = payload[field]
            if value is None:
                data[field] = None
                continue
            number = _num(value)
            if number is None:
                raise FilamentError("Ungültiger Zahlenwert.")
            if field == "remaining_g" and number < 0:
                raise FilamentError("Restmenge darf nicht negativ sein.")
            if field == "net_weight_g" and number <= 0:
                raise FilamentError("Nettogewicht muss größer als 0 sein.")
            if field == "diameter_mm" and number <= 0:
                raise FilamentError("Durchmesser muss größer als 0 sein.")
            if field == "tare_weight_g" and number < 0:
                raise FilamentError("Tara darf nicht negativ sein.")
            if field in ("purchase_price_eur", "price_per_kg_eur") and number < 0:
                raise FilamentError("Preis darf nicht negativ sein.")
            data[field] = number

        if "multi_color" in payload:
            value = payload["multi_color"]
            if not isinstance(value, bool):
                raise FilamentError("multi_color muss true oder false sein.")
            data["multi_color"] = 1 if value else 0

        if "status" in payload and payload["status"] is not None:
            status = str(payload["status"]).strip().lower()
            if status not in _STATUSES:
                raise FilamentError("Status muss active oder empty sein.")
            data["status"] = status
        elif "status" in payload and payload["status"] is None:
            raise FilamentError("Status muss active oder empty sein.")

        if "remaining_source" in payload and payload["remaining_source"] is not None:
            source = str(payload["remaining_source"]).strip().lower()
            if source not in _SOURCES:
                raise FilamentError("Restmengen-Quelle muss manual oder calculated sein.")
            data["remaining_source"] = source
        elif "remaining_source" in payload and payload["remaining_source"] is None:
            data["remaining_source"] = None

        if creating and not data.get("material"):
            raise FilamentError("Material fehlt.")
        return data

    # --------------------------------------------------------------- Spulen-CRUD
    async def create_spool(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = self._validate_spool_payload(payload, creating=True)
        now = _now_iso()
        data.setdefault("status", "active")
        if data.get("diameter_mm") is None:
            data["diameter_mm"] = filament_calc.FILAMENT_DIAMETER_MM
        data.setdefault("multi_color", 0)
        remaining = data.get("remaining_g")
        if remaining is None:
            data["remaining_source"] = None
        else:
            source = data.get("remaining_source")
            data["remaining_source"] = source if source in _SOURCES else "manual"
            if "status" not in payload or payload.get("status") is None:
                if remaining <= 0.05:
                    data["status"] = "empty"
        data["created_at"] = now
        data["updated_at"] = now
        data.setdefault("code", "")
        columns = list(data.keys())
        placeholders = ", ".join("?" for _ in columns)
        sql = f"INSERT INTO spools({', '.join(columns)}) VALUES ({placeholders})"
        spool_id = await self.db.execute(sql, tuple(data[c] for c in columns))
        code = f"SP-{spool_id:04d}"
        await self.db.execute("UPDATE spools SET code = ? WHERE id = ?", (code, spool_id))
        return await self.detail(spool_id)

    async def update_spool(self, spool_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        current = await self._require_spool(spool_id)
        data = self._validate_spool_payload(payload, creating=False, current=current)
        if not data:
            return await self.detail(spool_id)

        old_remaining = _num(current.get("remaining_g"))
        if "remaining_g" in data:
            new_remaining = data["remaining_g"]
            if new_remaining is None:
                data["remaining_source"] = None
            else:
                if old_remaining is None or abs(new_remaining - old_remaining) > 1e-9:
                    source = data.get("remaining_source")
                    if source not in _SOURCES:
                        source = "manual"
                    data["remaining_source"] = source
                if "status" not in data:
                    if new_remaining <= 0.05:
                        data["status"] = "empty"
                    elif current.get("status") == "empty" and new_remaining > 0.05:
                        data["status"] = "active"
        elif "remaining_source" in data and old_remaining is None:
            data["remaining_source"] = None

        data["updated_at"] = _now_iso()
        columns = list(data.keys())
        assignments = ", ".join(f"{col} = ?" for col in columns)
        await self.db.execute(
            f"UPDATE spools SET {assignments} WHERE id = ?",
            tuple(data[c] for c in columns) + (spool_id,),
        )
        return await self.detail(spool_id)

    async def delete_spool(self, spool_id: int) -> dict[str, Any]:
        await self._require_spool(spool_id)
        await self.db.execute("DELETE FROM spools WHERE id = ?", (spool_id,))
        return {"ok": True, "message": "Spool gelöscht."}

    async def set_remaining(self, spool_id: int, remaining_g: Any) -> dict[str, Any]:
        await self._require_spool(spool_id)
        if remaining_g is None:
            value = None
        else:
            value = _num(remaining_g)
            if value is None:
                raise FilamentError("Ungültiger Zahlenwert.")
            if value < 0:
                raise FilamentError("Restmenge darf nicht negativ sein.")
        now = _now_iso()
        if value is None:
            await self.db.execute(
                "UPDATE spools SET remaining_g = NULL, remaining_source = NULL, updated_at = ? WHERE id = ?",
                (now, spool_id),
            )
        else:
            status = "empty" if value <= 0.05 else "active"
            await self.db.execute(
                "UPDATE spools SET remaining_g = ?, remaining_source = 'manual', status = ?, updated_at = ? WHERE id = ?",
                (value, status, now, spool_id),
            )
        return await self.detail(spool_id)

    async def dry_spool(self, spool_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        await self._require_spool(spool_id)
        payload = payload or {}
        temp_c: float | None = None
        duration_min: float | None = None
        if payload.get("temp_c") is not None:
            temp_c = _num(payload.get("temp_c"))
            if temp_c is None or temp_c <= 0:
                raise FilamentError("Temperatur muss größer als 0 sein.")
        if payload.get("duration_min") is not None:
            duration_min = _num(payload.get("duration_min"))
            if duration_min is None or duration_min <= 0:
                raise FilamentError("Dauer muss größer als 0 sein.")
        dried_at = _clean_text(payload.get("dried_at")) or _now_iso()
        note = _clean_text(payload.get("note"))
        now = _now_iso()
        await self.db.execute(
            "INSERT INTO spool_dryings(spool_id, dried_at, temp_c, duration_min, note, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (spool_id, dried_at, temp_c, duration_min, note, now),
        )
        await self.db.execute(
            "UPDATE spools SET last_dried_at = ?, updated_at = ? WHERE id = ?",
            (dried_at, now, spool_id),
        )
        return await self.detail(spool_id)

    async def add_manual_usage(
        self, spool_id: int, payload: dict[str, Any]
    ) -> dict[str, Any]:
        spool = await self._require_spool(spool_id)
        payload = payload or {}
        raw = payload.get("grams")
        grams = _num(raw)
        if grams is None or grams <= 0:
            raise FilamentError("Menge muss größer als 0 sein.")
        grams = round(grams, 2)
        note = _clean_text(payload.get("note"))
        now = _now_iso()
        material = spool.get("material")
        price = filament_calc.price_per_kg_effective(
            _num(spool.get("price_per_kg_eur")),
            _num(spool.get("purchase_price_eur")),
            _num(spool.get("net_weight_g")),
        )
        cost = filament_calc.cost_of(grams, price)

        remaining = _num(spool.get("remaining_g"))
        if remaining is not None:
            new_remaining = round(max(0.0, remaining - grams), 2)
            new_status = spool.get("status") or "active"
            if new_remaining <= 0.05:
                new_status = "empty"
            await self.db.execute(
                "UPDATE spools SET remaining_g = ?, remaining_source = 'calculated', status = ?, "
                "updated_at = ? WHERE id = ?",
                (new_remaining, new_status, now, spool_id),
            )

        usage_id = await self.db.execute(
            "INSERT INTO spool_usage(spool_id, slot_index, grams, cost_eur, material, source, "
            "job_ref, note, created_at) VALUES (?, NULL, ?, ?, ?, 'manual', NULL, ?, ?)",
            (spool_id, grams, cost, material, note, now),
        )
        await add_nozzle_use(self.db, grams, material)
        usage = await self.db.fetchone("SELECT * FROM spool_usage WHERE id = ?", (usage_id,))
        return {"spool": await self.detail(spool_id), "usage": usage}

    async def detail(self, spool_id: int) -> dict[str, Any]:
        row = await self._require_spool(spool_id)
        stats = await self.db.fetchone(
            "SELECT COALESCE(SUM(grams), 0) AS used_g, SUM(cost_eur) AS used_cost "
            "FROM spool_usage WHERE spool_id = ?",
            (spool_id,),
        )
        dry_count = await self.db.fetchone(
            "SELECT COUNT(*) AS c FROM spool_dryings WHERE spool_id = ?", (spool_id,)
        )
        data = _spool_dict(
            row,
            used_g=_num((stats or {}).get("used_g")) or 0.0,
            used_cost_eur=_num((stats or {}).get("used_cost")),
            drying_count=int((dry_count or {}).get("c") or 0),
        )
        data["usage"] = await self.db.fetchall(
            "SELECT * FROM spool_usage WHERE spool_id = ? ORDER BY created_at DESC, id DESC LIMIT 50",
            (spool_id,),
        )
        data["dryings"] = await self.db.fetchall(
            "SELECT * FROM spool_dryings WHERE spool_id = ? ORDER BY dried_at DESC, id DESC",
            (spool_id,),
        )
        data["suggested_drying"] = await self._suggested_drying(row.get("material"))
        return data

    async def _suggested_drying(self, material: str | None) -> dict[str, Any] | None:
        if not material:
            return None
        model_id: int | None = None
        state = await self._state()
        if state is not None and state.ace is not None:
            model_id = state.ace.model_id
        temp, minutes, clamped = filament_calc.drying_profile_with_clamp(
            material, model_id
        )
        return {"temp_c": temp, "duration_min": minutes, "clamped": clamped}

    # --------------------------------------------------------------- Slots/ACE
    async def _assignments(self) -> dict[int, dict[str, Any]]:
        rows = await self.db.fetchall(
            "SELECT a.slot_index AS slot_index, s.* FROM ace_assignments a "
            "JOIN spools s ON s.id = a.spool_id"
        )
        result: dict[int, dict[str, Any]] = {}
        for row in rows:
            result[int(row["slot_index"])] = row
        return result

    @staticmethod
    def _slot_dict(
        index: int,
        live: Any | None,
        spool_view: dict[str, Any] | None,
        spool_row: dict[str, Any] | None,
    ) -> dict[str, Any]:
        present = bool(live.present) if live is not None else False
        live_material = live.material if live is not None else None
        live_hex = live.color_hex if live is not None else None
        live_name = live.color_name if live is not None else None
        mismatch = False
        mismatch_note: str | None = None
        if spool_row is not None:
            spool_material = spool_row.get("material")
            spool_hex = spool_row.get("color_hex")
            if (
                live_material
                and spool_material
                and filament_calc.same_material_family(live_material, spool_material) is False
                and filament_calc.material_family(live_material)
                and filament_calc.material_family(spool_material)
            ):
                mismatch = True
            if (
                live_hex
                and spool_hex
                and str(live_hex).strip().lower() != str(spool_hex).strip().lower()
            ):
                mismatch = True
            if mismatch:
                live_desc = " ".join(
                    part for part in (live_material, live_name or live_hex) if part
                ) or "unbekannt"
                spool_desc = " ".join(
                    part
                    for part in (
                        spool_material,
                        spool_row.get("color_name") or spool_row.get("color_hex"),
                    )
                    if part
                ) or str(spool_row.get("code") or "Spool")
                mismatch_note = (
                    f"Zuordnung weicht ab: Slot meldet {live_desc}, Spool ist {spool_desc}."
                )
        return {
            "index": index,
            "present": present,
            "material": live_material,
            "color_hex": live_hex,
            "color_name": live_name,
            "loaded": bool(live.loaded) if live is not None else False,
            "remaining_g": _num(live.remaining_g) if live is not None else None,
            "remaining_pct": _num(live.remaining_pct) if live is not None else None,
            "spool": spool_view,
            "assigned_spool_id": int(spool_row["id"]) if spool_row is not None else None,
            "mismatch": mismatch,
            "mismatch_note": mismatch_note,
        }

    async def _slots(self, state: PrinterState | None) -> list[dict[str, Any]]:
        spool_views = {s["id"]: s for s in await self._spool_views()}
        assignment_rows = await self._assignments()
        result: list[dict[str, Any]] = []
        if state is not None and state.ace is not None:
            for slot in state.ace.slots:
                if not (1 <= slot.index <= 4):
                    continue
                row = assignment_rows.get(int(slot.index))
                result.append(
                    self._slot_dict(
                        int(slot.index),
                        slot,
                        spool_views.get(int(row["id"])) if row is not None else None,
                        row,
                    )
                )
        return result

    async def assign_slot(self, slot: int, spool_id: Any) -> dict[str, Any]:
        if not isinstance(slot, int) or isinstance(slot, bool) or not (1 <= slot <= 4):
            raise FilamentError("Slot muss zwischen 1 und 4 liegen.")
        now = _now_iso()
        if spool_id is None:
            await self.db.execute(
                "DELETE FROM ace_assignments WHERE slot_index = ?", (slot,)
            )
        else:
            if not isinstance(spool_id, int) or isinstance(spool_id, bool):
                raise FilamentError("Spool nicht gefunden.", 404)
            await self._require_spool(spool_id)
            await self.db.execute(
                "INSERT INTO ace_assignments(slot_index, spool_id, assigned_at) VALUES (?, ?, ?) "
                "ON CONFLICT(slot_index) DO UPDATE SET spool_id = excluded.spool_id, "
                "assigned_at = excluded.assigned_at",
                (slot, spool_id, now),
            )
        state = await self._state()
        live = None
        if state is not None and state.ace is not None:
            for s in state.ace.slots:
                if s.index == slot:
                    live = s
                    break
        spool_views = {s["id"]: s for s in await self._spool_views()}
        assignment_rows = await self._assignments()
        row = assignment_rows.get(slot)
        return self._slot_dict(
            slot,
            live,
            spool_views.get(int(row["id"])) if row is not None else None,
            row,
        )

    # --------------------------------------------------------------- Düse
    async def _nozzle_row(self) -> dict[str, Any]:
        row = await self.db.fetchone("SELECT * FROM nozzle_state WHERE id = 1")
        if row is None:
            await self.db.execute(
                "INSERT OR IGNORE INTO nozzle_state(id, total_g, abrasive_g, nozzle_type, diameter_mm, updated_at) "
                "VALUES (1, 0, 0, 'brass', 0.4, ?)",
                (_now_iso(),),
            )
            row = await self.db.fetchone("SELECT * FROM nozzle_state WHERE id = 1")
        assert row is not None
        return row

    async def nozzle_info(self) -> dict[str, Any]:
        row = await self._nozzle_row()
        resets = await self.db.fetchall(
            "SELECT * FROM nozzle_resets WHERE nozzle_id = 1 ORDER BY reset_at DESC, id DESC"
        )
        total = float(row.get("total_g") or 0.0)
        abrasive = float(row.get("abrasive_g") or 0.0)
        return {
            "nozzle_type": row.get("nozzle_type"),
            "diameter_mm": _num(row.get("diameter_mm")),
            "total_g": round(total, 2),
            "abrasive_g": round(abrasive, 2),
            "last_changed_at": row.get("last_changed_at"),
            "installed_at": row.get("installed_at"),
            "updated_at": row.get("updated_at"),
            "soft_limit_g": filament_calc.NOZZLE_ABRASIVE_SOFT_LIMIT_G,
            "soft_limit_reached": abrasive
            >= filament_calc.NOZZLE_ABRASIVE_SOFT_LIMIT_G,
            "resets": resets,
            "counters_note": NOZZLE_NOTE,
        }

    async def _archive_nozzle(self, row: dict[str, Any], note: str | None) -> None:
        await self.db.execute(
            "INSERT INTO nozzle_resets(nozzle_id, reset_at, old_total_g, old_abrasive_g, "
            "old_nozzle_type, note) VALUES (1, ?, ?, ?, ?, ?)",
            (
                _now_iso(),
                _num(row.get("total_g")),
                _num(row.get("abrasive_g")),
                row.get("nozzle_type"),
                note,
            ),
        )

    async def update_nozzle(self, payload: dict[str, Any]) -> dict[str, Any]:
        payload = payload or {}
        row = await self._nozzle_row()
        current_type = str(row.get("nozzle_type") or "brass")
        current_diameter = _num(row.get("diameter_mm"))
        if current_diameter is None:
            current_diameter = 0.4
        new_type = current_type
        new_diameter = current_diameter

        if payload.get("nozzle_type") is not None:
            candidate = str(payload["nozzle_type"]).strip().lower()
            if candidate not in filament_calc.NOZZLE_TYPES:
                raise FilamentError(
                    "Düsentyp muss brass, hardened_steel, ruby oder unknown sein."
                )
            new_type = candidate
        if payload.get("diameter_mm") is not None:
            candidate_d = _num(payload["diameter_mm"])
            if candidate_d is None or candidate_d < 0.2 or candidate_d > 1.2:
                raise FilamentError("Durchmesser muss zwischen 0,2 und 1,2 mm liegen.")
            new_diameter = candidate_d

        reset_counters = payload.get("reset_counters", True)
        if not isinstance(reset_counters, bool):
            raise FilamentError("reset_counters muss true oder false sein.")

        type_changed = new_type != current_type or abs(new_diameter - current_diameter) > 1e-9
        now = _now_iso()
        if reset_counters or type_changed:
            note = _clean_text(payload.get("note"))
            if note is None:
                note = "Düse gewechselt" if type_changed else "Zähler zurückgesetzt"
            await self._archive_nozzle(row, note)
            installed_at = now
            last_changed = now if type_changed else row.get("last_changed_at")
            await self.db.execute(
                "UPDATE nozzle_state SET nozzle_type = ?, diameter_mm = ?, total_g = 0, abrasive_g = 0, "
                "installed_at = ?, last_changed_at = ?, updated_at = ? WHERE id = 1",
                (new_type, new_diameter, installed_at, last_changed, now),
            )
        return await self.nozzle_info()

    async def reset_nozzle(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        row = await self._nozzle_row()
        note = _clean_text(payload.get("note")) or "Zähler zurückgesetzt"
        now = _now_iso()
        await self._archive_nozzle(row, note)
        await self.db.execute(
            "UPDATE nozzle_state SET total_g = 0, abrasive_g = 0, installed_at = ?, updated_at = ? WHERE id = 1",
            (now, now),
        )
        return await self.nozzle_info()

    # ---------------------------------------------------------------- Übersicht
    async def overview(self) -> dict[str, Any]:
        state = await self._state()
        spools = await self._spool_views()
        slots = await self._slots(state)
        nozzle = await self.nozzle_info()
        active_row = await self.db.fetchone(
            "SELECT * FROM job_tracking WHERE status = 'running' ORDER BY id DESC LIMIT 1"
        )
        known_remaining = [s["remaining_g"] for s in spools if s["remaining_g"] is not None]
        summary = {
            "spool_count": len(spools),
            "active_count": sum(1 for s in spools if s["status"] == "active"),
            "low_count": sum(1 for s in spools if s["low"]),
            "total_remaining_g": (
                round(sum(known_remaining), 1) if known_remaining else None
            ),
        }
        return {
            "spools": spools,
            "slots": slots,
            "nozzle": nozzle,
            "active_job": _job_dict(active_row) if active_row is not None else None,
            "summary": summary,
            "demo": bool(state is not None and state.source == "demo"),
        }

    async def list_jobs(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = await self.db.fetchall(
            "SELECT * FROM job_tracking ORDER BY id DESC LIMIT ?", (limit,)
        )
        return [_job_dict(row) for row in rows]

    async def list_usage(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = await self.db.fetchall(
            "SELECT u.*, s.code AS spool_code, s.material AS spool_material, "
            "s.color_name AS spool_color_name FROM spool_usage u "
            "LEFT JOIN spools s ON s.id = u.spool_id "
            "ORDER BY u.created_at DESC, u.id DESC LIMIT ?",
            (limit,),
        )
        result: list[dict[str, Any]] = []
        for row in rows:
            data = dict(row)
            data["spool_name"] = _spool_display_name(
                {
                    "material": row.get("spool_material"),
                    "color_name": row.get("spool_color_name"),
                    "code": row.get("spool_code"),
                }
            )
            result.append(data)
        return result

    async def qr_content(self, spool_id: int, base_url: str) -> str:
        row = await self._require_spool(spool_id)
        return f"{base_url.rstrip('/')}/#/filament?spool={row.get('code')}"
