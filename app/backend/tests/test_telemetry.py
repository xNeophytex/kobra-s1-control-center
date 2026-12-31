"""Tests für das Live-Telemetrie-Mapping (Welle 3, anycubic-cloud-api 0.4.44)."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

from kobra.schemas import Connection, PrinterState, SpeedModeOption
from kobra.telemetry import build_live_state

CONN = Connection(cloud="connected", mqtt="connected", last_update="2026-12-29T14:32:02+01:00")


# ------------------------------------------------------------------ Attrappen
def make_project(**overrides):
    base = dict(
        name="Benchy.gcode",
        progress_percentage=42,
        print_current_layer=84,
        print_total_layers=200,
        print_time_elapsed_minutes=30,
        print_time_remaining_minutes=60,
        print_approximate_completion_time=1767012345,
        print_is_paused=False,
        print_failed=False,
        print_in_progress=True,
        print_complete=False,
        print_total_time_minutes=90,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def make_printer(**overrides):
    base = dict(
        device_status=1,
        printer_online=True,
        latest_project=None,
        latest_error_code=None,
        latest_error_message=None,
        latest_error_description=None,
        axis_position=None,
        curr_nozzle_temp=None,
        curr_hotbed_temp=None,
        latest_project_target_nozzle_temp=None,
        latest_project_target_hotbed_temp=None,
        fan_speed_pct=None,
        aux_fan_speed_pct=None,
        box_fan_level=None,
        print_speed_pct=None,
        latest_project_print_speed_mode_string=None,
        latest_project_print_speed_pct=None,
        latest_project_available_print_speed_modes_data_object=None,
        has_controllable_light=False,
        light_is_on=False,
        fw_version=None,
        primary_multi_color_box_fw_firmware_version=None,
        primary_multi_color_box=None,
        primary_multi_color_box_loaded_slot=None,
        latest_project_image_url=None,
        latest_project_job_details=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def make_slot(index, present, material="PLA", edit_status=None, percent=None):
    return SimpleNamespace(
        slot_index=index,
        spool_present=present,
        material_type=material,
        color_hex="#FF7A2F",
        is_multi_color=False,
        consumables_percent=percent,
        edit_status=edit_status,
    )


def make_box(model_id=40001, slots=None, drying=None, auto_feed=0, humidity=0, temp=33):
    return SimpleNamespace(
        model_id=model_id,
        slots=slots if slots is not None else [],
        drying_status=drying,
        auto_feed=auto_feed,
        humidity=humidity,
        current_temperature=temp,
    )


def make_drying(active=True, target=50, duration=240, remaining=80):
    return SimpleNamespace(
        is_drying=active,
        target_temperature=target,
        total_duration=duration,
        remaining_time=remaining,
    )


# ------------------------------------------------------------------ Grundfälle
def test_none_printer_is_unknown_live_state():
    state = build_live_state(None, CONN)
    assert isinstance(state, PrinterState)
    assert state.source == "live"
    assert state.online is None
    assert state.status == "unknown"
    assert state.job is None
    assert state.ace is None
    assert state.error is None
    assert state.connection == CONN
    assert state.temps.nozzle.actual is None
    assert state.fans.part is None
    assert state.speed is None
    assert state.light is None
    assert state.firmware is None


def test_offline_printer():
    state = build_live_state(
        make_printer(device_status=0, printer_online=False, latest_project=make_project()),
        CONN,
    )
    assert state.online is False
    assert state.status == "offline"
    # Der letzte Auftrag bleibt sichtbar, obwohl der Drucker offline ist.
    assert state.job is not None and state.job.filename == "Benchy.gcode"


def test_idle_printer_without_project():
    state = build_live_state(make_printer(device_status=1, printer_online=True), CONN)
    assert state.online is True
    assert state.status == "idle"
    assert state.job is None
    assert state.temps.nozzle.actual is None and state.temps.nozzle.target is None
    assert state.temps.humidity is None
    assert state.ace is None
    assert state.firmware is None


def test_unknown_status_without_device_status_and_project():
    printer = make_printer(device_status=None, printer_online=False)
    state = build_live_state(printer, CONN)
    assert state.online is None
    assert state.status == "unknown"


# ------------------------------------------------------------------ Auftrag
def test_printing_project_fields_and_details():
    eta_expected = (
        datetime.fromtimestamp(1767012345).astimezone().isoformat(timespec="seconds")
    )
    printer = make_printer(
        latest_project=make_project(),
        latest_project_target_nozzle_temp=215,
        latest_project_target_hotbed_temp=60,
        curr_nozzle_temp=214,
        curr_hotbed_temp=60,
        latest_project_image_url="https://cdn.example.invalid/preview.png",
        latest_project_job_details={
            "filament_types": ["PLA", "PETG"],
            "layer_height": 0.2,
            "model_size_mm": [60, 40, 28],
            "estimated_filament": 1234,
        },
        axis_position=SimpleNamespace(x=1.0, y=2.0, z=12.5),
    )
    state = build_live_state(printer, CONN)
    assert state.status == "printing"
    job = state.job
    assert job is not None
    assert job.filename == "Benchy.gcode"
    assert job.progress_pct == 42.0
    assert job.layer_current == 84 and job.layer_total == 200
    assert job.z_height_mm == 12.5  # nur aus gemeldeter Achsenposition
    assert job.time_elapsed_min == 30.0
    assert job.time_remaining_min == 60.0
    assert job.eta == eta_expected
    assert job.preview_url == "https://cdn.example.invalid/preview.png"
    assert job.material == "PLA / PETG"
    assert job.layer_height_mm == 0.2
    assert job.dimensions_mm == [60.0, 40.0, 28.0]
    assert job.estimated_total_min == 90.0
    assert state.temps.nozzle.actual == 214.0
    assert state.temps.nozzle.target == 215
    assert state.temps.bed.actual == 60.0
    assert state.temps.bed.target == 60


def test_job_without_axis_position_does_not_invent_z_height():
    state = build_live_state(make_printer(latest_project=make_project()), CONN)
    assert state.job is not None
    assert state.job.z_height_mm is None


def test_project_without_name_gives_no_job():
    state = build_live_state(
        make_printer(latest_project=make_project(name="")), CONN
    )
    assert state.job is None
    assert state.status == "printing"


def test_preview_url_only_http_or_https():
    for bad in ("javascript:alert(1)", "file:///etc/passwd", "", None):
        printer = make_printer(
            latest_project=make_project(), latest_project_image_url=bad
        )
        assert build_live_state(printer, CONN).job.preview_url is None


def test_invalid_details_are_dropped_not_guessed():
    printer = make_printer(
        latest_project=make_project(print_total_time_minutes=0),
        latest_project_job_details={
            "filament_types": [],
            "layer_height": "dick",
            "model_size_mm": [60, None, 28],
        },
    )
    job = build_live_state(printer, CONN).job
    assert job.material is None
    assert job.layer_height_mm is None
    assert job.dimensions_mm is None
    assert job.estimated_total_min is None


def test_paused_status():
    project = make_project(print_is_paused=True)
    state = build_live_state(make_printer(latest_project=project), CONN)
    assert state.status == "paused"
    assert state.error is None


def test_complete_and_failed_without_error():
    complete = make_project(print_complete=True, print_in_progress=False)
    state = build_live_state(make_printer(latest_project=complete), CONN)
    assert state.status == "finished"

    failed = make_project(
        print_failed=True, print_in_progress=False, print_complete=False
    )
    state = build_live_state(make_printer(latest_project=failed), CONN)
    assert state.status == "idle"
    assert state.job is not None


# ------------------------------------------------------------------ Fehler
def test_active_error_pauses_print_and_marks_error():
    printer = make_printer(
        latest_project=make_project(print_is_paused=True),
        latest_error_code=11801,
        latest_error_message="Spaghetti detected",
    )
    state = build_live_state(printer, CONN)
    assert state.status == "error"
    assert state.error is not None
    assert state.error.code == 11801
    assert state.error.message == "Spaghetti detected"
    assert state.error.active is True


def test_error_description_is_fallback_message():
    printer = make_printer(
        latest_project=make_project(print_failed=True, print_in_progress=False),
        latest_error_code=10107,
        latest_error_message=None,
        latest_error_description="Filament broken",
    )
    state = build_live_state(printer, CONN)
    assert state.status == "error"
    assert state.error.message == "Filament broken"
    assert state.error.active is True


def test_sticky_error_while_printing_is_only_last_error():
    printer = make_printer(
        latest_project=make_project(print_in_progress=True),
        latest_error_code=11801,
        latest_error_message="Spaghetti detected",
    )
    state = build_live_state(printer, CONN)
    assert state.status == "printing"
    assert state.error is not None
    assert state.error.code == 11801
    assert state.error.active is False


def test_no_error_code_gives_no_error():
    state = build_live_state(make_printer(latest_error_code=None), CONN)
    assert state.error is None


# ------------------------------------------------------------------ ACE
def test_ace_pro_gen1_slots_and_loaded_slot():
    slots = [
        make_slot(0, True, "PLA", percent=55),
        make_slot(1, False, "PETG", percent=0),
        make_slot(2, True, "PLA", percent=0),
        make_slot(3, False, "PLA", percent=None),
    ]
    box = make_box(model_id=40001, slots=slots, drying=make_drying(), auto_feed=1, humidity=0)
    printer = make_printer(
        primary_multi_color_box=box,
        primary_multi_color_box_loaded_slot=2,
        primary_multi_color_box_fw_firmware_version="1.2.3",
    )
    state = build_live_state(printer, CONN)
    ace = state.ace
    assert ace is not None
    assert ace.model == "ACE Pro Gen 1"
    assert ace.model_id == 40001
    assert [s.index for s in ace.slots] == [1, 2, 3, 4]
    assert [s.present for s in ace.slots] == [True, False, True, False]
    assert [s.loaded for s in ace.slots] == [False, False, True, False]
    # Leere Slots erfinden kein Material und keine Farbe.
    empty = ace.slots[1]
    assert empty.material is None and empty.color_hex is None
    assert empty.multi_color is False
    assert empty.percent_from_device is None
    # Live werden keine Farbnamen erfunden und keine Restmengen berechnet.
    for slot in ace.slots:
        assert slot.color_name is None
        assert slot.remaining_g is None
        assert slot.remaining_pct is None
        assert slot.remaining_source is None
    assert ace.slots[0].material == "PLA"
    assert ace.slots[0].color_hex == "#FF7A2F"
    assert ace.slots[0].percent_from_device == 55.0
    assert ace.slots[2].percent_from_device is None  # 0 = kein Sensorwert
    assert ace.auto_feed is True
    assert ace.drying is not None
    assert ace.drying.active is True
    assert ace.drying.target_temp == 50
    assert ace.drying.remaining_min == 80
    assert ace.drying.total_min == 240
    assert state.temps.ace.actual == 33.0
    assert state.temps.ace.target == 50
    assert state.temps.humidity is None  # 0 = kein Feuchtesensor
    assert state.firmware.ace == "1.2.3"


def test_ace_model_2_pro_and_unknown_model():
    box = make_box(model_id=40002)
    state = build_live_state(make_printer(primary_multi_color_box=box), CONN)
    assert state.ace.model == "ACE 2 Pro"
    assert state.ace.model_id == 40002

    box_unknown = make_box(model_id=99999)
    state = build_live_state(make_printer(primary_multi_color_box=box_unknown), CONN)
    assert state.ace.model == "ACE (Modell unbekannt)"
    assert state.ace.model_id == 99999


def test_ace_humidity_and_drying_inactive():
    box = make_box(drying=make_drying(active=False, target=0, duration=0, remaining=0), humidity=42)
    state = build_live_state(make_printer(primary_multi_color_box=box), CONN)
    assert state.temps.humidity == 42.0
    assert state.ace.drying is not None
    assert state.ace.drying.active is False
    assert state.ace.auto_feed is False


def test_ace_without_drying_object_has_none_drying():
    state = build_live_state(make_printer(primary_multi_color_box=make_box(drying=None)), CONN)
    assert state.ace is not None
    assert state.ace.drying is None
    assert state.temps.ace.target is None


def test_loaded_slot_unknown_marks_no_slot_loaded():
    slots = [make_slot(0, True), make_slot(1, True)]
    printer = make_printer(
        primary_multi_color_box=make_box(slots=slots),
        primary_multi_color_box_loaded_slot=None,
    )
    state = build_live_state(printer, CONN)
    assert [s.loaded for s in state.ace.slots] == [False, False]


# ------------------------------------------------------------------ Lüfter, Tempo, Licht, Firmware
def test_fans_speed_light_firmware():
    printer = make_printer(
        fan_speed_pct=80,
        aux_fan_speed_pct=60,
        box_fan_level=40,
        print_speed_pct=120,
        latest_project_print_speed_pct=100,
        latest_project_print_speed_mode_string="Sport",
        latest_project_available_print_speed_modes_data_object=[
            {"description": "Quiet", "mode": 0},
            {"description": "Standard", "mode": 1},
            {"description": "Sport", "mode": 2},
        ],
        has_controllable_light=True,
        light_is_on=True,
        fw_version=SimpleNamespace(firmware_version="2.6.1"),
    )
    state = build_live_state(printer, CONN)
    assert state.fans.part == 80 and state.fans.aux == 60 and state.fans.ace == 40
    assert state.speed is not None
    assert state.speed.mode == "Sport"
    assert state.speed.pct == 120  # Wert des Druckers hat Vorrang
    assert state.speed.available_modes == [
        SpeedModeOption(mode=0, title="Quiet"),
        SpeedModeOption(mode=1, title="Standard"),
        SpeedModeOption(mode=2, title="Sport"),
    ]
    assert state.light is True
    assert state.firmware is not None and state.firmware.printer == "2.6.1"
    assert state.firmware.ace is None


def test_speed_fallback_to_project_pct_and_none_without_data():
    printer = make_printer(
        print_speed_pct=None,
        latest_project_print_speed_pct=80,
        latest_project_print_speed_mode_string="Quiet",
    )
    state = build_live_state(printer, CONN)
    assert state.speed.mode == "Quiet"
    assert state.speed.pct == 80
    assert state.speed.available_modes is None

    empty = build_live_state(make_printer(), CONN)
    assert empty.speed is None


def test_light_none_when_not_controllable():
    printer = make_printer(has_controllable_light=False, light_is_on=True)
    assert build_live_state(printer, CONN).light is None


def test_firmware_none_when_both_empty():
    printer = make_printer(fw_version=SimpleNamespace(firmware_version=""))
    assert build_live_state(printer, CONN).firmware is None


def test_broken_property_never_raises():
    class Exploding:
        @property
        def device_status(self):
            raise RuntimeError("kaputt")

        @property
        def latest_project(self):
            raise RuntimeError("kaputt")

        @property
        def primary_multi_color_box(self):
            raise RuntimeError("kaputt")

    state = build_live_state(Exploding(), CONN)
    assert state.source == "live"
    assert state.status == "unknown"
    assert state.online is None


# ------------------------------------------------------------------ Echte Bibliotheksklassen
def test_real_library_0444_classes():
    """Sichert die Attributnamen gegen anycubic-cloud-api 0.4.44 ab."""
    from anycubic_cloud_api.data_models.printer import AnycubicPrinter
    from anycubic_cloud_api.data_models.project import AnycubicProject

    project = AnycubicProject(
        api_parent=None,
        id=11,
        taskid=11,
        gcode_id=22,
        estimate=3600,
        progress=42,
        status=1,
        create_time=1767000000,
        gcode_name="Kobra_Test.gcode",
        print_status=1,
        pause=0,
        remain_time=55,
        print_time=12,
        total_time="80",
        settings={"curr_layer": 84, "total_layers": 200, "supplies_usage": 1234},
        print_speed_mode=2,
        print_speed_pct=120,
        fan_speed_pct=100,
        slice_param={
            "filament_type": "PLA;PETG",
            "layer_height": 0.2,
            "temperature": 215,
            "bed_temperature": 60,
        },
        slice_result={
            "size_x": 100,
            "size_y": 80,
            "size_z": 50,
            "used_filament": 1234,
        },
        available_print_speed_modes=[
            {"title": "Quiet", "print_speed_mode": 0},
            {"title": "Standard", "print_speed_mode": 1},
            {"title": "Sport", "print_speed_mode": 2},
        ],
    )
    printer = AnycubicPrinter(
        api_parent=None,
        id=5,
        name="Kobra S1",
        key="key-123",
        machine_type=20025,
        machine_name="Kobra S1",
        device_status=1,
        is_printing=2,
        ready_status=1,
        parameter={"curr_hotbed_temp": 60, "curr_nozzle_temp": 214},
        fw_version={"need_update": 0, "firmware_version": "2.6.1"},
        multi_color_box_fw_version=[
            {"need_update": 0, "firmware_version": "1.2.3", "box_id": 0}
        ],
        multi_color_box=[
            {
                "id": 0,
                "status": 1,
                "model_id": 40001,
                "auto_feed": 1,
                "loaded_slot": 2,
                "temp": 34,
                "humidity": 0,
                "drying_status": {
                    "status": 1,
                    "target_temp": 50,
                    "duration": 240,
                    "remain_time": 85,
                },
                "slots": [
                    {
                        "index": 0,
                        "sku": "PLA-BK",
                        "type": "PLA",
                        "color": [47, 49, 56],
                        "edit_status": 0,
                        "status": 4,
                    },
                    {
                        "index": 1,
                        "sku": "PETG-WH",
                        "type": "PETG",
                        "color": [233, 228, 217],
                        "edit_status": 2,
                        "status": 4,
                    },
                    {
                        "index": 2,
                        "sku": "PLA-OR",
                        "type": "PLA",
                        "color": [255, 122, 47],
                        "edit_status": 0,
                        "status": 5,
                        "consumables_percent": 55,
                    },
                    {
                        "index": 3,
                        "sku": "PLA-GR",
                        "type": "PLA",
                        "color": [138, 140, 147],
                        "edit_status": 2,
                        "status": 4,
                    },
                ],
            }
        ],
    )
    project.update_extra_data(
        {
            "temp": {"target_nozzle_temp": 215, "target_hotbed_temp": 60},
            "print_speed_mode": 2,
            "print_speed_model_des": [
                {"title": "Quiet", "print_speed_mode": 0},
                {"title": "Standard", "print_speed_mode": 1},
                {"title": "Sport", "print_speed_mode": 2},
            ],
        }
    )
    printer._latest_project = project
    printer._fan_speed = 80
    printer._aux_fan_speed = 60
    printer._box_fan_level = 40
    printer._print_speed_pct = 120
    printer._lights = {2: {"status": 1, "brightness": 100}}

    state = build_live_state(printer, CONN)
    assert state.source == "live"
    assert state.online is True
    assert state.status == "printing"
    assert state.job is not None
    assert state.job.filename == "Kobra_Test"  # Bibliothek entfernt die Endung
    assert state.job.progress_pct == 42.0
    assert state.job.layer_current == 84
    assert state.job.layer_total == 200
    assert state.job.material == "PLA / PETG"
    assert state.job.layer_height_mm == 0.2
    assert state.job.dimensions_mm == [100.0, 80.0, 50.0]
    assert state.job.estimated_total_min == 80.0
    assert state.job.time_elapsed_min == 12.0
    assert state.job.time_remaining_min == 55.0
    assert state.job.eta is not None
    assert state.temps.nozzle.actual == 214.0
    assert state.temps.nozzle.target == 215
    assert state.temps.bed.actual == 60.0
    assert state.temps.bed.target == 60
    assert state.fans.part == 80 and state.fans.aux == 60 and state.fans.ace == 40
    assert state.speed is not None
    assert state.speed.mode == "Sport"
    assert state.speed.pct == 120
    assert [m.title for m in (state.speed.available_modes or [])] == [
        "Quiet",
        "Standard",
        "Sport",
    ]
    assert [m.mode for m in (state.speed.available_modes or [])] == [0, 1, 2]
    assert state.light is True
    assert state.firmware is not None
    assert state.firmware.printer == "2.6.1"
    assert state.firmware.ace == "1.2.3"
    assert state.ace is not None
    assert state.ace.model == "ACE Pro Gen 1"
    assert state.ace.model_id == 40001
    assert state.ace.auto_feed is True
    assert state.ace.drying is not None
    assert state.ace.drying.active is True
    assert state.ace.drying.target_temp == 50
    assert state.ace.drying.remaining_min == 85
    assert state.ace.drying.total_min == 240
    assert state.temps.ace.actual == 34.0
    assert state.temps.ace.target == 50
    assert state.temps.humidity is None
    slots = state.ace.slots
    assert [s.index for s in slots] == [1, 2, 3, 4]
    assert [s.present for s in slots] == [True, False, True, False]
    assert [s.loaded for s in slots] == [False, False, True, False]
    assert slots[0].material == "PLA"
    assert slots[0].color_hex == "#2F3138"
    assert slots[2].percent_from_device == 55.0
    assert slots[1].material is None
    assert all(s.remaining_g is None for s in slots)
