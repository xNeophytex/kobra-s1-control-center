"""Rechenformeln für Filament (Welle 4).

Die Dichte-, Verbrauchs-, Trocknungs- und Düsen-Regeln sind aus dem Projekt
hass-anycubic (custom_components/anycubic_cloud/filament.py, GPL-3.0)
übernommen und an diese App angepasst. Siehe NOTICE.md.

Reine Funktionen ohne Datenbank und ohne Netzwerk. Unbekannte Werte sind None,
niemals 0 als Ersatz.
"""

from __future__ import annotations

import math
import re
from typing import Any

# Gramm pro Kubikzentimeter (übliche Herstellerangaben).
FILAMENT_DENSITY_G_CM3: dict[str, float] = {
    "PLA": 1.24,
    "PLA+": 1.24,
    "PLA-SE": 1.24,
    "PETG": 1.27,
    "ABS": 1.04,
    "ASA": 1.07,
    "PC": 1.20,
    "PA": 1.14,
    "PAHT-CF": 1.30,
    "PACF": 1.30,
    "HIPS": 1.04,
    "TPU": 1.21,
}
# Unbekanntes Material: PLA und PETG liegen dicht beieinander.
DEFAULT_DENSITY_G_CM3 = 1.24
FILAMENT_DIAMETER_MM = 1.75

# Abrasive Füllstoffe, die eine Messingdüse schnell verschleißen.
ABRASIVE_MARKERS = ("CF", "GF", "CARBON", "GLASS", "GLOW", "GLITTER", "WOOD", "METAL")

KNOWN_FAMILIES = ("PLA", "PETG", "ABS", "ASA", "PC", "PA", "HIPS", "TPU")
_FAMILY_ALIASES: dict[str, str] = {
    "PLA+": "PLA",
    "PLA-SE": "PLA",
    "PAHT-CF": "PA",
    "PACF": "PA",
}

# Herstellerempfehlung zum Trocknen: (Temperatur °C, Stunden).
DRYING_PROFILES: dict[str, tuple[int, int]] = {
    "PLA": (45, 6),
    "PLA+": (45, 6),
    "PLA-SE": (45, 6),
    "PETG": (65, 6),
    "ABS": (70, 4),
    "ASA": (70, 4),
    "PC": (70, 6),
    "PA": (70, 12),
    "PAHT-CF": (70, 12),
    "PACF": (70, 12),
    "HIPS": (65, 4),
    "TPU": (50, 8),
}
DEFAULT_DRYING_PROFILE = (45, 6)

# Höchste Trocknungstemperatur je ACE-Modell (ACE Pro lehnt > 55 °C ab).
ACE_MAX_DRYING_TEMPERATURE: dict[int, int] = {40001: 55}

NOZZLE_ABRASIVE_SOFT_LIMIT_G = 1000.0
NOZZLE_TYPES = ("brass", "hardened_steel", "ruby", "unknown")

_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def normalize_material(value: Any) -> str | None:
    """Materialname für Vergleiche: getrimmt, Großschreibung, leer → None."""
    text = _clean_text(value)
    return text.upper() if text else None


def parse_color_hex(value: Any) -> str | None:
    """Nur exakte #rrggbb-Werte; alles andere → None."""
    text = _clean_text(value)
    if not text or not _COLOR_RE.match(text):
        return None
    return text.lower()


def density_for_material(material: str | None) -> float:
    """Dichte in g/cm³ für einen Materialnamen, sonst Standardwert."""
    name = normalize_material(material)
    if not name:
        return DEFAULT_DENSITY_G_CM3
    return FILAMENT_DENSITY_G_CM3.get(name, DEFAULT_DENSITY_G_CM3)


def mm_to_grams(
    length_mm: float | None,
    material: str | None = None,
    diameter_mm: float = FILAMENT_DIAMETER_MM,
) -> float:
    """Filamentlänge (mm) in Gramm umrechnen. Ungültige Werte → 0.0."""
    if length_mm is None or length_mm <= 0:
        return 0.0
    diameter = diameter_mm if diameter_mm and diameter_mm > 0 else FILAMENT_DIAMETER_MM
    radius_cm = (diameter / 10) / 2
    volume_cm3 = math.pi * radius_cm**2 * (length_mm / 10)
    return volume_cm3 * density_for_material(material)


