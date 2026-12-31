"""Anycubic-Cloud-Anbindung für Welle 3.

Aufgaben: Token prüfen, MQTT in einem eigenen Hintergrund-Thread verbinden,
Live-Telemetrie als PrinterState cachen, Kamera-Info cachen und Steuerbefehle
im Worker-Thread der Bibliothek ausführen. Die Bibliothek anycubic-cloud-api
wird erst bei Bedarf importiert, damit Demo-Modus und Tests ohne sie laufen.
Fehler dürfen den App-Start nicht verhindern. Tokens und Zugangsdaten werden
nie geloggt.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any

from . import telemetry
from .schemas import Connection, PrinterState

logger = logging.getLogger("kobra.cloud")

_CONNECTION_MAP = {
    "checking": "connecting",
    "ok": "connected",
    "rejected": "disconnected",
    "error": "disconnected",
    "none": "unknown",
}

_ALLOWED_COMMANDS = frozenset(
    {
        "pause",
        "resume",
        "cancel",
        "set_temperature_idle",
        "set_nozzle_temp_print",
        "set_bed_temp_print",
        "set_fan",
        "set_speed_mode",
        "set_light",
        "axis_move",
        "axis_home",
        "axis_home_all",
        "disengage",
        "ace_feed",
        "ace_feed_finish",
        "ace_retract",
        "ace_auto_feed",
        "ace_drying_start",
        "ace_drying_stop",
    }
)

_FAN_PARAM_KEYS = frozenset({"fan_speed_pct", "aux_fan_speed_pct", "box_fan_level"})

_DEFAULT_FAIL_MESSAGE = "Der Drucker hat den Befehl nicht angenommen."


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _default_library_provider() -> Any:
    import anycubic_cloud_api  # wird absichtlich erst hier importiert

    return anycubic_cloud_api


def _safe_error(exc: BaseException, token: str | None = None) -> str:
    """Fehlertext für Logs: Token schwärzen, Länge begrenzen."""
    message = f"{type(exc).__name__}: {exc}"
    if token:
        message = message.replace(token, "***")
    return message[:300]


# Bekannte Bibliotheksmeldungen → deutsche Meldungen (Welle 4).
_CLOUD_ERROR_TRANSLATIONS: tuple[tuple[str, str], ...] = (
    (
        "must supply a slot list when using ace",
        "Für den ACE muss jedem Material ein Slot zugeordnet sein.",
    ),
    (
        "must supply box mapping when using ace",
        "Für den ACE muss jedem Material ein Slot zugeordnet sein.",
    ),
    (
        "no ace found for slot list",
        "Der Drucker hat keinen ACE – eine Slot-Zuordnung ist nicht erlaubt.",
    ),
    (
        "no ace found for supplied box mapping",
        "Der Drucker hat keinen ACE – eine Slot-Zuordnung ist nicht erlaubt.",
    ),
    (
        "slots supplied but",
        "Die Anzahl der Slots passt nicht zur Materialliste der Datei.",
    ),
    (
        "cannot load ams paint info",
        "Die Datei enthält keine Materialzuordnung (paint_info) für den ACE.",
    ),
    (
        "empty material list",
        "Die Datei enthält keine Materialliste.",
    ),
    (
        "cannot load used filament",
        "Die Datei enthält keine Filamentmengen.",
    ),
    (
        "not enough used filament",
        "Die Filamentmengen in der Datei passen nicht zur Materialzuordnung.",
    ),
    (
        "failed to fetch project gcode data",
        "Projektdaten der Cloud-Datei konnten nicht geladen werden.",
    ),
    (
        "no printer to print",
        "Kein Drucker gefunden.",
    ),
)


def _translate_cloud_error(exc: BaseException) -> str:
    """Übersetzt bekannte Bibliotheksfehler; sonst allgemeine Meldung."""
    text = str(exc).lower()
    for needle, message in _CLOUD_ERROR_TRANSLATIONS:
        if needle in text:
            return message
    return "Druck konnte nicht gestartet werden."


class CloudUnavailable(Exception):
    """Keine nutzbare Verbindung zu Anycubic (ok + MQTT verbunden nötig)."""

    def __init__(self, message: str = "Keine Verbindung zur Anycubic Cloud.") -> None:
        super().__init__(message)
        self.message = message


class CloudCommandFailed(Exception):
    """Befehl wurde nicht angenommen; ``message`` ist eine deutsche Meldung."""

    def __init__(self, message: str = _DEFAULT_FAIL_MESSAGE) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class CloudSnapshot:
    state: str = "none"  # none | checking | ok | rejected | error
    message: str | None = None
    mqtt: str = "off"  # connected | connecting | disconnected | off
    last_update: str | None = None
    epoch: int = 0  # zählt bei jedem start() und stop() hoch


class _Run:
    """Zustand eines Verbindungsversuchs."""

    def __init__(self, token: str) -> None:
        self.token = token
        self.stopping = False
        self.loop: asyncio.AbstractEventLoop | None = None
        self.api: Any = None
        self.printer: Any = None
        self.thread: threading.Thread | None = None


def _connection_from(snap: CloudSnapshot) -> Connection:
    return Connection(
        cloud=_CONNECTION_MAP.get(snap.state, "unknown"),  # type: ignore[arg-type]
        mqtt=snap.mqtt,  # type: ignore[arg-type]
        last_update=snap.last_update,
    )


class AnycubicService:
    """Verbindet den Anycubic-Cloud-Client im Hintergrund-Thread."""

    def __init__(
        self,
        on_change: Callable[[], None] | None = None,
        library_provider: Callable[[], Any] | None = None,
    ) -> None:
        self._on_change = on_change
        self._library_provider = library_provider or _default_library_provider
        self._lock = threading.Lock()
        self._snapshot = CloudSnapshot()
        self._run: _Run | None = None
        self._live_state: PrinterState | None = None
        self._camera_info: dict[str, Any] | None = None
        self._epoch = 0

    # ------------------------------------------------------------------ status
    def snapshot(self) -> CloudSnapshot:
        with self._lock:
            return self._snapshot

    def live_state(self) -> PrinterState | None:
        with self._lock:
            return self._live_state

    def camera_info(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._camera_info) if self._camera_info is not None else None

    def _notify(self) -> None:
        callback = self._on_change
        if callback is None:
            return
        try:
            callback()
        except Exception:  # Callback darf den Dienst nie umbringen
            logger.debug("on_change-Callback fehlgeschlagen", exc_info=False)

    def _set(self, run: _Run | None, **changes: Any) -> None:
        with self._lock:
            if run is not None and self._run is not run:
                return
            self._snapshot = replace(self._snapshot, **changes)
        self._notify()

    def _publish_live(self, run: _Run) -> None:
        """Live-Zustand und Kamera-Info aus dem Druckerobjekt neu bauen."""
        with self._lock:
            if self._run is not run:
                return
            snap = self._snapshot
        printer = run.printer
        state: PrinterState | None = None
        info: dict[str, Any] | None = None
        if printer is not None:
            try:
                state = telemetry.build_live_state(printer, _connection_from(snap))
            except Exception as exc:  # Mapping darf nie den Dienst stoppen
                logger.debug("Telemetrie nicht baubar: %s", _safe_error(exc, run.token))
                state = None
            try:
                info = {
                    "available": getattr(printer, "has_peripheral_camera", None),
                    "streaming": getattr(printer, "camera_is_streaming", None),
                    "push_state": getattr(printer, "camera_push_state", None),
                }
            except Exception:
                info = None
        with self._lock:
            if self._run is not run:
                return
            self._live_state = state
            self._camera_info = info
        self._notify()

    # ------------------------------------------------------------ Steuerung
    async def start(self, token: str) -> None:
        """Startet die Verbindung neu. Wirft nicht, wenn die Bibliothek fehlt."""
        await self.stop()
        run = _Run(token)
        with self._lock:
            self._run = run
            self._epoch += 1
            self._snapshot = CloudSnapshot(
                state="checking",
                message=None,
                mqtt="connecting",
                last_update=None,
                epoch=self._epoch,
            )
            self._live_state = None
            self._camera_info = None
        self._notify()
        thread = threading.Thread(
            target=self._thread_main,
            args=(run,),
            name="anycubic-cloud",
            daemon=True,
        )
        run.thread = thread
        thread.start()

    async def stop(self) -> None:
        with self._lock:
            run = self._run
            self._run = None
        if run is not None:
            run.stopping = True
            self._request_stop(run)
            await asyncio.to_thread(self._join_run, run)
        with self._lock:
            self._epoch += 1
            self._snapshot = CloudSnapshot(
                state="none",
                message=None,
                mqtt="off",
                last_update=None,
                epoch=self._epoch,
            )
            self._live_state = None
            self._camera_info = None
        self._notify()

    @staticmethod
    def _join_run(run: _Run) -> None:
        if run.thread is not None and run.thread.is_alive():
            run.thread.join(timeout=4.0)

    def _request_stop(self, run: _Run) -> None:
        loop = run.loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(self._async_disconnect, run)
        except RuntimeError:
            pass

    def _async_disconnect(self, run: _Run) -> None:
        api = run.api
        if api is None:
            return
        try:
            if getattr(api, "mqtt_is_started", False):
                api.disconnect_mqtt()
        except Exception as exc:  # sauber weiterlaufen lassen
            logger.debug("MQTT-Stopp: %s", _safe_error(exc, run.token))

    # ------------------------------------------------------------- Worker
    def _thread_main(self, run: _Run) -> None:
        loop = asyncio.new_event_loop()
        run.loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._run_session(run))
        except Exception as exc:
            logger.warning("Anycubic-Dienst beendet: %s", _safe_error(exc, run.token))
            if not run.stopping:
                self._set(
                    run,
                    state="error",
                    message="Verbindung zur Anycubic Cloud fehlgeschlagen.",
                    mqtt="disconnected",
                )
        finally:
            try:
                loop.close()
            except Exception:
                pass
            run.loop = None

    async def _run_session(self, run: _Run) -> None:
        try:
            lib = self._library_provider()
        except Exception as exc:
            logger.warning("anycubic-cloud-api nicht verfügbar: %s", _safe_error(exc))
            self._set(
                run,
                state="error",
                message="Die Bibliothek anycubic-cloud-api ist nicht installiert.",
                mqtt="off",
            )
            return

        import aiohttp

        cookie_jar = aiohttp.CookieJar(unsafe=True)
        timeout = aiohttp.ClientTimeout(total=30)
        session = aiohttp.ClientSession(cookie_jar=cookie_jar, timeout=timeout)

        def _subscribed() -> None:
            if run.stopping:
                return
            self._set(
                run,
                state="ok",
                message=None,
                mqtt="connected",
                last_update=_now_iso(),
            )
            self._publish_live(run)
            loop = run.loop
            if loop is not None and not loop.is_closed():
                try:
                    asyncio.run_coroutine_threadsafe(
                        self._post_connect_queries(run), loop
                    )
                except RuntimeError:
                    pass

        def _updated() -> None:
            if run.stopping:
                return
            with self._lock:
                if self._run is not run:
                    return
                self._snapshot = replace(self._snapshot, last_update=_now_iso())
            self._publish_live(run)

        try:
            api = lib.AnycubicMQTTAPI(
                session=session,
                cookie_jar=cookie_jar,
                mqtt_callback_subscribed=_subscribed,
                mqtt_callback_printer_update=_updated,
            )
            run.api = api
            api.set_authentication(
                auth_token=run.token,
                auth_mode=lib.AnycubicAuthMode.SLICER,
            )

            ok = bool(await api.check_api_tokens())
            if run.stopping:
                return
            if not ok:
                self._set(
                    run,
                    state="rejected",
                    message=(
                        "Anycubic hat den Token abgelehnt. Bitte einen neuen "
                        "Slicer-Token eingeben."
                    ),
                    mqtt="off",
                )
                return

            printers: list[Any] = []
            try:
                printers = list(await api.list_my_printers(ignore_init_errors=True) or [])
            except Exception as exc:
                logger.warning("Druckerliste nicht ladbar: %s", _safe_error(exc, run.token))
            if run.stopping:
                return
            for printer in printers:
                try:
                    api.mqtt_add_subscribed_printer(printer)
                except Exception as exc:
                    logger.debug("MQTT-Abo nicht möglich: %s", _safe_error(exc, run.token))

            run.printer = printers[0] if printers else None
            self._set(
                run,
                state="ok",
                message=None,
                mqtt="connecting",
                last_update=_now_iso(),
            )
            self._publish_live(run)

            loop = asyncio.get_running_loop()
            try:
                # connect_mqtt() blockiert (loop_forever) und läuft deshalb
                # in einem Executor, nicht im Event-Loop.
                await loop.run_in_executor(None, api.connect_mqtt)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "MQTT-Verbindung fehlgeschlagen: %s", _safe_error(exc, run.token)
                )
                if not run.stopping:
                    self._set(
                        run,
                        mqtt="disconnected",
                        message=(
                            "Cloud-Prüfung war erfolgreich, aber die MQTT-Verbindung "
                            "ist fehlgeschlagen."
                        ),
                    )
            else:
                if not run.stopping:
                    self._set(run, mqtt="disconnected")
        finally:
            try:
                await session.close()
            except Exception:
                pass
            if not run.stopping:
                self._publish_live(run)

    async def _post_connect_queries(self, run: _Run) -> None:
        """Einmal nach dem Abonnieren: Peripherie, Licht und ACE abfragen."""
        api = run.api
        printer = run.printer
        if api is None or printer is None or run.stopping:
            return
        queries: tuple[tuple[str, Callable[[], Any]], ...] = (
            ("Peripherie", lambda: api.send_order_query_peripherals(printer)),
            ("Lichtstatus", lambda: api.send_order_get_light_status(printer)),
            ("ACE-Info", lambda: api.multi_color_box_get_info(printer)),
        )
        for name, call in queries:
            if run.stopping:
                return
            try:
                await call()
            except Exception as exc:
                logger.debug(
                    "Abfrage %s fehlgeschlagen: %s", name, _safe_error(exc, run.token)
                )

    # --------------------------------------------------------- Befehle / Kamera
    def _require_ready(self) -> _Run:
        with self._lock:
            run = self._run
            snap = self._snapshot
        if (
            run is None
            or run.stopping
            or run.api is None
            or run.printer is None
            or run.loop is None
            or run.loop.is_closed()
            or snap.state != "ok"
            or snap.mqtt != "connected"
        ):
            raise CloudUnavailable("Keine Verbindung zur Anycubic Cloud.")
        return run

    async def execute(self, command: str, **params: Any) -> Any:
        """Führt einen geprüften Steuerbefehl im Worker-Loop aus."""
        if command not in _ALLOWED_COMMANDS:
            raise CloudCommandFailed("Unbekannter Befehl.")
        run = self._require_ready()
        assert run.loop is not None
        timeout = 45.0 if command == "axis_home_all" else 15.0
        try:
            future = asyncio.run_coroutine_threadsafe(
                self._worker_command(run, command, params), run.loop
            )
        except RuntimeError as exc:
            raise CloudUnavailable("Keine Verbindung zur Anycubic Cloud.") from exc
        try:
            return await asyncio.wait_for(asyncio.wrap_future(future), timeout=timeout)
        except asyncio.TimeoutError as exc:
            future.cancel()
            raise CloudCommandFailed(
                "Der Drucker hat nicht rechtzeitig geantwortet."
            ) from exc

    # ------------------------------------------ Dateien / Druckstart (Welle 4)
    def _require_cloud(self) -> _Run:
        """Wie _require_ready, aber ohne MQTT (REST reicht für Dateien)."""
        with self._lock:
            run = self._run
            snap = self._snapshot
        if (
            run is None
            or run.stopping
            or run.api is None
            or run.loop is None
            or run.loop.is_closed()
            or snap.state != "ok"
        ):
            raise CloudUnavailable("Keine Verbindung zur Anycubic Cloud.")
        return run

    async def _run_worker(
        self,
        fn: Callable[[_Run], Any],
        timeout: float = 20.0,
        require_printer: bool = False,
    ) -> Any:
        run = self._require_cloud()
        if require_printer and run.printer is None:
            raise CloudCommandFailed("Kein Drucker gefunden.")
        assert run.loop is not None
        try:
            future = asyncio.run_coroutine_threadsafe(fn(run), run.loop)
        except RuntimeError as exc:
            raise CloudUnavailable("Keine Verbindung zur Anycubic Cloud.") from exc
        try:
            return await asyncio.wait_for(asyncio.wrap_future(future), timeout=timeout)
        except asyncio.TimeoutError as exc:
            future.cancel()
            raise CloudCommandFailed(
                "Anycubic hat nicht rechtzeitig geantwortet."
            ) from exc

    @staticmethod
    def _map_cloud_file(file_obj: Any) -> dict[str, Any] | None:
        """AnycubicCloudFile → schmales Dict; fehlende Attribute bleiben None."""

        def _get(name: str) -> Any:
            try:
                return getattr(file_obj, name, None)
            except Exception:
                return None

        raw_id = _get("id")
        try:
            cloud_file_id = int(raw_id) if raw_id is not None else None
        except (TypeError, ValueError):
            cloud_file_id = None
        if cloud_file_id is None:
            return None
        name = _get("old_filename") or _get("name") or "Unbenannt"

        def _number(value: Any) -> float | None:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return None
            return float(value)

        raw_est = _get("estimate_seconds")
        if raw_est is None:
            raw_est = _get("estimate")
        est_num = _number(raw_est)
        raw_mat = _get("material_name") or _get("material")
        material = str(raw_mat) if raw_mat not in (None, "") else None
        raw_thumb = _get("thumbnail")
        thumbnail = str(raw_thumb) if raw_thumb not in (None, "") else None
        raw_fil = _get("filament_mm")
        if raw_fil is None:
            raw_fil = _get("supplies_usage")
        raw_gcode = _get("gcode_id")
        try:
            gcode_id = int(raw_gcode) if raw_gcode is not None else None
        except (TypeError, ValueError):
            gcode_id = None
        dimensions: list[float] | None = None
        raw_dims = _get("dimensions")
        if isinstance(raw_dims, dict):
            dims = [
                _number(raw_dims.get("x")),
                _number(raw_dims.get("y")),
                _number(raw_dims.get("z")),
            ]
            if all(v is not None for v in dims):
                dimensions = [float(v) for v in dims if v is not None]
        elif isinstance(raw_dims, (list, tuple)) and len(raw_dims) >= 3:
            dims = [_number(raw_dims[0]), _number(raw_dims[1]), _number(raw_dims[2])]
            if all(v is not None for v in dims):
                dimensions = [float(v) for v in dims if v is not None]
        return {
            "cloud_file_id": cloud_file_id,
            "name": str(name),
            "gcode_id": gcode_id,
            "size_mb": _number(_get("size_mb")),
            "thumbnail": thumbnail,
            "estimated_seconds": int(est_num) if est_num is not None else None,
            "material": material,
            "layer_height": _number(_get("layer_height")),
            "filament_mm": _number(raw_fil),
            "dimensions": dimensions,
        }

    async def list_cloud_files(
        self, page: int = 1, limit: int | None = None
    ) -> list[dict[str, Any]]:
        """Cloud-Dateibibliothek lesen (REST, ohne MQTT).

        Ohne ``limit`` gilt das Standardlimit der Bibliothek.
        """

        async def job(run: _Run) -> list[dict[str, Any]]:
            try:
                if limit is None:
                    files = await run.api.get_user_cloud_files(page=page)
                else:
                    files = await run.api.get_user_cloud_files(page=page, limit=limit)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "Cloud-Bibliothek nicht ladbar: %s", _safe_error(exc, run.token)
                )
                raise CloudCommandFailed(
                    "Cloud-Bibliothek konnte nicht geladen werden."
                ) from exc
            result: list[dict[str, Any]] = []
            for entry in files or []:
                mapped = self._map_cloud_file(entry)
                if mapped is not None:
                    result.append(mapped)
            return result

        return await self._run_worker(job, timeout=20.0)

    async def upload_file_to_cloud(self, filename: str, data: bytes) -> int:
        """Lokale G-Code-Datei in die Anycubic Cloud hochladen → Datei-ID."""

        async def job(run: _Run) -> int:
            try:
                result = await run.api.upload_file_to_cloud(
                    file_name=filename, file_bytes=data
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "Cloud-Upload fehlgeschlagen: %s", _safe_error(exc, run.token)
                )
                raise CloudCommandFailed("Cloud-Upload fehlgeschlagen.") from exc
            try:
                return int(result)
            except (TypeError, ValueError) as exc:
                raise CloudCommandFailed("Cloud-Upload fehlgeschlagen.") from exc

        return await self._run_worker(job, timeout=45.0)

    async def delete_cloud_file(self, cloud_file_id: int) -> None:
        """Datei aus der Anycubic Cloud löschen."""

        async def job(run: _Run) -> bool:
            try:
                return bool(
                    await run.api.delete_file_from_cloud(file_id=int(cloud_file_id))
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "Cloud-Löschen fehlgeschlagen: %s", _safe_error(exc, run.token)
                )
                raise CloudCommandFailed(
                    "Cloud-Datei konnte nicht gelöscht werden."
                ) from exc

        deleted = await self._run_worker(job, timeout=45.0)
        if deleted is not True:
            raise CloudCommandFailed("Cloud-Datei konnte nicht gelöscht werden.")

    @staticmethod
    def _check_start_response(result: Any) -> None:
        if result is None:
            raise CloudCommandFailed("Druck konnte nicht gestartet werden.")
        order_id = getattr(result, "order_msg_id", None)
        if order_id is None or str(order_id).strip() in ("", "None"):
            raise CloudCommandFailed("Druck konnte nicht gestartet werden.")

    async def start_local_print(
        self,
        filename: str,
        data: bytes,
        slot_index_list: list[int] | None = None,
    ) -> None:
        """Lokale Datei hochladen und Druck starten (ohne Cloud-Speicherung)."""

        async def job(run: _Run) -> Any:
            try:
                return await run.api.print_and_upload_no_cloud_save(
                    printer=run.printer,
                    file_name=filename,
                    file_bytes=data,
                    slot_index_list=slot_index_list,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "Druckstart (lokal) fehlgeschlagen: %s",
                    _safe_error(exc, run.token),
                )
                raise CloudCommandFailed(_translate_cloud_error(exc)) from exc

        result = await self._run_worker(job, timeout=45.0, require_printer=True)
        self._check_start_response(result)

    async def start_cloud_print(
        self,
        gcode_id: int,
        filename: str,
        slot_index_list: list[int] | None = None,
    ) -> None:
        """Cloud-Datei über ihre Gcode-ID drucken."""

        async def job(run: _Run) -> Any:
            try:
                return await run.api.print_with_cloud_gcode_id(
                    printer=run.printer,
                    gcode_id=int(gcode_id),
                    slot_index_list=slot_index_list,
                    file_name=filename,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "Druckstart (Cloud) fehlgeschlagen: %s",
                    _safe_error(exc, run.token),
                )
                raise CloudCommandFailed(_translate_cloud_error(exc)) from exc

        result = await self._run_worker(job, timeout=45.0, require_printer=True)
        self._check_start_response(result)

    async def _worker_command(
        self, run: _Run, command: str, params: dict[str, Any]
    ) -> Any:
        api = run.api
        printer = run.printer
        try:
            if command == "pause":
                result = await api.pause_print(printer)
            elif command == "resume":
                result = await api.resume_print(printer)
            elif command == "cancel":
                result = await api.cancel_print(printer)
            elif command == "set_temperature_idle":
                result = await printer.set_target_temperature(
                    target_nozzle_temp=params.get("nozzle"),
                    target_hotbed_temp=params.get("bed"),
                )
            elif command == "set_nozzle_temp_print":
                result = await printer.change_print_setting_target_nozzle_temp(
                    new_temperature=int(params["value"])
                )
            elif command == "set_bed_temp_print":
                result = await printer.change_print_setting_target_hotbed_temp(
                    new_temperature=int(params["value"])
                )
            elif command == "set_fan":
                key = params.get("key")
                if key not in _FAN_PARAM_KEYS:
                    raise CloudCommandFailed("Unbekannter Lüfter.")
                result = await printer.set_fan_speed(**{key: int(params["pct"])})
            elif command == "set_speed_mode":
                result = await printer.change_print_setting_speed_mode(
                    new_speed=int(params["mode"])
                )
            elif command == "set_light":
                # set_printer_light gibt in 0.4.44 immer None zurück; der
                # Erfolg zeigt sich nur daran, dass keine Ausnahme kommt.
                await api.set_printer_light(printer, light_on=bool(params.get("on")))
                return True
            elif command == "axis_move":
                result = await printer.move_axis(
                    axis=int(params["axis"]),
                    move_type=int(params["move_type"]),
                    distance=int(params["distance"]),
                )
            elif command == "axis_home":
                result = await printer.home_axis(axis=int(params["axis"]))
            elif command == "axis_home_all":
                result = await self._home_all_axes(run)
            elif command == "disengage":
                result = await printer.disengage_motors()
            elif command == "ace_feed":
                # API-Slot 1..4 -> Bibliothek 0..3 (wie hass-anycubic)
                result = await api.multi_color_box_feed_filament(
                    printer,
                    slot_index=int(params["slot"]) - 1,
                    box_id=0,
                    finish=False,
                )
            elif command == "ace_feed_finish":
                result = await api.multi_color_box_feed_filament(
                    printer,
                    slot_index=int(params["slot"]) - 1,
                    box_id=0,
                    finish=True,
                )
            elif command == "ace_retract":
                result = await api.multi_color_box_retract_filament(printer, box_id=0)
            elif command == "ace_auto_feed":
                result = await api.multi_color_box_set_auto_feed(
                    printer, enabled=bool(params.get("enabled")), box_id=0
                )
            elif command == "ace_drying_start":
                result = await api.multi_color_box_drying_start(
                    printer,
                    duration=int(params["duration_min"]),
                    target_temp=int(params["temp"]),
                    box_id=0,
                )
            elif command == "ace_drying_stop":
                result = await api.multi_color_box_drying_stop(printer, box_id=0)
            else:  # pragma: no cover - durch Whitelist ausgeschlossen
                raise CloudCommandFailed("Unbekannter Befehl.")
        except CloudCommandFailed:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "Befehl %s fehlgeschlagen: %s", command, _safe_error(exc, run.token)
            )
            raise CloudCommandFailed(_DEFAULT_FAIL_MESSAGE) from exc

        if result is None:
            logger.debug("Befehl %s ohne Auftragsnummer beantwortet", command)
            raise CloudCommandFailed(_DEFAULT_FAIL_MESSAGE)
        return result

    async def _home_all_axes(self, run: _Run) -> Any:
        """Erst X/Y (axis=4), warten bis still, dann Z (axis=3)."""
        api = run.api
        printer = run.printer
        result = await printer.home_axis(axis=4)
        if result is None:
            raise CloudCommandFailed(_DEFAULT_FAIL_MESSAGE)
        deadline = 30
        while deadline > 0:
            if run.stopping:
                raise CloudCommandFailed("Verbindung wurde beendet.")
            await asyncio.sleep(1.0)
            deadline -= 1
            try:
                await api.printer_info_for_id(printer.id, update_object=printer)
            except Exception as exc:
                logger.debug(
                    "Aktualisierung beim Homen fehlgeschlagen: %s",
                    _safe_error(exc, run.token),
                )
                continue
            if not getattr(printer, "axis_is_moving", False) and not getattr(
                printer, "is_busy", False
            ):
                break
        return await printer.home_axis(axis=3)

    async def open_camera_credentials(self) -> Any:
        """Kamera-Zugangsdaten pro Sitzung über den Worker-Loop holen."""
        run = self._require_ready()
        assert run.loop is not None
        try:
            future = asyncio.run_coroutine_threadsafe(
                self._worker_open_camera(run), run.loop
            )
        except RuntimeError as exc:
            raise CloudUnavailable("Keine Verbindung zur Anycubic Cloud.") from exc
        try:
            return await asyncio.wait_for(asyncio.wrap_future(future), timeout=30.0)
        except asyncio.TimeoutError as exc:
            future.cancel()
            raise CloudCommandFailed(
                "Anycubic hat nicht rechtzeitig geantwortet."
            ) from exc

    async def _worker_open_camera(self, run: _Run) -> Any:
        api = run.api
        printer = run.printer
        try:
            return await api.send_anycubic_camera_open_order(printer=printer)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Kamerazugang fehlgeschlagen: %s", _safe_error(exc, run.token))
            raise CloudCommandFailed("Kamerazugang konnte nicht abgerufen werden.") from exc
