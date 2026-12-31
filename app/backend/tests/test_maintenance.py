"""Tests für den Wartungsplaner (Welle 5, Agent 12)."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kobra.api.maintenance import router as maintenance_router
from kobra.db import Database
from kobra.maintenance import MaintenanceError, MaintenanceService

DEFAULT_TASKS = [
    "Düsenwechsel",
    "Düse reinigen",
    "Druckbett reinigen",
    "Druckplatte kontrollieren",
    "Achsen schmieren",
    "Riemen kontrollieren",
    "Lüfter reinigen",
    "ACE-Einheit reinigen",
    "Filamentreste entfernen",
]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


async def _open_db(tmp_path) -> Database:
    db = Database(tmp_path / "data" / "kobra.db")
    await db.connect()
    return db


async def _add_history(
    db: Database,
    job_ref: str,
    *,
    status: str = "finished",
    ended_at: datetime | None = None,
    duration_s: float | None = 3600.0,
    started_at: datetime | None = None,
) -> None:
    now = _iso(_now())
    start = _iso(started_at or (ended_at or _now()) - timedelta(hours=1))
    await db.execute(
        """
        INSERT INTO print_history(
            job_ref, status, source, filename, started_at, ended_at, duration_s,
            created_at, updated_at
        ) VALUES (?, ?, 'demo', 'Teil.gcode', ?, ?, ?, ?, ?)
        """,
        (
            job_ref,
            status,
            start,
            _iso(ended_at) if ended_at is not None else None,
            duration_s,
            now,
            now,
        ),
    )


async def _task_by_name(svc: MaintenanceService, name: str) -> dict:
    data = await svc.overview()
    for task in data["tasks"]:
        if task["name"] == name:
            return task
    raise AssertionError(f"Aufgabe {name} fehlt")


# ----------------------------------------------------------- Defaults / Übersicht
def test_default_tasks_unconfigured(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = MaintenanceService(db, None)
        try:
            data = await svc.overview()
            names = [t["name"] for t in data["tasks"]]
            assert names == DEFAULT_TASKS
            assert data["summary"] == {
                "total": 9,
                "due_count": 0,
                "configured_count": 0,
                "unconfigured_count": 9,
            }
            assert "Druckhistorie" in data["counters_note"]
            for task in data["tasks"]:
                assert task["interval_hours"] is None
                assert task["interval_days"] is None
                assert task["status"] == "unconfigured"
                assert task["due"] is False
                assert task["due_reasons"] == []
                assert task["next_due_at"] is None
                assert task["hours_remaining"] is None
                assert task["days_remaining"] is None
                assert task["prints_since"] == 0
                assert task["hours_since"] == 0.0
                assert task["last_done_at"] is None
                assert task["last_log"] is None
                assert task["notes"] is None
            detail = await svc.get_task(data["tasks"][0]["id"])
            assert detail["logs"] == []
            assert await svc.due_tasks() == []
        finally:
            await db.close()

    asyncio.run(body())


# ------------------------------------------------------------ Zählung / Fälligkeit
def test_counting_since_last_done_and_hours_due(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = MaintenanceService(db, None)
        try:
            task = await _task_by_name(svc, "Düse reinigen")
            tid = task["id"]
            await svc.update_task(
                tid, {"interval_hours": 2, "interval_days": 30, "notes": "Vor jedem langen Druck"}
            )
            now = _now()
            try:
                await svc.mark_done(tid, {"done_at": _iso(now - timedelta(hours=5))})
            except MaintenanceError as exc:  # pragma: no cover - nur Sicherheitsnetz
                raise AssertionError(exc.message)

            # vor letzter Wartung → zählt nicht
            await _add_history(db, "h-old", ended_at=now - timedelta(hours=6), duration_s=7200)
            # danach: 2 finished (1 h + 1 h), 1 failed (0,5 h), 1 tracked, 1 ohne Dauer
            await _add_history(db, "h-1", ended_at=now - timedelta(hours=4), duration_s=3600)
            await _add_history(db, "h-2", ended_at=now - timedelta(hours=3), duration_s=3600)
            await _add_history(
                db,
                "h-3",
                status="failed",
                ended_at=now - timedelta(hours=2),
                duration_s=1800,
            )
            await _add_history(
                db,
                "h-4",
                status="tracked",
                ended_at=now - timedelta(hours=2),
                duration_s=3600,
            )
            await _add_history(
                db,
                "h-5",
                status="cancelled",
                ended_at=now - timedelta(hours=1),
                duration_s=None,
            )

            view = await _task_by_name(svc, "Düse reinigen")
            assert view["prints_since"] == 4
            assert view["hours_since"] == 2.5
            assert view["interval_hours"] == 2.0
            assert view["interval_days"] == 30
            assert view["notes"] == "Vor jedem langen Druck"
            assert view["due"] is True
            assert view["status"] == "due"
            assert view["due_reasons"] == ["Druckstunden-Intervall erreicht"]
            assert view["hours_remaining"] == 0.0
            assert view["next_due_at"] is not None
            assert view["days_remaining"] > 0
        finally:
            await db.close()

    asyncio.run(body())


def test_days_due_and_not_due(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = MaintenanceService(db, None)
        try:
            task = await _task_by_name(svc, "Achsen schmieren")
            tid = task["id"]
            await svc.update_task(tid, {"interval_days": 30})
            now = _now()

            # vor 31 Tagen erledigt → Zeitintervall erreicht
            await svc.mark_done(tid, {"done_at": _iso(now - timedelta(days=31))})
            view = await _task_by_name(svc, "Achsen schmieren")
            assert view["due"] is True
            assert view["due_reasons"] == ["Zeitintervall erreicht"]
            assert view["days_remaining"] == 0.0
            assert view["hours_remaining"] is None
            assert view["interval_hours"] is None

            # vor 1 Tag erledigt → ok, ca. 29 Tage übrig
            await svc.mark_done(tid, {"done_at": _iso(now - timedelta(days=1))})
            view = await _task_by_name(svc, "Achsen schmieren")
            assert view["due"] is False
            assert view["status"] == "ok"
            assert view["due_reasons"] == []
            assert 28.5 <= view["days_remaining"] <= 29.1
            done_dt = datetime.fromisoformat(view["last_done_at"])
            next_dt = datetime.fromisoformat(view["next_due_at"])
            assert (next_dt - done_dt) == timedelta(days=30)

            # Beide Intervalle: Stunden noch offen, Zeit abgelaufen
            await svc.mark_done(tid, {"done_at": _iso(now - timedelta(days=31))})
            await svc.update_task(tid, {"interval_hours": 100})
            view = await _task_by_name(svc, "Achsen schmieren")
            assert view["due_reasons"] == ["Zeitintervall erreicht"]
            assert view["hours_remaining"] == 100.0
            assert view["status"] == "due"
        finally:
            await db.close()

    asyncio.run(body())


def test_due_tasks_lists_only_due(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = MaintenanceService(db, None)
        try:
            now = _now()
            task = await _task_by_name(svc, "Lüfter reinigen")
            await svc.update_task(task["id"], {"interval_days": 7})
            await svc.mark_done(task["id"], {"done_at": _iso(now - timedelta(days=8))})
            await _add_history(db, "h-1", ended_at=now - timedelta(hours=1), duration_s=3600)
            due = await svc.due_tasks()
            assert len(due) == 1
            assert due[0]["id"] == task["id"]
            assert due[0]["name"] == "Lüfter reinigen"
            assert due[0]["due_reasons"] == ["Zeitintervall erreicht"]
            assert set(due[0].keys()) == {
                "id",
                "name",
                "last_done_at",
                "interval_hours",
                "interval_days",
                "due_reasons",
            }
            summary = (await svc.overview())["summary"]
            assert summary["due_count"] == 1
            assert summary["configured_count"] == 1
            assert summary["unconfigured_count"] == 8
        finally:
            await db.close()

    asyncio.run(body())


# ------------------------------------------------------------------- Erledigt buchen
def test_mark_done_logs_counters_and_validation(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = MaintenanceService(db, None)
        try:
            task = await _task_by_name(svc, "Druckbett reinigen")
            tid = task["id"]
            await svc.update_task(tid, {"interval_hours": 1})
            now = _now()
            await _add_history(db, "h-1", ended_at=now - timedelta(hours=2), duration_s=3600)

            result = await svc.mark_done(tid, {"note": "Mit Isopropanol"})
            assert set(result.keys()) == {"task", "log"}
            log = result["log"]
            assert log["task_id"] == tid
            assert log["prints_since"] == 1
            assert log["hours_since"] == 1.0
            assert log["note"] == "Mit Isopropanol"
            refreshed = result["task"]
            assert refreshed["last_done_at"] == log["done_at"]
            assert refreshed["prints_since"] == 0
            assert refreshed["hours_since"] == 0.0
            assert refreshed["status"] == "ok"
            assert refreshed["hours_remaining"] == 1.0
            assert refreshed["last_log"]["id"] == log["id"]

            # Detail liefert Verlauf, neueste zuerst
            detail = await svc.get_task(tid)
            assert len(detail["logs"]) == 1
            assert detail["logs"][0]["id"] == log["id"]

            # Datum ohne Uhrzeit → 12:00 UTC, Z-Suffix erlaubt
            dated = await svc.mark_done(tid, {"done_at": "2026-12-01"})
            assert dated["log"]["done_at"] == "2026-12-01T12:00:00+00:00"
            zulu = await svc.mark_done(tid, {"done_at": "2026-12-02T08:30:00Z"})
            assert zulu["log"]["done_at"] == "2026-12-02T08:30:00+00:00"
            naive = await svc.mark_done(tid, {"done_at": "2026-12-03T09:15:00"})
            assert naive["log"]["done_at"] == "2026-12-03T09:15:00+00:00"
            detail = await svc.get_task(tid)
            assert [entry["done_at"] for entry in detail["logs"]] == [
                "2026-12-03T09:15:00+00:00",
                "2026-12-02T08:30:00+00:00",
                "2026-12-01T12:00:00+00:00",
                log["done_at"],
            ]
            # Backdating: heute-2h-Druck liegt nach dem 03.12. → zählt wieder
            assert detail["prints_since"] == 1

            with pytest.raises(MaintenanceError) as err:
                await svc.mark_done(tid, {"done_at": "kein datum"})
            assert err.value.message == "Datum ist ungültig."
            with pytest.raises(MaintenanceError) as err:
                await svc.mark_done(tid, {"done_at": "2026-13-40"})
            assert err.value.message == "Datum ist ungültig."
            with pytest.raises(MaintenanceError) as err:
                await svc.mark_done(
                    tid, {"done_at": _iso(now + timedelta(minutes=10))}
                )
            assert err.value.message == "Datum darf nicht in der Zukunft liegen."
            with pytest.raises(MaintenanceError) as err:
                await svc.mark_done(tid, {"note": "x" * 2001})
            assert err.value.message == "Notiz ist zu lang (maximal 2000 Zeichen)."
            with pytest.raises(MaintenanceError) as err:
                await svc.mark_done(9999, {})
            assert err.value.status_code == 404
            assert err.value.message == "Wartungsaufgabe nicht gefunden."
        finally:
            await db.close()

    asyncio.run(body())


# ------------------------------------------------------------------------ CRUD
def test_create_update_delete_and_validation(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = MaintenanceService(db, None)
        try:
            created = await svc.create_task(
                {
                    "name": "  Gehäuse entstauben  ",
                    "interval_hours": 12.5,
                    "interval_days": 14,
                    "notes": "Mit Pinsel",
                }
            )
            assert created["name"] == "Gehäuse entstauben"
            assert created["interval_hours"] == 12.5
            assert created["interval_days"] == 14
            assert created["notes"] == "Mit Pinsel"
            assert created["status"] == "ok"
            assert created["due"] is False
            tid = created["id"]

            # Konflikt (case-insensitiv)
            with pytest.raises(MaintenanceError) as err:
                await svc.create_task({"name": "gehäuse entstauben"})
            assert err.value.status_code == 409
            assert err.value.message == "Eine Wartung mit diesem Namen existiert bereits."
            with pytest.raises(MaintenanceError) as err:
                await svc.create_task({"name": "Düse reinigen"})
            assert err.value.status_code == 409

            # Validierung
            with pytest.raises(MaintenanceError) as err:
                await svc.create_task({})
            assert err.value.message == "Name fehlt."
            with pytest.raises(MaintenanceError) as err:
                await svc.create_task({"name": "   "})
            assert err.value.message == "Name fehlt."
            with pytest.raises(MaintenanceError) as err:
                await svc.create_task({"name": "x" * 121})
            assert err.value.message == "Name ist zu lang (maximal 120 Zeichen)."
            for bad in (0, -1, "5", True, float("nan")):
                with pytest.raises(MaintenanceError) as err:
                    await svc.create_task({"name": "Test", "interval_hours": bad})
                assert err.value.message == "Stunden-Intervall muss größer als 0 sein."
            for bad in (0, -3, 1.5, "7", True):
                with pytest.raises(MaintenanceError) as err:
                    await svc.create_task({"name": "Test", "interval_days": bad})
                assert (
                    err.value.message
                    == "Tage-Intervall muss eine ganze Zahl größer als 0 sein."
                )
            with pytest.raises(MaintenanceError) as err:
                await svc.create_task({"name": "Test", "notes": "x" * 2001})
            assert err.value.message == "Notiz ist zu lang (maximal 2000 Zeichen)."

            # Update: Teilfelder, null löscht
            updated = await svc.update_task(
                tid, {"name": "Gehäuse reinigen", "interval_days": None, "notes": None}
            )
            assert updated["name"] == "Gehäuse reinigen"
            assert updated["interval_hours"] == 12.5
            assert updated["interval_days"] is None
            assert updated["notes"] is None
            assert updated["next_due_at"] is None
            assert updated["days_remaining"] is None
            with pytest.raises(MaintenanceError) as err:
                await svc.update_task(tid, {"name": "Riemen kontrollieren"})
            assert err.value.status_code == 409
            with pytest.raises(MaintenanceError) as err:
                await svc.update_task(9999, {"name": "Egal"})
            assert err.value.status_code == 404
            assert err.value.message == "Wartungsaufgabe nicht gefunden."

            # Verlauf + Kaskade beim Löschen
            await svc.mark_done(tid, {"note": "Erledigt"})
            assert len((await svc.get_task(tid))["logs"]) == 1
            res = await svc.delete_task(tid)
            assert res == {"ok": True, "message": "Wartungsaufgabe gelöscht."}
            with pytest.raises(MaintenanceError) as err:
                await svc.get_task(tid)
            assert err.value.status_code == 404
            with pytest.raises(MaintenanceError) as err:
                await svc.delete_task(tid)
            assert err.value.status_code == 404
            logs = await db.fetchall(
                "SELECT * FROM maintenance_logs WHERE task_id = ?", (tid,)
            )
            assert logs == []
        finally:
            await db.close()

    asyncio.run(body())


# ------------------------------------------------------------------------- API
def build_app(settings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db = Database(settings.db_path)
        await db.connect()
        app.state.db = db
        app.state.maintenance = MaintenanceService(db, settings)
        try:
            yield
        finally:
            await db.close()

    app = FastAPI(lifespan=lifespan)
    app.include_router(maintenance_router)
    return app


@pytest.fixture
def api(settings):
    with TestClient(build_app(settings)) as client:
        yield client


def test_api_overview_and_crud(api):
    res = api.get("/api/maintenance")
    assert res.status_code == 200
    body = res.json()
    assert len(body["tasks"]) == 9
    assert body["summary"]["total"] == 9
    tid = body["tasks"][0]["id"]

    res = api.post("/api/maintenance/tasks", json={"name": ""})
    assert res.status_code == 400
    assert res.json()["detail"] == "Name fehlt."

    res = api.post(
        "/api/maintenance/tasks",
        json={"name": "Bauraum prüfen", "interval_hours": 5, "interval_days": 10},
    )
    assert res.status_code == 201
    created = res.json()
    cid = created["id"]
    assert created["name"] == "Bauraum prüfen"
    assert created["interval_hours"] == 5.0
    assert created["interval_days"] == 10

    res = api.post("/api/maintenance/tasks", json={"name": "bauraum prüfen"})
    assert res.status_code == 409
    assert res.json()["detail"] == "Eine Wartung mit diesem Namen existiert bereits."

    res = api.put(f"/api/maintenance/tasks/{cid}", json={"interval_days": None})
    assert res.status_code == 200
    assert res.json()["interval_days"] is None
    assert res.json()["interval_hours"] == 5.0

    res = api.post(f"/api/maintenance/tasks/{cid}/done", json={"note": "OK"})
    assert res.status_code == 200
    done = res.json()
    assert done["task"]["last_done_at"] == done["log"]["done_at"]
    assert done["log"]["note"] == "OK"

    # ohne Body ebenfalls erlaubt
    res = api.post(f"/api/maintenance/tasks/{cid}/done")
    assert res.status_code == 200

    res = api.post(
        f"/api/maintenance/tasks/{cid}/done", json={"done_at": "morgen"}
    )
    assert res.status_code == 400
    assert res.json()["detail"] == "Datum ist ungültig."

    res = api.get(f"/api/maintenance/tasks/{cid}")
    assert res.status_code == 200
    detail = res.json()
    assert detail["id"] == cid
    assert len(detail["logs"]) == 2

    res = api.get("/api/maintenance/tasks/9999")
    assert res.status_code == 404
    assert res.json()["detail"] == "Wartungsaufgabe nicht gefunden."

    res = api.get(f"/api/maintenance/tasks/{tid}")
    assert res.status_code == 200
    assert res.json()["logs"] == []

    res = api.delete(f"/api/maintenance/tasks/{cid}")
    assert res.status_code == 200
    assert res.json() == {"ok": True, "message": "Wartungsaufgabe gelöscht."}

    res = api.delete(f"/api/maintenance/tasks/{cid}")
    assert res.status_code == 404

    res = api.put("/api/maintenance/tasks/9999", json={"name": "X"})
    assert res.status_code == 404


def test_api_without_service(settings):
    app = FastAPI()
    app.include_router(maintenance_router)
    with TestClient(app) as client:
        res = client.get("/api/maintenance")
        assert res.status_code == 503
        assert res.json()["detail"] == "Der Wartungsdienst ist nicht eingerichtet."
