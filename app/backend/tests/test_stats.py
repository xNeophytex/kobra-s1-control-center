"""Tests für die reine Statistikberechnung (Welle 5, Agent 10)."""

from __future__ import annotations

from datetime import datetime, timezone

from kobra.stats import ELECTRICITY_NOTE, build_stats

NOW = datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc)


def _usage(
    material="PLA",
    grams=10.0,
    cost=0.25,
    color_name="Orange",
    color_hex="#ff7a2f",
    manufacturer="Anycubic",
    **extra,
):
    entry = {
        "slot_index": 1,
        "spool_id": 1,
        "spool_code": "SP-1",
        "material": material,
        "color_name": color_name,
        "color_hex": color_hex,
        "manufacturer": manufacturer,
        "grams": grams,
        "cost_eur": cost,
    }
    entry.update(extra)
    return entry


def _entry(
    status="finished",
    *,
    ended_at="2026-12-29T10:00:00+00:00",
    started_at="2026-12-29T09:00:00+00:00",
    duration_min=60.0,
    usage=None,
    source="live",
):
    return {
        "id": 1,
        "job_ref": "live:abc",
        "filename": "Teil.gcode",
        "status": status,
        "source": source,
        "started_at": started_at,
        "ended_at": ended_at,
        "duration_min": duration_min,
        "usage": [] if usage is None else usage,
    }


def test_empty_stats_uses_null_not_zero():
    result = build_stats([], now=NOW)
    assert result["range_days"] is None
    assert result["generated_at"] == "2026-12-29T12:00:00+00:00"
    assert result["print_counts"] == {
        "total": 0,
        "finished": 0,
        "failed": 0,
        "cancelled": 0,
        "tracked": 0,
    }
    assert result["success_rate_pct"] is None
    assert result["total_duration_min"] is None
    assert result["finished_duration_min"] is None
    assert result["avg_duration_min"] is None
    filament = result["filament"]
    assert filament["total_g"] is None
    assert filament["booked_entries"] == 0
    assert filament["unknown_cost_entries"] == 0
    assert filament["by_material"] == []
    assert filament["by_color"] == []
    assert filament["by_manufacturer"] == []
    costs = result["costs"]
    assert costs["material_cost_eur"] is None
    assert costs["electricity_cost_eur"] is None
    assert costs["total_cost_eur"] is None
    assert costs["avg_material_cost_per_print_eur"] is None
    assert costs["electricity_note"] == ELECTRICITY_NOTE
    assert result["notes"] == [
        "Basis: gebuchte Verbräuche aus der Druckhistorie. Manueller Verbrauch und nicht gebuchte Drucke zählen nicht mit.",
        ELECTRICITY_NOTE,
    ]


def test_counts_and_success_rate():
    entries = [
        _entry("finished"),
        _entry("finished"),
        _entry("failed"),
        _entry("cancelled"),
        _entry("tracked"),
    ]
    result = build_stats(entries, now=NOW)
    assert result["print_counts"] == {
        "total": 5,
        "finished": 2,
        "failed": 1,
        "cancelled": 1,
        "tracked": 1,
    }
    assert result["success_rate_pct"] == 50.0


def test_success_rate_null_when_only_tracked_or_empty_completed():
    result = build_stats([_entry("tracked"), _entry("tracked")], now=NOW)
    assert result["print_counts"]["tracked"] == 2
    assert result["print_counts"]["total"] == 2
    assert result["success_rate_pct"] is None


def test_durations_ignore_unknown_values():
    entries = [
        _entry("finished", duration_min=30.0),
        _entry("finished", duration_min=90.0),
        _entry("failed", duration_min=10.0),
        _entry("cancelled", duration_min=None),
        _entry("tracked", duration_min=None),
    ]
    result = build_stats(entries, now=NOW)
    assert result["total_duration_min"] == 130.0
    assert result["finished_duration_min"] == 120.0
    assert result["avg_duration_min"] == 60.0


def test_durations_null_when_all_unknown():
    entries = [_entry("finished", duration_min=None), _entry("failed", duration_min=None)]
    result = build_stats(entries, now=NOW)
    assert result["total_duration_min"] is None
    assert result["finished_duration_min"] is None
    assert result["avg_duration_min"] is None