def grams_to_mm(
    grams: float | None,
    material: str | None = None,
    diameter_mm: float = FILAMENT_DIAMETER_MM,
) -> float:
    """Gramm in Filamentlänge (mm) umrechnen. Ungültige Werte → 0.0."""
    if grams is None or grams <= 0:
        return 0.0
    diameter = diameter_mm if diameter_mm and diameter_mm > 0 else FILAMENT_DIAMETER_MM
    radius_cm = (diameter / 10) / 2
    area_cm2 = math.pi * radius_cm**2
    length_cm = grams / density_for_material(material) / area_cm2
    return length_cm * 10


def cost_of(grams: float | None, price_per_kg: float | None) -> float | None:
    """Kosten in Euro oder None, wenn Menge oder Preis unbekannt sind."""
    if grams is None or grams <= 0:
        return None
    if price_per_kg is None or price_per_kg <= 0:
        return None
    return round(grams / 1000 * price_per_kg, 2)


def is_abrasive(material: str | None) -> bool:
    """Ob das Material die Düse besonders stark verschleißt."""
    name = normalize_material(material)
    if not name:
        return False
    return any(marker in name for marker in ABRASIVE_MARKERS)


def material_family(material: str | None) -> str | None:
    """Kompatible Materialfamilie, z. B. PLA+ → PLA, PAHT-CF → PA."""
    name = normalize_material(material)
    if not name:
        return None
    if name in _FAMILY_ALIASES:
        return _FAMILY_ALIASES[name]
    if name in KNOWN_FAMILIES:
        return name
    token = re.split(r"[- +]", name, maxsplit=1)[0].strip()
    if not token:
        return None
    if token in _FAMILY_ALIASES:
        return _FAMILY_ALIASES[token]
    return token


def same_material_family(a: str | None, b: str | None) -> bool:
    """True nur, wenn beide Materialien bekannt und in derselben Familie sind."""
    family_a = material_family(a)
    family_b = material_family(b)
    return bool(family_a and family_b and family_a == family_b)


def clamp_drying_temperature(temperature: int, model_id: int | None) -> int:
    """Trocknungstemperatur auf das Limit des ACE-Modells begrenzen."""
    if model_id is None:
        return temperature
    limit = ACE_MAX_DRYING_TEMPERATURE.get(model_id)
    if limit is None:
        return temperature
    return min(temperature, limit)


def drying_profile_with_clamp(
    material: str | None, model_id: int | None = None
) -> tuple[int, int, bool]:
    """(Temperatur °C, Dauer Minuten, begrenzt?) für ein Material."""
    name = normalize_material(material)
    temperature, hours = DEFAULT_DRYING_PROFILE
    if name:
        temperature, hours = DRYING_PROFILES.get(name, DEFAULT_DRYING_PROFILE)
    clamped_temp = clamp_drying_temperature(temperature, model_id)
    return clamped_temp, hours * 60, clamped_temp != temperature


def drying_profile(
    material: str | None, model_id: int | None = None
) -> tuple[int, int]:
    """(Temperatur °C, Dauer Minuten) für ein Material, inkl. ACE-Begrenzung."""
    temperature, minutes, _ = drying_profile_with_clamp(material, model_id)
    return temperature, minutes


def price_per_kg_effective(
    price_per_kg_eur: float | None,
    purchase_price_eur: float | None,
    net_weight_g: float | None,
) -> float | None:
    """Preis pro kg: direkt angegeben, sonst aus Kaufpreis und Nettogewicht."""
    if price_per_kg_eur is not None:
        return float(price_per_kg_eur)
    if purchase_price_eur is None or net_weight_g is None or net_weight_g <= 0:
        return None
    return round(purchase_price_eur / net_weight_g * 1000, 2)
