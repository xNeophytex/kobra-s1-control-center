"""Tests für den Geschichtsdienst (Welle 5, Agent 10)."""

from __future__ import annotations

import asyncio
import json

import pytest

from kobra.db import Database
from kobra.file_service import FileLibrary
from kobra.history import HistoryError, HistoryService
from kobra.queue import QueueError, QueueService
from kobra.schemas import PrinterState

NOW_START = "2026-12-29T10:00:00+00:00"
NOW_END = "2026-12-29T10:30:00+00:00"


class FakeQueue:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.error: Exception | None = None

    async def add_item(self, file_id=None, cloud_file_id=None, slot_map=None, note=None):
        self.calls.append(
            {
                "file_id": file_id,
                "cloud_file_id": cloud_file_id,
                "slot_map": slot_map,
                "note": note,
            }
        )
        if self.error is not None:
            raise self.error
        return {
            "item": {"id": 99, "filename": "Teil.gcode", "status": "queued"},
            "queue": {"items": []},
        }


class FakeBus:
    def __init__(self) -> None:
        self.events: list[dict] = []

    async def broadcast(self, event: dict) -> None:
        self.events.append(event)


class FakeController:
    def __init__(self) -> None:
        self.bus = FakeBus()
        self.broadcasts = 0

    async def get_state(self) -> PrinterState:
        return PrinterState(source="live", online=True, status="idle")

    async def broadcast_state(self) -> None:
        self.broadcasts += 1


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


async def add_job(
    db,
    job_ref: str,
    *,
    status: str = "finished",
    source: str = "live",
    filename: str | None = "Teil.gcode",
    started_at: str = NOW_START,
    ended_at: str | None = NOW_END,
    progress_pct: float | None = 100.0,
    supplies_usage_mm: float | None = 6700.0,
    attributed_json: str | None = "[]",
    note: str | None = None,
    error_code: int | None = None,
    error_message: str | None = None,
) -> None:
    await db.execute(
        "INSERT INTO job_tracking(job_ref, source, filename, status, progress_pct, "
        "started_at, ended_at, supplies_usage_mm, attributed_json, note, error_code, "
        "error_message, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            job_ref,
            source,
            filename,
            status,
            progress_pct,
            started_at,
            ended_at,
            supplies_usage_mm,
            attributed_json,
            note,
            error_code,
            error_message,
            NOW_END,
        ),
    )


async def add_spool(
    db,
    code: str = "SP-1",
    *,
    material: str | None = "PLA",
    color_name: str | None = "Orange",
    color_hex: str | None = "#ff7a2f",
    manufacturer: str | None = "Anycubic",
) -> int:
    return await db.execute(
        "INSERT INTO spools(code, material, color_name, color_hex, manufacturer, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (code, material, color_name, color_hex, manufacturer, NOW_START, NOW_START),
    )


async def add_usage(
    db,
    job_ref: str,
    *,
    spool_id: int | None = None,
    slot_index: int = 1,
    grams: float = 10.0,
    cost_eur: float | None = 0.25,
    material: str | None = "PLA",
) -> int:
    return await db.execute(
        "INSERT INTO spool_usage(spool_id, slot_index, grams, cost_eur, material, "
        "source, job_ref, note, created_at) VALUES (?, ?, ?, ?, ?, 'job', ?, NULL, ?)",
        (spool_id, slot_index, grams, cost_eur, material, job_ref, NOW_END),
    )


async def add_file(
    db,
    filename: str,
    *,
    stored_name: str | None = None,
    analysis_json: str | None = '{"ok": true}',
    preview_name: str | None = None,
) -> int:
    stored = stored_name or f"stored-{filename}"
    return await db.execute(
        "INSERT INTO files(filename, stored_name, size_bytes, uploaded_at, updated_at, "
        "analysis_json, preview_name) VALUES (?, ?, 10, ?, ?, ?, ?)",
        (filename, stored, NOW_START, NOW_START, analysis_json, preview_name),
    )


async def add_queue_item(
    db,
    job_ref: str,
    *,
    source: str = "local",
    file_id: int | None = None,
    cloud_file_id: int | None = None,
    filename: str = "Teil.gcode",
    slot_map_json: str | None = '{"0": 2}',
    note: str | None = "Auftragsnotiz",
    status: str = "done",
) -> int:
    return await db.execute(
        "INSERT INTO queue_items(position, source, file_id, cloud_file_id, filename, "
        "status, slot_map_json, note, created_at, job_ref, ended_at) "
        "VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            source,
            file_id,
            cloud_file_id,
            filename,
            status,
            slot_map_json,
            note,
            NOW_START,
            job_ref,
            NOW_END,
        ),
    )


