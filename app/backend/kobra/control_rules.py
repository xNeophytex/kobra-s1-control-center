"""Regeln für Steuerbefehle (Welle 3).

Unabhängig von Quelle (Live/Demo) und Oberfläche: prüft Eingaben und den
aktuellen Druckerzustand und liefert einen normalisierten Befehl zurück.
Der Controller führt ihn aus (Live über den Cloud-Dienst, Demo auf der
Simulation). Alle Meldungen sind Deutsch; keine rohen G-Code-Befehle.
"""

from __future__ import annotations

from typing import Any

from .schemas import PrinterState

AXIS_STEPS: tuple[int, ...] = (1, 15, 50)
NOZZLE_MIN, NOZZLE_MAX = 0, 320
BED_MIN, BED_MAX = 0, 120
FAN_MIN, FAN_MAX = 0, 100
FAN_KEYS: dict[str, str] = {
    "part": "fan_speed_pct",
    "aux": "aux_fan_speed_pct",
    "ace": "box_fan_level",
}
DRY_TEMP_MIN, DRY_TEMP_MAX = 35, 70
DRY_TEMP_MAX_ACE_PRO_GEN1 = 55
DRY_DURATION_MIN, DRY_DURATION_MAX = 1, 720
ACE_MODEL_ID_PRO_GEN1 = 40001
ACE_MODEL_ID_2_PRO = 40002
RUNNING_STATUSES = ("printing", "paused")

ACTION_LABELS = {
    "pause": "Pause",
    "resume": "Fortsetzen",
    "cancel": "Abbruch",
}


