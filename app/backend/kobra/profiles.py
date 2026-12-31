"""Materialprofile (Welle 5): Richtwerte für Düse, Bett und Trocknung."""

from __future__ import annotations

import logging
import math
from datetime import datetime, timezone
from typing import Any

from .filament_calc import normalize_material

logger = logging.getLogger(__name__)

DISCLAIMER = (
    "Allgemeine Richtwerte zur Orientierung – keine Herstellergarantie. "
    "Herstellerangaben der Spule prüfen; ACE Pro Gen 1 trocknet höchstens mit 55 °C."
)

BUILTIN_PROFILES: list[dict[str, Any]] = [
    {
        "material": "PLA",
        "nozzle_temp_c": 210,
        "bed_temp_c": 60,
        "drying_temp_c": 45,
        "drying_hours": 6,
        "max_nozzle_temp_c": 230,
        "max_bed_temp_c": 70,
        "notes": "Standardmaterial für viele Modelle. Gute Betthaftung; Bauteilkühlung früh einschalten.",
    },
    {
        "material": "PLA+",
        "nozzle_temp_c": 215,
        "bed_temp_c": 60,
        "drying_temp_c": 45,
        "drying_hours": 6,
        "max_nozzle_temp_c": 235,
        "max_bed_temp_c": 70,
        "notes": "Zähflüssiger als PLA, oft etwas temperaturfester. Herstellerangaben prüfen.",
    },
    {
        "material": "PETG",
        "nozzle_temp_c": 240,
        "bed_temp_c": 80,
        "drying_temp_c": 65,
        "drying_hours": 6,
        "max_nozzle_temp_c": 260,
        "max_bed_temp_c": 90,
        "notes": "Neigt zu Fäden. Bauteilkühlung gering halten, Betthaftung beachten.",
    },
    {
        "material": "ABS",
        "nozzle_temp_c": 250,
        "bed_temp_c": 100,
        "drying_temp_c": 70,
        "drying_hours": 4,
        "max_nozzle_temp_c": 270,
        "max_bed_temp_c": 110,
        "notes": "Verzieht bei Zugluft. Ruhigen, warmen Bauraum nutzen; Dämpfe absaugen.",
    },
    {
        "material": "ASA",
        "nozzle_temp_c": 255,
        "bed_temp_c": 100,
        "drying_temp_c": 70,
        "drying_hours": 4,
        "max_nozzle_temp_c": 270,
        "max_bed_temp_c": 110,
        "notes": "Witterungsbeständig. Zugluft und schnelles Abkühlen vermeiden.",
    },
    {
        "material": "TPU",
        "nozzle_temp_c": 230,
        "bed_temp_c": 50,
        "drying_temp_c": 50,
        "drying_hours": 8,
        "max_nozzle_temp_c": 250,
        "max_bed_temp_c": 60,
        "notes": "Flexibel. Langsam drucken, Retract klein halten, Bauteilkühlung gering.",
    },
    {
        "material": "PA",
        "nozzle_temp_c": 260,
        "bed_temp_c": 80,
        "drying_temp_c": 70,
        "drying_hours": 12,
        "max_nozzle_temp_c": 280,
        "max_bed_temp_c": 100,
        "notes": "Stark hygroskopisch. Trocken verarbeiten; Betthaftung oft mit Kleber verbessern.",
    },
    {
        "material": "PC",
        "nozzle_temp_c": 280,
        "bed_temp_c": 100,
        "drying_temp_c": 70,
        "drying_hours": 6,
        "max_nozzle_temp_c": 300,
        "max_bed_temp_c": 110,
        "notes": "Hohe Temperaturen und Verzug. Herstellerangaben prüfen; warmer Bauraum empfohlen.",
    },
    {
        "material": "PAHT-CF",
        "nozzle_temp_c": 270,
        "bed_temp_c": 90,
        "drying_temp_c": 70,
        "drying_hours": 12,
        "max_nozzle_temp_c": 290,
        "max_bed_temp_c": 100,
        "notes": "Abrasiv – gehärtete Düse empfohlen. Trocken verarbeiten.",
    },
    {
        "material": "PETG-CF",
        "nozzle_temp_c": 250,
        "bed_temp_c": 80,
        "drying_temp_c": 65,
        "drying_hours": 6,
        "max_nozzle_temp_c": 265,
        "max_bed_temp_c": 90,
        "notes": "Abrasiv – gehärtete Düse empfohlen. Neigt zu Fäden.",
    },
    {
        "material": "PLA-CF",
        "nozzle_temp_c": 220,
        "bed_temp_c": 60,
        "drying_temp_c": 45,
        "drying_hours": 6,
        "max_nozzle_temp_c": 240,
        "max_bed_temp_c": 70,
        "notes": "Abrasiv – gehärtete Düse empfohlen. Etwas spröder als PLA.",
    },
    {
        "material": "HIPS",
        "nozzle_temp_c": 240,
        "bed_temp_c": 90,
        "drying_temp_c": 65,
        "drying_hours": 4,
        "max_nozzle_temp_c": 260,
        "max_bed_temp_c": 100,
        "notes": "Oft als Stützmaterial genutzt; löst sich in Limonen. Gute Betthaftung beachten.",
    },
]

