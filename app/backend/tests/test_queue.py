"""Tests für die Warteschlange: Statusmaschine, Plattenfreigabe, API (Welle 4)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kobra.api import queue as queue_api
from kobra.cloud import CloudCommandFailed, CloudUnavailable
from kobra.db import Database
from kobra.demo import DemoSource
from kobra.file_service import FileLibrary
from kobra.queue import QueueService, QueueError
from kobra.schemas import (
    Ace,
    AceSlot,
    Job,
    PrinterError,
    PrinterState,
    TempValue,
    Temps,
)


class FakeBus:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def broadcast(self, event: dict[str, Any]) -> None:
        self.events.append(event)


class FakeController:
    def __init__(self) -> None:
        self.demo = DemoSource()
        self.bus = FakeBus()
        self.custom_state: PrinterState | None = None
        self.broadcasts = 0

    async def get_state(self) -> PrinterState:
        if self.custom_state is not None:
            return self.custom_state
        return self.demo.build_state()

    async def broadcast_state(self) -> None:
        self.broadcasts += 1


class WorkingCloud:
    def __init__(self) -> None:
        self.local_calls: list[tuple[str, bytes, list[int] | None]] = []
        self.cloud_calls: list[tuple[int, str, list[int] | None]] = []

    async def start_local_print(self, filename, data, slot_index_list=None):
        self.local_calls.append((filename, data, slot_index_list))

    async def start_cloud_print(self, gcode_id, filename, slot_index_list=None):
        self.cloud_calls.append((gcode_id, filename, slot_index_list))


class BrokenCloud(WorkingCloud):
    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error

    async def start_local_print(self, filename, data, slot_index_list=None):
        raise self.error

    async def start_cloud_print(self, gcode_id, filename, slot_index_list=None):
        raise self.error


def gcode_text(material: str = "PLA", grams: float = 20.0) -> str:
    paint = json.dumps(
        [{"paint_index": 0, "material_type": material, "paint_color": "#ff7a2f"}]
    )
    return "\n".join(
        [
            f"; filament used [g] = {grams}",
            f"; filament used [mm] = {round(grams * 335.0, 1)}",
            f"; filament_type = {material}",
            f"; paint_info = {paint}",
            "; layer_height = 0.2",
            "G1 X1 Y1",
            "",
        ]
    )


def make_state(
    source: str = "live",
    status: str = "idle",
    online: bool = True,
    bed: float | None = 25.0,
    error_message: str | None = None,
    with_ace: bool = False,
    loaded_slot: int | None = None,
    job_name: str | None = None,
) -> PrinterState:
    slots: list[AceSlot] = []
    if with_ace:
        slots = [
            AceSlot(
                index=index,
                present=True,
                material="PLA",
                color_hex="#ffffff",
                color_name="Weiß",
                loaded=(loaded_slot == index),
                remaining_g=500.0,
                remaining_pct=50,
                remaining_source="calculated",
            )
            for index in range(1, 5)
        ]
    ace = Ace(model="ACE Pro Gen 1", model_id=40001, slots=slots) if with_ace else None
    job = Job(filename=job_name) if job_name else None
    error = (
        PrinterError(code=None, message=error_message, active=True)
        if error_message
        else None
    )
    return PrinterState(
        source=source,  # type: ignore[arg-type]
        online=online,
        status=status,  # type: ignore[arg-type]
        job=job,
        temps=Temps(bed=TempValue(actual=bed, target=0)),
        ace=ace,
        error=error,
    )


async def _setup(settings, cloud: Any = None):
    db = Database(settings.db_path)
    await db.connect()
    lib = FileLibrary(db, settings, cloud=cloud)
    controller = FakeController()
    svc = QueueService(db, settings, controller, cloud, lib, None)
    return db, lib, controller, svc


async def _add_file(lib: FileLibrary, name: str = "Teil.gcode", **kwargs: Any) -> dict[str, Any]:
    file_dict, _ = await lib.add_upload(name, gcode_text(**kwargs).encode("latin-1"))
    return file_dict


def _ids(ov: dict[str, Any]) -> list[int]:
    return [item["id"] for item in ov["items"]]


def _item(ov: dict[str, Any], item_id: int) -> dict[str, Any]:
    for item in ov["items"]:
        if item["id"] == item_id:
            return item
    raise AssertionError(f"Item {item_id} fehlt")


# ------------------------------------------------------------------ Hinzufügen
def test_add_item_validates_deduplicates_and_suggests_loaded_slot(settings):
    async def body():
        db, lib, controller, svc = await _setup(settings)
        try:
            file_a = await _add_file(lib, "A.gcode")
            res = await svc.add_item(file_id=file_a["id"], note="  erster Auftrag  ")
            item = res["item"]
            ov = res["queue"]
            assert item["status"] == "queued"
            assert item["source"] == "local"
            assert item["filename"] == "A.gcode"
            assert item["note"] == "erster Auftrag"
            assert item["error"] is None
            # Demo lädt Slot 3 → Vorschlag für die eine Anforderung
            assert item["slot_map"] == {"0": 3}
            assert item["slot_map_complete"] is True
            assert item["required"] == [{"paint_index": 0, "material": "PLA", "grams": 20.0}]
            assert item["check"] is not None
            assert item["check"]["checked"] is True
            assert len(item["check"]["items"]) == 1
            assert item["attempts"] == 0
            assert ov["armed"] is False
            assert ov["next_id"] == item["id"]
            assert ov["demo"] is True
            assert ov["plate_max_bed_temp_c"] == 35.0
            assert controller.bus.events, "Queue-Änderung muss gebroadcastet werden"
            event = controller.bus.events[-1]
            assert event["type"] == "queue"
            assert event["data"]["queue"]["items"][0]["id"] == item["id"]

            with pytest.raises(QueueError) as exc:
                await svc.add_item(file_id=file_a["id"])
            assert exc.value.status_code == 409
            assert exc.value.message == "Dieser Auftrag ist bereits in der Warteschlange."

            with pytest.raises(QueueError) as exc:
                await svc.add_item()
            assert exc.value.status_code == 400
            assert exc.value.message == "Bitte Datei oder Cloud-Datei angeben."

            with pytest.raises(QueueError) as exc:
                await svc.add_item(file_id=file_a["id"], cloud_file_id=5)
            assert exc.value.status_code == 400

            with pytest.raises(QueueError) as exc:
                await svc.add_item(file_id=9999)
            assert exc.value.status_code == 404
            assert exc.value.message == "Datei nicht gefunden."

            with pytest.raises(QueueError) as exc:
                await svc.add_item(cloud_file_id=999)
            assert exc.value.status_code == 404
            assert "Cloud-Datei nicht gefunden" in exc.value.message

            file_b = await _add_file(lib, "B.gcode", material="PETG", grams=5.0)
            for bad_map, expected in (
                ({"0": 5}, "Ungültige Slot-Zuordnung."),
                ({"0": True}, "Ungültige Slot-Zuordnung."),
                ({"0": "x"}, "Ungültige Slot-Zuordnung."),
                ({"": 1}, "Ungültige Slot-Zuordnung."),
                ({"0": 1, "1": 1}, "Jeder Slot darf nur einmal zugeordnet werden."),
                (["nope"], "Ungültige Slot-Zuordnung."),
            ):
                with pytest.raises(QueueError) as exc:
                    await svc.add_item(file_id=file_b["id"], slot_map=bad_map)
                assert exc.value.status_code == 400
                assert exc.value.message == expected
        finally:
            await db.close()

    asyncio.run(body())


def test_add_item_rejects_unanalyzed_file_and_supports_cloud_cache(settings):
    async def body():
        db, lib, controller, svc = await _setup(settings)
        try:
            # Datei ohne Analyse (direkt eingefügt)
            file_id = await db.execute(
                """
                INSERT INTO files(filename, stored_name, size_bytes, uploaded_at, updated_at, analysis_json)
                VALUES ('Roh.gcode', 'roh.gcode', 10, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00', NULL)
                """
            )
            with pytest.raises(QueueError) as exc:
                await svc.add_item(file_id=file_id)
            assert exc.value.status_code == 400
            assert exc.value.message == "Datei ist noch nicht analysiert."

            cloud_data = {
                "cloud_file_id": 11,
                "name": "Cloud_Teil.gcode",
                "gcode_id": 901,
                "size_mb": 1.2,
                "thumbnail": None,
                "estimated_seconds": 600,
                "material": "PLA",
                "layer_height": 0.2,
                "filament_mm": 1200.0,
                "dimensions": None,
            }
            await db.execute(
                "INSERT INTO cloud_files_cache(cloud_file_id, data_json, fetched_at) VALUES (11, ?, '2026-01-01T00:00:00+00:00')",
                (json.dumps(cloud_data),),
            )
            res = await svc.add_item(cloud_file_id=11)
            item = res["item"]
            assert item["source"] == "cloud"
            assert item["cloud_file_id"] == 11
            assert item["gcode_id"] == 901
            assert item["filename"] == "Cloud_Teil.gcode"
            assert item["required"] == [
                {"paint_index": None, "material": "PLA", "grams": None, "mm": 1200.0}
            ]
            assert item["slot_map"] == {"0": 3}
            # Cloud-Prüfung rechnet mm in Gramm um
            assert item["check"] is not None
            assert item["check"]["items"][0]["required_g"] == pytest.approx(3.58, abs=0.05)
            assert item["check"]["items"][0]["available_g"] == pytest.approx(480.0)

            with pytest.raises(QueueError) as exc:
                await svc.add_item(cloud_file_id=11)
            assert exc.value.status_code == 409

            await db.execute(
                "INSERT INTO cloud_files_cache(cloud_file_id, data_json, fetched_at) VALUES (12, ?, '2026-01-01T00:00:00+00:00')",
                (json.dumps({"cloud_file_id": 12, "name": "Ohne.gcode", "gcode_id": None}),),
            )
            with pytest.raises(QueueError) as exc:
                await svc.add_item(cloud_file_id=12)
            assert exc.value.status_code == 400
            assert exc.value.message == "Cloud-Datei hat keine Gcode-ID."
        finally:
            await db.close()

    asyncio.run(body())


# ------------------------------------------------------- Statusmaschine (Demo)
def test_start_only_when_idle_while_printer_busy(settings):
    async def body():
        db, lib, controller, svc = await _setup(settings)
        try:
            # Demo startet mit laufendem Torso-Benchy → kein Start möglich
            file_a = await _add_file(lib, "A.gcode")
            added = await svc.add_item(file_id=file_a["id"])
            item_id = added["item"]["id"]
            started = await svc.arm()
            ov = started["queue"]
            assert ov["armed"] is True
            assert ov["paused"] is False
            assert _item(ov, item_id)["status"] == "queued"
            assert _item(ov, item_id)["attempts"] == 0
            assert ov["printer_ready"] is False
            assert controller.demo.build_state().job.filename == "Torso_Benchy_v3.gcode"

            # Druck abbrechen → Drucker idle, nächster Tick startet den Auftrag
            controller.demo.apply("print", {"action": "cancel", "confirm": True})
            await svc.tick()
            assert controller.demo.build_state().status == "printing"
            assert controller.demo.build_state().job.filename == "A.gcode"
            ov = await svc.overview()
            assert _item(ov, item_id)["status"] == "printing"
            assert [s.index for s in controller.demo.build_state().ace.slots if s.loaded] == [3]
        finally:
            await db.close()

    asyncio.run(body())


def test_missing_slot_map_blocks_and_update_starts(settings):
    async def body():
        db, lib, controller, svc = await _setup(settings)
        try:
            controller.demo.apply("print", {"action": "cancel", "confirm": True})
            controller.demo.apply("ace", {"action": "retract"})
            file_a = await _add_file(lib, "A.gcode")
            added = await svc.add_item(file_id=file_a["id"])
            item_id = added["item"]["id"]
            assert added["item"]["slot_map"] == {}

            await svc.arm()
            await svc.tick()
            ov = await svc.overview()
            item = _item(ov, item_id)
            assert item["status"] == "queued"
            assert item["error"] == "Kein Slot zugeordnet."
            assert item["check"]["start_error"] == "Kein Slot zugeordnet."
            assert controller.demo.build_state().status == "idle"

            updated = await svc.update_item(item_id, slot_map={"0": 2})
            assert updated["item"]["error"] is None
            assert updated["item"]["slot_map"] == {"0": 2}
            assert updated["item"]["check"].get("start_error") is None

            await svc.tick()
            state = controller.demo.build_state()
            assert state.status == "printing"
            assert state.job is not None and state.job.filename == "A.gcode"
            assert [s.index for s in state.ace.slots if s.loaded] == [2]
            ov = await svc.overview()
            item = _item(ov, item_id)
            assert item["status"] == "printing"
            assert item["attempts"] == 1
            assert item["job_ref"] == f"queue:{item_id}:1"
            assert ov["printing_id"] == item_id

            with pytest.raises(QueueError) as exc:
                await svc.update_item(item_id, slot_map={"0": 1})
            assert exc.value.status_code == 409
            assert exc.value.message == "Nur wartende Aufträge können geändert werden."
        finally:
            await db.close()

    asyncio.run(body())


def test_full_lifecycle_waiting_plate_and_manual_release(settings):
    async def body():
        db, lib, controller, svc = await _setup(settings)
        try:
            controller.demo.apply("print", {"action": "cancel", "confirm": True})
            file_a = await _add_file(lib, "A.gcode")
            file_b = await _add_file(lib, "B.gcode", material="PETG", grams=5.0)
            a = (await svc.add_item(file_id=file_a["id"]))["item"]
            b = (await svc.add_item(file_id=file_b["id"]))["item"]
            ov = (await svc.arm())["queue"]
            assert _item(ov, a["id"])["status"] == "printing"
            assert _item(ov, b["id"])["status"] == "queued"

            # Pause/Fortsetzen des Druckers spiegelt sich im Item
            controller.demo.apply("print", {"action": "pause"})
            await svc.tick()
            ov = await svc.overview()
            assert _item(ov, a["id"])["status"] == "paused"
            controller.demo.apply("print", {"action": "resume"})
            await svc.tick()
            ov = await svc.overview()
            assert _item(ov, a["id"])["status"] == "printing"

            # Demo: Druck beendet → waiting_plate, KEIN Auto-Start
            finished = await svc.simulate_finished(a["id"])
            ov = finished["queue"]
            assert _item(ov, a["id"])["status"] == "waiting_plate"
            assert _item(ov, a["id"])["ended_at"] is not None
            assert _item(ov, b["id"])["status"] == "queued"
            assert ov["waiting_plate_id"] == a["id"]
            assert ov["printing_id"] is None
            assert controller.demo.build_state().status == "finished"
            assert controller.demo.build_state().job is None

            # Weitere Ticks, arm() und resume() starten nichts
            await svc.tick()
            await svc.tick()
            await svc.arm()
            await svc.resume()
            ov = await svc.overview()
            assert _item(ov, a["id"])["status"] == "waiting_plate"
            assert _item(ov, b["id"])["status"] == "queued"
            assert controller.demo.build_state().status == "finished"

            # Falsche Bestätigung wird abgelehnt
            with pytest.raises(QueueError) as exc:
                await svc.plate_done(False)
            assert exc.value.status_code == 400
            assert exc.value.message == "Bitte bestätigen, dass die Druckplatte gereinigt ist."
            with pytest.raises(QueueError) as exc:
                await svc.plate_done(None)
            assert exc.value.status_code == 400

            # Freigabe → A erledigt, B startet
            released = await svc.plate_done(True)
            assert released["ok"] is True
            assert released["message"] == "Druckplatte freigegeben."
            assert released["done_item_id"] == a["id"]
            assert released["started_item_id"] == b["id"]
            ov = released["queue"]
            assert _item(ov, a["id"])["status"] == "done"
            assert _item(ov, b["id"])["status"] == "printing"
            assert controller.demo.build_state().status == "printing"
            assert controller.demo.build_state().job.filename == "B.gcode"

            # B endet → waiting_plate; ohne weitere Aufträge startet nichts
            ov = (await svc.simulate_finished(b["id"]))["queue"]
            assert _item(ov, b["id"])["status"] == "waiting_plate"
            final = await svc.plate_done(True)
            assert final["done_item_id"] == b["id"]
            assert final["started_item_id"] is None
            assert _item(final["queue"], b["id"])["status"] == "done"

            with pytest.raises(QueueError) as exc:
                await svc.plate_done(True)
            assert exc.value.status_code == 409
            assert exc.value.message == "Kein Auftrag wartet auf die Druckplatte."
        finally:
            await db.close()

    asyncio.run(body())


def test_cancel_and_error_fail_item_pause_queue_and_requeue(settings):
    async def body():
        db, lib, controller, svc = await _setup(settings)
        try:
            controller.demo.apply("print", {"action": "cancel", "confirm": True})
            file_a = await _add_file(lib, "A.gcode")
            file_b = await _add_file(lib, "B.gcode", material="PETG", grams=5.0)
            a = (await svc.add_item(file_id=file_a["id"]))["item"]
            b = (await svc.add_item(file_id=file_b["id"]))["item"]
            await svc.arm()
            assert (await svc.overview())["items"][0]["status"] == "printing"

            # Abbruch über die Druckersteuerung → failed + pausiert
            controller.demo.apply("print", {"action": "cancel", "confirm": True})
            await svc.tick()
            ov = await svc.overview()
            assert _item(ov, a["id"])["status"] == "failed"
            assert _item(ov, a["id"])["error"] == "Druck wurde abgebrochen oder vom Drucker beendet."
            assert _item(ov, a["id"])["ended_at"] is not None
            assert ov["paused"] is True
            assert _item(ov, b["id"])["status"] == "queued"  # kein Auto-Start

            # Erneut einreihen → ans Ende (B ist jetzt zuerst)
            requeued = await svc.requeue(a["id"])
            item_a = requeued["item"]
            assert item_a["status"] == "queued"
            assert item_a["error"] is None
            assert item_a["started_at"] is None
            assert item_a["ended_at"] is None
            assert item_a["job_ref"] is None
            assert item_a["position"] > _item(requeued["queue"], b["id"])["position"]
            assert requeued["queue"]["paused"] is True

            # Fortsetzen startet B (vorderster Auftrag)
            resumed = await svc.resume()
            ov = resumed["queue"]
            assert _item(ov, b["id"])["status"] == "printing"
            assert _item(ov, a["id"])["status"] == "queued"

            # Demo-Fehler → failed + pausiert
            ov = (await svc.simulate_failed(b["id"]))["queue"]
            assert _item(ov, b["id"])["status"] == "failed"
            assert _item(ov, b["id"])["error"] == "Simulierter Druckfehler (Demo)."
            assert ov["paused"] is True
            assert _item(ov, a["id"])["status"] == "queued"
            assert controller.demo.build_state().status == "error"

            # Laufender Auftrag kann nicht entfernt werden: Demo wieder idle setzen,
            # fortsetzen startet a.
            controller.custom_state = make_state("demo", "idle", bed=25.0)
            await svc.resume()
            ov = await svc.overview()
            assert _item(ov, a["id"])["status"] == "printing"
            with pytest.raises(QueueError) as exc:
                await svc.remove(a["id"])
            assert exc.value.status_code == 409
            assert exc.value.message == "Laufender Auftrag kann nicht entfernt werden."

            # Terminale Aufträge: entfernen und requeue-Regeln
            removed = await svc.remove(b["id"])
            assert removed["ok"] is True
            assert removed["message"] == "Auftrag entfernt."
            assert [i["id"] for i in removed["queue"]["items"]] == [a["id"]]
            with pytest.raises(QueueError) as exc:
                await svc.requeue(a["id"])
            assert exc.value.status_code == 409
            assert exc.value.message == "Dieser Auftrag kann nicht wieder eingereiht werden."
            controller.custom_state = None
        finally:
            await db.close()

    asyncio.run(body())


def test_reorder_skip_and_order_validation(settings):
    async def body():
        db, lib, controller, svc = await _setup(settings)
        try:
            controller.demo.apply("print", {"action": "cancel", "confirm": True})
            ids = []
            for name, grams in (("A.gcode", 20.0), ("B.gcode", 21.0), ("C.gcode", 22.0)):
                f = await _add_file(lib, name, grams=grams)
                ids.append((await svc.add_item(file_id=f["id"]))["item"]["id"])
            a, b, c = ids
            ov = await svc.overview()
            assert _ids(ov) == [a, b, c]
            assert ov["next_id"] == a

            with pytest.raises(QueueError) as exc:
                await svc.reorder([a, b])
            assert exc.value.status_code == 409
            assert exc.value.message == "Die Reihenfolge passt nicht zur Warteschlange."
            with pytest.raises(QueueError) as exc:
                await svc.reorder([a, b, b])
            assert exc.value.status_code == 409
            with pytest.raises(QueueError) as exc:
                await svc.reorder([a, b, 999])
            assert exc.value.status_code == 409

            ov = (await svc.reorder([c, a, b]))["queue"]
            assert _ids(ov) == [c, a, b]
            assert ov["next_id"] == c

            skipped = await svc.skip(c)
            assert _ids(skipped["queue"]) == [a, b, c]
            assert skipped["queue"]["next_id"] == a

            with pytest.raises(QueueError) as exc:
                await svc.skip(999)
            assert exc.value.status_code == 404
            assert exc.value.message == "Auftrag nicht gefunden."

            await db.execute("UPDATE queue_items SET status = 'done' WHERE id = ?", (b,))
            with pytest.raises(QueueError) as exc:
                await svc.skip(b)
            assert exc.value.status_code == 409
            assert exc.value.message == "Nur wartende Aufträge können übersprungen werden."
            # Nur queued-IDs sind erlaubt (b ist done)
            with pytest.raises(QueueError) as exc:
                await svc.reorder([a, b, c])
            assert exc.value.status_code == 409
        finally:
            await db.close()

    asyncio.run(body())


def test_successful_plate_done_without_queue_start_does_not_arm_next(settings):
    async def body():
        db, lib, controller, svc = await _setup(settings)
        try:
            controller.demo.apply("print", {"action": "cancel", "confirm": True})
            file_a = await _add_file(lib, "A.gcode")
            file_b = await _add_file(lib, "B.gcode", material="PETG", grams=5.0)
            a = (await svc.add_item(file_id=file_a["id"]))["item"]
            b = (await svc.add_item(file_id=file_b["id"]))["item"]
            await svc.arm()
            await svc.simulate_finished(a["id"])
            # Warteschlange anhalten (laufender Druck bleibt, hier schon beendet)
            stopped = await svc.disarm()
            assert stopped["queue"]["armed"] is False
            released = await svc.plate_done(True)
            assert released["done_item_id"] == a["id"]
            assert released["started_item_id"] is None
            assert _item(released["queue"], b["id"])["status"] == "queued"
            assert controller.demo.build_state().status == "finished"

            # arm() ohne queued-Aufträge → 409
            await db.execute("UPDATE queue_items SET status = 'done' WHERE id = ?", (b["id"],))
            with pytest.raises(QueueError) as exc:
                await svc.arm()
            assert exc.value.status_code == 409
            assert exc.value.message == "Keine Aufträge in der Warteschlange."
        finally:
            await db.close()

    asyncio.run(body())


# ------------------------------------------------------ Plattenfreigabe-Wächter
def test_plate_done_guards_bed_temperature_and_printer_state(settings):
    async def body():
        db, lib, controller, svc = await _setup(settings)
        try:
            file_a = await _add_file(lib, "A.gcode")
            item = (await svc.add_item(file_id=file_a["id"]))["item"]
            # Ohne waiting_plate-Item
            with pytest.raises(QueueError) as exc:
                await svc.plate_done(True)
            assert exc.value.status_code == 409
            assert exc.value.message == "Kein Auftrag wartet auf die Druckplatte."
            await db.execute(
                "UPDATE queue_items SET status = 'waiting_plate' WHERE id = ?",
                (item["id"],),
            )

            # Zu heiß
            controller.custom_state = make_state("demo", "finished", bed=60.0)
            with pytest.raises(QueueError) as exc:
                await svc.plate_done(True)
            assert exc.value.status_code == 409
            assert exc.value.message == "Druckplatte noch zu heiß (60 °C, maximal 35 °C)."

            # Bett-Temperatur unbekannt
            controller.custom_state = make_state("demo", "finished", bed=None)
            with pytest.raises(QueueError) as exc:
                await svc.plate_done(True)
            assert exc.value.status_code == 409
            assert exc.value.message == "Bett-Temperatur unbekannt – Freigabe nicht möglich."

            # Druck läuft noch
            controller.custom_state = make_state("live", "printing", bed=25.0)
            with pytest.raises(QueueError) as exc:
                await svc.plate_done(True)
            assert exc.value.status_code == 409
            assert exc.value.message == "Drucker ist nicht bereit: Druck läuft noch."

            # Aktiver Fehler
            controller.custom_state = make_state(
                "live", "idle", bed=25.0, error_message="Motorfehler"
            )
            with pytest.raises(QueueError) as exc:
                await svc.plate_done(True)
            assert exc.value.status_code == 409
            assert exc.value.message == "Drucker ist nicht bereit: Motorfehler."

            # Offline
            controller.custom_state = make_state("live", "idle", bed=25.0, online=False)
            with pytest.raises(QueueError) as exc:
                await svc.plate_done(True)
            assert exc.value.status_code == 409
            assert exc.value.message == "Drucker ist nicht bereit: Drucker ist offline."

            # Item bleibt waiting_plate
            ov = await svc.overview()
            assert _item(ov, item["id"])["status"] == "waiting_plate"

            # Grenzwert: 35 °C ist erlaubt (nicht > 35); Start ohne arm bleibt aus
            controller.custom_state = make_state("live", "idle", bed=35.0)
            released = await svc.plate_done(True)
            assert released["done_item_id"] == item["id"]
            assert released["started_item_id"] is None
        finally:
            await db.close()

    asyncio.run(body())


def test_plate_done_allows_stale_job_on_finished_and_idle(settings):
    """Live-Telemetrie lässt latest_project oft auch nach Druckende stehen."""

    async def body():
        db, lib, controller, svc = await _setup(settings)
        try:
            file_a = await _add_file(lib, "A.gcode")
            item = (await svc.add_item(file_id=file_a["id"]))["item"]
            await db.execute(
                "UPDATE queue_items SET status = 'waiting_plate' WHERE id = ?",
                (item["id"],),
            )
            for status in ("finished", "idle"):
                if status == "idle":
                    await db.execute(
                        "UPDATE queue_items SET status = 'waiting_plate' WHERE id = ?",
                        (item["id"],),
                    )
                controller.custom_state = make_state(
                    "live", status, bed=30.0, job_name="Fertig.gcode"
                )
                assert (await svc.overview())["printer_ready"] is True
                released = await svc.plate_done(True)
                assert released["done_item_id"] == item["id"]
                assert released["started_item_id"] is None
                ov = await svc.overview()
                assert _item(ov, item["id"])["status"] == "done"
        finally:
            await db.close()

    asyncio.run(body())


# --------------------------------------------------------------- Live / Cloud
def test_live_cloud_start_failure_and_success_with_slot_list(settings):
    async def body():
        working = WorkingCloud()
        db, lib, controller, svc = await _setup(settings, cloud=working)
        try:
            controller.custom_state = make_state("live", "idle", bed=25.0, with_ace=False)
            file_a = await _add_file(lib, "Live.gcode")
            a = (await svc.add_item(file_id=file_a["id"], slot_map={"0": 2}))["item"]
            armed = await svc.arm()
            ov = armed["queue"]
            assert _item(ov, a["id"])["status"] == "printing"
            assert len(working.local_calls) == 1
            name, data, slot_list = working.local_calls[0]
            assert name == "Live.gcode"
            assert data.startswith(b"; filament used [g] = 20.0")
            # Ohne ACE in der Telemetrie keine Slot-Liste an die Bibliothek
            assert slot_list is None

            # Druck läuft → Item bleibt printing; finished → waiting_plate
            controller.custom_state = make_state(
                "live", "printing", bed=60.0, job_name="Live.gcode"
            )
            await svc.tick()
            assert _item(await svc.overview(), a["id"])["status"] == "printing"
            controller.custom_state = make_state("live", "finished", bed=30.0)
            await svc.tick()
            assert _item(await svc.overview(), a["id"])["status"] == "waiting_plate"

            # Mit ACE: Slot 3 → 0-basierte Liste [2]
            controller.custom_state = make_state(
                "live", "finished", bed=30.0, with_ace=True, loaded_slot=3
            )
            file_b = await _add_file(lib, "MitAce.gcode", grams=25.0)
            b = (await svc.add_item(file_id=file_b["id"], slot_map={"0": 3}))["item"]
            released = await svc.plate_done(True)
            assert released["done_item_id"] == a["id"]
            assert released["started_item_id"] == b["id"]
            assert working.local_calls[-1][2] == [2]
            assert working.local_calls[-1][0] == "MitAce.gcode"
        finally:
            await db.close()

    asyncio.run(body())


def test_live_cloud_errors_fail_item_and_pause(settings):
    async def body():
        broken = BrokenCloud(CloudUnavailable("Keine Verbindung zur Anycubic Cloud."))
        db, lib, controller, svc = await _setup(settings, cloud=broken)
        try:
            controller.custom_state = make_state("live", "idle", bed=25.0)
            file_a = await _add_file(lib, "Live.gcode")
            a = (await svc.add_item(file_id=file_a["id"], slot_map={"0": 1}))["item"]
            ov = (await svc.arm())["queue"]
            item = _item(ov, a["id"])
            assert item["status"] == "failed"
            assert item["error"] == "Keine Verbindung zur Anycubic Cloud."
            assert item["attempts"] == 1
            assert item["ended_at"] is not None
            assert ov["paused"] is True

            # Cloud-Datei-Auftrag: Fehler der Bibliothek wird deutsch übernommen
            broken.error = CloudCommandFailed(
                "Die Datei enthält keine Materialzuordnung (paint_info) für den ACE."
            )
            await db.execute(
                "INSERT INTO cloud_files_cache(cloud_file_id, data_json, fetched_at) VALUES (21, ?, '2026-01-01T00:00:00+00:00')",
                (
                    json.dumps(
                        {
                            "cloud_file_id": 21,
                            "name": "Cloud.gcode",
                            "gcode_id": 777,
                            "material": "PLA",
                            "filament_mm": 1000.0,
                        }
                    ),
                ),
            )
            c = (await svc.add_item(cloud_file_id=21, slot_map={"0": 2}))["item"]
            await svc.resume()  # startet Cloud-Auftrag → Fehler
            ov = await svc.overview()
            item_c = _item(ov, c["id"])
            assert item_c["status"] == "failed"
            assert item_c["error"] == "Die Datei enthält keine Materialzuordnung (paint_info) für den ACE."
            assert ov["paused"] is True
        finally:
            await db.close()

    asyncio.run(body())


def test_live_cloud_print_start_passes_gcode_id_and_errors_without_cloud(settings):
    async def body():
        working = WorkingCloud()
        db, lib, controller, svc = await _setup(settings, cloud=working)
        try:
            controller.custom_state = make_state(
                "live", "idle", bed=25.0, with_ace=True, loaded_slot=1
            )
            await db.execute(
                "INSERT INTO cloud_files_cache(cloud_file_id, data_json, fetched_at) VALUES (31, ?, '2026-01-01T00:00:00+00:00')",
                (
                    json.dumps(
                        {
                            "cloud_file_id": 31,
                            "name": "Cloud.gcode",
                            "gcode_id": 888,
                            "material": "PLA",
                            "filament_mm": 1000.0,
                        }
                    ),
                ),
            )
            c = (await svc.add_item(cloud_file_id=31, slot_map={"0": 4}))["item"]
            await svc.arm()
            assert working.cloud_calls == [(888, "Cloud.gcode", [3])]
            assert _item(await svc.overview(), c["id"])["status"] == "printing"
        finally:
            await db.close()

    asyncio.run(body())


def test_live_without_cloud_fails_item(settings):
    async def body():
        db, lib, controller, svc = await _setup(settings, cloud=None)
        try:
            controller.custom_state = make_state("live", "idle", bed=25.0)
            f = await _add_file(lib, "OhneCloud.gcode", grams=33.0)
            it = (await svc.add_item(file_id=f["id"], slot_map={"0": 1}))["item"]
            await svc.arm()
            ov = await svc.overview()
            assert _item(ov, it["id"])["status"] == "failed"
            assert _item(ov, it["id"])["error"] == "Keine Verbindung zur Anycubic Cloud."
            assert ov["paused"] is True
        finally:
            await db.close()

    asyncio.run(body())


# ----------------------------------------------------- Neustart / Unerreichbar
def test_unreachable_printer_fails_after_timeout(settings, monkeypatch):
    async def body():
        db, lib, controller, svc = await _setup(settings)
        try:
            controller.demo.apply("print", {"action": "cancel", "confirm": True})
            file_a = await _add_file(lib, "A.gcode")
            a = (await svc.add_item(file_id=file_a["id"]))["item"]
            await svc.arm()
            assert _item(await svc.overview(), a["id"])["status"] == "printing"

            controller.custom_state = make_state("demo", "offline", online=False, bed=None)
            await svc.tick()
            ov = await svc.overview()
            assert _item(ov, a["id"])["status"] == "printing"  # noch nicht gewertet
            assert ov["paused"] is False

            # Zeit künstlich vorspulen (60 s vergangen)
            svc._unreachable_since[a["id"]] -= 61.0
            await svc.tick()
            ov = await svc.overview()
            item = _item(ov, a["id"])
            assert item["status"] == "failed"
            assert item["error"] == "Drucker war nicht mehr erreichbar."
            assert ov["paused"] is True
        finally:
            await db.close()

    asyncio.run(body())


def test_restart_safety_with_persisted_printing_item(settings):
    async def body():
        db, lib, controller, svc = await _setup(settings)
        try:
            file_a = await _add_file(lib, "A.gcode")
            a = (await svc.add_item(file_id=file_a["id"]))["item"]
            await db.execute(
                "UPDATE queue_items SET status = 'printing', attempts = 1, job_ref = ? WHERE id = ?",
                (f"queue:{a['id']}:1", a["id"]),
            )

            # Neuer Service (Neustart), Drucker fertig → waiting_plate, kein Auto-Start
            controller.custom_state = make_state("demo", "finished", bed=30.0)
            svc2 = QueueService(db, settings, controller, None, lib, None)
            await svc2.tick()
            ov = await svc2.overview()
            assert _item(ov, a["id"])["status"] == "waiting_plate"
            assert ov["waiting_plate_id"] == a["id"]

            # Neustart während Druck läuft → bleibt printing
            await db.execute(
                "UPDATE queue_items SET status = 'printing' WHERE id = ?", (a["id"],)
            )
            controller.custom_state = make_state(
                "live", "printing", bed=60.0, job_name="A.gcode"
            )
            svc3 = QueueService(db, settings, controller, None, lib, None)
            await svc3.tick()
            assert _item(await svc3.overview(), a["id"])["status"] == "printing"

            # Neustart, Drucker idle (z. B. Abbruch während Ausfall) → failed + pausiert
            controller.custom_state = make_state("demo", "idle", bed=25.0)
            svc4 = QueueService(db, settings, controller, None, lib, None)
            await svc4.tick()
            ov = await svc4.overview()
            assert _item(ov, a["id"])["status"] == "failed"
            assert _item(ov, a["id"])["error"] == "Druck wurde abgebrochen oder vom Drucker beendet."
            assert ov["paused"] is True
        finally:
            await db.close()

    asyncio.run(body())


# ----------------------------------------------------------------------- API
def _api_app(svc: QueueService) -> FastAPI:
    app = FastAPI()
    app.include_router(queue_api.router)
    app.state.queue = svc
    return app


def test_queue_api_endpoints(settings):
    db = Database(settings.db_path)
    asyncio.run(db.connect())
    lib = FileLibrary(db, settings)
    controller = FakeController()
    svc = QueueService(db, settings, controller, None, lib, None)

    async def seed():
        f1 = await _add_file(lib, "A.gcode")
        f2 = await _add_file(lib, "B.gcode", grams=22.0)
        return f1["id"], f2["id"]

    try:
        file_a, file_b = asyncio.run(seed())
        controller.custom_state = make_state("live", "idle", bed=25.0)
        client = TestClient(_api_app(svc))

        # Leere Warteschlange
        empty = client.get("/api/queue")
        assert empty.status_code == 200
        assert empty.json()["items"] == []
        assert empty.json()["armed"] is False

        started_empty = client.post("/api/queue/start")
        assert started_empty.status_code == 409
        assert started_empty.json()["detail"] == "Keine Aufträge in der Warteschlange."

        # Fehlerfälle beim Hinzufügen
        bad = client.post("/api/queue/items", json={})
        assert bad.status_code == 400
        assert bad.json()["detail"] == "Bitte Datei oder Cloud-Datei angeben."
        missing = client.post("/api/queue/items", json={"file_id": 999})
        assert missing.status_code == 404
        assert missing.json()["detail"] == "Datei nicht gefunden."

        added = client.post(
            "/api/queue/items", json={"file_id": file_a, "slot_map": {"0": 1}}
        )
        assert added.status_code == 201
        item_a = added.json()["item"]
        assert item_a["slot_map"] == {"0": 1}
        dup = client.post("/api/queue/items", json={"file_id": file_a})
        assert dup.status_code == 409
        assert dup.json()["detail"] == "Dieser Auftrag ist bereits in der Warteschlange."

        added_b = client.post(
            "/api/queue/items", json={"file_id": file_b, "slot_map": {"0": 2}}
        )
        assert added_b.status_code == 201
        item_b = added_b.json()["item"]

        # Ändern
        updated = client.put(
            f"/api/queue/items/{item_a['id']}", json={"slot_map": {"0": 4}}
        )
        assert updated.status_code == 200
        assert updated.json()["item"]["slot_map"] == {"0": 4}
        bad_map = client.put(
            f"/api/queue/items/{item_a['id']}", json={"slot_map": {"0": 9}}
        )
        assert bad_map.status_code == 400
        assert bad_map.json()["detail"] == "Ungültige Slot-Zuordnung."

        # Reihenfolge und Überspringen
        ordered = client.put("/api/queue/order", json={"ids": [item_b["id"], item_a["id"]]})
        assert ordered.status_code == 200
        assert [i["id"] for i in ordered.json()["queue"]["items"]] == [item_b["id"], item_a["id"]]
        bad_order = client.put("/api/queue/order", json={"ids": [item_a["id"]]})
        assert bad_order.status_code == 409
        skipped = client.post(f"/api/queue/items/{item_b['id']}/skip")
        assert skipped.status_code == 200
        assert [i["id"] for i in skipped.json()["queue"]["items"]] == [item_a["id"], item_b["id"]]

        # Pausieren / Fortsetzen / Start / Stopp
        assert client.post("/api/queue/pause").json()["queue"]["paused"] is True
        assert client.post("/api/queue/resume").json()["queue"]["paused"] is False
        stopped = client.post("/api/queue/stop")
        assert stopped.status_code == 200
        assert stopped.json()["queue"]["armed"] is False

        # Demo-Endpunkte sind live gesperrt
        sim = client.post(f"/api/queue/items/{item_a['id']}/simulate-finished")
        assert sim.status_code == 403
        assert sim.json()["detail"] == "Nur im Demo-Modus verfügbar."

        # Plattenfreigabe
        no_confirm = client.post("/api/queue/plate-done", json={"confirm": False})
        assert no_confirm.status_code == 400
        assert no_confirm.json()["detail"] == "Bitte bestätigen, dass die Druckplatte gereinigt ist."
        no_waiting = client.post("/api/queue/plate-done", json={"confirm": True})
        assert no_waiting.status_code == 409
        assert no_waiting.json()["detail"] == "Kein Auftrag wartet auf die Druckplatte."

        # Demo: Auftrag wird nicht gedruckt → simulate 409
        controller.custom_state = None
        not_printing = client.post(f"/api/queue/items/{item_a['id']}/simulate-finished")
        assert not_printing.status_code == 409
        assert not_printing.json()["detail"] == "Dieser Auftrag wird nicht gedruckt."

        # Entfernen
        removed = client.delete(f"/api/queue/items/{item_b['id']}")
        assert removed.status_code == 200
        assert removed.json()["ok"] is True
        assert removed.json()["message"] == "Auftrag entfernt."
        removed_again = client.delete(f"/api/queue/items/{item_b['id']}")
        assert removed_again.status_code == 404
        assert removed_again.json()["detail"] == "Auftrag nicht gefunden."
    finally:
        asyncio.run(db.close())


def test_queue_api_without_service_returns_503():
    app = FastAPI()
    app.include_router(queue_api.router)
    client = TestClient(app)
    assert client.get("/api/queue").status_code == 503
