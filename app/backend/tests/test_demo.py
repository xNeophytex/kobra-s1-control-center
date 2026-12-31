"""Tests für die Demo-Datenquelle."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from kobra.control_rules import ControlError
from kobra.demo import DemoSource


def test_initial_state_matches_contract():
    demo = DemoSource()
    state = demo.build_state(now=datetime(2026, 12, 29, 14, 32, tzinfo=timezone(timedelta(hours=1))))
    assert state.source == "demo"
    assert state.online is True
    assert state.status == "printing"
    assert state.job is not None
    assert state.job.filename == "Torso_Benchy_v3.gcode"
    assert state.job.progress_pct == 61.7
    assert state.job.layer_current == 142
    assert state.job.layer_total == 230
    assert state.job.z_height_mm == 28.4
    assert state.job.time_elapsed_min == 108.0
    assert state.job.time_remaining_min == 192.0
    assert state.job.eta.startswith("2026-12-29T17:44:00")
    assert state.temps.nozzle.actual == 215.2
    assert state.temps.nozzle.target == 215
    assert state.temps.bed.actual == 60.0
    assert state.temps.ace.actual == 33.8
    assert state.temps.humidity is None
    assert state.fans.part == 80 and state.fans.aux == 60 and state.fans.ace == 40
    assert state.speed is not None and state.speed.mode == "Standard" and state.speed.pct == 100
    assert state.light is False
    assert state.error is None
    assert state.firmware is not None and state.firmware.printer == "2.6.1"
    assert state.ace is not None
    assert state.ace.model == "ACE Pro Gen 1"
    assert state.ace.model_id == 40001
    slots = state.ace.slots
    assert [s.index for s in slots] == [1, 2, 3, 4]
    assert [s.color_name for s in slots] == ["Schwarz", "Weiß", "Orange", "Grau"]
    assert [s.material for s in slots] == ["PLA", "PETG", "PLA", "PLA"]
    assert [s.remaining_g for s in slots] == [742, 310, 480, 890]
    assert [s.remaining_pct for s in slots] == [74, 31, 48, 89]
    assert [s.loaded for s in slots] == [False, False, True, False]
    assert all(s.remaining_source == "calculated" for s in slots)
    assert all(s.percent_from_device is None for s in slots)
    assert state.connection.cloud == "connected"
    assert state.connection.mqtt == "connected"


def test_tick_advances_progress_and_reduces_remaining_time():
    demo = DemoSource()
    first = demo.build_state()
    for _ in range(5):
        demo.tick()
    later = demo.build_state()
    assert later.job is not None and first.job is not None
    assert later.job.progress_pct > first.job.progress_pct
    assert later.job.time_remaining_min < first.job.time_remaining_min
    assert later.job.time_elapsed_min > first.job.time_elapsed_min
    assert later.job.layer_current >= first.job.layer_current
    assert later.job.z_height_mm >= first.job.z_height_mm


def test_progress_stays_bounded():
    demo = DemoSource()
    for _ in range(10000):
        demo.tick()
    state = demo.build_state()
    assert state.job is not None
    assert state.job.progress_pct <= 99.0
    assert state.job.layer_current <= 230
    assert state.job.time_remaining_min >= 0.5


# ------------------------------------------------------------ Welle 3: neue Felder
def test_initial_state_has_welle3_fields():
    state = DemoSource().build_state()
    assert state.job is not None
    assert state.job.material == "PLA"
    assert state.job.layer_height_mm == 0.2
    assert state.job.dimensions_mm == [60.0, 40.0, 28.0]
    assert state.job.estimated_total_min == 300.0
    assert state.speed is not None
    assert [(m.mode, m.title) for m in (state.speed.available_modes or [])] == [
        (0, "Quiet"),
        (1, "Standard"),
        (2, "Sport"),
    ]
    assert state.ace is not None
    assert state.ace.auto_feed is False
    assert state.ace.drying is not None
    assert state.ace.drying.active is False
    assert state.ace.drying.target_temp == 45
    assert state.ace.drying.remaining_min == 0
    assert state.ace.drying.total_min == 360
    assert state.temps.ace.target == 45


# ------------------------------------------------------------ Welle 3: Steuerung simuliert
def test_apply_pause_resume_cancel_controls_progress():
    demo = DemoSource()
    assert demo.apply("print", {"action": "pause"}) == "Druck pausiert."
    assert demo.build_state().status == "paused"
    demo.tick()
    demo.tick()
    paused_state = demo.build_state()
    assert paused_state.job is not None
    assert paused_state.job.progress_pct == 61.7  # Fortschritt bleibt stehen
    assert demo.ticks == 2

    assert demo.apply("print", {"action": "resume"}) == "Druck fortgesetzt."
    demo.tick()
    resumed = demo.build_state()
    assert resumed.status == "printing"
    assert resumed.job is not None and resumed.job.progress_pct > 61.7

    assert demo.apply("print", {"action": "cancel", "confirm": True}) == "Druck abgebrochen."
    state = demo.build_state()
    assert state.status == "idle"
    assert state.job is None
    demo.tick()
    assert demo.build_state().job is None
    with pytest.raises(ControlError) as exc:
        demo.apply("print", {"action": "pause"})
    assert exc.value.status_code == 409


def test_apply_temperature_fan_light_speed():
    demo = DemoSource()
    demo.apply("temperature", {"nozzle": 230, "bed": 80})
    demo.apply("fan", {"fan": "part", "pct": 20})
    demo.apply("fan", {"fan": "aux", "pct": 30})
    demo.apply("fan", {"fan": "ace", "pct": 50})
    demo.apply("speed", {"mode": 0})
    demo.apply("light", {"on": True})
    state = demo.build_state()
    assert state.temps.nozzle.target == 230
    assert state.temps.bed.target == 80
    assert state.fans.part == 20 and state.fans.aux == 30 and state.fans.ace == 50
    assert state.speed is not None
    assert state.speed.mode == "Quiet" and state.speed.pct == 70
    assert state.light is True
    demo.apply("speed", {"mode": 2})
    assert demo.build_state().speed.pct == 130
    demo.apply("light", {"on": False})
    assert demo.build_state().light is False


def test_apply_ace_feed_retract_auto_feed_and_drying():
    demo = DemoSource()
    with pytest.raises(ControlError):  # während des Demo-Drucks gesperrt
        demo.apply("ace", {"action": "feed", "slot": 1})
    demo.apply("print", {"action": "cancel", "confirm": True})

    demo.apply("ace", {"action": "feed", "slot": 1})
    assert [s.loaded for s in demo.build_state().ace.slots] == [True, False, False, False]
    demo.apply("ace", {"action": "feed_finish", "slot": 1})
    assert demo.apply("ace", {"action": "retract"}) == "Filament wird zurückgezogen."
    assert [s.loaded for s in demo.build_state().ace.slots] == [False, False, False, False]

    demo.apply("ace", {"action": "auto_feed", "enabled": True})
    assert demo.build_state().ace.auto_feed is True
    demo.apply("ace", {"action": "auto_feed", "enabled": False})
    assert demo.build_state().ace.auto_feed is False

    # ACE Pro Gen 1: 55 °C-Grenze
    with pytest.raises(ControlError) as exc:
        demo.apply(
            "ace",
            {"action": "drying_start", "temp": 60, "duration_min": 60, "confirm": True},
        )
    assert exc.value.status_code == 422
    assert "55 °C" in exc.value.message

    msg = demo.apply(
        "ace",
        {"action": "drying_start", "temp": 55, "duration_min": 2, "confirm": True},
    )
    assert "55 °C" in msg and "2 Minuten" in msg
    drying = demo.build_state().ace.drying
    assert drying.active is True
    assert drying.target_temp == 55
    assert drying.remaining_min == 2
    assert drying.total_min == 2

    demo.tick()  # 2 Sekunden von 120
    assert demo.build_state().ace.drying.remaining_min == 2  # aufgerundet
    for _ in range(58):
        demo.tick()
    assert demo.build_state().ace.drying.active is True
    assert demo.build_state().ace.drying.remaining_min == 1
    demo.tick()  # 120 Sekunden voll
    drying = demo.build_state().ace.drying
    assert drying.active is False
    assert drying.remaining_min == 0

    # Trocknung läuft auch bei pausiertem Druck weiter; Stopp setzt zurück
    paused = DemoSource()
    paused.apply("print", {"action": "pause"})
    paused.apply(
        "ace",
        {"action": "drying_start", "temp": 45, "duration_min": 10, "confirm": True},
    )
    paused.tick()
    assert paused.build_state().ace.drying.remaining_min == 10
    paused.apply("ace", {"action": "drying_stop"})
    drying = paused.build_state().ace.drying
    assert drying.active is False
    assert drying.remaining_min == 0


def test_apply_axes_only_after_cancel_and_with_homing_rules():
    demo = DemoSource()
    with pytest.raises(ControlError) as exc:
        demo.apply("axis", {"action": "home", "target": "xy"})
    assert exc.value.status_code == 409

    demo.apply("print", {"action": "cancel", "confirm": True})
    with pytest.raises(ControlError) as exc:
        demo.apply(
            "axis",
            {"action": "move", "axis": "x", "direction": "plus", "step": 15},
        )
    assert exc.value.message == "X/Y zuerst homen."

    assert demo.apply("axis", {"action": "home", "target": "xy"}) == "X/Y werden gehomt."
    demo.apply(
        "axis", {"action": "move", "axis": "x", "direction": "plus", "step": 15}
    )
    with pytest.raises(ControlError) as exc:
        demo.apply(
            "axis",
            {"action": "move", "axis": "z", "direction": "plus", "step": 15, "confirm": True},
        )
    assert exc.value.message == "Z zuerst separat homen."

    demo.apply("axis", {"action": "home", "target": "z"})
    with pytest.raises(ControlError) as exc:
        demo.apply(
            "axis",
            {"action": "move", "axis": "z", "direction": "minus", "step": 1},
        )
    assert exc.value.message == "Z-Bewegungen brauchen eine Bestätigung (confirm=true)."
    demo.apply(
        "axis",
        {"action": "move", "axis": "z", "direction": "minus", "step": 1, "confirm": True},
    )

    demo.apply("axis", {"action": "disengage", "confirm": True})
    # Nach Motoren lösen ist X/Y wieder gesperrt
    with pytest.raises(ControlError) as exc:
        demo.apply(
            "axis",
            {"action": "move", "axis": "x", "direction": "plus", "step": 1},
        )
    assert exc.value.status_code == 409

    demo.apply("axis", {"action": "home", "target": "all"})
    demo.apply(
        "axis",
        {"action": "move", "axis": "z", "direction": "plus", "step": 50, "confirm": True},
    )
    demo.apply(
        "axis",
        {"action": "move", "axis": "x", "direction": "plus", "step": 50},
    )



# ------------------------------------------------------------ Welle 4: Warteschlange
def test_initial_job_reports_filament_used_mm():
    state = DemoSource().build_state()
    assert state.job is not None
    assert state.job.filament_used_mm is not None
    assert state.job.filament_used_mm > 0


def test_start_queue_job_reports_progress_and_loaded_slot():
    demo = DemoSource()
    demo.apply("print", {"action": "cancel", "confirm": True})
    assert demo.build_state().status == "idle"

    demo.start_queue_job("Warteschlange_Teil.gcode", loaded_slot=2)
    first = demo.build_state()
    assert first.status == "printing"
    assert first.error is None
    assert first.job is not None
    assert first.job.filename == "Warteschlange_Teil.gcode"
    assert first.job.progress_pct == pytest.approx(1.0)
    assert first.job.material == "PETG"
    assert first.job.layer_current >= 1
    assert first.job.time_elapsed_min is not None and first.job.time_elapsed_min > 0
    assert first.job.time_remaining_min is not None and first.job.time_remaining_min > 0
    assert first.job.filament_used_mm == pytest.approx(4.8)
    assert first.ace is not None
    assert [s.index for s in first.ace.slots if s.loaded] == [2]

    for _ in range(10):
        demo.tick()
    later = demo.build_state()
    assert later.job is not None
    assert later.job.progress_pct > first.job.progress_pct
    assert later.job.filament_used_mm > first.job.filament_used_mm
    assert later.job.progress_pct <= 98.0


def test_finish_job_cools_bed_and_clears_job():
    demo = DemoSource()
    demo.start_queue_job("Teil.gcode", loaded_slot=1)
    demo.finish_job()
    state = demo.build_state()
    assert state.status == "finished"
    assert state.job is None
    assert state.error is None
    assert state.temps.bed.actual == 30.0
    assert state.temps.bed.target == 0
    assert state.temps.nozzle.actual == 40.0


def test_fail_job_reports_simulated_error():
    demo = DemoSource()
    demo.start_queue_job("Teil.gcode", loaded_slot=3)
    demo.fail_job()
    state = demo.build_state()
    assert state.status == "error"
    assert state.job is None
    assert state.error is not None
    assert state.error.message == "Simulierter Druckfehler (Demo)."


def test_cancel_clears_queue_job():
    demo = DemoSource()
    demo.apply("print", {"action": "cancel", "confirm": True})
    demo.start_queue_job("Teil.gcode", loaded_slot=4)
    assert demo.build_state().status == "printing"
    assert demo.apply("print", {"action": "cancel", "confirm": True}) == "Druck abgebrochen."
    state = demo.build_state()
    assert state.status == "idle"
    assert state.job is None
    # Nach Cancel startet kein alter Warteschlangen-Job wieder
    demo.tick()
    assert demo.build_state().job is None
