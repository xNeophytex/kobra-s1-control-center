"""Statistikberechnung über die Druckhistorie (Welle 5, Agent 10).

Reine Funktionen ohne Datenbankzugriff. Basis sind ausschließlich die
gebuchten Verbräuche aus der Historie; unbekannte Werte bleiben ``None``
und werden nie durch 0 ersetzt. Stromkosten sind nicht verfügbar, weil der
Drucker keine Strommessung liefert.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

ELECTRICITY_NOTE = (
    "Stromkosten sind nicht verfügbar: Der Drucker liefert keine Strommessung."
)
NOTES = [
    "Basis: gebuchte Verbräuche aus der Druckhistorie. Manueller Verbrauch und nicht gebuchte Drucke zählen nicht mit.",
    ELECTRICITY_NOTE,
]


def _now() -> datetime:
    return datetime.now(timezone.utc)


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


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        result = float(value)
    else:
        return None
    if not math.isfinite(result):
        return None
    return result


def _text_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _group_key(value: Any) -> str:
    text = _text_or_none(value)
    return text if text is not None else "Unbekannt"


def _reference_at(entry: dict[str, Any]) -> datetime | None:
    return _parse_iso(entry.get("ended_at")) or _parse_iso(entry.get("started_at"))


def _filter_entries(
    entries: list[dict[str, Any]], days: int | None, now: datetime
) -> list[dict[str, Any]]:
    if days is None:
        return list(entries)
    threshold = now - timedelta(days=days)
    result: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        reference = _reference_at(entry)
        if reference is None:
            continue
        if reference >= threshold:
            result.append(entry)
    return result


def _usage_of(entry: dict[str, Any]) -> list[Any]:
    usage = entry.get("usage")
    return usage if isinstance(usage, list) else []


def build_stats(
    entries: list[dict[str, Any]],
    *,
    days: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Berechnet die Statistik aus Historien-Einträgen (siehe ARCHITEKTUR-WELLE5.md)."""
    current = now or _now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    current = current.astimezone(timezone.utc)

    selected = _filter_entries(entries, days, current)

    counts = {
        "total": 0,
        "finished": 0,
        "failed": 0,
        "cancelled": 0,
        "tracked": 0,
    }
    total_duration = 0.0
    total_duration_known = False
    finished_duration = 0.0
    finished_duration_known = False
    finished_duration_count = 0

    booked_entries = 0
    unknown_cost_entries = 0
    total_grams = 0.0
    total_grams_known = False
    material_cost = 0.0
    material_cost_known = False
    finished_material_cost = 0.0
    finished_with_known_cost = 0

    by_material: dict[str, dict[str, Any]] = {}
    by_color: dict[tuple[str | None, str | None], dict[str, Any]] = {}
    by_manufacturer: dict[str, dict[str, Any]] = {}

    for entry in selected:
        if not isinstance(entry, dict):
            continue
        counts["total"] += 1
        status = entry.get("status")
        if status in ("finished", "failed", "cancelled", "tracked"):
            counts[status] += 1

        duration = _num(entry.get("duration_min"))
        if duration is not None:
            total_duration += duration
            total_duration_known = True
            if status == "finished":
                finished_duration += duration
                finished_duration_known = True
                finished_duration_count += 1

        entry_has_known_cost = False
        for item in _usage_of(entry):
            if not isinstance(item, dict):
                unknown_cost_entries += 1
                continue
            booked_entries += 1

            grams = _num(item.get("grams"))
            if grams is not None:
                total_grams += grams
                total_grams_known = True

            cost = _num(item.get("cost_eur"))
            if cost is None:
                unknown_cost_entries += 1
            else:
                material_cost += cost
                material_cost_known = True
                entry_has_known_cost = True
                if status == "finished":
                    finished_material_cost += cost

            material_key = _group_key(item.get("material"))
            mat = by_material.setdefault(
                material_key,
                {"grams": 0.0, "cost": 0.0, "known": 0, "unknown": 0},
            )
            if grams is not None:
                mat["grams"] += grams
            if cost is None:
                mat["unknown"] += 1
            else:
                mat["cost"] += cost
                mat["known"] += 1

            manufacturer_key = _group_key(item.get("manufacturer"))
            man = by_manufacturer.setdefault(
                manufacturer_key,
                {"grams": 0.0, "cost": 0.0, "known": 0, "unknown": 0},
            )
            if grams is not None:
                man["grams"] += grams
            if cost is None:
                man["unknown"] += 1
            else:
                man["cost"] += cost
                man["known"] += 1

            color_key = (
                _text_or_none(item.get("color_name")),
                _text_or_none(item.get("color_hex")),
            )
            color = by_color.setdefault(color_key, {"grams": 0.0})
            if grams is not None:
                color["grams"] += grams

        if status == "finished" and entry_has_known_cost:
            finished_with_known_cost += 1

    completed = counts["finished"] + counts["failed"] + counts["cancelled"]
    success_rate = (
        round(counts["finished"] / completed * 100.0, 1) if completed > 0 else None
    )

    material_rows = [
        {
            "material": key,
            "grams": round(value["grams"], 2),
            "cost_eur": round(value["cost"], 2) if value["known"] > 0 else None,
            "unknown_cost_count": value["unknown"],
        }
        for key, value in by_material.items()
    ]
    material_rows.sort(key=lambda row: (-row["grams"], row["material"]))

    color_rows = [
        {
            "color_name": key[0],
            "color_hex": key[1],
            "grams": round(value["grams"], 2),
        }
        for key, value in by_color.items()
    ]
    color_rows.sort(
        key=lambda row: (
            -row["grams"],
            row["color_name"] or "",
            row["color_hex"] or "",
        )
    )

    manufacturer_rows = [
        {
            "manufacturer": key,
            "grams": round(value["grams"], 2),
            "cost_eur": round(value["cost"], 2) if value["known"] > 0 else None,
            "unknown_cost_count": value["unknown"],
        }
        for key, value in by_manufacturer.items()
    ]
    manufacturer_rows.sort(key=lambda row: (-row["grams"], row["manufacturer"]))

    material_cost_value = round(material_cost, 2) if material_cost_known else None
    avg_cost = (
        round(finished_material_cost / finished_with_known_cost, 2)
        if finished_with_known_cost > 0
        else None
    )

    return {
        "range_days": days,
        "generated_at": current.isoformat(timespec="seconds"),
        "print_counts": counts,
        "success_rate_pct": success_rate,
        "total_duration_min": (
            round(total_duration, 1) if total_duration_known else None
        ),
        "finished_duration_min": (
            round(finished_duration, 1) if finished_duration_known else None
        ),
        "avg_duration_min": (
            round(finished_duration / finished_duration_count, 1)
            if finished_duration_count > 0
            else None
        ),
        "filament": {
            "total_g": (
                round(total_grams, 2) if booked_entries > 0 and total_grams_known else None
            ),
            "booked_entries": booked_entries,
            "unknown_cost_entries": unknown_cost_entries,
            "by_material": material_rows,
            "by_color": color_rows,
            "by_manufacturer": manufacturer_rows,
        },
        "costs": {
            "material_cost_eur": material_cost_value,
            "electricity_cost_eur": None,
            "total_cost_eur": material_cost_value,
            "avg_material_cost_per_print_eur": avg_cost,
            "electricity_note": ELECTRICITY_NOTE,
        },
        "notes": list(NOTES),
    }