async def add_cloud_cache(db, cloud_file_id: int, data: dict) -> None:
    await db.execute(
        "INSERT INTO cloud_files_cache(cloud_file_id, data_json, fetched_at) VALUES (?, ?, ?)",
        (cloud_file_id, json.dumps(data), NOW_START),
    )


def test_sync_copies_terminal_jobs_with_usage_and_errors(settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            spool_id = await add_spool(db)
            await add_job(
                db,
                "live:done",
                filename="Teil.gcode",
                attributed_json=json.dumps(
                    [{"slot": 1, "booked": True, "grams": 10.0}]
                ),
            )
            await add_usage(db, "live:done", spool_id=spool_id, slot_index=1, grams=10.0, cost_eur=0.25)
            await add_usage(db, "live:done", spool_id=spool_id, slot_index=2, grams=5.0, cost_eur=None)
            await add_job(
                db,
                "live:fail",
                status="failed",
                filename="Kaputt.gcode",
                error_code=11503,
                error_message="ACE Fehler",
                attributed_json="kein json",
                started_at="2026-12-29T11:00:00+00:00",
                ended_at="2026-12-29T11:10:00+00:00",
            )
            # laufender Job wird nicht übernommen
            await add_job(
                db, "live:running", status="running", ended_at=None, filename="Läuft.gcode"
            )
            await add_job(
                db,
                "live:tracked",
                status="tracked",
                filename="Nur.gcode",
                started_at="2026-12-29T09:00:00+00:00",
                ended_at=None,
                supplies_usage_mm=None,
            )

            svc = HistoryService(db, settings)
            assert await svc.sync() == 3
            assert await svc.sync() == 0
            count = await db.fetchone("SELECT COUNT(*) AS c FROM print_history")
            assert count["c"] == 3

            listed = await svc.list_entries()
            assert listed["total"] == 3
            assert listed["limit"] == 50
            assert listed["offset"] == 0
            items = listed["items"]
            assert [item["job_ref"] for item in items] == [
                "live:fail",
                "live:done",
                "live:tracked",
            ]

            done = items[1]
            assert done["filename"] == "Teil.gcode"
            assert done["status"] == "finished"
            assert done["source"] == "live"
            assert done["duration_min"] == 30.0
            assert done["started_at"] == NOW_START
            assert done["ended_at"] == NOW_END
            assert done["progress_pct"] == 100.0
            assert done["filament_mm"] == 6700.0
            assert done["error_code"] is None
            assert done["error_message"] is None
            assert done["note"] is None
            assert done["usage"] == [
                {
                    "slot_index": 1,
                    "spool_id": spool_id,
                    "spool_code": "SP-1",
                    "material": "PLA",
                    "color_name": "Orange",
                    "color_hex": "#ff7a2f",
                    "manufacturer": "Anycubic",
                    "grams": 10.0,
                    "cost_eur": 0.25,
                },
                {
                    "slot_index": 2,
                    "spool_id": spool_id,
                    "spool_code": "SP-1",
                    "material": "PLA",
                    "color_name": "Orange",
                    "color_hex": "#ff7a2f",
                    "manufacturer": "Anycubic",
                    "grams": 5.0,
                    "cost_eur": None,
                },
            ]
            assert done["attributed"] == [{"slot": 1, "booked": True, "grams": 10.0}]
            assert done["grams_total"] == 15.0
            assert done["cost_eur"] == 0.25
            assert done["unknown_cost_count"] == 1
            assert done["preview_url"] is None
            assert done["file_id"] is None
            assert done["queue_item_id"] is None
            assert done["repeatable"] is False

            failed = items[0]
            assert failed["status"] == "failed"
            assert failed["error_code"] == 11503
            assert failed["error_message"] == "ACE Fehler"
            assert failed["usage"] == []
            assert failed["attributed"] == []
            assert failed["grams_total"] is None
            assert failed["cost_eur"] is None
            assert failed["unknown_cost_count"] == 0
            assert failed["duration_min"] == 10.0

            tracked = items[2]
            assert tracked["status"] == "tracked"
            assert tracked["duration_min"] is None
            assert tracked["usage"] == []
            assert tracked["grams_total"] is None
            assert tracked["cost_eur"] is None

            # Snapshot bleibt eingefroren, auch wenn die Spule später gelöscht wird.
            await db.execute("DELETE FROM spools WHERE id = ?", (spool_id,))
            fresh = await svc.get_entry(done["id"])
            assert fresh["usage"][0]["spool_code"] == "SP-1"
            assert fresh["usage"][0]["grams"] == 10.0
            assert await svc.sync() == 0
        finally:
            await db.close()

    asyncio.run(body())


def test_sync_resolves_local_queue_file_preview(settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            file_id = await add_file(
                db, "Anderer-Name.gcode", preview_name="preview.png"
            )
            await add_job(db, "live:q1", filename="Teil.gcode")
            queue_id = await add_queue_item(
                db,
                "live:q1",
                source="local",
                file_id=file_id,
                slot_map_json='{"0": 3}',
                note="Auftragsnotiz",
            )
            svc = HistoryService(db, settings, queue=FakeQueue())
            await svc.sync()
            entry = (await svc.list_entries())["items"][0]
            assert entry["file_id"] == file_id
            assert entry["queue_item_id"] == queue_id
            assert entry["preview_url"] == f"/api/files/{file_id}/preview"
            assert entry["repeatable"] is True

            target = await svc._repeat_target(entry)
            assert target == {
                "source": "local",
                "file_id": file_id,
                "slot_map": {"0": 3},
                "note": "Auftragsnotiz",
            }
            res = await svc.repeat(entry["id"])
            assert res["ok"] is True
            assert res["message"] == "Auftrag wieder in die Warteschlange aufgenommen."
            assert res["item"]["id"] == 99
            assert svc.queue.calls[-1] == {
                "file_id": file_id,
                "cloud_file_id": None,
                "slot_map": {"0": 3},
                "note": "Auftragsnotiz",
            }
        finally:
            await db.close()

    asyncio.run(body())


def test_sync_resolves_cloud_queue_and_ignores_local_file(settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            # lokale Datei mit gleichem Namen darf Cloud-Queue-Item nicht überschreiben
            await add_file(db, "Wolke.gcode")
            await add_cloud_cache(
                db, 11, {"cloud_file_id": 11, "name": "Wolke.gcode", "gcode_id": 901}
            )
            await add_job(db, "live:c1", filename="Wolke.gcode")
            queue_id = await add_queue_item(
                db,
                "live:c1",
                source="cloud",
                cloud_file_id=11,
                filename="Wolke.gcode",
                slot_map_json='{"0": 1}',
                note="Cloud-Notiz",
            )
            svc = HistoryService(db, settings, queue=FakeQueue())
            await svc.sync()
            entry = (await svc.list_entries())["items"][0]
            assert entry["file_id"] is None
            assert entry["queue_item_id"] == queue_id
            assert entry["repeatable"] is True
            target = await svc._repeat_target(entry)
            assert target == {
                "source": "cloud",
                "cloud_file_id": 11,
                "slot_map": {"0": 1},
                "note": "Cloud-Notiz",
            }
            await svc.repeat(entry["id"])
            assert svc.queue.calls[-1] == {
                "file_id": None,
                "cloud_file_id": 11,
                "slot_map": {"0": 1},
                "note": "Cloud-Notiz",
            }
        finally:
            await db.close()

    asyncio.run(body())


def test_fallback_by_filename_local_highest_id_and_cloud(settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            await add_file(db, "Teil.gcode", stored_name="s1")
            newest = await add_file(db, "TEIL.GCODE", stored_name="s2")
            await add_job(db, "live:noqueue", filename=" teil.gcode ")
            await add_cloud_cache(
                db, 5, {"name": "Nur-Cloud.gcode", "gcode_id": None}
            )
            await add_cloud_cache(
                db, 6, {"name": "Nur-Cloud.gcode", "gcode_id": 777}
            )
            await add_cloud_cache(
                db, 7, {"name": "nur-cloud.gcode", "gcode_id": 888}
            )
            await add_job(db, "live:cloudonly", filename="Nur-Cloud.gcode")

            svc = HistoryService(db, settings, queue=FakeQueue())
            await svc.sync()
            items = (await svc.list_entries())["items"]
            by_ref = {item["job_ref"]: item for item in items}
            local = by_ref["live:noqueue"]
            assert local["file_id"] == newest
            assert local["repeatable"] is True
            assert await svc._repeat_target(local) == {
                "source": "local",
                "file_id": newest,
                "slot_map": None,
                "note": None,
            }

            cloud = by_ref["live:cloudonly"]
            assert cloud["file_id"] is None
            assert cloud["repeatable"] is True
            assert await svc._repeat_target(cloud) == {
                "source": "cloud",
                "cloud_file_id": 7,
                "slot_map": None,
                "note": None,
            }

            # Ohne Analyse ist die lokale Datei nicht wiederholbar.
            await db.execute("UPDATE files SET analysis_json = NULL")
            fresh = await svc.get_entry(local["id"])
            assert fresh["repeatable"] is False
            assert await svc._repeat_target(fresh) is None
        finally:
            await db.close()

    asyncio.run(body())


def test_repeat_errors_queue_missing_target_and_duplicate(settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            await add_job(db, "live:missing", filename="Weg.gcode")
            svc = HistoryService(db, settings, queue=None)
            await svc.sync()
            entry = (await svc.list_entries())["items"][0]
            assert entry["repeatable"] is False

            with pytest.raises(HistoryError) as exc:
                await svc.repeat(12345)
            assert exc.value.status_code == 404
            assert exc.value.message == "Historie-Eintrag nicht gefunden."

            with pytest.raises(HistoryError) as exc:
                await svc.repeat(entry["id"])
            assert exc.value.status_code == 503
            assert exc.value.message == "Die Warteschlange ist nicht eingerichtet."

            queue = FakeQueue()
            svc2 = HistoryService(db, settings, queue=queue)
            with pytest.raises(HistoryError) as exc:
                await svc2.repeat(entry["id"])
            assert exc.value.status_code == 409
            assert (
                exc.value.message
                == "Keine passende Datei in der Bibliothek gefunden. Bitte Datei erneut hochladen."
            )
            assert queue.calls == []

            # lokal mit Datei, aber Queue meldet Duplikat
            await add_file(db, "Weg.gcode", analysis_json='{"a": 1}')
            await db.execute(
                "UPDATE job_tracking SET status = 'running' WHERE job_ref = 'live:missing'"
            )
            await db.execute("DELETE FROM print_history")
            await add_job(db, "live:dup", filename="Weg.gcode")
            await svc2.sync()
            entry2 = (await svc2.list_entries())["items"][0]
            assert entry2["repeatable"] is True
            queue.error = QueueError("Dieser Auftrag ist bereits in der Warteschlange.", 409)
            with pytest.raises(HistoryError) as exc:
                await svc2.repeat(entry2["id"])
            assert exc.value.status_code == 409
            assert exc.value.message == "Dieser Auftrag ist bereits in der Warteschlange."
        finally:
            await db.close()

    asyncio.run(body())


def test_note_set_clear_and_validation(settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            await add_job(db, "live:note", filename="Teil.gcode")
            svc = HistoryService(db, settings)
            await svc.sync()
            entry = (await svc.list_entries())["items"][0]
            updated = await svc.set_note(entry["id"], "  Schöner Druck  ")
            assert updated["note"] == "Schöner Druck"
            assert updated["updated_at"] >= entry["updated_at"]
            assert (await svc.get_entry(entry["id"]))["note"] == "Schöner Druck"
            assert (await svc.set_note(entry["id"], "   "))["note"] is None
            assert (await svc.set_note(entry["id"], None))["note"] is None

            with pytest.raises(HistoryError) as exc:
                await svc.set_note(entry["id"], "x" * 2001)
            assert exc.value.status_code == 400
            assert exc.value.message == "Notiz ist zu lang (maximal 2000 Zeichen)."

            with pytest.raises(HistoryError) as exc:
                await svc.set_note(entry["id"], 5)
            assert exc.value.status_code == 400

            with pytest.raises(HistoryError) as exc:
                await svc.set_note(999, "x")
            assert exc.value.status_code == 404
            assert exc.value.message == "Historie-Eintrag nicht gefunden."

            assert (await svc.set_note(entry["id"], "x" * 2000))["note"] == "x" * 2000
        finally:
            await db.close()

    asyncio.run(body())


def test_list_filters_pagination_and_demo_source(settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            await add_job(
                db,
                "live:a",
                status="finished",
                filename="Alpha.gcode",
                started_at="2026-12-29T08:00:00+00:00",
                ended_at="2026-12-29T08:10:00+00:00",
            )
            await add_job(
                db,
                "demo:b",
                status="failed",
                source="demo",
                filename="Beta.gcode",
                started_at="2026-12-29T09:00:00+00:00",
                ended_at="2026-12-29T09:20:00+00:00",
            )
            await add_job(
                db,
                "live:c",
                status="finished",
                filename="alpha-teil.gcode",
                started_at="2026-12-29T10:00:00+00:00",
                ended_at="2026-12-29T10:30:00+00:00",
            )
            svc = HistoryService(db, settings)
            await svc.sync()

            all_items = await svc.list_entries()
            assert [i["job_ref"] for i in all_items["items"]] == [
                "live:c",
                "demo:b",
                "live:a",
            ]
            assert all_items["items"][1]["source"] == "demo"

            page = await svc.list_entries(limit=1, offset=1)
            assert page["total"] == 3
            assert page["limit"] == 1
            assert page["offset"] == 1
            assert [i["job_ref"] for i in page["items"]] == ["demo:b"]

            by_status = await svc.list_entries(status="finished")
            assert [i["job_ref"] for i in by_status["items"]] == ["live:c", "live:a"]

            search = await svc.list_entries(q="ALPHA")
            assert [i["job_ref"] for i in search["items"]] == ["live:c", "live:a"]

            search_status = await svc.list_entries(status="finished", q="teil")
            assert [i["job_ref"] for i in search_status["items"]] == ["live:c"]

            with pytest.raises(HistoryError) as exc:
                await svc.list_entries(status="running")
            assert exc.value.status_code == 400
            assert exc.value.message == "Ungültiger Status."

            with pytest.raises(HistoryError):
                await svc.list_entries(limit=0)
            with pytest.raises(HistoryError):
                await svc.list_entries(limit=201)
            with pytest.raises(HistoryError):
                await svc.list_entries(offset=-1)
        finally:
            await db.close()

    asyncio.run(body())


def test_stats_and_days_validation(settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            spool_id = await add_spool(db)
            await add_job(db, "live:s1", filename="Teil.gcode")
            await add_usage(db, "live:s1", spool_id=spool_id, grams=10.0, cost_eur=0.25)
            svc = HistoryService(db, settings)
            result = await svc.stats()
            assert result["print_counts"]["finished"] == 1
            assert result["filament"]["total_g"] == 10.0
            assert result["range_days"] is None

            recent = await svc.stats(days=7)
            assert recent["range_days"] == 7
            assert recent["print_counts"]["finished"] == 1

            assert (await svc.stats(days=3650))["range_days"] == 3650

            for bad in (0, -1, 3651, True, "7"):
                with pytest.raises(HistoryError) as exc:
                    await svc.stats(days=bad)  # type: ignore[arg-type]
                assert exc.value.status_code == 400
                assert exc.value.message == "Zeitraum muss zwischen 1 und 3650 Tagen liegen."
        finally:
            await db.close()

    asyncio.run(body())


def test_repeat_with_real_queue_and_duplicate(settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            lib = FileLibrary(db, settings)
            controller = FakeController()
            queue = QueueService(db, settings, controller, None, lib, None)
            file_dict, _ = await lib.add_upload(
                "Teil.gcode", gcode_text().encode("latin-1")
            )
            added = await queue.add_item(file_id=file_dict["id"], slot_map={"0": 2})
            item_id = added["item"]["id"]
            job_ref = f"queue:{item_id}:1"
            await db.execute(
                "UPDATE queue_items SET status = 'done', job_ref = ?, ended_at = ? WHERE id = ?",
                (job_ref, NOW_END, item_id),
            )
            await add_job(db, job_ref, filename="Teil.gcode")

            svc = HistoryService(db, settings, queue=queue)
            await svc.sync()
            entry = (await svc.list_entries())["items"][0]
            assert entry["file_id"] == file_dict["id"]
            assert entry["queue_item_id"] == item_id
            assert entry["repeatable"] is True

            res = await svc.repeat(entry["id"])
            assert res["ok"] is True
            assert res["item"]["file_id"] == file_dict["id"]
            assert res["item"]["slot_map"] == {"0": 2}
            assert res["item"]["note"] is None
            assert res["item"]["id"] != item_id
            assert res["queue"]["items"]

            with pytest.raises(HistoryError) as exc:
                await svc.repeat(entry["id"])
            assert exc.value.status_code == 409
            assert exc.value.message == "Dieser Auftrag ist bereits in der Warteschlange."
        finally:
            await db.close()

    asyncio.run(body())