def test_filament_grouping_costs_and_unknown_cost():
    entries = [
        _entry(
            "finished",
            usage=[
                _usage("PLA", 10.0, 0.25, "Orange", "#ff7a2f", "Anycubic"),
                _usage("PETG", 5.0, None, "Weiß", "#e9e4d9", "Anycubic"),
            ],
        ),
        _entry(
            "failed",
            usage=[
                _usage("PLA", 20.0, 0.5, "Orange", "#ff7a2f", "Anycubic"),
            ],
        ),
        _entry("finished", usage=None),
    ]
    result = build_stats(entries, now=NOW)
    filament = result["filament"]
    assert filament["booked_entries"] == 3
    assert filament["unknown_cost_entries"] == 1
    assert filament["total_g"] == 35.0
    assert filament["by_material"] == [
        {"material": "PLA", "grams": 30.0, "cost_eur": 0.75, "unknown_cost_count": 0},
        {"material": "PETG", "grams": 5.0, "cost_eur": None, "unknown_cost_count": 1},
    ]
    assert filament["by_color"] == [
        {"color_name": "Orange", "color_hex": "#ff7a2f", "grams": 30.0},
        {"color_name": "Weiß", "color_hex": "#e9e4d9", "grams": 5.0},
    ]
    assert filament["by_manufacturer"] == [
        {
            "manufacturer": "Anycubic",
            "grams": 35.0,
            "cost_eur": 0.75,
            "unknown_cost_count": 1,
        }
    ]
    costs = result["costs"]
    assert costs["material_cost_eur"] == 0.75
    assert costs["total_cost_eur"] == 0.75
    assert costs["electricity_cost_eur"] is None
    # Nur bekannte Kosten fertiger Drucke / Anzahl fertiger Drucke mit bekannten Kosten
    # (der fehlgeschlagene Druck mit 0,50 € zählt nicht in den Durchschnitt).
    assert costs["avg_material_cost_per_print_eur"] == 0.25


def test_unknown_material_manufacturer_and_null_color():
    entries = [
        _entry(
            "finished",
            usage=[
                _usage(None, 4.0, None, None, None, None),
                _usage("", 2.0, 0.1, "", "", "  "),
            ],
        )
    ]
    result = build_stats(entries, now=NOW)
    filament = result["filament"]
    assert filament["by_material"] == [
        {"material": "Unbekannt", "grams": 6.0, "cost_eur": 0.1, "unknown_cost_count": 1}
    ]
    assert filament["by_color"] == [
        {"color_name": None, "color_hex": None, "grams": 6.0}
    ]
    assert filament["by_manufacturer"] == [
        {
            "manufacturer": "Unbekannt",
            "grams": 6.0,
            "cost_eur": 0.1,
            "unknown_cost_count": 1,
        }
    ]
    assert filament["unknown_cost_entries"] == 1
    assert result["costs"]["material_cost_eur"] == 0.1
    # Kein finished-Eintrag mit bekannten Kosten? Doch: 0.1 ist bekannt.
    assert result["costs"]["avg_material_cost_per_print_eur"] == 0.1


def test_usage_without_known_costs_leaves_cost_null():
    entries = [
        _entry("finished", usage=[_usage("PLA", 12.0, None)]),
    ]
    result = build_stats(entries, now=NOW)
    assert result["filament"]["total_g"] == 12.0
    assert result["filament"]["unknown_cost_entries"] == 1
    assert result["costs"]["material_cost_eur"] is None
    assert result["costs"]["total_cost_eur"] is None
    assert result["costs"]["avg_material_cost_per_print_eur"] is None


def test_avg_cost_null_without_finished_entry_with_known_cost():
    entries = [
        _entry("failed", usage=[_usage("PLA", 12.0, 0.3)]),
    ]
    result = build_stats(entries, now=NOW)
    assert result["costs"]["material_cost_eur"] == 0.3
    assert result["costs"]["avg_material_cost_per_print_eur"] is None


def test_entries_without_usage_do_not_count_as_filament():
    entries = [_entry("finished", usage=[]), _entry("failed")]
    result = build_stats(entries, now=NOW)
    assert result["filament"]["total_g"] is None
    assert result["filament"]["booked_entries"] == 0
    assert result["costs"]["material_cost_eur"] is None


def test_range_filter_uses_ended_or_started_and_excludes_invalid_dates():
    entries = [
        _entry(
            "finished",
            started_at="2026-12-27T09:00:00+00:00",
            ended_at="2026-12-27T10:00:00+00:00",
        ),
        _entry(
            "finished",
            started_at="2026-12-10T09:00:00+00:00",
            ended_at="2026-12-10T10:00:00+00:00",
        ),
        # kein ended_at → started_at zählt
        _entry(
            "tracked",
            started_at="2026-12-28T09:00:00+00:00",
            ended_at=None,
        ),
        _entry(
            "finished",
            started_at="2026-12-28T09:00:00Z",
            ended_at="2026-12-28T10:00:00Z",
        ),
        _entry("finished", started_at="kaputt", ended_at="auch kaputt"),
    ]
    result = build_stats(entries, days=7, now=NOW)
    assert result["range_days"] == 7
    assert result["print_counts"] == {
        "total": 3,
        "finished": 2,
        "failed": 0,
        "cancelled": 0,
        "tracked": 1,
    }
    all_result = build_stats(entries, now=NOW)
    assert all_result["range_days"] is None
    assert all_result["print_counts"]["total"] == 5
    assert all_result["print_counts"]["finished"] == 4


def test_demo_entries_are_not_filtered_out():
    entries = [_entry("finished", source="demo", usage=[_usage("PLA", 3.0, 0.1)])]
    result = build_stats(entries, now=NOW)
    assert result["print_counts"]["finished"] == 1
    assert result["filament"]["total_g"] == 3.0
