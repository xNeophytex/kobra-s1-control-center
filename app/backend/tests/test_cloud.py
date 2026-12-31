"""Unit-Tests für den Anycubic-Cloud-Dienst mit gefälschter Bibliothek.

Kein Netzwerk, kein echter Token. Der Worker-Thread und die MQTT-Schleife
werden mit Attrappen geprüft.
"""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

from kobra.cloud import (
    AnycubicService,
    CloudCommandFailed,
    CloudUnavailable,
)

FAKE_TOKEN = "eyJ fake token nur fuer tests"


class FakeAuthMode:
    SLICER = "slicer"


class BaseFakeAPI:
    instances: list["BaseFakeAPI"] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.auth = None
        self.added_printers = []
        self.mqtt_started = False
        type(self).instances.append(self)

    def set_authentication(self, auth_token=None, auth_mode=None, **kw):
        self.auth = (auth_token, auth_mode)

    async def check_api_tokens(self):
        return True

    async def list_my_printers(self, ignore_init_errors=False):
        return ["printer-1"]

    def mqtt_add_subscribed_printer(self, printer):
        self.added_printers.append(printer)

    @property
    def mqtt_is_started(self):
        return self.mqtt_started

    def connect_mqtt(self):
        raise AssertionError("nicht verwendet")

    def disconnect_mqtt(self):
        pass


class RejectedAPI(BaseFakeAPI):
    async def check_api_tokens(self):
        return False


class AcceptedAPI(BaseFakeAPI):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._stop = threading.Event()
        self.was_disconnected = False

    def connect_mqtt(self):
        self.mqtt_started = True
        callback = self.kwargs.get("mqtt_callback_subscribed")
        if callback:
            callback()
        self._stop.wait(5)
        self.mqtt_started = False

    def disconnect_mqtt(self):
        self.was_disconnected = True
        self._stop.set()


def _lib(api_cls):
    return SimpleNamespace(AnycubicMQTTAPI=api_cls, AnycubicAuthMode=FakeAuthMode)


async def _wait_for(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.02)
    return False


def test_rejected_token_sets_rejected_state():
    RejectedAPI.instances.clear()

    async def body():
        changes = []
        service = AnycubicService(
            on_change=lambda: changes.append(1),
            library_provider=lambda: _lib(RejectedAPI),
        )
        await service.start(FAKE_TOKEN)
        assert await _wait_for(lambda: service.snapshot().state == "rejected")
        snap = service.snapshot()
        assert snap.state == "rejected"
        assert snap.mqtt == "off"
        assert snap.message and "abgelehnt" in snap.message
        assert FAKE_TOKEN not in (snap.message or "")
        assert RejectedAPI.instances and RejectedAPI.instances[0].auth == (
            FAKE_TOKEN,
            "slicer",
        )
        assert changes  # on_change wurde gerufen

        await service.stop()
        snap = service.snapshot()
        assert snap.state == "none"
        assert snap.mqtt == "off"
        assert snap.message is None

    asyncio.run(body())


def test_accepted_token_connects_mqtt_and_stops_cleanly():
    AcceptedAPI.instances.clear()

    async def body():
        service = AnycubicService(library_provider=lambda: _lib(AcceptedAPI))
        await service.start(FAKE_TOKEN)
        assert await _wait_for(
            lambda: service.snapshot().state == "ok"
            and service.snapshot().mqtt == "connected"
        )
        snap = service.snapshot()
        assert snap.state == "ok"
        assert snap.mqtt == "connected"
        assert snap.last_update
        api = AcceptedAPI.instances[0]
        assert api.added_printers == ["printer-1"]
        assert api.mqtt_started is True

        await service.stop()
        assert api.was_disconnected is True
        assert api.mqtt_started is False
        snap = service.snapshot()
        assert snap.state == "none"
        assert snap.mqtt == "off"

    asyncio.run(body())


def test_missing_library_sets_error_without_crashing():
    def broken_provider():
        raise ImportError("anycubic_cloud_api fehlt")

    async def body():
        service = AnycubicService(library_provider=broken_provider)
        await service.start(FAKE_TOKEN)
        assert await _wait_for(lambda: service.snapshot().state == "error")
        snap = service.snapshot()
        assert snap.state == "error"
        assert snap.mqtt == "off"
        assert snap.message and "nicht installiert" in snap.message
        await service.stop()
        assert service.snapshot().state == "none"

    asyncio.run(body())


