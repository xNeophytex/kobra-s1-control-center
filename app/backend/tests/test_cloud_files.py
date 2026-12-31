"""Tests für die Cloud-Erweiterungen der Welle 4 (Dateien/Druckstart).

Kein Netzwerk: Ein Fake-API-Objekt hängt direkt im aktiven Run des
AnycubicService. Geprüft werden _require_cloud (REST ohne MQTT), die
Feldabbildung der Cloud-Dateien, Fehlerübersetzungen und die Aufrufparameter
der Druckstart-Funktionen.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from kobra.cloud import (
    AnycubicService,
    CloudCommandFailed,
    CloudSnapshot,
    CloudUnavailable,
    _Run,
)


class FakeAPIError(Exception):
    pass


class FakeCloudFile:
    def __init__(self, file_id: int, **overrides: Any) -> None:
        self.id = file_id
        self.old_filename = overrides.get("old_filename", f"Teil_{file_id}.gcode")
        self.gcode_id = overrides.get("gcode_id", 900 + file_id)
        self.size_mb = overrides.get("size_mb", 2.5)
        self.thumbnail = overrides.get("thumbnail", "https://example.invalid/t.png")
        self.estimate = overrides.get("estimate", 3600)
        self.material_name = overrides.get("material_name", "PLA")
        self.layer_height = overrides.get("layer_height", 0.2)
        self.supplies_usage = overrides.get("supplies_usage", 4200)
        self.dimensions = overrides.get("dimensions", {"x": 10.0, "y": 20.0, "z": 30.0})
        self.raise_on_get = overrides.get("raise_on_get")


class FakeAPI:
    def __init__(self) -> None:
        self.files: list[Any] = [
            FakeCloudFile(1),
            FakeCloudFile(2, old_filename=None, gcode_id=None, thumbnail=None),
            SimpleNamespace(id=3, old_filename="Schlicht.gcode"),  # fehlende Attribute
        ]
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.upload_result: Any = 555
        self.delete_result: Any = True
        self.start_result: Any = SimpleNamespace(order_msg_id="order-1")
        self.raise_on: str | None = None
        self.raise_error: Exception | None = None

    def _maybe_raise(self, name: str) -> None:
        if self.raise_on == name and self.raise_error is not None:
            raise self.raise_error
        if self.raise_on == name:
            raise FakeAPIError("kaputt")

    async def get_user_cloud_files(self, page: int = 1, limit: int = 10):
        self.calls.append(("get_user_cloud_files", {"page": page, "limit": limit}))
        self._maybe_raise("get_user_cloud_files")
        return self.files

    async def upload_file_to_cloud(self, **kwargs: Any):
        self.calls.append(("upload_file_to_cloud", kwargs))
        self._maybe_raise("upload_file_to_cloud")
        return self.upload_result

    async def delete_file_from_cloud(self, file_id: int):
        self.calls.append(("delete_file_from_cloud", {"file_id": file_id}))
        self._maybe_raise("delete_file_from_cloud")
        return self.delete_result

    async def print_and_upload_no_cloud_save(self, **kwargs: Any):
        self.calls.append(("print_and_upload_no_cloud_save", kwargs))
        self._maybe_raise("print_and_upload_no_cloud_save")
        return self.start_result

    async def print_with_cloud_gcode_id(self, **kwargs: Any):
        self.calls.append(("print_with_cloud_gcode_id", kwargs))
        self._maybe_raise("print_with_cloud_gcode_id")
        return self.start_result


def _service(
    api: Any | None = None,
    *,
    printer: Any = "printer-obj",
    state: str = "ok",
    mqtt: str = "disconnected",
) -> tuple[AnycubicService, Any]:
    service = AnycubicService()
    run = _Run("test-token")
    run.api = api
    run.printer = printer
    run.loop = asyncio.get_running_loop()
    service._run = run
    service._snapshot = CloudSnapshot(state=state, mqtt=mqtt, epoch=1)
    return service, run


def test_list_cloud_files_maps_fields_without_mqtt():
    api = FakeAPI()

    async def body():
        service, _ = _service(api, mqtt="disconnected")
        files = await service.list_cloud_files(page=1, limit=50)
        assert api.calls[0] == ("get_user_cloud_files", {"page": 1, "limit": 50})
        assert len(files) == 3
        first = files[0]
        assert first == {
            "cloud_file_id": 1,
            "name": "Teil_1.gcode",
            "gcode_id": 901,
            "size_mb": 2.5,
            "thumbnail": "https://example.invalid/t.png",
            "estimated_seconds": 3600,
            "material": "PLA",
            "layer_height": 0.2,
            "filament_mm": 4200.0,
            "dimensions": [10.0, 20.0, 30.0],
        }
        second = files[1]
        assert second["name"] == "Unbenannt"
        assert second["gcode_id"] is None
        assert second["thumbnail"] is None
        # Schlichtes Objekt: fehlende Attribute bleiben None
        third = files[2]
        assert third["cloud_file_id"] == 3
        assert third["gcode_id"] is None
        assert third["size_mb"] is None
        assert third["dimensions"] is None
        assert third["filament_mm"] is None

    asyncio.run(body())


def test_require_cloud_rules_and_mapping_edges():
    api = FakeAPI()
    api.files = [FakeCloudFile(4, dimensions=[1.0, 2.0, 3.0])]

    async def body():
        service, run = _service(api, state="ok", mqtt="off")
        files = await service.list_cloud_files()
        assert files[0]["dimensions"] == [1.0, 2.0, 3.0]
        assert service._map_cloud_file(SimpleNamespace(id=None)) is None

        service._snapshot = CloudSnapshot(state="checking", mqtt="off")
        with pytest.raises(CloudUnavailable):
            await service.list_cloud_files()

        service._snapshot = CloudSnapshot(state="ok", mqtt="off")
        run.stopping = True
        with pytest.raises(CloudUnavailable):
            await service.list_cloud_files()

        service2, run2 = _service(api)
        run2.api = None
        with pytest.raises(CloudUnavailable):
            await service2.upload_file_to_cloud("a.gcode", b"x")

    asyncio.run(body())


def test_list_errors_and_upload_delete():
    api = FakeAPI()

    async def body():
        service, _ = _service(api)
        api.raise_on = "get_user_cloud_files"
        with pytest.raises(CloudCommandFailed) as exc:
            await service.list_cloud_files()
        assert exc.value.message == "Cloud-Bibliothek konnte nicht geladen werden."
        api.raise_on = None

        fid = await service.upload_file_to_cloud("Test.gcode", b"G1 X1\n")
        assert fid == 555
        call = api.calls[-1]
        assert call[0] == "upload_file_to_cloud"
        assert call[1]["file_name"] == "Test.gcode"
        assert call[1]["file_bytes"] == b"G1 X1\n"

        api.upload_result = "keine-id"
        with pytest.raises(CloudCommandFailed) as exc:
            await service.upload_file_to_cloud("Test.gcode", b"x")
        assert exc.value.message == "Cloud-Upload fehlgeschlagen."

        api.upload_result = 7
        api.raise_on = "upload_file_to_cloud"
        with pytest.raises(CloudCommandFailed) as exc:
            await service.upload_file_to_cloud("Test.gcode", b"x")
        assert exc.value.message == "Cloud-Upload fehlgeschlagen."
        api.raise_on = None

        await service.delete_cloud_file(42)
        assert api.calls[-1] == ("delete_file_from_cloud", {"file_id": 42})

        api.delete_result = False
        with pytest.raises(CloudCommandFailed) as exc:
            await service.delete_cloud_file(42)
        assert exc.value.message == "Cloud-Datei konnte nicht gelöscht werden."

        api.raise_on = "delete_file_from_cloud"
        with pytest.raises(CloudCommandFailed) as exc:
            await service.delete_cloud_file(42)
        assert exc.value.message == "Cloud-Datei konnte nicht gelöscht werden."

    asyncio.run(body())


def test_start_local_print_parameters_and_errors():
    api = FakeAPI()

    async def body():
        service, _ = _service(api)
        await service.start_local_print("Teil.gcode", b"G1", [2, 0])
        name, kwargs = api.calls[-1]
        assert name == "print_and_upload_no_cloud_save"
        assert kwargs["printer"] == "printer-obj"
        assert kwargs["file_name"] == "Teil.gcode"
        assert kwargs["file_bytes"] == b"G1"
        assert kwargs["slot_index_list"] == [2, 0]

        # Kein ACE → None bleibt erlaubt
        await service.start_local_print("Teil.gcode", b"G1", None)
        assert api.calls[-1][1]["slot_index_list"] is None

        # Bibliotheksfehler mit bekannter Meldung → Deutsch
        api.raise_on = "print_and_upload_no_cloud_save"
        api.raise_error = FakeAPIError("Must supply a slot list when using ACE.")
        with pytest.raises(CloudCommandFailed) as exc:
            await service.start_local_print("Teil.gcode", b"G1", None)
        assert exc.value.message == "Für den ACE muss jedem Material ein Slot zugeordnet sein."

        api.raise_error = FakeAPIError("2 slots supplied but 3 materials found in gcode file.")
        with pytest.raises(CloudCommandFailed) as exc:
            await service.start_local_print("Teil.gcode", b"G1", [0, 1])
        assert "Anzahl der Slots" in exc.value.message

        api.raise_error = FakeAPIError("irgendwas anderes")
        with pytest.raises(CloudCommandFailed) as exc:
            await service.start_local_print("Teil.gcode", b"G1", [0])
        assert exc.value.message == "Druck konnte nicht gestartet werden."
        api.raise_on = None

        # Antwort ohne Auftrags-ID → Fehler
        api.start_result = SimpleNamespace(order_msg_id=None)
        with pytest.raises(CloudCommandFailed) as exc:
            await service.start_local_print("Teil.gcode", b"G1", [0])
        assert exc.value.message == "Druck konnte nicht gestartet werden."
        api.start_result = SimpleNamespace(order_msg_id="None")
        with pytest.raises(CloudCommandFailed):
            await service.start_local_print("Teil.gcode", b"G1", [0])
        api.start_result = None
        with pytest.raises(CloudCommandFailed):
            await service.start_local_print("Teil.gcode", b"G1", [0])

        # Kein Drucker
        service_no_printer, _ = _service(api, printer=None)
        with pytest.raises(CloudCommandFailed) as exc:
            await service_no_printer.start_local_print("Teil.gcode", b"G1", [0])
        assert exc.value.message == "Kein Drucker gefunden."

    asyncio.run(body())


def test_start_cloud_print_parameters_and_errors():
    api = FakeAPI()

    async def body():
        service, _ = _service(api)
        await service.start_cloud_print(4711, "Cloud.gcode", [3])
        name, kwargs = api.calls[-1]
        assert name == "print_with_cloud_gcode_id"
        assert kwargs == {
            "printer": "printer-obj",
            "gcode_id": 4711,
            "slot_index_list": [3],
            "file_name": "Cloud.gcode",
        }

        api.raise_on = "print_with_cloud_gcode_id"
        api.raise_error = FakeAPIError("No ACE found for slot list.")
        with pytest.raises(CloudCommandFailed) as exc:
            await service.start_cloud_print(4711, "Cloud.gcode", [0])
        assert "keinen ACE" in exc.value.message

        api.raise_error = FakeAPIError("Failed to fetch project gcode data.")
        with pytest.raises(CloudCommandFailed) as exc:
            await service.start_cloud_print(4711, "Cloud.gcode", [0])
        assert "Projektdaten" in exc.value.message

        api.raise_on = None
        api.start_result = SimpleNamespace(order_msg_id="order-9")
        await service.start_cloud_print(4711, "Cloud.gcode", None)
        assert api.calls[-1][1]["slot_index_list"] is None

    asyncio.run(body())