class ControlError(Exception):
    """Prüf- oder Zustandsfehler mit HTTP-Status und deutscher Meldung."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _fail(status_code: int, message: str) -> None:
    raise ControlError(status_code, message)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_bool(value: Any) -> bool:
    return isinstance(value, bool)


def _cmd(kind: str, message: str, **params: Any) -> dict[str, Any]:
    return {"kind": kind, "params": params, "message": message}


def _validate_print(state: PrinterState, payload: dict[str, Any]) -> dict[str, Any]:
    action = payload.get("action")
    if action not in ACTION_LABELS:
        _fail(422, "Unbekannte Aktion.")
    if action == "pause":
        if state.status != "printing":
            _fail(409, "Es läuft gerade kein Druck, der pausiert werden kann.")
        return _cmd("pause", "Druck pausiert.")
    if action == "resume":
        if state.status != "paused":
            _fail(409, "Der Druck ist nicht pausiert.")
        return _cmd("resume", "Druck fortgesetzt.")
    # cancel
    if state.status not in RUNNING_STATUSES:
        _fail(409, "Es läuft gerade kein Druck, der abgebrochen werden kann.")
    if payload.get("confirm") is not True:
        _fail(422, "Ein Abbruch braucht eine Bestätigung (confirm=true).")
    return _cmd("cancel", "Druck abgebrochen.")


def _validate_temperature(state: PrinterState, payload: dict[str, Any]) -> dict[str, Any]:
    nozzle = payload.get("nozzle")
    bed = payload.get("bed")
    if nozzle is not None:
        if not _is_int(nozzle):
            _fail(422, "Düsentemperatur muss eine ganze Zahl sein.")
        if not (NOZZLE_MIN <= nozzle <= NOZZLE_MAX):
            _fail(422, "Düsentemperatur muss zwischen 0 und 320 °C liegen.")
    if bed is not None:
        if not _is_int(bed):
            _fail(422, "Betttemperatur muss eine ganze Zahl sein.")
        if not (BED_MIN <= bed <= BED_MAX):
            _fail(422, "Betttemperatur muss zwischen 0 und 120 °C liegen.")
    if nozzle is None and bed is None:
        _fail(422, "Bitte Düse oder Bett angeben.")

    parts: list[str] = []
    if nozzle is not None:
        parts.append(f"Düse {nozzle} °C")
    if bed is not None:
        parts.append(f"Bett {bed} °C")
    if nozzle == 0 and bed == 0:
        message = "Heizung aus."
    elif nozzle == 0 and bed is None:
        message = "Düsenheizung aus."
    elif bed == 0 and nozzle is None:
        message = "Bettbeheizung aus."
    else:
        message = "Zieltemperatur gesetzt: " + ", ".join(parts) + "."
    return _cmd("temperature", message, nozzle=nozzle, bed=bed)


def _validate_fan(state: PrinterState, payload: dict[str, Any]) -> dict[str, Any]:
    fan = payload.get("fan")
    if fan not in FAN_KEYS:
        _fail(422, "Unbekannter Lüfter.")
    pct = payload.get("pct")
    if not _is_int(pct) or not (FAN_MIN <= pct <= FAN_MAX):
        _fail(422, "Lüfterleistung muss zwischen 0 und 100 % liegen.")
    return _cmd("fan", f"Lüfterleistung auf {pct} % gesetzt.", key=FAN_KEYS[fan], pct=pct)


def _validate_speed(state: PrinterState, payload: dict[str, Any]) -> dict[str, Any]:
    mode = payload.get("mode")
    if state.status not in RUNNING_STATUSES:
        _fail(409, "Der Geschwindigkeitsmodus geht nur während eines Drucks.")
    if not _is_int(mode):
        _fail(422, "Diesen Geschwindigkeitsmodus bietet der Drucker nicht an.")
    available = state.speed.available_modes if state.speed is not None else None
    title: str | None = None
    if available:
        for option in available:
            if option.mode == mode:
                title = option.title
                break
    if title is None:
        _fail(422, "Diesen Geschwindigkeitsmodus bietet der Drucker nicht an.")
    return _cmd("speed", f"Geschwindigkeitsmodus „{title}“ gesetzt.", mode=mode)


def _validate_light(state: PrinterState, payload: dict[str, Any]) -> dict[str, Any]:
    on = payload.get("on")
    if not _is_bool(on):
        _fail(422, "Lichtstatus muss true oder false sein.")
    return _cmd("light", "Licht eingeschaltet." if on else "Licht ausgeschaltet.", on=on)


def _validate_axis(
    state: PrinterState,
    payload: dict[str, Any],
    *,
    xy_homed: bool,
    z_homed: bool,
) -> dict[str, Any]:
    action = payload.get("action")
    if action not in ("move", "home", "disengage"):
        _fail(422, "Unbekannte Aktion.")
    if state.status in RUNNING_STATUSES:
        _fail(409, "Während eines Drucks sind Achsenbefehle gesperrt.")

    if action == "move":
        axis = payload.get("axis")
        direction = payload.get("direction")
        step = payload.get("step")
        if axis not in ("x", "y", "z") or direction not in ("plus", "minus"):
            _fail(422, "Ungültige Achse oder Richtung.")
        if not _is_int(step) or step not in AXIS_STEPS:
            _fail(422, "Nur die Schrittweiten 1, 15 und 50 mm sind erlaubt.")
        confirm = payload.get("confirm") is True
        if axis in ("x", "y") and not xy_homed:
            _fail(409, "X/Y zuerst homen.")
        if axis == "z":
            if not z_homed:
                _fail(409, "Z zuerst separat homen.")
            if not confirm:
                _fail(422, "Z-Bewegungen brauchen eine Bestätigung (confirm=true).")
        axis_code = {"x": 1, "y": 2, "z": 3}[axis]
        move_type = 1 if direction == "plus" else 0
        sign = "+" if direction == "plus" else "−"
        return _cmd(
            "axis_move",
            f"Achse {axis.upper()} bewegt: {sign}{step} mm.",
            axis=axis_code,
            move_type=move_type,
            distance=step,
            is_z=axis == "z",
        )

    if action == "home":
        target = payload.get("target")
        if target == "xy":
            return _cmd("home_xy", "X/Y werden gehomt.", axis=4)
        if target == "z":
            return _cmd("home_z", "Z wird gehomt.", axis=3)
        if target == "all":
            return _cmd("home_all", "Alle Achsen werden gehomt.")
        _fail(422, "Unbekanntes Homing-Ziel.")

    # disengage
    if payload.get("confirm") is not True:
        _fail(422, "Motoren lösen braucht eine Bestätigung (confirm=true).")
    return _cmd(
        "disengage",
        "Motoren gelöst. Achsen vor der nächsten Bewegung neu homen.",
    )


def _validate_ace(state: PrinterState, payload: dict[str, Any]) -> dict[str, Any]:
    action = payload.get("action")
    if action not in (
        "feed",
        "feed_finish",
        "retract",
        "auto_feed",
        "drying_start",
        "drying_stop",
    ):
        _fail(422, "Unbekannte Aktion.")

    ace = state.ace
    if ace is None:
        _fail(409, "Kein ACE erkannt.")

    if action in ("feed", "feed_finish"):
        if state.status in RUNNING_STATUSES:
            _fail(409, "Während eines Drucks darf kein Filament zu- oder zurückgeführt werden.")
        slot = payload.get("slot")
        if not _is_int(slot) or not (1 <= slot <= 4):
            _fail(422, "Ungültiger Slot. Erlaubt sind 1 bis 4.")
        present = any(s.index == slot and s.present for s in ace.slots)
        if not present:
            _fail(422, f"Slot {slot} ist nicht belegt.")
        if action == "feed":
            return _cmd("ace_feed", f"Filament von Slot {slot} wird zugeführt.", slot=slot)
        return _cmd("ace_feed_finish", "Zuführen beendet.", slot=slot)

    if action == "retract":
        if state.status in RUNNING_STATUSES:
            _fail(409, "Während eines Drucks darf kein Filament zu- oder zurückgeführt werden.")
        return _cmd("ace_retract", "Filament wird zurückgezogen.")

    if action == "auto_feed":
        enabled = payload.get("enabled")
        if not _is_bool(enabled):
            _fail(422, "Auto-Refill braucht enabled=true oder false.")
        if enabled:
            return _cmd(
                "ace_auto_feed",
                "Auto-Refill eingeschaltet (ungetestet).",
                enabled=True,
            )
        return _cmd("ace_auto_feed", "Auto-Refill ausgeschaltet.", enabled=False)

    if action == "drying_start":
        if payload.get("confirm") is not True:
            _fail(422, "Trocknung braucht eine Bestätigung (confirm=true).")
        temp = payload.get("temp")
        if not _is_int(temp) or not (DRY_TEMP_MIN <= temp <= DRY_TEMP_MAX):
            _fail(422, "Trocknungstemperatur muss zwischen 35 und 70 °C liegen.")
        if ace.model_id == ACE_MODEL_ID_PRO_GEN1 and temp > DRY_TEMP_MAX_ACE_PRO_GEN1:
            _fail(422, "ACE Pro Gen 1 erlaubt höchstens 55 °C Trocknungstemperatur.")
        duration = payload.get("duration_min")
        if not _is_int(duration) or not (DRY_DURATION_MIN <= duration <= DRY_DURATION_MAX):
            _fail(422, "Trocknungsdauer muss zwischen 1 und 720 Minuten liegen.")
        return _cmd(
            "ace_drying_start",
            f"Trocknung gestartet: {temp} °C für {duration} Minuten.",
            temp=temp,
            duration_min=duration,
        )

    # drying_stop
    return _cmd("ace_drying_stop", "Trocknung gestoppt.")


def validate_command(
    group: str,
    payload: dict[str, Any],
    state: PrinterState,
    *,
    xy_homed: bool = False,
    z_homed: bool = False,
) -> dict[str, Any]:
    """Prüft einen Steuerbefehl und liefert den normalisierten Befehl.

    Wirft ``ControlError`` mit HTTP-Status und deutscher Meldung.
    """
    if not isinstance(payload, dict):
        _fail(422, "Die Anfrage enthält ungültige oder fehlende Werte.")
    if group == "print":
        return _validate_print(state, payload)
    if group == "temperature":
        return _validate_temperature(state, payload)
    if group == "fan":
        return _validate_fan(state, payload)
    if group == "speed":
        return _validate_speed(state, payload)
    if group == "light":
        return _validate_light(state, payload)
    if group == "axis":
        return _validate_axis(state, payload, xy_homed=xy_homed, z_homed=z_homed)
    if group == "ace":
        return _validate_ace(state, payload)
    _fail(404, "Unbekannte Steuerungsgruppe.")