def test_start_replaces_previous_run():
    AcceptedAPI.instances.clear()

    async def body():
        service = AnycubicService(library_provider=lambda: _lib(AcceptedAPI))
        await service.start(FAKE_TOKEN)
        assert await _wait_for(lambda: service.snapshot().mqtt == "connected")
        first_api = AcceptedAPI.instances[0]

        await service.start(FAKE_TOKEN)
        assert first_api.was_disconnected is True
        assert await _wait_for(
            lambda: len(AcceptedAPI.instances) == 2
            and service.snapshot().mqtt == "connected"
        )
        await service.stop()
        assert all(not api.mqtt_started for api in AcceptedAPI.instances)

    asyncio.run(body())


def test_stop_without_start_is_safe():
    async def body():
        service = AnycubicService(library_provider=lambda: _lib(AcceptedAPI))
        await service.stop()
        assert service.snapshot().state == "none"

    asyncio.run(body())


# ------------------------------------------------------------ Welle 3: Live-Zustand, Befehle, Kamera
class FakePrinter:
    """Drucker-Attrappe mit aufzeichnenden Befehlsmethoden."""

    COMMAND_METHODS = (
        "set_target_temperature",
        "change_print_setting_target_nozzle_temp",
        "change_print_setting_target_hotbed_temp",
        "set_fan_speed",
        "change_print_setting_speed_mode",
        "move_axis",
        "home_axis",
        "disengage_motors",
    )

    def __init__(self) -> None:
        self.id = 7
        self.key = "printer-key"
        self.device_status = 1
        self.printer_online = True
        self.latest_project = None
        self.curr_nozzle_temp = 210
        self.has_peripheral_camera = True
        self.camera_is_streaming = None
        self.camera_push_state = "pushStarted"
        self.axis_is_moving = False
        self.is_busy = False
        self.calls: list[tuple[str, dict]] = []
        for name in self.COMMAND_METHODS:
            setattr(self, name, self._recorder(name, "printer-msg"))

    def _recorder(self, name: str, result):
        async def method(*args, **kwargs):
            self.calls.append((name, kwargs))
            return result

        return method


