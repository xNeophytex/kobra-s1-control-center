"""Tests für reine Filament-Formeln (Welle 4)."""

from __future__ import annotations

import pytest

from kobra import filament_calc as fc


def test_density_known_and_default():
    assert fc.density_for_material("PLA") == 1.24
    assert fc.density_for_material("petg") == 1.27
    assert fc.density_for_material("PAHT-CF") == 1.30
    assert fc.density_for_material("Unbekannt") == fc.DEFAULT_DENSITY_G_CM3
    assert fc.density_for_material(None) == fc.DEFAULT_DENSITY_G_CM3


def test_mm_grams_roundtrip():
    grams = fc.mm_to_grams(1000.0, "PLA")
    assert grams == pytest.approx(2.98, abs=0.02)
    back = fc.grams_to_mm(grams, "PLA")
    assert back == pytest.approx(1000.0, rel=0.001)
    # None und 0 ergeben 0.0, nie Fehler
    assert fc.mm_to_grams(None, "PLA") == 0.0
    assert fc.mm_to_grams(0, "PLA") == 0.0
    assert fc.grams_to_mm(None, "PLA") == 0.0
    assert fc.grams_to_mm(-5, "PLA") == 0.0


def test_mm_grams_with_diameter():
    thin = fc.mm_to_grams(1000.0, "PLA", 1.75)
    thick = fc.mm_to_grams(1000.0, "PLA", 2.85)
    assert thick > thin * 2.5


def test_cost_of_only_with_known_price():
    assert fc.cost_of(1000.0, 20.0) == 20.0
    assert fc.cost_of(500.0, 24.0) == 12.0
    assert fc.cost_of(100.0, None) is None
    assert fc.cost_of(100.0, 0) is None
    assert fc.cost_of(None, 20.0) is None
    assert fc.cost_of(0, 20.0) is None


def test_is_abrasive_markers():
    assert fc.is_abrasive("PLA-CF") is True
    assert fc.is_abrasive("PAHT-CF") is True
    assert fc.is_abrasive("PA6-GF") is True
    assert fc.is_abrasive("Glow PLA") is True
    assert fc.is_abrasive("PLA") is False
    assert fc.is_abrasive("PETG") is False
    assert fc.is_abrasive(None) is False


def test_material_family():
    assert fc.material_family("PLA") == "PLA"
    assert fc.material_family("pla+") == "PLA"
    assert fc.material_family("PLA-SE") == "PLA"
    assert fc.material_family("PAHT-CF") == "PA"
    assert fc.material_family("PACF") == "PA"
    assert fc.material_family("PETG-CF") == "PETG"
    assert fc.material_family("TPU 95A") == "TPU"
    assert fc.material_family("") is None
    assert fc.material_family(None) is None
    assert fc.same_material_family("PLA+", "PLA") is True
    assert fc.same_material_family("PLA", "PETG") is False
    assert fc.same_material_family(None, "PLA") is False
    assert fc.same_material_family("", "") is False


def test_drying_profiles_and_clamp():
    assert fc.drying_profile("PLA") == (45, 360)
    assert fc.drying_profile("PETG") == (65, 360)
    assert fc.drying_profile("ABS") == (70, 240)
    assert fc.drying_profile("TPU") == (50, 480)
    assert fc.drying_profile("PAHT-CF") == (70, 720)
    assert fc.drying_profile(None) == (45, 360)
    # ACE Pro Gen 1 (40001) begrenzt auf 55 °C
    assert fc.drying_profile("PETG", 40001) == (55, 360)
    assert fc.drying_profile("PLA", 40001) == (45, 360)
    assert fc.drying_profile("ABS", 40001) == (55, 240)
    temp, minutes, clamped = fc.drying_profile_with_clamp("PETG", 40001)
    assert (temp, minutes, clamped) == (55, 360, True)
    temp, minutes, clamped = fc.drying_profile_with_clamp("PLA", 40001)
    assert (temp, minutes, clamped) == (45, 360, False)
    # Anderes Modell ohne Limit
    assert fc.drying_profile("PETG", 99999) == (65, 360)


def test_color_and_material_normalization():
    assert fc.parse_color_hex("#FF7A2F") == "#ff7a2f"
    assert fc.parse_color_hex("  #00ff00 ") == "#00ff00"
    assert fc.parse_color_hex("#fff") is None
    assert fc.parse_color_hex("rot") is None
    assert fc.parse_color_hex(None) is None
    assert fc.normalize_material("  pla ") == "PLA"
    assert fc.normalize_material("  ") is None
    assert fc.normalize_material(None) is None


def test_price_per_kg_effective():
    assert fc.price_per_kg_effective(25.0, 20.0, 1000.0) == 25.0
    assert fc.price_per_kg_effective(None, 20.0, 1000.0) == 20.0
    assert fc.price_per_kg_effective(None, 15.0, 750.0) == 20.0
    assert fc.price_per_kg_effective(None, 20.0, None) is None
    assert fc.price_per_kg_effective(None, None, 1000.0) is None