_BUILTIN_BY_NAME = {p["material"].casefold(): p for p in BUILTIN_PROFILES}


class ProfileError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "material": row["material"],
        "nozzle_temp_c": row.get("nozzle_temp_c"),
        "bed_temp_c": row.get("bed_temp_c"),
        "drying_temp_c": row.get("drying_temp_c"),
        "drying_hours": (
            float(row["drying_hours"]) if row.get("drying_hours") is not None else None
        ),
        "max_nozzle_temp_c": row.get("max_nozzle_temp_c"),
        "max_bed_temp_c": row.get("max_bed_temp_c"),
        "notes": row.get("notes"),
        "is_builtin": bool(row.get("is_builtin")),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def _parse_material(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProfileError("Material fehlt.")
    if len(value.strip()) > 60:
        raise ProfileError("Materialname ist zu lang (maximal 60 Zeichen).")
    normalized = normalize_material(value)
    if not normalized:
        raise ProfileError("Material fehlt.")
    return normalized


def _parse_temp(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProfileError("Temperatur muss eine Zahl zwischen 0 und 500 sein.")
    if value < 0 or value > 500:
        raise ProfileError("Temperatur muss eine Zahl zwischen 0 und 500 sein.")
    return int(value)


def _parse_drying_hours(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProfileError("Trocknungsdauer muss größer als 0 sein.")
    number = float(value)
    if not math.isfinite(number) or number <= 0 or number > 200:
        raise ProfileError("Trocknungsdauer muss größer als 0 sein.")
    return number


def _parse_notes(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ProfileError("Ungültiger Wert.")
    text = value.strip()
    if not text:
        return None
    if len(text) > 2000:
        raise ProfileError("Notiz ist zu lang (maximal 2000 Zeichen).")
    return text


class ProfileService:
    def __init__(self, db: Any) -> None:
        self.db = db

    async def ensure_seeded(self) -> None:
        now = _now_iso()
        for profile in BUILTIN_PROFILES:
            await self.db.execute(
                """
                INSERT OR IGNORE INTO material_profiles(
                    material, nozzle_temp_c, bed_temp_c, drying_temp_c, drying_hours,
                    max_nozzle_temp_c, max_bed_temp_c, notes, is_builtin, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    profile["material"],
                    profile["nozzle_temp_c"],
                    profile["bed_temp_c"],
                    profile["drying_temp_c"],
                    profile["drying_hours"],
                    profile["max_nozzle_temp_c"],
                    profile["max_bed_temp_c"],
                    profile["notes"],
                    now,
                    now,
                ),
            )

    async def _name_conflict(self, material: str, exclude_id: int | None = None) -> bool:
        rows = await self.db.fetchall("SELECT id, material FROM material_profiles")
        needle = material.casefold()
        for row in rows:
            if exclude_id is not None and int(row["id"]) == exclude_id:
                continue
            if str(row["material"]).strip().casefold() == needle:
                return True
        return False

    async def list_profiles(self) -> dict[str, Any]:
        await self.ensure_seeded()
        rows = await self.db.fetchall(
            "SELECT * FROM material_profiles ORDER BY material COLLATE NOCASE ASC"
        )
        return {
            "profiles": [_view(row) for row in rows],
            "disclaimer": DISCLAIMER,
        }

    async def get_profile(self, profile_id: int) -> dict[str, Any]:
        await self.ensure_seeded()
        row = await self.db.fetchone(
            "SELECT * FROM material_profiles WHERE id = ?", (profile_id,)
        )
        if row is None:
            raise ProfileError("Materialprofil nicht gefunden.", 404)
        return _view(row)

    async def create_profile(self, payload: dict[str, Any]) -> dict[str, Any]:
        await self.ensure_seeded()
        if not isinstance(payload, dict):
            raise ProfileError("Ungültiger Wert.")
        material = _parse_material(payload.get("material"))
        nozzle = _parse_temp(payload.get("nozzle_temp_c"))
        bed = _parse_temp(payload.get("bed_temp_c"))
        drying_temp = _parse_temp(payload.get("drying_temp_c"))
        drying_hours = _parse_drying_hours(payload.get("drying_hours"))
        max_nozzle = _parse_temp(payload.get("max_nozzle_temp_c"))
        max_bed = _parse_temp(payload.get("max_bed_temp_c"))
        notes = _parse_notes(payload.get("notes"))
        if await self._name_conflict(material):
            raise ProfileError("Materialprofil existiert bereits.", 409)
        now = _now_iso()
        profile_id = await self.db.execute(
            """
            INSERT INTO material_profiles(
                material, nozzle_temp_c, bed_temp_c, drying_temp_c, drying_hours,
                max_nozzle_temp_c, max_bed_temp_c, notes, is_builtin, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                material,
                nozzle,
                bed,
                drying_temp,
                drying_hours,
                max_nozzle,
                max_bed,
                notes,
                now,
                now,
            ),
        )
        row = await self.db.fetchone(
            "SELECT * FROM material_profiles WHERE id = ?", (profile_id,)
        )
        return _view(row)

    async def update_profile(
        self, profile_id: int, payload: dict[str, Any]
    ) -> dict[str, Any]:
        await self.ensure_seeded()
        if not isinstance(payload, dict):
            raise ProfileError("Ungültiger Wert.")
        row = await self.db.fetchone(
            "SELECT * FROM material_profiles WHERE id = ?", (profile_id,)
        )
        if row is None:
            raise ProfileError("Materialprofil nicht gefunden.", 404)

        material = row["material"]
        if "material" in payload:
            new_material = _parse_material(payload.get("material"))
            if bool(row.get("is_builtin")) and new_material.casefold() != str(
                row["material"]
            ).casefold():
                raise ProfileError(
                    "Material von Standardprofilen kann nicht geändert werden."
                )
            material = new_material
            if await self._name_conflict(material, exclude_id=profile_id):
                raise ProfileError("Materialprofil existiert bereits.", 409)

        def pick(field: str, parser: Any) -> Any:
            if field in payload:
                return parser(payload.get(field))
            return row.get(field)

        nozzle = pick("nozzle_temp_c", _parse_temp)
        bed = pick("bed_temp_c", _parse_temp)
        drying_temp = pick("drying_temp_c", _parse_temp)
        drying_hours = pick("drying_hours", _parse_drying_hours)
        max_nozzle = pick("max_nozzle_temp_c", _parse_temp)
        max_bed = pick("max_bed_temp_c", _parse_temp)
        if "notes" in payload:
            notes = _parse_notes(payload.get("notes"))
        else:
            notes = row.get("notes")

        await self.db.execute(
            """
            UPDATE material_profiles
               SET material = ?, nozzle_temp_c = ?, bed_temp_c = ?, drying_temp_c = ?,
                   drying_hours = ?, max_nozzle_temp_c = ?, max_bed_temp_c = ?, notes = ?,
                   updated_at = ?
             WHERE id = ?
            """,
            (
                material,
                nozzle,
                bed,
                drying_temp,
                drying_hours,
                max_nozzle,
                max_bed,
                notes,
                _now_iso(),
                profile_id,
            ),
        )
        updated = await self.db.fetchone(
            "SELECT * FROM material_profiles WHERE id = ?", (profile_id,)
        )
        return _view(updated)

    async def delete_profile(self, profile_id: int) -> dict[str, Any]:
        await self.ensure_seeded()
        row = await self.db.fetchone(
            "SELECT * FROM material_profiles WHERE id = ?", (profile_id,)
        )
        if row is None:
            raise ProfileError("Materialprofil nicht gefunden.", 404)
        if bool(row.get("is_builtin")):
            raise ProfileError("Standardprofil kann nicht gelöscht werden.", 409)
        await self.db.execute("DELETE FROM material_profiles WHERE id = ?", (profile_id,))
        return {"ok": True, "message": "Materialprofil gelöscht."}

    async def reset_profile(self, profile_id: int) -> dict[str, Any]:
        await self.ensure_seeded()
        row = await self.db.fetchone(
            "SELECT * FROM material_profiles WHERE id = ?", (profile_id,)
        )
        if row is None:
            raise ProfileError("Materialprofil nicht gefunden.", 404)
        if not bool(row.get("is_builtin")):
            raise ProfileError("Nur Standardprofile können zurückgesetzt werden.", 409)
        builtin = _BUILTIN_BY_NAME.get(str(row["material"]).strip().casefold())
        if builtin is None:
            raise ProfileError("Nur Standardprofile können zurückgesetzt werden.", 409)
        await self.db.execute(
            """
            UPDATE material_profiles
               SET nozzle_temp_c = ?, bed_temp_c = ?, drying_temp_c = ?, drying_hours = ?,
                   max_nozzle_temp_c = ?, max_bed_temp_c = ?, notes = ?, updated_at = ?
             WHERE id = ?
            """,
            (
                builtin["nozzle_temp_c"],
                builtin["bed_temp_c"],
                builtin["drying_temp_c"],
                builtin["drying_hours"],
                builtin["max_nozzle_temp_c"],
                builtin["max_bed_temp_c"],
                builtin["notes"],
                _now_iso(),
                profile_id,
            ),
        )
        updated = await self.db.fetchone(
            "SELECT * FROM material_profiles WHERE id = ?", (profile_id,)
        )
        return _view(updated)
