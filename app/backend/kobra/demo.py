"""Simulierte Demo-Datenquelle (nur wenn der Demo-Modus bewusst an ist).

Alle Werte sind erfunden und werden im Frontend klar als Demo gekennzeichnet.
Basiswerte siehe app/ARCHITEKTUR.md und app/ARCHITEKTUR-WELLE3.md.
Fortschritt steigt alle 2 Sekunden, solange der Demo-Druck läuft. Steuerbefehle
wirken nur auf diese Simulation; die Regeln sind dieselben wie live
(kobra.control_rules).
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any

from .control_rules import validate_command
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

DEMO_SPEED_MODES: tuple[SpeedModeOption, ...] = (
    SpeedModeOption(mode=0, title="Quiet"),
    SpeedModeOption(mode=1, title="Standard"),
    SpeedModeOption(mode=2, title="Sport"),
)
DEMO_SPEED_PCT: dict[int, int] = {0: 70, 1: 100, 2: 130}
DEMO_DRY_TARGET = 45
DEMO_DRY_TOTAL = 360
DEMO_LOADED_SLOT = 3
DEMO_SECONDS_PER_TICK = 2.0

_FAN_BACK = {
    "fan_speed_pct": "part",
    "aux_fan_speed_pct": "aux",
    "box_fan_level": "ace",
}


def _slot(
    index: int,
    material: str,
    color_hex: str,
    color_name: str,
    remaining_g: float,
    loaded: bool = False,
) -> AceSlot:
    total_g = 1000.0
    return AceSlot(
        index=index,
        present=True,
        material=material,
        color_hex=color_hex,
        color_name=color_name,
        multi_color=False,
        loaded=loaded,
        remaining_g=remaining_g,
        remaining_pct=round(remaining_g / total_g * 100),
        remaining_source="calculated",
        percent_from_device=None,
    )


class DemoSource:
    """Deterministische Simulation mit veränderbarem Zustand."""

    def __init__(self) -> None:
        self._ticks = 0
        self._run_ticks = 0
        self._status = "printing"
        self._nozzle_target = 215
        self._bed_target = 60
        self._fans = {"part": 80, "aux": 60, "ace": 40}
        self._light = False
        self._speed_mode = 1
        self._auto_feed = False
        self._loaded_slot: int | None = DEMO_LOADED_SLOT
        self._drying_active = False
        self._drying_target = DEMO_DRY_TARGET
        self._drying_total = DEMO_DRY_TOTAL
        self._drying_remaining = 0
        self._drying_elapsed_s = 0.0
        self._xy_homed = False
        self._z_homed = False
        # Welle 4: Warteschlangen-Auftrag (getrennt vom Start-Job Torso-Benchy)
        self._queue_job: dict[str, Any] | None = None
        self._error: PrinterError | None = None

    @property
    def ticks(self) -> int:
        return self._ticks

    def tick(self) -> None:
        self._ticks += 1
        if self._status == "printing":
            self._run_ticks += 1
        if self._drying_active:
            self._drying_elapsed_s += DEMO_SECONDS_PER_TICK
            left_s = self._drying_total * 60.0 - self._drying_elapsed_s
            if left_s <= 0:
                self._drying_active = False
                self._drying_remaining = 0
                self._drying_elapsed_s = self._drying_total * 60.0
            else:
                remaining = int(math.ceil(left_s / 60.0))
                self._drying_remaining = max(1, remaining)

    def _speed_title(self) -> str:
        for option in DEMO_SPEED_MODES:
            if option.mode == self._speed_mode:
                return option.title
        return "Standard"

    def build_state(self, now: datetime | None = None) -> PrinterState:
        local_now = now or datetime.now().astimezone()
        t = self._run_ticks
        if self._status == "finished":
            nozzle_actual = 40.0
            nozzle_target = 0
            bed_actual = 30.0
            bed_target = 0
        else:
            nozzle_actual = round(215.2 + 0.2 * math.sin(t / 3.0), 1)
            nozzle_target = self._nozzle_target
            bed_actual = 60.0
            bed_target = self._bed_target

        loaded_slot = self._loaded_slot
        slots = [
            _slot(1, "PLA", "#2f3138", "Schwarz", 742, loaded=(loaded_slot == 1)),
            _slot(2, "PETG", "#e9e4d9", "Weiß", 310, loaded=(loaded_slot == 2)),
            _slot(3, "PLA", "#ff7a2f", "Orange", 480, loaded=(loaded_slot == 3)),
            _slot(4, "PLA", "#8a8c93", "Grau", 890, loaded=(loaded_slot == 4)),
        ]

        job: Job | None = None
        queue_job = self._queue_job if self._status in ("printing", "paused") else None
        if queue_job is not None:
            # Welle 4: simulierter Warteschlangen-Auftrag (Demo, keine echten Daten)
            progress = min(98.0, round(1.0 + 0.6 * t, 2))
            total_min = 240.0
            elapsed = round(total_min * progress / 100.0, 2)
            remaining = max(0.5, round(total_min - elapsed, 2))
            layer_total = 200
            layer_current = max(1, min(layer_total, int(progress * 2.0)))
            z_height = round(28.0 * progress / 100.0, 2)
            eta = (local_now + timedelta(minutes=remaining)).replace(microsecond=0)
            job_material: str | None = None
            for slot in slots:
                if slot.index == queue_job.get("loaded_slot") and slot.present:
                    job_material = slot.material
                    break
            job = Job(
                filename=str(queue_job["filename"]),
                progress_pct=progress,
                layer_current=layer_current,
                layer_total=layer_total,
                z_height_mm=z_height,
                time_elapsed_min=elapsed,
                time_remaining_min=remaining,
                eta=eta.isoformat(),
                preview_url=None,
                material=job_material,
                layer_height_mm=0.2,
                dimensions_mm=[50.0, 40.0, 28.0],
                estimated_total_min=total_min,
                filament_used_mm=round(480.0 * progress / 100.0, 1),
            )
        elif self._status in ("printing", "paused"):
            progress = min(99.0, round(61.7 + 0.05 * t, 2))
            elapsed = round(108.0 + (t * DEMO_SECONDS_PER_TICK) / 60.0, 2)
            remaining = max(0.5, round(192.0 - (t * DEMO_SECONDS_PER_TICK) / 60.0, 2))
            layer_current = min(230, 142 + int((progress - 61.7) * 230.0 / 100.0))
            z_height = round(
                28.4 + (progress - 61.7) * (46.0 - 28.4) / (100.0 - 61.7), 2
            )
            eta = (local_now + timedelta(minutes=remaining)).replace(microsecond=0)
            job = Job(
                filename="Torso_Benchy_v3.gcode",
                progress_pct=progress,
                layer_current=layer_current,
                layer_total=230,
                z_height_mm=z_height,
                time_elapsed_min=elapsed,
                time_remaining_min=remaining,
                eta=eta.isoformat(),
                preview_url=None,
                material="PLA",
                layer_height_mm=0.2,
                dimensions_mm=[60.0, 40.0, 28.0],
                estimated_total_min=300.0,
                filament_used_mm=round(480.0 * progress / 100.0, 1),
            )

        return PrinterState(
            source="demo",
            online=True,
            status=self._status,  # type: ignore[arg-type]
            job=job,
            temps=Temps(
                nozzle=TempValue(actual=nozzle_actual, target=nozzle_target),
                bed=TempValue(actual=bed_actual, target=bed_target),
                ace=TempValue(actual=33.8, target=self._drying_target),
                humidity=None,
            ),
            fans=Fans(
                part=self._fans["part"],
                aux=self._fans["aux"],
                ace=self._fans["ace"],
            ),
            speed=Speed(
                mode=self._speed_title(),
                pct=DEMO_SPEED_PCT.get(self._speed_mode, 100),
                available_modes=list(DEMO_SPEED_MODES),
            ),
            light=self._light,
            ace=Ace(
                model="ACE Pro Gen 1",
                model_id=40001,
                slots=slots,
                auto_feed=self._auto_feed,
                drying=Drying(
                    active=self._drying_active,
                    target_temp=self._drying_target,
                    remaining_min=self._drying_remaining if self._drying_active else 0,
                    total_min=self._drying_total,
                ),
            ),
            error=self._error,
            firmware=Firmware(printer="2.6.1", ace=None),
            connection=Connection(
                cloud="connected",
                mqtt="connected",
                last_update=local_now.isoformat(timespec="seconds"),
            ),
        )

    # ------------------------------------------------- Warteschlange (Welle 4)
    def start_queue_job(self, filename: str, loaded_slot: int | None = None) -> None:
        """Startet einen simulierten Warteschlangen-Auftrag (nur Demo)."""
        self._status = "printing"
        self._run_ticks = 0
        self._queue_job = {
            "filename": str(filename),
            "loaded_slot": int(loaded_slot) if loaded_slot is not None else None,
        }
        self._error = None
        if loaded_slot is not None:
            self._loaded_slot = int(loaded_slot)

    def finish_job(self) -> None:
        """Beendet den laufenden Druck erfolgreich (simuliert, nur Demo)."""
        self._status = "finished"
        self._queue_job = None
        self._error = None

    def fail_job(self) -> None:
        """Beendet den laufenden Druck mit Fehler (simuliert, nur Demo)."""
        self._status = "error"
        self._queue_job = None
        self._error = PrinterError(
            code=None, message="Simulierter Druckfehler (Demo).", active=True
        )

    # --------------------------------------------------------------- Steuerung
    def apply(self, group: str, payload: dict[str, Any]) -> str:
        """Prüft und simuliert einen Steuerbefehl; wirft ``ControlError``."""
        state = self.build_state()
        cmd = validate_command(
            group,
            payload,
            state,
            xy_homed=self._xy_homed,
            z_homed=self._z_homed,
        )
        kind = cmd["kind"]
        params = cmd["params"]

        if kind == "pause":
            self._status = "paused"
        elif kind == "resume":
            self._status = "printing"
        elif kind == "cancel":
            self._status = "idle"
            self._queue_job = None
        elif kind == "temperature":
            if params["nozzle"] is not None:
                self._nozzle_target = int(params["nozzle"])
            if params["bed"] is not None:
                self._bed_target = int(params["bed"])
        elif kind == "fan":
            name = _FAN_BACK.get(params["key"])
            if name is not None:
                self._fans[name] = int(params["pct"])
        elif kind == "speed":
            self._speed_mode = int(params["mode"])
        elif kind == "light":
            self._light = bool(params["on"])
        elif kind == "axis_move":
            pass  # Position wird nicht simuliert; Homing bleibt erhalten
        elif kind in ("home_xy", "home_all"):
            self._xy_homed = True
            if kind == "home_all":
                self._z_homed = True
        elif kind == "home_z":
            self._z_homed = True
        elif kind == "disengage":
            self._xy_homed = False
            self._z_homed = False
        elif kind == "ace_feed":
            self._loaded_slot = int(params["slot"])
        elif kind == "ace_feed_finish":
            pass
        elif kind == "ace_retract":
            self._loaded_slot = None
        elif kind == "ace_auto_feed":
            self._auto_feed = bool(params["enabled"])
        elif kind == "ace_drying_start":
            self._drying_active = True
            self._drying_target = int(params["temp"])
            self._drying_total = int(params["duration_min"])
            self._drying_remaining = int(params["duration_min"])
            self._drying_elapsed_s = 0.0
        elif kind == "ace_drying_stop":
            self._drying_active = False
            self._drying_remaining = 0
            self._drying_elapsed_s = 0.0

        return str(cmd["message"])
