"""Datenexporte als JSON und CSV (Welle 5).

Exporte enthalten keine Tokens, Passwörter oder Secret-Dateien. Die
CSV-Dateien sind UTF-8 mit BOM, Semikolon-getrennt und schützen Zellen
vor Tabellen-Formeln (=, +, -, @ am Zellbeginn).
"""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from typing import Any

from . import VERSION

EXPORT_VERSION = 1

_SECRET_KEY_PARTS = ("token", "password", "passwort", "secret")
_FORMULA_PREFIXES = ("=", "+", "-", "@")

_SPOOLS_HEADER = [
    "Code",
    "Hersteller",
    "Material",
    "Farbe",
    "Farbcode",
    "Netto_g",
    "Rest_g",
    "Restquelle",
    "Preis_pro_kg_EUR",
    "Kaufpreis_EUR",
    "Lagerort",
    "Fach",
    "Status",
    "Angelegt",
]

_HISTORY_HEADER = [
    "ID",
    "Dateiname",
    "Status",
    "Quelle",
    "Start",
    "Ende",
    "Dauer_Min",
    "Material",
    "Farbe",
    "Gramm",
    "Kosten_EUR",
    "Spulen",
    "Notiz",
    "Fehlercode",
    "Fehlermeldung",
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json_loads(raw: Any, fallback: Any = None) -> Any:
    if raw is None or raw == "":
        return fallback
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(str(raw))
    except (ValueError, TypeError):
        return fallback


# ----------------------------------------------------------------- JSON-Export
async def build_json_export(db: Any, version: str = VERSION) -> dict[str, Any]:
    """Baut den vollständigen JSON-Export aus allen Anwendungstabellen."""
    data: dict[str, Any] = {}

    data["spools"] = await db.fetchall("SELECT * FROM spools ORDER BY id")
    data["spool_usage"] = await db.fetchall("SELECT * FROM spool_usage ORDER BY id")
    data["spool_dryings"] = await db.fetchall("SELECT * FROM spool_dryings ORDER BY id")
    data["ace_assignments"] = await db.fetchall("SELECT * FROM ace_assignments ORDER BY slot_index")
    data["nozzle_state"] = await db.fetchall("SELECT * FROM nozzle_state ORDER BY id")
    data["nozzle_resets"] = await db.fetchall("SELECT * FROM nozzle_resets ORDER BY id")
    data["job_tracking"] = await db.fetchall("SELECT * FROM job_tracking ORDER BY id")

    files: list[dict[str, Any]] = []
    for row in await db.fetchall("SELECT * FROM files ORDER BY id"):
        item = dict(row)
        item["favorite"] = bool(item.get("favorite"))
        item["analysis_json"] = _json_loads(item.get("analysis_json"), None)
        files.append(item)
    data["files"] = files

    cloud_files: list[dict[str, Any]] = []
    for row in await db.fetchall("SELECT * FROM cloud_files_cache ORDER BY cloud_file_id"):
        item = dict(row)
        item["data"] = _json_loads(item.pop("data_json", None), {})
        cloud_files.append(item)
    data["cloud_files_cache"] = cloud_files

    queue_items: list[dict[str, Any]] = []
    for row in await db.fetchall("SELECT * FROM queue_items ORDER BY position, id"):
        item = dict(row)
        item["slot_map"] = _json_loads(item.pop("slot_map_json", None), None)
        item["required"] = _json_loads(item.pop("required_json", None), [])
        item["check"] = _json_loads(item.pop("check_json", None), None)
        queue_items.append(item)
    data["queue_items"] = queue_items

    history: list[dict[str, Any]] = []
    for row in await db.fetchall(
        "SELECT * FROM print_history ORDER BY COALESCE(ended_at, started_at) DESC, id DESC"
    ):
        item = dict(row)
        item["usage"] = _json_loads(item.pop("usage_json", None), [])
        item["attributed"] = _json_loads(item.pop("attributed_json", None), [])
        history.append(item)
    data["print_history"] = history

    data["maintenance_tasks"] = await db.fetchall("SELECT * FROM maintenance_tasks ORDER BY id")
    data["maintenance_logs"] = await db.fetchall("SELECT * FROM maintenance_logs ORDER BY id")
    data["material_profiles"] = await db.fetchall("SELECT * FROM material_profiles ORDER BY id")

    notifications: list[dict[str, Any]] = []
    for row in await db.fetchall("SELECT * FROM notifications ORDER BY id"):
        item = dict(row)
        item["data"] = _json_loads(item.pop("data_json", None), {})
        item["delivery"] = _json_loads(item.pop("delivery_json", None), None)
        item.pop("dedupe_key", None)
        notifications.append(item)
    data["notifications"] = notifications

    settings_rows: list[dict[str, Any]] = []
    for row in await db.fetchall("SELECT key, value, updated_at FROM settings ORDER BY key"):
        key = str(row.get("key") or "")
        if any(part in key.lower() for part in _SECRET_KEY_PARTS):
            # Defensive Sperre: Geheimnisse gehören nicht in den Export.
            continue
        settings_rows.append(dict(row))
    data["settings"] = settings_rows

    return {
        "export_version": EXPORT_VERSION,
        "exported_at": _now_iso(),
        "app_version": version,
        "data": data,
    }


# ------------------------------------------------------------------ CSV-Helfer
def _clean_text(value: Any) -> str:
    """Macht aus einem Wert eine einzeilige, formelsichere CSV-Zelle."""
    if value is None:
        return ""
    text = str(value)
    text = text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    if text[:1] in _FORMULA_PREFIXES:
        text = "'" + text
    return text


def _fmt_decimal(value: Any, decimals: int = 2) -> str:
    if value is None:
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    return f"{number:.{decimals}f}".replace(".", ",")


def _csv_text(header: list[str], rows: list[list[Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(header)
    for row in rows:
        writer.writerow([_clean_text(cell) for cell in row])
    return "\ufeff" + buffer.getvalue()


# ------------------------------------------------------------------ CSV-Exporte
async def build_spools_csv(db: Any) -> str:
    """Spulenlager als CSV (UTF-8-BOM, Semikolon, deutsches Dezimalkomma)."""
    rows = await db.fetchall("SELECT * FROM spools ORDER BY id")
    output: list[list[Any]] = []
    for row in rows:
        output.append(
            [
                row.get("code"),
                row.get("manufacturer"),
                row.get("material"),
                row.get("color_name"),
                row.get("color_hex"),
                _fmt_decimal(row.get("net_weight_g")),
                _fmt_decimal(row.get("remaining_g")),
                row.get("remaining_source"),
                _fmt_decimal(row.get("price_per_kg_eur")),
                _fmt_decimal(row.get("purchase_price_eur")),
                row.get("storage_location"),
                row.get("shelf"),
                row.get("status"),
                row.get("created_at"),
            ]
        )
    return _csv_text(_SPOOLS_HEADER, output)


def _unique_join(values: list[str], separator: str = " | ") -> str:
    seen: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.append(value)
    return separator.join(seen)


async def build_history_csv(db: Any) -> str:
    """Druckhistorie als CSV (UTF-8-BOM, Semikolon, deutsches Dezimalkomma)."""
    rows = await db.fetchall(
        "SELECT * FROM print_history ORDER BY COALESCE(ended_at, started_at) DESC, id DESC"
    )
    output: list[list[Any]] = []
    for row in rows:
        usage = _json_loads(row.get("usage_json"), [])
        if not isinstance(usage, list):
            usage = []
        materials: list[str] = []
        colors: list[str] = []
        spools: list[str] = []
        grams_values: list[float] = []
        known_costs: list[float] = []
        for entry in usage:
            if not isinstance(entry, dict):
                continue
            material = entry.get("material")
            if isinstance(material, str) and material.strip():
                materials.append(material.strip())
            color_name = entry.get("color_name")
            color_hex = entry.get("color_hex")
            if isinstance(color_name, str) and color_name.strip():
                colors.append(color_name.strip())
            elif isinstance(color_hex, str) and color_hex.strip():
                colors.append(color_hex.strip())
            code = entry.get("spool_code")
            if isinstance(code, str) and code.strip():
                spools.append(code.strip())
            grams = entry.get("grams")
            if isinstance(grams, (int, float)) and not isinstance(grams, bool):
                grams_values.append(float(grams))
            cost = entry.get("cost_eur")
            if isinstance(cost, (int, float)) and not isinstance(cost, bool):
                known_costs.append(float(cost))

        duration_s = row.get("duration_s")
        if isinstance(duration_s, (int, float)) and not isinstance(duration_s, bool):
            duration_min: Any = _fmt_decimal(float(duration_s) / 60.0, 1)
        else:
            duration_min = ""
        grams_total = _fmt_decimal(sum(grams_values)) if grams_values else ""
        cost_total = _fmt_decimal(sum(known_costs)) if known_costs else ""
        output.append(
            [
                row.get("id"),
                row.get("filename"),
                row.get("status"),
                row.get("source"),
                row.get("started_at"),
                row.get("ended_at"),
                duration_min,
                _unique_join(materials),
                _unique_join(colors),
                grams_total,
                cost_total,
                _unique_join(spools),
                row.get("note"),
                row.get("error_code"),
                row.get("error_message"),
            ]
        )
    return _csv_text(_HISTORY_HEADER, output)
