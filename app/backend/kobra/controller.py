"""Zentrale Steuerung: Quelle (Demo/live/none), Setup, Steuerung, Events, Diagnose."""

from __future__ import annotations

import asyncio
import logging
import platform
import ssl
import time
from datetime import datetime, timezone
from typing import Any

from . import VERSION
from .bus import EventBus
from .cloud import CloudCommandFailed, CloudUnavailable
from .config import Settings
from .control_rules import ControlError, validate_command
from .db import Database
from .demo import DemoSource
from .schemas import (
    CloudStatus,
    Connection,
    DiagnosticsResponse,
    PrinterState,
    SetupResponse,
    TokenShort,
    TokenStatus,
    empty_state,
)
from .token_store import TokenStore, validate_token

logger = logging.getLogger("kobra.controller")

_CLOUD_CONN_MAP = {
    "checking": "connecting",
    "ok": "connected",
    "rejected": "disconnected",
    "error": "disconnected",
    "none": "unknown",
}

_STATE_PUSH_INTERVAL = 0.3


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class AppController:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        token_store: TokenStore,
        bus: EventBus,
        cloud: Any,
    ) -> None:
        self.settings = settings
        self.db = db
        self.token_store = token_store
        self.bus = bus
        self.cloud = cloud
        self.demo = DemoSource()
        self.camera: Any | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._demo_task: asyncio.Task | None = None
        self._heartbeat_task: asyncio.Task | None = None
        self._mutation_lock = asyncio.Lock()
        self._control_lock = asyncio.Lock()
        self._started_at = time.monotonic()
        # Homing-Erinnerung für Achsenbefehle (nur im Speicher, pro Verbindung)
        self._axes_epoch: int | None = None
        self._axes_xy_homed = False
        self._axes_z_homed = False
        # Gebündelte Cloud-Ereignisse
        self._last_setup_sig: tuple[str, str | None, str] | None = None
        self._last_state_push = 0.0
        self._delayed_push: asyncio.Task | None = None

    # ------------------------------------------------------------ Lebenszyklus
    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._axes_epoch = None
        self._reset_axes()
        if await self.demo_mode_enabled():
            self._start_demo()
        else:
            token = self.token_store.read_raw()
            if token:
                await self._safe_cloud_start(token)
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
        await self.broadcast_state()

    async def stop(self) -> None:
        await self._stop_camera("quelle")
        self._cancel_demo()
        if self._delayed_push is not None and not self._delayed_push.done():
            self._delayed_push.cancel()
        self._delayed_push = None
        if self._heartbeat_task is not None:
            self._heartbeat_task.cancel()
            try:
                await self._heartbeat_task
            except (asyncio.CancelledError, Exception):
                pass
            self._heartbeat_task = None
        await self._safe_cloud_stop()

    # ------------------------------------------------------------------ Kamera
    def attach_camera(self, camera: Any) -> None:
        """CameraManager anhängen (Lead verdrahtet ihn in main.py)."""
        self.camera = camera

    async def _stop_camera(self, reason: str) -> None:
        camera = self.camera
        if camera is None:
            return
        try:
            await camera.stop_session(reason=reason)
        except Exception as exc:  # Kamera-Fehler dürfen hier nie stören
            logger.debug("Kamera-Stopp fehlgeschlagen: %s", type(exc).__name__)

    # ------------------------------------------------------------------ Quelle
    async def demo_mode_enabled(self) -> bool:
        value = await self.db.get_setting("demo_mode")
        if value is None:
            return self.settings.demo_mode_default
        return value == "1"

    def _start_demo(self) -> None:
        self._cancel_demo()
        self.demo = DemoSource()
        self._reset_axes()
        self._demo_task = asyncio.create_task(self._demo_loop())

    def _cancel_demo(self) -> None:
        if self._demo_task is not None and not self._demo_task.done():
            self._demo_task.cancel()
        self._demo_task = None

    async def _demo_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(2)
                self.demo.tick()
                await self.broadcast_state()
        except asyncio.CancelledError:
            return

    async def _heartbeat_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(10)
                await self.broadcast_state()
        except asyncio.CancelledError:
            return

    async def _safe_cloud_start(self, token: str) -> None:
        try:
            await self.cloud.start(token)
        except Exception as exc:
            logger.warning("Cloud-Dienst konnte nicht gestartet werden: %s", type(exc).__name__)

    async def _safe_cloud_stop(self) -> None:
        try:
            await self.cloud.stop()
        except Exception as exc:
            logger.warning("Cloud-Dienst konnte nicht gestoppt werden: %s", type(exc).__name__)

    # ----------------------------------------------------------------- Zustand
    def _reset_axes(self) -> None:
        self._axes_xy_homed = False
        self._axes_z_homed = False

    async def get_state(self) -> PrinterState:
        if await self.demo_mode_enabled():
            return self.demo.build_state()

        snap = self.cloud.snapshot()
        if snap.state == "none":
            return empty_state()

        connection = Connection(
            cloud=_CLOUD_CONN_MAP.get(snap.state, "unknown"),  # type: ignore[arg-type]
            mqtt=snap.mqtt,  # type: ignore[arg-type]
            last_update=snap.last_update,
        )
        live_fn = getattr(self.cloud, "live_state", None)
        live = live_fn() if callable(live_fn) else None
        if isinstance(live, PrinterState):
            # Verbindungsdaten immer aktuell halten, auch wenn der letzte
            # Telemetrie-Stand etwas älter ist.
            return live.model_copy(update={"source": "live", "connection": connection})
        return PrinterState(
            source="live",
            online=None,
            status="unknown",
            connection=connection,
        )

    async def get_setup(self) -> SetupResponse:
        enabled = await self.demo_mode_enabled()
        snap = self.cloud.snapshot()
        return SetupResponse(
            version=VERSION,
            demo_mode=enabled,
            token=self.token_store.status(),
            cloud=CloudStatus(state=snap.state, message=snap.message),  # type: ignore[arg-type]
        )

    async def hello(self) -> dict[str, Any]:
        state = await self.get_state()
        return {
            "version": VERSION,
            "source": state.source,
            "demo_mode": await self.demo_mode_enabled(),
            "server_time": utc_now_iso(),
        }

    async def diagnostics(self) -> DiagnosticsResponse:
        state = await self.get_state()
        token_status = self.token_store.status()
        demo_enabled = await self.demo_mode_enabled()
        # Im Demo-Modus läuft keine echte Cloud-/MQTT-Verbindung. Die
        # simulierten Verbindungswerte dürfen in der Diagnose nicht als
        # echte Verbindung erscheinen.
        if demo_enabled:
            connection = Connection(
                cloud="unknown",
                mqtt="off",
                last_update=state.connection.last_update,
            )
        else:
            connection = state.connection
        return DiagnosticsResponse(
            version=VERSION,
            python=platform.python_version(),
            platform=platform.platform(),
            openssl=ssl.OPENSSL_VERSION,
            uptime_s=round(time.monotonic() - self._started_at, 1),
            data_dir=str(self.settings.data_dir),
            db_size_bytes=self.db.size_bytes(),
            demo_mode=demo_enabled,
            connection=connection,
            token=TokenShort(
                present=token_status.present,
                state=token_status.state,
                days_left=token_status.days_left,
            ),
        )

    # -------------------------------------------------------------- Mutationen
    async def save_token(self, token: str) -> SetupResponse:
        async with self._mutation_lock:
            cleaned = validate_token(token)
            self.token_store.save(cleaned)
            await self._stop_camera("quelle")
            self._reset_axes()
            if not await self.demo_mode_enabled():
                await self._safe_cloud_start(cleaned)
            await self._broadcast_setup()
            await self.broadcast_state()
        return await self.get_setup()

    async def delete_token(self) -> SetupResponse:
        async with self._mutation_lock:
            await self._stop_camera("quelle")
            self.token_store.clear()
            self._reset_axes()
            await self._safe_cloud_stop()
            await self._broadcast_setup()
            await self.broadcast_state()
        return await self.get_setup()

    async def set_demo(self, enabled: bool) -> SetupResponse:
        async with self._mutation_lock:
            await self._stop_camera("quelle")
            await self.db.set_setting("demo_mode", "1" if enabled else "0")
            self._reset_axes()
            if enabled:
                await self._safe_cloud_stop()
                self._start_demo()
            else:
                self._cancel_demo()
                token = self.token_store.read_raw()
                if token:
                    await self._safe_cloud_start(token)
                else:
                    await self._safe_cloud_stop()
            await self._broadcast_setup()
            await self.broadcast_state()
        return await self.get_setup()

    # -------------------------------------------------------------- Steuerung
    @staticmethod
    def _demo_message(message: str) -> str:
        text = message.rstrip(".").strip()
        return f"Demo: {text} (simuliert)."

    async def control(self, group: str, payload: dict[str, Any]) -> str:
        """Prüft und führt einen Steuerbefehl aus. Wirft ``ControlError``."""
        async with self._control_lock:
            if await self.demo_mode_enabled():
                message = self.demo.apply(group, payload)
                # Simulierten Zustand sofort senden, nicht erst beim nächsten Tick.
                await self.broadcast_state()
                return self._demo_message(message)

            snap = self.cloud.snapshot()
            if snap.state == "none":
                raise ControlError(409, "Keine Datenquelle verbunden.")
            if snap.epoch != self._axes_epoch:
                self._axes_epoch = snap.epoch
                self._reset_axes()
            if snap.state != "ok" or snap.mqtt != "connected":
                raise ControlError(503, "Keine Verbindung zur Anycubic Cloud.")

            state = await self.get_state()
            cmd = validate_command(
                group,
                payload,
                state,
                xy_homed=self._axes_xy_homed,
                z_homed=self._axes_z_homed,
            )
            await self._run_live_command(cmd, state)
            return str(cmd["message"])

    async def _run_live_command(self, cmd: dict[str, Any], state: PrinterState) -> None:
        kind = cmd["kind"]
        params = cmd["params"]
        cloud = self.cloud
        try:
            if kind == "pause":
                await cloud.execute("pause")
            elif kind == "resume":
                await cloud.execute("resume")
            elif kind == "cancel":
                await cloud.execute("cancel")
            elif kind == "temperature":
                if state.status in ("printing", "paused"):
                    if params["nozzle"] is not None:
                        await cloud.execute("set_nozzle_temp_print", value=params["nozzle"])
                    if params["bed"] is not None:
                        await cloud.execute("set_bed_temp_print", value=params["bed"])
                else:
                    await cloud.execute(
                        "set_temperature_idle",
                        nozzle=params["nozzle"],
                        bed=params["bed"],
                    )
            elif kind == "fan":
                await cloud.execute("set_fan", key=params["key"], pct=params["pct"])
            elif kind == "speed":
                await cloud.execute("set_speed_mode", mode=params["mode"])
            elif kind == "light":
                await cloud.execute("set_light", on=params["on"])
            elif kind == "axis_move":
                await cloud.execute(
                    "axis_move",
                    axis=params["axis"],
                    move_type=params["move_type"],
                    distance=params["distance"],
                )
            elif kind == "home_xy":
                await cloud.execute("axis_home", axis=params["axis"])
                self._axes_xy_homed = True
            elif kind == "home_z":
                await cloud.execute("axis_home", axis=params["axis"])
                self._axes_z_homed = True
            elif kind == "home_all":
                await cloud.execute("axis_home_all")
                self._axes_xy_homed = True
                self._axes_z_homed = True
            elif kind == "disengage":
                await cloud.execute("disengage")
                self._reset_axes()
            elif kind == "ace_feed":
                await cloud.execute("ace_feed", slot=params["slot"])
            elif kind == "ace_feed_finish":
                await cloud.execute("ace_feed_finish", slot=params["slot"])
            elif kind == "ace_retract":
                await cloud.execute("ace_retract")
            elif kind == "ace_auto_feed":
                await cloud.execute("ace_auto_feed", enabled=params["enabled"])
            elif kind == "ace_drying_start":
                await cloud.execute(
                    "ace_drying_start",
                    temp=params["temp"],
                    duration_min=params["duration_min"],
                )
            elif kind == "ace_drying_stop":
                await cloud.execute("ace_drying_stop")
            else:  # pragma: no cover - Regeln liefern nur bekannte Befehle
                raise ControlError(422, "Unbekannte Aktion.")
        except CloudUnavailable as exc:
            raise ControlError(
                503, exc.message or "Keine Verbindung zur Anycubic Cloud."
            ) from exc
        except CloudCommandFailed as exc:
            raise ControlError(
                502, exc.message or "Der Drucker hat den Befehl nicht angenommen."
            ) from exc

    # ---------------------------------------------------------------- Ereignisse
    async def broadcast_state(self) -> None:
        state = await self.get_state()
        await self.bus.broadcast(
            {
                "type": "state",
                "data": {
                    "printer": state.model_dump(mode="json"),
                    "timestamp": utc_now_iso(),
                },
            }
        )

    async def _broadcast_setup(self) -> None:
        setup = await self.get_setup()
        snap = self.cloud.snapshot()
        self._last_setup_sig = (snap.state, snap.message, snap.mqtt)
        await self.bus.broadcast({"type": "setup", "data": setup.model_dump(mode="json")})

    # Wird vom Cloud-Dienst auch aus fremden Threads aufgerufen.
    def on_cloud_change(self) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(self._cloud_changed(), loop)
        except RuntimeError:
            pass

    async def _cloud_changed(self) -> None:
        if await self.demo_mode_enabled():
            return
        snap = self.cloud.snapshot()
        sig = (snap.state, snap.message, snap.mqtt)
        if sig != self._last_setup_sig:
            setup = await self.get_setup()
            now_snap = self.cloud.snapshot()
            self._last_setup_sig = (now_snap.state, now_snap.message, now_snap.mqtt)
            await self.bus.broadcast({"type": "setup", "data": setup.model_dump(mode="json")})

        now = time.monotonic()
        if now - self._last_state_push >= _STATE_PUSH_INTERVAL:
            self._last_state_push = now
            await self.broadcast_state()
        elif self._delayed_push is None or self._delayed_push.done():
            self._delayed_push = asyncio.create_task(self._delayed_state_broadcast())

    async def _delayed_state_broadcast(self) -> None:
        try:
            await asyncio.sleep(_STATE_PUSH_INTERVAL)
            if await self.demo_mode_enabled():
                return
            self._last_state_push = time.monotonic()
            await self.broadcast_state()
        except asyncio.CancelledError:
            return
