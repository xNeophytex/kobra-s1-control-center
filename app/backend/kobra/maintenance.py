"""Wartungsplaner (Welle 5): Aufgaben, Intervalle, Verlauf und Fälligkeit."""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any

logger = logging.getLogger(__name__)

COUNTED_STATUSES = ("finished", "failed", "cancelled")
COUNTERS_NOTE = (
    "Druckstunden und Drucke werden aus der Druckhistorie dieser App gezählt "
    "(abgeschlossene, fehlgeschlagene und abgebrochene Drucke mit bekannter Dauer)."
)


class MaintenanceError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _format_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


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


def _parse_done_at(value: Any, now: datetime) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise MaintenanceError("Datum ist ungültig.")
    text = value.strip()
    try:
        if len(text) == 10:
            parsed = datetime.strptime(text, "%Y-%m-%d").replace(
                hour=12, minute=0, second=0, tzinfo=timezone.utc
            )
        else:
            raw = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
            parsed = datetime.fromisoformat(raw)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            parsed = parsed.astimezone(timezone.utc)
    except ValueError as exc:
        raise MaintenanceError("Datum ist ungültig.") from exc
    if parsed > now + timedelta(minutes=5):
        raise MaintenanceError("Datum darf nicht in der Zukunft liegen.")
    return parsed


def _clean_name(value: Any) -> str:
    if not isinstance(value, str):
        raise MaintenanceError("Name fehlt.")
    name = value.strip()
    if not name:
        raise MaintenanceError("Name fehlt.")
    if len(name) > 120:
        raise MaintenanceError("Name ist zu lang (maximal 120 Zeichen).")
    return name


