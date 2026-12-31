"""Pydantic-Modelle nach app/ARCHITEKTUR.md. null = unbekannt, niemals 0."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Source = Literal["demo", "live", "none"]
CloudConn = Literal["connected", "disconnected", "connecting", "unknown"]
MqttConn = Literal["connected", "connecting", "disconnected", "off"]
RemainingSource = Literal["calculated", "manual"]


class TempValue(BaseModel):
    actual: float | None = None
    target: float | None = None


class Temps(BaseModel):
    nozzle: TempValue = Field(default_factory=TempValue)
    bed: TempValue = Field(default_factory=TempValue)
    ace: TempValue = Field(default_factory=TempValue)
    humidity: float | None = None


class Fans(BaseModel):
    part: int | None = None
    aux: int | None = None
    ace: int | None = None


class SpeedModeOption(BaseModel):
    mode: int
    title: str


class Speed(BaseModel):
    mode: str | None = None
    pct: int | None = None
    available_modes: list[SpeedModeOption] | None = None


class Job(BaseModel):
    filename: str
    progress_pct: float | None = None
    layer_current: int | None = None
    layer_total: int | None = None
    z_height_mm: float | None = None
    time_elapsed_min: float | None = None
    time_remaining_min: float | None = None
    eta: str | None = None
    preview_url: str | None = None
    material: str | None = None
    layer_height_mm: float | None = None
    dimensions_mm: list[float] | None = None
    estimated_total_min: float | None = None
    filament_used_mm: float | None = None


class AceSlot(BaseModel):
    index: int
    present: bool
    material: str | None = None
    color_hex: str | None = None
    color_name: str | None = None
    multi_color: bool = False
    loaded: bool = False
    remaining_g: float | None = None
    remaining_pct: float | None = None
    remaining_source: RemainingSource | None = None
    percent_from_device: float | None = None


class Drying(BaseModel):
    active: bool = False
    target_temp: int | None = None
    remaining_min: int | None = None
    total_min: int | None = None


class Ace(BaseModel):
    model: str
    model_id: int | None = None
    slots: list[AceSlot] = Field(default_factory=list)
    auto_feed: bool | None = None
    drying: Drying | None = None


class PrinterError(BaseModel):
    code: int | None = None
    message: str | None = None
    active: bool = True


class Firmware(BaseModel):
    printer: str | None = None
    ace: str | None = None


class Connection(BaseModel):
    cloud: CloudConn = "unknown"
    mqtt: MqttConn = "off"
    last_update: str | None = None


class PrinterState(BaseModel):
    source: Source = "none"
    online: bool | None = None
    status: Literal[
        "idle", "printing", "paused", "finished", "error", "offline", "unknown"
    ] = "unknown"
    job: Job | None = None
    temps: Temps = Field(default_factory=Temps)
    fans: Fans = Field(default_factory=Fans)
    speed: Speed | None = None
    light: bool | None = None
    ace: Ace | None = None
    error: PrinterError | None = None
    firmware: Firmware | None = None
    connection: Connection = Field(default_factory=Connection)


class TokenStatus(BaseModel):
    present: bool
    state: Literal["missing", "invalid", "expired", "expiring", "valid", "unknown"]
    expires_at: str | None = None
    days_left: int | None = None
    warning: str | None = None


class CloudStatus(BaseModel):
    state: Literal["none", "checking", "ok", "rejected", "error"] = "none"
    message: str | None = None


class SetupResponse(BaseModel):
    version: str
    demo_mode: bool
    token: TokenStatus
    cloud: CloudStatus


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    version: str
    time: str


class TokenShort(BaseModel):
    present: bool
    state: str
    days_left: int | None = None


class DiagnosticsResponse(BaseModel):
    version: str
    python: str
    platform: str
    openssl: str
    uptime_s: float
    data_dir: str
    db_size_bytes: int
    demo_mode: bool
    connection: Connection
    token: TokenShort


class TokenBody(BaseModel):
    token: str


class DemoBody(BaseModel):
    enabled: bool


class AuthLoginBody(BaseModel):
    secret: str


class AuthSetupBody(BaseModel):
    mode: str
    password: str | None = None
    current_secret: str | None = None


def empty_state() -> PrinterState:
    """Zustand ohne Quelle: alle Messwerte unbekannt (null), nie 0."""
    return PrinterState(source="none", online=None, status="unknown")
