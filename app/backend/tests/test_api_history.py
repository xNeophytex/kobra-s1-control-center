"""API-Tests für /api/history und /api/stats (Welle 5, Agent 10)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kobra.api.history import router as history_router
from kobra.api.stats import router as stats_router
from kobra.db import Database
from kobra.history import HistoryService
from kobra.queue import QueueError

START = "2026-12-29T10:00:00+00:00"
END = "2026-12-29T10:30:00+00:00"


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
            "item": {"id": 77, "filename": "Teil.gcode", "status": "queued"},
            "queue": {"items": [{"id": 77}]},
        }


class FakeController:
    def __init__(self, demo: bool = True) -> None:
        self.demo = demo
        self.calls = 0

    async def demo_mode_enabled(self) -> bool:
        self.calls += 1
        return self.demo


@pytest.fixture
def api(settings):
    db = Database(settings.db_path)
    asyncio.run(db.connect())
    queue = FakeQueue()
    svc = HistoryService(db, settings, queue=queue)
    controller = FakeController()
    app = FastAPI()
    app.include_router(history_router)
    app.include_router(stats_router)
    app.state.history = svc
    app.state.controller = controller
    client = TestClient(app)
    ctx = SimpleNamespace(
        client=client,
        db=db,
        queue=queue,
        controller=controller,
        svc=svc,
        settings=settings,
        app=app,
    )
    try:
        yield ctx
    finally:
        client.close()
        asyncio.run(db.close())


async def seed_job(
    db,
    job_ref: str,
    *,
    status: str = "finished",
    source: str = "live",
    filename: str = "Teil.gcode",
    started_at: str = START,
    ended_at: str | None = END,
    error_code: int | None = None,
    error_message: str | None = None,
) -> None:
    await db.execute(
        "INSERT INTO job_tracking(job_ref, source, filename, status, progress_pct, "
        "started_at, ended_at, supplies_usage_mm, attributed_json, updated_at, "
        "error_code, error_message) VALUES (?, ?, ?, ?, 100.0, ?, ?, 1000.0, '[]', ?, ?, ?)",
        (
            job_ref,
            source,
            filename,
            status,
            started_at,
            ended_at,
            END,
            error_code,
            error_message,
        ),
    )


async def seed_usage(
    db, job_ref: str, *, grams: float = 10.0, cost: float | None = 0.25
) -> int:
    spool_id = await db.execute(
        "INSERT INTO spools(code, material, color_name, color_hex, manufacturer, "
        "created_at, updated_at) VALUES ('SP-1', 'PLA', 'Orange', '#ff7a2f', 'Anycubic', ?, ?)",
        (START, START),
    )
    await db.execute(
        "INSERT INTO spool_usage(spool_id, slot_index, grams, cost_eur, material, "
        "source, job_ref, created_at) VALUES (?, 1, ?, ?, 'PLA', 'job', ?, ?)",
        (spool_id, grams, cost, job_ref, END),
    )
    return spool_id


async def seed_file(db, filename: str, *, analysis_json: str | None = '{"ok": true}') -> int:
    return await db.execute(
        "INSERT INTO files(filename, stored_name, size_bytes, uploaded_at, updated_at, analysis_json) "
        "VALUES (?, ?, 10, ?, ?, ?)",
        (filename, f"stored-{filename}", START, START, analysis_json),
    )


async def seed_queue_item(
    db,
    job_ref: str,
    *,
    source: str = "local",
    file_id: int | None = None,
    cloud_file_id: int | None = None,
    filename: str = "Teil.gcode",
    slot_map_json: str | None = '{"0": 2}',
    note: str | None = "Notiz",
) -> int:
    return await db.execute(
        "INSERT INTO queue_items(position, source, file_id, cloud_file_id, filename, "
        "status, slot_map_json, note, created_at, job_ref, ended_at) "
        "VALUES (1, ?, ?, ?, ?, 'done', ?, ?, ?, ?, ?)",
        (
            source,
            file_id,
            cloud_file_id,
            filename,
            slot_map_json,
            note,
            START,
            job_ref,
            END,
        ),
    )


def test_list_detail_filters_and_demo_flag(api):
    async def seed():
        await seed_job(api.db, "live:a", filename="Alpha.gcode")
        await seed_usage(api.db, "live:a", grams=10.0, cost=0.25)
        await seed_job(
            api.db,
            "demo:b",
            source="demo",
            status="failed",
            filename="Beta.gcode",
            started_at="2026-12-29T09:00:00+00:00",
            ended_at="2026-12-29T09:20:00+00:00",
            error_code=11503,
            error_message="ACE Fehler",
        )
        await seed_job(
            api.db,
            "live:c",
            filename="Gamma.gcode",
            started_at="2026-12-29T11:00:00+00:00",
            ended_at="2026-12-29T11:10:00+00:00",
        )

    asyncio.run(seed())

    res = api.client.get("/api/history")
    assert res.status_code == 200
    body = res.json()
    assert body["demo"] is True
    assert body["total"] == 3
    assert body["limit"] == 50
    assert body["offset"] == 0
    assert [i["job_ref"] for i in body["items"]] == ["live:c", "live:a", "demo:b"]
    alpha = body["items"][1]
    assert alpha["grams_total"] == 10.0
    assert alpha["cost_eur"] == 0.25
    assert alpha["duration_min"] == 30.0
    assert body["items"][2]["source"] == "demo"
    assert body["items"][2]["error_code"] == 11503
    assert body["items"][2]["error_message"] == "ACE Fehler"

    api.controller.demo = False
    assert api.client.get("/api/history").json()["demo"] is False

    filtered = api.client.get("/api/history", params={"status": "finished", "q": "alpha"})
    assert filtered.status_code == 200
    assert [i["job_ref"] for i in filtered.json()["items"]] == ["live:a"]

    paged = api.client.get("/api/history", params={"limit": 1, "offset": 2})
    assert paged.status_code == 200
    assert [i["job_ref"] for i in paged.json()["items"]] == ["demo:b"]
    assert paged.json()["total"] == 3

    bad_status = api.client.get("/api/history", params={"status": "running"})
    assert bad_status.status_code == 400
    assert bad_status.json()["detail"] == "Ungültiger Status."

    bad_limit = api.client.get("/api/history", params={"limit": 0})
    assert bad_limit.status_code == 400
    assert bad_limit.json()["detail"] == "limit muss zwischen 1 und 200 liegen."

    detail = api.client.get(f"/api/history/{alpha['id']}")
    assert detail.status_code == 200
    assert detail.json()["filename"] == "Alpha.gcode"

    missing = api.client.get("/api/history/99999")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Historie-Eintrag nicht gefunden."


def test_note_endpoint_validation(api):
    async def seed():
        await seed_job(api.db, "live:a", filename="Alpha.gcode")

    asyncio.run(seed())
    entry_id = api.client.get("/api/history").json()["items"][0]["id"]

    missing_note = api.client.put(f"/api/history/{entry_id}", json={})
    assert missing_note.status_code == 400
    assert missing_note.json()["detail"] == "note fehlt."

    no_body = api.client.put(f"/api/history/{entry_id}")
    assert no_body.status_code == 400
    assert no_body.json()["detail"] == "note fehlt."

    bad_type = api.client.put(f"/api/history/{entry_id}", json={"note": 5})
    assert bad_type.status_code == 400
    assert bad_type.json()["detail"] == "Notiz muss ein Text sein."

    saved = api.client.put(f"/api/history/{entry_id}", json={"note": "  Sehr gut  "})
    assert saved.status_code == 200
    assert saved.json()["note"] == "Sehr gut"

    too_long = api.client.put(f"/api/history/{entry_id}", json={"note": "x" * 2001})
    assert too_long.status_code == 400
    assert too_long.json()["detail"] == "Notiz ist zu lang (maximal 2000 Zeichen)."

    cleared = api.client.put(f"/api/history/{entry_id}", json={"note": None})
    assert cleared.status_code == 200
    assert cleared.json()["note"] is None

    missing_entry = api.client.put("/api/history/99999", json={"note": "x"})
    assert missing_entry.status_code == 404
    assert missing_entry.json()["detail"] == "Historie-Eintrag nicht gefunden."


def test_repeat_endpoint_local_cloud_and_errors(api):
    async def seed():
        file_id = await seed_file(api.db, "Teil.gcode")
        await seed_job(api.db, "live:local", filename="Teil.gcode")
        await seed_queue_item(
            api.db,
            "live:local",
            source="local",
            file_id=file_id,
            slot_map_json='{"0": 3}',
            note="Nochmal",
        )
        await api.db.execute(
            "INSERT INTO cloud_files_cache(cloud_file_id, data_json, fetched_at) VALUES (21, ?, ?)",
            (json.dumps({"name": "Wolke.gcode", "gcode_id": 501}), START),
        )
        await seed_job(api.db, "live:cloud", filename="Wolke.gcode")
        await seed_queue_item(
            api.db,
            "live:cloud",
            source="cloud",
            cloud_file_id=21,
            filename="Wolke.gcode",
            slot_map_json=None,
            note=None,
        )
        await seed_job(api.db, "live:nofile", filename="Weg.gcode")
        return file_id

    file_id = asyncio.run(seed())
    items = api.client.get("/api/history").json()["items"]
    by_ref = {item["job_ref"]: item for item in items}
    assert by_ref["live:local"]["repeatable"] is True
    assert by_ref["live:cloud"]["repeatable"] is True
    assert by_ref["live:cloud"]["file_id"] is None
    assert by_ref["live:nofile"]["repeatable"] is False

    local_id = by_ref["live:local"]["id"]
    res = api.client.post(f"/api/history/{local_id}/repeat")
    assert res.status_code == 201
    body = res.json()
    assert body["ok"] is True
    assert body["message"] == "Auftrag wieder in die Warteschlange aufgenommen."
    assert body["item"]["id"] == 77
    assert body["queue"] == {"items": [{"id": 77}]}
    assert api.queue.calls[-1] == {
        "file_id": file_id,
        "cloud_file_id": None,
        "slot_map": {"0": 3},
        "note": "Nochmal",
    }

    cloud_id = by_ref["live:cloud"]["id"]
    cloud_res = api.client.post(f"/api/history/{cloud_id}/repeat")
    assert cloud_res.status_code == 201
    assert api.queue.calls[-1] == {
        "file_id": None,
        "cloud_file_id": 21,
        "slot_map": None,
        "note": None,
    }

    nofile_id = by_ref["live:nofile"]["id"]
    nofile_res = api.client.post(f"/api/history/{nofile_id}/repeat")
    assert nofile_res.status_code == 409
    assert (
        nofile_res.json()["detail"]
        == "Keine passende Datei in der Bibliothek gefunden. Bitte Datei erneut hochladen."
    )

    api.queue.error = QueueError("Dieser Auftrag ist bereits in der Warteschlange.", 409)
    dup = api.client.post(f"/api/history/{local_id}/repeat")
    assert dup.status_code == 409
    assert dup.json()["detail"] == "Dieser Auftrag ist bereits in der Warteschlange."
    api.queue.error = None

    missing = api.client.post("/api/history/99999/repeat")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Historie-Eintrag nicht gefunden."

    # Ohne Queue: 503
    api.app.state.history = HistoryService(api.db, api.settings, queue=None)
    no_queue = api.client.post(f"/api/history/{local_id}/repeat")
    assert no_queue.status_code == 503
    assert no_queue.json()["detail"] == "Die Warteschlange ist nicht eingerichtet."


def test_stats_endpoint(api):
    async def seed():
        await seed_job(api.db, "live:a", filename="Alpha.gcode")
        await seed_usage(api.db, "live:a", grams=10.0, cost=0.25)
        await seed_job(
            api.db,
            "live:b",
            status="failed",
            filename="Beta.gcode",
            started_at="2026-12-29T09:00:00+00:00",
            ended_at="2026-12-29T09:20:00+00:00",
        )

    asyncio.run(seed())

    res = api.client.get("/api/stats")
    assert res.status_code == 200
    body = res.json()
    assert body["demo"] is True
    assert body["range_days"] is None
    assert body["print_counts"]["total"] == 2
    assert body["print_counts"]["finished"] == 1
    assert body["print_counts"]["failed"] == 1
    assert body["success_rate_pct"] == 50.0
    assert body["filament"]["total_g"] == 10.0
    assert body["costs"]["material_cost_eur"] == 0.25
    assert body["costs"]["electricity_cost_eur"] is None
    assert body["costs"]["electricity_note"]

    api.controller.demo = False
    assert api.client.get("/api/stats").json()["demo"] is False

    week = api.client.get("/api/stats", params={"days": "7"})
    assert week.status_code == 200
    assert week.json()["range_days"] == 7

    empty_days = api.client.get("/api/stats", params={"days": ""})
    assert empty_days.status_code == 200
    assert empty_days.json()["range_days"] is None

    for bad in ("abc", "7.5"):
        bad_days = api.client.get("/api/stats", params={"days": bad})
        assert bad_days.status_code == 400
        assert (
            bad_days.json()["detail"]
            == "Zeitraum muss zwischen 1 und 3650 Tagen liegen."
        )

    for bad in ("0", "-1", "3651"):
        bad_days = api.client.get("/api/stats", params={"days": bad})
        assert bad_days.status_code == 400
        assert (
            bad_days.json()["detail"]
            == "Zeitraum muss zwischen 1 und 3650 Tagen liegen."
        )


def test_routers_report_503_without_service():
    app = FastAPI()
    app.include_router(history_router)
    app.include_router(stats_router)
    with TestClient(app) as client:
        history = client.get("/api/history")
        assert history.status_code == 503
        assert (
            history.json()["detail"]
            == "Der Historien-Dienst ist auf diesem Server nicht eingerichtet."
        )
        stats = client.get("/api/stats")
        assert stats.status_code == 503
        assert (
            stats.json()["detail"]
            == "Der Historien-Dienst ist auf diesem Server nicht eingerichtet."
        )