def _parse_hours(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MaintenanceError("Stunden-Intervall muss größer als 0 sein.")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise MaintenanceError("Stunden-Intervall muss größer als 0 sein.")
    return number


def _parse_days(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise MaintenanceError("Tage-Intervall muss eine ganze Zahl größer als 0 sein.")
    if isinstance(value, int):
        number = value
    elif isinstance(value, float) and math.isfinite(value) and value.is_integer():
        number = int(value)
    else:
        raise MaintenanceError("Tage-Intervall muss eine ganze Zahl größer als 0 sein.")
    if number <= 0:
        raise MaintenanceError("Tage-Intervall muss eine ganze Zahl größer als 0 sein.")
    return number


def _parse_note(value: Any, *, max_length: int = 2000, label: str = "Notiz") -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise MaintenanceError("Ungültiger Wert.")
    text = value.strip()
    if not text:
        return None
    if len(text) > max_length:
        raise MaintenanceError(f"{label} ist zu lang (maximal {max_length} Zeichen).")
    return text


def _log_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "task_id": row["task_id"],
        "done_at": row["done_at"],
        "prints_since": int(row["prints_since"]) if row.get("prints_since") is not None else 0,
        "hours_since": (
            round(float(row["hours_since"]), 2)
            if row.get("hours_since") is not None
            else 0.0
        ),
        "note": row.get("note"),
        "created_at": row["created_at"],
    }


def _count_since(
    history_rows: list[dict[str, Any]], since: datetime | None
) -> tuple[int, float]:
    """Zählt terminale Drucke (und bekannte Dauer) seit `since` (oder alle)."""
    prints = 0
    seconds = 0.0
    for row in history_rows:
        if row.get("status") not in COUNTED_STATUSES:
            continue
        if since is not None:
            ended = _parse_iso(row.get("ended_at"))
            if ended is None or ended <= since:
                continue
        prints += 1
        duration = row.get("duration_s")
        if isinstance(duration, (int, float)) and not isinstance(duration, bool):
            if math.isfinite(duration) and duration > 0:
                seconds += float(duration)
    return prints, round(seconds / 3600.0, 2)


class MaintenanceService:
    def __init__(self, db: Any, settings: Any = None) -> None:
        self.db = db
        self.settings = settings

    async def _history(self) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            "SELECT status, ended_at, duration_s FROM print_history"
        )

    async def _last_log(self, task_id: int) -> dict[str, Any] | None:
        row = await self.db.fetchone(
            "SELECT * FROM maintenance_logs WHERE task_id = ? ORDER BY id DESC LIMIT 1",
            (task_id,),
        )
        return _log_view(row) if row else None

    def _build_view(
        self,
        task: dict[str, Any],
        history_rows: list[dict[str, Any]],
        last_log: dict[str, Any] | None,
        now: datetime,
    ) -> dict[str, Any]:
        last_done_dt = _parse_iso(task.get("last_done_at"))
        created_dt = _parse_iso(task.get("created_at"))
        prints_since, hours_since = _count_since(history_rows, last_done_dt)

        interval_hours = (
            float(task["interval_hours"]) if task.get("interval_hours") is not None else None
        )
        interval_days = (
            int(task["interval_days"]) if task.get("interval_days") is not None else None
        )

        anchor = last_done_dt or created_dt
        next_due_dt: datetime | None = None
        if interval_days is not None and anchor is not None:
            next_due_dt = anchor + timedelta(days=interval_days)

        due_reasons: list[str] = []
        if interval_hours is not None and hours_since >= interval_hours:
            due_reasons.append("Druckstunden-Intervall erreicht")
        if interval_days is not None and next_due_dt is not None and now >= next_due_dt:
            due_reasons.append("Zeitintervall erreicht")
        due = len(due_reasons) > 0

        if interval_hours is None and interval_days is None:
            status = "unconfigured"
        elif due:
            status = "due"
        else:
            status = "ok"

        hours_remaining = (
            round(max(0.0, interval_hours - hours_since), 2)
            if interval_hours is not None
            else None
        )
        days_remaining = (
            round(max(0.0, (next_due_dt - now).total_seconds() / 86400.0), 1)
            if next_due_dt is not None
            else None
        )

        return {
            "id": task["id"],
            "name": task["name"],
            "interval_hours": interval_hours,
            "interval_days": interval_days,
            "notes": task.get("notes"),
            "last_done_at": task.get("last_done_at"),
            "created_at": task.get("created_at"),
            "updated_at": task.get("updated_at"),
            "prints_since": prints_since,
            "hours_since": hours_since,
            "due": due,
            "due_reasons": due_reasons,
            "status": status,
            "next_due_at": _format_iso(next_due_dt) if next_due_dt else None,
            "hours_remaining": hours_remaining,
            "days_remaining": days_remaining,
            "last_log": last_log,
        }

    async def _task_view(
        self, task: dict[str, Any], now: datetime | None = None
    ) -> dict[str, Any]:
        now = now or datetime.now(timezone.utc)
        history_rows = await self._history()
        last_log = await self._last_log(int(task["id"]))
        return self._build_view(task, history_rows, last_log, now)

    async def overview(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        tasks = await self.db.fetchall(
            "SELECT * FROM maintenance_tasks ORDER BY id ASC"
        )
        history_rows = await self._history()
        views: list[dict[str, Any]] = []
        for task in tasks:
            last_log = await self._last_log(int(task["id"]))
            views.append(self._build_view(task, history_rows, last_log, now))
        due_count = sum(1 for v in views if v["due"])
        configured = sum(1 for v in views if v["status"] != "unconfigured")
        return {
            "tasks": views,
            "summary": {
                "total": len(views),
                "due_count": due_count,
                "configured_count": configured,
                "unconfigured_count": len(views) - configured,
            },
            "counters_note": COUNTERS_NOTE,
        }

    async def get_task(self, task_id: int) -> dict[str, Any]:
        task = await self.db.fetchone(
            "SELECT * FROM maintenance_tasks WHERE id = ?", (task_id,)
        )
        if task is None:
            raise MaintenanceError("Wartungsaufgabe nicht gefunden.", 404)
        view = await self._task_view(task)
        rows = await self.db.fetchall(
            "SELECT * FROM maintenance_logs WHERE task_id = ? ORDER BY id DESC LIMIT 50",
            (task_id,),
        )
        view["logs"] = [_log_view(row) for row in rows]
        return view

    async def due_tasks(self) -> list[dict[str, Any]]:
        data = await self.overview()
        result: list[dict[str, Any]] = []
        for task in data["tasks"]:
            if not task["due"]:
                continue
            result.append(
                {
                    "id": task["id"],
                    "name": task["name"],
                    "last_done_at": task["last_done_at"],
                    "interval_hours": task["interval_hours"],
                    "interval_days": task["interval_days"],
                    "due_reasons": task["due_reasons"],
                }
            )
        return result

    async def _name_conflict(self, name: str, exclude_id: int | None = None) -> bool:
        rows = await self.db.fetchall("SELECT id, name FROM maintenance_tasks")
        needle = name.casefold()
        for row in rows:
            if exclude_id is not None and int(row["id"]) == exclude_id:
                continue
            if str(row["name"]).strip().casefold() == needle:
                return True
        return False

    async def create_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise MaintenanceError("Ungültiger Wert.")
        name = _clean_name(payload.get("name"))
        interval_hours = _parse_hours(payload.get("interval_hours"))
        interval_days = _parse_days(payload.get("interval_days"))
        notes = _parse_note(payload.get("notes"))
        if await self._name_conflict(name):
            raise MaintenanceError(
                "Eine Wartung mit diesem Namen existiert bereits.", 409
            )
        now = _now_iso()
        task_id = await self.db.execute(
            """
            INSERT INTO maintenance_tasks(
                name, interval_hours, interval_days, notes, last_done_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, NULL, ?, ?)
            """,
            (name, interval_hours, interval_days, notes, now, now),
        )
        task = await self.db.fetchone(
            "SELECT * FROM maintenance_tasks WHERE id = ?", (task_id,)
        )
        return await self._task_view(task)

    async def update_task(self, task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise MaintenanceError("Ungültiger Wert.")
        task = await self.db.fetchone(
            "SELECT * FROM maintenance_tasks WHERE id = ?", (task_id,)
        )
        if task is None:
            raise MaintenanceError("Wartungsaufgabe nicht gefunden.", 404)

        name = task["name"]
        interval_hours = task.get("interval_hours")
        interval_days = task.get("interval_days")
        notes = task.get("notes")

        if "name" in payload:
            name = _clean_name(payload.get("name"))
            if await self._name_conflict(name, exclude_id=task_id):
                raise MaintenanceError(
                    "Eine Wartung mit diesem Namen existiert bereits.", 409
                )
        if "interval_hours" in payload:
            interval_hours = _parse_hours(payload.get("interval_hours"))
        if "interval_days" in payload:
            interval_days = _parse_days(payload.get("interval_days"))
        if "notes" in payload:
            notes = _parse_note(payload.get("notes"))

        await self.db.execute(
            """
            UPDATE maintenance_tasks
               SET name = ?, interval_hours = ?, interval_days = ?, notes = ?, updated_at = ?
             WHERE id = ?
            """,
            (name, interval_hours, interval_days, notes, _now_iso(), task_id),
        )
        updated = await self.db.fetchone(
            "SELECT * FROM maintenance_tasks WHERE id = ?", (task_id,)
        )
        return await self._task_view(updated)

    async def mark_done(
        self, task_id: int, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise MaintenanceError("Ungültiger Wert.")
        task = await self.db.fetchone(
            "SELECT * FROM maintenance_tasks WHERE id = ?", (task_id,)
        )
        if task is None:
            raise MaintenanceError("Wartungsaufgabe nicht gefunden.", 404)

        now = datetime.now(timezone.utc)
        note = _parse_note(payload.get("note")) if "note" in payload else None
        raw_done_at = payload.get("done_at")
        if raw_done_at is None or (isinstance(raw_done_at, str) and not raw_done_at.strip()):
            done_dt = now
        else:
            done_dt = _parse_done_at(raw_done_at, now)
        done_iso = _format_iso(done_dt)

        old_last_done = _parse_iso(task.get("last_done_at"))
        history_rows = await self._history()
        prints_since, hours_since = _count_since(history_rows, old_last_done)

        created = _now_iso()
        log_id = await self.db.execute(
            """
            INSERT INTO maintenance_logs(task_id, done_at, prints_since, hours_since, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (task_id, done_iso, prints_since, hours_since, note, created),
        )
        await self.db.execute(
            "UPDATE maintenance_tasks SET last_done_at = ?, updated_at = ? WHERE id = ?",
            (done_iso, created, task_id),
        )
        updated = await self.db.fetchone(
            "SELECT * FROM maintenance_tasks WHERE id = ?", (task_id,)
        )
        log_row = await self.db.fetchone(
            "SELECT * FROM maintenance_logs WHERE id = ?", (log_id,)
        )
        return {"task": await self._task_view(updated, now), "log": _log_view(log_row)}

    async def delete_task(self, task_id: int) -> dict[str, Any]:
        task = await self.db.fetchone(
            "SELECT id FROM maintenance_tasks WHERE id = ?", (task_id,)
        )
        if task is None:
            raise MaintenanceError("Wartungsaufgabe nicht gefunden.", 404)
        await self.db.execute("DELETE FROM maintenance_tasks WHERE id = ?", (task_id,))
        return {"ok": True, "message": "Wartungsaufgabe gelöscht."}