class CommandAPI(BaseFakeAPI):
    """Bibliotheks-Attrappe mit Druckerobjekt, Befehlen und Kamera."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.printer = FakePrinter()
        self.api_calls: list[tuple[str, tuple, dict]] = []
        self.queries: list[str] = []
        self.info_polls = 0
        self.camera_result = "CAMERA-CREDS-SECRET-KVS"
        self.camera_error: Exception | None = None
        self._stop = threading.Event()
        self.was_disconnected = False

        self.pause_print = self._recorder("pause_print", "api-msg")
        self.resume_print = self._recorder("resume_print", "api-msg")
        self.cancel_print = self._recorder("cancel_print", "api-msg")
        self.set_printer_light = self._recorder("set_printer_light", None)
        self.multi_color_box_feed_filament = self._recorder(
            "multi_color_box_feed_filament", "api-msg"
        )
        self.multi_color_box_retract_filament = self._recorder(
            "multi_color_box_retract_filament", "api-msg"
        )
        self.multi_color_box_set_auto_feed = self._recorder(
            "multi_color_box_set_auto_feed", "api-msg"
        )
        self.multi_color_box_drying_start = self._recorder(
            "multi_color_box_drying_start", "api-msg"
        )
        self.multi_color_box_drying_stop = self._recorder(
            "multi_color_box_drying_stop", "api-msg"
        )

    def _recorder(self, name: str, result):
        async def method(*args, **kwargs):
            self.api_calls.append((name, args, kwargs))
            return result

        return method

    async def list_my_printers(self, ignore_init_errors=False):
        return [self.printer]

    async def printer_info_for_id(self, printer_id, update_object=None):
        self.info_polls += 1
        if update_object is not None:
            update_object.axis_is_moving = False
            update_object.is_busy = False
        return None

    def connect_mqtt(self):
        self.mqtt_started = True
        callback = self.kwargs.get("mqtt_callback_subscribed")
        if callback:
            callback()
        self._stop.wait(5)
        self.mqtt_started = False

    def disconnect_mqtt(self):
        self.was_disconnected = True
        self._stop.set()

    async def send_order_query_peripherals(self, printer):
        self.queries.append("peripherals")
        return "ok"

    async def send_order_get_light_status(self, printer):
        self.queries.append("light")
        return "ok"

    async def multi_color_box_get_info(self, printer):
        self.queries.append("ace")
        return None

    async def send_anycubic_camera_open_order(self, printer, raw_data=False):
        self.api_calls.append(("send_anycubic_camera_open_order", (printer,), {}))
        if self.camera_error is not None:
            raise self.camera_error
        return self.camera_result


async def _start_command_service():
    CommandAPI.instances.clear()
    changes: list[int] = []
    service = AnycubicService(
        on_change=lambda: changes.append(1),
        library_provider=lambda: _lib(CommandAPI),
    )
    await service.start(FAKE_TOKEN)
    assert await _wait_for(
        lambda: service.snapshot().state == "ok"
        and service.snapshot().mqtt == "connected"
    )
    api = CommandAPI.instances[0]
    assert await _wait_for(lambda: len(api.queries) >= 3)
    return service, api, changes


def test_live_state_camera_info_epoch_and_updates():
    async def body():
        service, api, _changes = await _start_command_service()
        assert api.queries == ["peripherals", "light", "ace"]
        assert api.printer.calls == []  # Abfragen sind keine Steuerbefehle

        assert await _wait_for(lambda: service.live_state() is not None)
        live = service.live_state()
        assert live is not None
        assert live.source == "live"
        assert live.online is True
        assert live.temps.nozzle.actual == 210.0
        assert live.connection.cloud == "connected"
        assert live.connection.mqtt == "connected"
        assert live.connection.last_update
        assert service.camera_info() == {
            "available": True,
            "streaming": None,
            "push_state": "pushStarted",
        }

        before_epoch = service.snapshot().epoch
        # MQTT-Update: Druckerwert ändert sich, Callback baut Zustand neu
        api.printer.curr_nozzle_temp = 222
        update_callback = api.kwargs.get("mqtt_callback_printer_update")
        assert update_callback is not None
        update_callback()
        assert await _wait_for(
            lambda: (s := service.live_state()) is not None
            and s.temps.nozzle.actual == 222.0
        )
        # Einmalige Abfragen laufen nicht bei jedem Update erneut
        assert api.queries == ["peripherals", "light", "ace"]

        await service.stop()
        assert service.snapshot().epoch > before_epoch
        assert service.snapshot().state == "none"
        assert service.snapshot().mqtt == "off"
        assert service.live_state() is None
        assert service.camera_info() is None

    asyncio.run(body())


def test_command_api_maps_all_whitelisted_commands():
    async def body():
        service, api, _changes = await _start_command_service()
        printer = api.printer

        await service.execute("pause")
        await service.execute("resume")
        await service.execute("cancel")
        await service.execute("set_temperature_idle", nozzle=200, bed=None)
        await service.execute("set_nozzle_temp_print", value=221)
        await service.execute("set_bed_temp_print", value=65)
        await service.execute("set_fan", key="fan_speed_pct", pct=55)
        await service.execute("set_fan", key="aux_fan_speed_pct", pct=45)
        await service.execute("set_fan", key="box_fan_level", pct=35)
        await service.execute("set_speed_mode", mode=2)
        light_result = await service.execute("set_light", on=True)
        await service.execute("axis_move", axis=3, move_type=0, distance=15)
        await service.execute("axis_home", axis=4)
        home_all_result = await service.execute("axis_home_all")
        await service.execute("disengage")
        await service.execute("ace_feed", slot=3)
        await service.execute("ace_feed_finish", slot=3)
        await service.execute("ace_retract")
        await service.execute("ace_auto_feed", enabled=True)
        await service.execute("ace_drying_start", temp=50, duration_min=240)
        await service.execute("ace_drying_stop")

        names = [name for name, _args, _kwargs in api.api_calls]
        assert names == [
            "pause_print",
            "resume_print",
            "cancel_print",
            "set_printer_light",
            "multi_color_box_feed_filament",
            "multi_color_box_feed_filament",
            "multi_color_box_retract_filament",
            "multi_color_box_set_auto_feed",
            "multi_color_box_drying_start",
            "multi_color_box_drying_stop",
        ]
        calls = {name: (args, kwargs) for name, args, kwargs in api.api_calls}
        assert calls["pause_print"][0] == (printer,)
        assert calls["resume_print"][0] == (printer,)
        assert calls["cancel_print"][0] == (printer,)
        assert calls["set_printer_light"] == ((printer,), {"light_on": True})
        # API-Slot 1..4 -> Bibliothek 0..3
        feeds = [
            kwargs
            for name, _args, kwargs in api.api_calls
            if name == "multi_color_box_feed_filament"
        ]
        assert feeds == [
            {"slot_index": 2, "box_id": 0, "finish": False},
            {"slot_index": 2, "box_id": 0, "finish": True},
        ]
        assert calls["multi_color_box_retract_filament"][1] == {"box_id": 0}
        assert calls["multi_color_box_set_auto_feed"] == (
            (printer,),
            {"enabled": True, "box_id": 0},
        )
        assert calls["multi_color_box_drying_start"] == (
            (printer,),
            {"duration": 240, "target_temp": 50, "box_id": 0},
        )
        assert calls["multi_color_box_drying_stop"] == ((printer,), {"box_id": 0})

        # set_printer_light liefert in 0.4.44 immer None; das ist trotzdem Erfolg
        assert light_result is True
        assert home_all_result == "printer-msg"

        assert printer.calls == [
            (
                "set_target_temperature",
                {"target_nozzle_temp": 200, "target_hotbed_temp": None},
            ),
            ("change_print_setting_target_nozzle_temp", {"new_temperature": 221}),
            ("change_print_setting_target_hotbed_temp", {"new_temperature": 65}),
            ("set_fan_speed", {"fan_speed_pct": 55}),
            ("set_fan_speed", {"aux_fan_speed_pct": 45}),
            ("set_fan_speed", {"box_fan_level": 35}),
            ("change_print_setting_speed_mode", {"new_speed": 2}),
            ("move_axis", {"axis": 3, "move_type": 0, "distance": 15}),
            ("home_axis", {"axis": 4}),
            ("home_axis", {"axis": 4}),
            ("home_axis", {"axis": 3}),
            ("disengage_motors", {}),
        ]
        assert api.info_polls >= 1
        await service.stop()

    asyncio.run(body())


def test_command_failures_and_token_redaction(caplog):
    import logging

    caplog.set_level(logging.DEBUG, logger="kobra")

    async def body():
        service, api, _changes = await _start_command_service()
        printer = api.printer

        # Unbekannter Befehl wird nie ausgeführt
        with pytest.raises(CloudCommandFailed) as exc:
            await service.execute("raw_gcode", code="G28")
        assert "Unbekannter Befehl" in exc.value.message
        assert api.api_calls == [] and printer.calls == []

        # None als Rückgabe = nicht angenommen
        async def returns_none(*args, **kwargs):
            return None

        printer.set_fan_speed = returns_none
        with pytest.raises(CloudCommandFailed) as exc:
            await service.execute("set_fan", key="fan_speed_pct", pct=10)
        assert exc.value.message == "Der Drucker hat den Befehl nicht angenommen."

        # Ausnahme mit Token im Text: Meldung bleibt deutsch und ohne Token
        async def raises_with_token(*args, **kwargs):
            raise RuntimeError(f"kaputt mit {FAKE_TOKEN}")

        printer.move_axis = raises_with_token
        with pytest.raises(CloudCommandFailed) as exc:
            await service.execute("axis_move", axis=1, move_type=1, distance=15)
        assert exc.value.message == "Der Drucker hat den Befehl nicht angenommen."
        assert FAKE_TOKEN not in str(exc.value)
        assert FAKE_TOKEN not in caplog.text

        # Unbekannter Lüfter-Schlüssel
        with pytest.raises(CloudCommandFailed) as exc:
            await service.execute("set_fan", key="laser", pct=10)
        assert "Lüfter" in exc.value.message

        await service.stop()

    asyncio.run(body())


def test_execute_requires_connected_cloud():
    async def body():
        service = AnycubicService(library_provider=lambda: _lib(CommandAPI))
        with pytest.raises(CloudUnavailable):
            await service.execute("pause")
        with pytest.raises(CloudUnavailable):
            await service.open_camera_credentials()

        await service.start(FAKE_TOKEN)
        assert await _wait_for(lambda: service.snapshot().mqtt == "connected")
        await service.stop()
        with pytest.raises(CloudUnavailable):
            await service.execute("pause")

    asyncio.run(body())


def test_open_camera_credentials():
    async def body():
        service, api, _changes = await _start_command_service()
        creds = await service.open_camera_credentials()
        assert creds == "CAMERA-CREDS-SECRET-KVS"
        assert FAKE_TOKEN not in str(creds)
        assert any(
            name == "send_anycubic_camera_open_order" for name, _a, _k in api.api_calls
        )

        api.camera_result = None
        assert await service.open_camera_credentials() is None

        api.camera_error = RuntimeError(f"kaputt mit {FAKE_TOKEN}")
        with pytest.raises(CloudCommandFailed) as exc:
            await service.open_camera_credentials()
        assert "Kamerazugang" in exc.value.message
        assert FAKE_TOKEN not in exc.value.message
        await service.stop()

    asyncio.run(body())
