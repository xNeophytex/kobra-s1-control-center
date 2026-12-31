"""Live-Telemetrie: Abbildung AnycubicPrinter (anycubic-cloud-api 0.4.44)
auf den PrinterState-Vertrag aus app/ARCHITEKTUR-WELLE3.md.

Reine Funktion, keine Zugangsdaten, keine Seiteneffekte. Unbekannte Werte
bleiben ``None``, niemals 0. Feldnamen gegen die Bibliothek 0.4.44 geprüft
(reference/anycubic-cloud-api/src/anycubic_cloud_api/data_models/).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .schemas import (
    Ace,
    AceSlot,
    Connection,
    Drying,
    Fans,
    Firmware,
    Job,
    PrinterError,
    PrinterState,
    Speed,
    SpeedModeOption,
    TempValue,
    Temps,
)

ACE_MODELS: dict[int, str] = {
    40001: "ACE Pro Gen 1",
    40002: "ACE 2 Pro",
}
ACE_MODEL_UNKNOWN = "ACE (Modell unbekannt)"


def _get(obj: Any, name: str, default: Any = None) -> Any:
    """Attribut lesen; fehlende Attribute oder Fehler ergeben ``default``."""
    if obj is None:
        return default
    try:
        return getattr(obj, name, default)
    except Exception:
        return default


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN
        return None
    return number


def _int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _positive_int(value: Any) -> int | None:
    number = _int(value)
    return number if number is not None and number > 0 else None


def _http_url(value: Any) -> str | None:
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("http://") or text.startswith("https://"):
            return text
    return None


def _eta_iso(value: Any) -> str | None:
    seconds = _num(value)
    if seconds is None or seconds <= 0:
        return None
    try:
        return (
            datetime.fromtimestamp(seconds)
            .astimezone()
            .isoformat(timespec="seconds")
        )
    except (OverflowError, OSError, ValueError):
        return None


def _temp_value(actual: Any, target: Any) -> TempValue:
    return TempValue(actual=_num(actual), target=_int(target))


def _build_job(printer: Any, project: Any) -> Job | None:
    if project is None:
        return None
    name = _get(project, "name")
    if not isinstance(name, str) or not name.strip():
        return None
    try:
        position = _get(printer, "axis_position")
        z_height = _num(_get(position, "z")) if position is not None else None
        progress = _num(_get(project, "progress_percentage"))
        if progress is not None:
            progress = max(0.0, min(100.0, progress))
        estimated_total = _num(_get(project, "print_total_time_minutes"))
        if estimated_total is not None and estimated_total <= 0:
            estimated_total = None

        details = _get(printer, "latest_project_job_details")
        if not isinstance(details, dict):
            details = {}

        material: str | None = None
        filament_types = details.get("filament_types")
        if isinstance(filament_types, (list, tuple)):
            parts = [str(x).strip() for x in filament_types if str(x).strip()]
            if parts:
                material = " / ".join(parts)

        layer_height = _num(details.get("layer_height"))

        dimensions: list[float] | None = None
        raw_size = details.get("model_size_mm")
        if isinstance(raw_size, (list, tuple)) and len(raw_size) >= 1:
            values = [_num(x) for x in raw_size]
            if all(v is not None for v in values):
                dimensions = [float(v) for v in values if v is not None]

        return Job(
            filename=name,
            progress_pct=progress,
            layer_current=_positive_int(_get(project, "print_current_layer")),
            layer_total=_positive_int(_get(project, "print_total_layers")),
            z_height_mm=z_height,
            time_elapsed_min=_num(_get(project, "print_time_elapsed_minutes")),
            time_remaining_min=_num(
                _get(project, "print_time_remaining_minutes")
            ),
            eta=_eta_iso(_get(project, "print_approximate_completion_time")),
            preview_url=_http_url(_get(printer, "latest_project_image_url")),
            material=material,
            layer_height_mm=layer_height,
            dimensions_mm=dimensions,
            estimated_total_min=estimated_total,
            filament_used_mm=_num(_get(project, "print_supplies_usage")),
        )
    except Exception:
        return None


def _build_drying(box: Any) -> Drying | None:
    raw = _get(box, "drying_status") if box is not None else None
    if raw is None:
        return None
    try:
        return Drying(
            active=bool(_get(raw, "is_drying", False)),
            target_temp=_int(_get(raw, "target_temperature")),
            remaining_min=_int(_get(raw, "remaining_time")),
            total_min=_int(_get(raw, "total_duration")),
        )
    except Exception:
        return None


def _build_ace(printer: Any, box: Any) -> Ace | None:
    if box is None:
        return None
    try:
        model_id = _int(_get(box, "model_id"))
        model = ACE_MODELS.get(model_id, ACE_MODEL_UNKNOWN) if model_id is not None else ACE_MODEL_UNKNOWN
        active_slot = _int(_get(printer, "primary_multi_color_box_loaded_slot"))

        slots: list[AceSlot] = []
        raw_slots = _get(box, "slots")
        if isinstance(raw_slots, (list, tuple)):
            for position, spool in enumerate(raw_slots):
                slot_index = _int(_get(spool, "slot_index"))
                if slot_index is None or slot_index < 0:
                    slot_index = position
                present = bool(_get(spool, "spool_present", False))
                if present:
                    material = _get(spool, "material_type")
                    material = str(material) if material not in (None, "") else None
                    color_hex = _get(spool, "color_hex")
                    color_hex = str(color_hex) if color_hex not in (None, "") else None
                    multi_color = bool(_get(spool, "is_multi_color", False))
                else:
                    material = None
                    color_hex = None
                    multi_color = False

                percent_raw = _num(_get(spool, "consumables_percent"))
                percent_from_device = (
                    percent_raw if percent_raw is not None and percent_raw > 0 else None
                )
                loaded = bool(
                    present and active_slot is not None and slot_index == active_slot
                )
                slots.append(
                    AceSlot(
                        index=slot_index + 1,
                        present=present,
                        material=material,
                        color_hex=color_hex,
                        color_name=None,
                        multi_color=multi_color,
                        loaded=loaded,
                        remaining_g=None,
                        remaining_pct=None,
                        remaining_source=None,
                        percent_from_device=percent_from_device,
                    )
                )

        auto_feed_raw = _get(box, "auto_feed")
        auto_feed = bool(auto_feed_raw) if auto_feed_raw is not None else None
        return Ace(
            model=model,
            model_id=model_id,
            slots=slots,
            auto_feed=auto_feed,
            drying=_build_drying(box),
        )
    except Exception:
        return None


def build_live_state(printer: Any, connection: Connection) -> PrinterState:
    """Baut den Live-Zustand aus einem ``AnycubicPrinter`` (oder ``None``)."""
    state = PrinterState(source="live", online=None, status="unknown", connection=connection)
    if printer is None:
        return state

    project = _get(printer, "latest_project")

    # Online / Offline
    online: bool | None = None
    try:
        device_status = _get(printer, "device_status")
        if device_status is not None:
            online = bool(_get(printer, "printer_online", False))
    except Exception:
        online = None
    state.online = online

    # Fehler (bleibt in der Bibliothek stehen; "aktiv" nur bei pausiertem
    # oder fehlgeschlagenem Projekt)
    error: PrinterError | None = None
    try:
        code = _int(_get(printer, "latest_error_code"))
        if code is not None:
            message = _get(printer, "latest_error_message") or _get(
                printer, "latest_error_description"
            )
            paused = bool(_get(project, "print_is_paused", False)) if project is not None else False
            failed = bool(_get(project, "print_failed", False)) if project is not None else False
            error = PrinterError(
                code=code,
                message=str(message) if message else None,
                active=bool(paused or failed),
            )
    except Exception:
        error = None
    state.error = error

    # Status
    try:
        if online is False:
            status = "offline"
        elif error is not None and error.active:
            status = "error"
        elif project is not None and _get(project, "print_is_paused", False):
            status = "paused"
        elif project is not None and _get(project, "print_in_progress", False):
            status = "printing"
        elif error is not None and project is not None and _get(project, "print_failed", False):
            status = "error"
        elif project is not None and _get(project, "print_complete", False):
            status = "finished"
        elif online is True:
            status = "idle"
        else:
            status = "unknown"
    except Exception:
        status = "unknown"
    state.status = status  # type: ignore[assignment]

    # Auftrag
    state.job = _build_job(printer, project)

    # ACE-Einheit
    box = _get(printer, "primary_multi_color_box")
    state.ace = _build_ace(printer, box)

    # Temperaturen
    try:
        drying_raw = _get(box, "drying_status") if box is not None else None
        ace_actual = _num(_get(box, "current_temperature")) if box is not None else None
        ace_target = (
            _int(_get(drying_raw, "target_temperature"))
            if drying_raw is not None
            else None
        )
        humidity_raw = _num(_get(box, "humidity")) if box is not None else None
        humidity = humidity_raw if humidity_raw is not None and humidity_raw > 0 else None
        state.temps = Temps(
            nozzle=_temp_value(
                _get(printer, "curr_nozzle_temp"),
                _get(printer, "latest_project_target_nozzle_temp"),
            ),
            bed=_temp_value(
                _get(printer, "curr_hotbed_temp"),
                _get(printer, "latest_project_target_hotbed_temp"),
            ),
            ace=_temp_value(ace_actual, ace_target),
            humidity=humidity,
        )
    except Exception:
        pass

    # Lüfter
    try:
        state.fans = Fans(
            part=_int(_get(printer, "fan_speed_pct")),
            aux=_int(_get(printer, "aux_fan_speed_pct")),
            ace=_int(_get(printer, "box_fan_level")),
        )
    except Exception:
        pass

    # Geschwindigkeit
    try:
        mode_raw = _get(printer, "latest_project_print_speed_mode_string")
        mode = str(mode_raw) if isinstance(mode_raw, str) and mode_raw else None
        pct_raw = _get(printer, "print_speed_pct")
        if pct_raw is None:
            pct_raw = _get(printer, "latest_project_print_speed_pct")
        pct = _int(pct_raw)

        modes: list[SpeedModeOption] | None = None
        raw_modes = _get(
            printer, "latest_project_available_print_speed_modes_data_object"
        )
        if isinstance(raw_modes, (list, tuple)) and raw_modes:
            parsed: list[SpeedModeOption] = []
            for item in raw_modes:
                if not isinstance(item, dict):
                    continue
                mode_number = _int(item.get("mode"))
                title = item.get("description", item.get("title"))
                if mode_number is not None and title not in (None, ""):
                    parsed.append(
                        SpeedModeOption(mode=mode_number, title=str(title))
                    )
            modes = parsed or None

        if mode is not None or pct is not None or modes is not None:
            state.speed = Speed(mode=mode, pct=pct, available_modes=modes)
    except Exception:
        state.speed = None

    # Licht
    try:
        if _get(printer, "has_controllable_light", False):
            light_on = _get(printer, "light_is_on")
            state.light = bool(light_on) if light_on is not None else None
    except Exception:
        state.light = None

    # Firmware
    try:
        fw_obj = _get(printer, "fw_version")
        fw_printer_raw = _get(fw_obj, "firmware_version") if fw_obj is not None else None
        fw_printer = str(fw_printer_raw) if fw_printer_raw else None
        fw_ace_raw = _get(printer, "primary_multi_color_box_fw_firmware_version")
        fw_ace = str(fw_ace_raw) if fw_ace_raw else None
        if fw_printer is not None or fw_ace is not None:
            state.firmware = Firmware(printer=fw_printer, ace=fw_ace)
    except Exception:
        state.firmware = None

    return state
