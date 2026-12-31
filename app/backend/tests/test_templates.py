"""Tests für die Vorlagen-Übersicht (/api/templates, Welle 5)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kobra.api.templates import router as templates_router
from kobra.db import Database
from kobra.file_service import FileLibrary
from kobra.templates import TemplateService

GOOD_GCODE = "; filament used [g] = 5\nG1 X1 Y1\n"


class FakeController:
    def __init__(self, demo: bool = False) -> None:
        self.demo = demo

    async def demo_mode_enabled(self) -> bool:
        return self.demo


def _run(coro):
    return asyncio.run(coro)


async def _add_history(
    db: Database,
    job_ref: str,
    filename: str | None,
    *,
    status: str = "finished",
    source: str = "live",
    started_at: str = "2026-12-29T10:00:00+00:00",
    ended_at: str | None = "2026-12-29T10:30:00+00:00",
) -> int:
    return await db.execute(
        """
        INSERT INTO print_history(job_ref, status, source, filename, started_at, ended_at,
                                  created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, '2026-12-29T11:00:00+00:00', '2026-12-29T11:00:00+00:00')
        """,
        (job_ref, status, source, filename, started_at, ended_at),
    )


async def _add_file(
    db: Database,
    lib: FileLibrary,
    filename: str,
    data: bytes,
) -> dict:
    file_dict, _ = await lib.add_upload(filename, data)
    return file_dict


def test_empty_overview_returns_empty_lists(tmp_path: Path, settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            svc = TemplateService(db)
            overview = await svc.overview()
            assert overview["favorites"] == []
            assert overview["noted"] == []
            assert overview["recent"] == []
            assert overview["frequent"] == []
            assert overview["notes"] == [
                "Meistgedruckt und Zuletzt zählen alle Einträge der Druckhistorie (auch Demo-Drucke)."
            ]
        finally:
            await db.close()

    _run(body())


def test_favorites_and_noted_with_file_library(tmp_path: Path, settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            lib = FileLibrary(db, settings)
            a = await _add_file(db, lib, "A.gcode", GOOD_GCODE.encode())
            b = await _add_file(db, lib, "B.gcode", b"; filament used [g] = 7\nG1 X2\n")
            c = await _add_file(db, lib, "C.gcode", b"; filament used [g] = 9\nG1 X3\n")
            await lib.update_file(a["id"], {"favorite": True, "notes": "Notiz A"})
            await lib.update_file(b["id"], {"notes": "  Notiz B  "})
            await lib.update_file(c["id"], {"notes": "   "})  # leer → keine Notiz

            svc = TemplateService(db, files=lib)
            overview = await svc.overview()
            assert [f["id"] for f in overview["favorites"]] == [a["id"]]
            assert overview["favorites"][0]["favorite"] is True
            assert overview["favorites"][0]["qr_url"] == f"/api/files/{a['id']}/qr.svg"
            noted_ids = {f["id"] for f in overview["noted"]}
            assert noted_ids == {a["id"], b["id"]}
            for f in overview["noted"]:
                assert f["notes"].strip()
        finally:
            await db.close()

    _run(body())


def test_favorites_and_noted_without_file_library(tmp_path: Path, settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            now = "2026-12-29T10:00:00+00:00"
            fav_id = await db.execute(
                """
                INSERT INTO files(filename, stored_name, size_bytes, uploaded_at, updated_at,
                                  favorite, notes)
                VALUES ('Fav.gcode', 'fav.gcode', 10, ?, ?, 1, 'Merken')
                """,
                (now, now),
            )
            old_id = await db.execute(
                """
                INSERT INTO files(filename, stored_name, size_bytes, uploaded_at, updated_at,
                                  favorite, notes)
                VALUES ('Alt.gcode', 'alt.gcode', 10, ?, ?, 1, NULL)
                """,
                (now, "2026-12-28T10:00:00+00:00"),
            )
            await db.execute(
                """
                INSERT INTO files(filename, stored_name, size_bytes, uploaded_at, updated_at,
                                  favorite, notes)
                VALUES ('Notiz.gcode', 'notiz.gcode', 10, ?, ?, 0, 'Text')
                """,
                (now, "2026-12-27T10:00:00+00:00"),
            )

            svc = TemplateService(db, files=None)
            overview = await svc.overview()
            assert [f["id"] for f in overview["favorites"]] == [fav_id, old_id]
            fav = overview["favorites"][0]
            assert fav["filename"] == "Fav.gcode"
            assert fav["favorite"] is True
            assert fav["notes"] == "Merken"
            assert fav["qr_url"] == f"/api/files/{fav_id}/qr.svg"
            assert fav["has_preview"] is False
            assert fav["preview_url"] is None
            assert fav["analysis"] is None
            assert fav["requirements"] == []
            assert fav["size_bytes"] == 10
            assert "sha256" in fav and "cloud_file_id" in fav
            assert [f["filename"] for f in overview["noted"]] == ["Fav.gcode", "Notiz.gcode"]
        finally:
            await db.close()

    _run(body())


def test_recent_frequent_grouping_and_counts(tmp_path: Path, settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            lib = FileLibrary(db, settings)
            teil = await _add_file(db, lib, "Teil.gcode", GOOD_GCODE.encode())

            # "Teil.gcode" / "teil.gcode" werden zusammengefasst; neueste Schreibweise gewinnt.
            await _add_history(
                db, "j1", "Teil.gcode",
                status="finished", source="live",
                started_at="2026-12-29T08:00:00+00:00",
                ended_at="2026-12-29T08:30:00+00:00",
            )
            newest = await _add_history(
                db, "j2", "teil.gcode",
                status="failed", source="demo",
                started_at="2026-12-29T10:00:00+00:00",
                ended_at="2026-12-29T10:15:00+00:00",
            )
            await _add_history(
                db, "j3", "Andere.gcode",
                status="finished", source="live",
                started_at="2026-12-29T09:00:00+00:00",
                ended_at=None,
            )
            # Leere/NULL-Dateinamen und Leerzeichen werden übersprungen.
            await _add_history(db, "j4", None)
            await _add_history(db, "j5", "   ")
            # Ohne ended_at zählt started_at.
            await _add_history(
                db, "j6", "Dritte.gcode",
                started_at="2026-12-29T11:00:00+00:00",
                ended_at=None,
            )

            svc = TemplateService(db, files=lib)
            overview = await svc.overview()

            recent = overview["recent"]
            # Reihenfolge: Dritte (11:00), teil (10:15), Andere (09:00); "Teil.gcode" ist zusammengefasst.
            assert [e["filename"] for e in recent] == [
                "Dritte.gcode",
                "teil.gcode",
                "Andere.gcode",
            ]

            teil_entry = next(e for e in recent if e["filename"].casefold() == "teil.gcode")
            assert teil_entry["print_count"] == 2
            assert teil_entry["last_printed_at"] == "2026-12-29T10:15:00+00:00"
            assert teil_entry["last_status"] == "failed"
            assert teil_entry["last_source"] == "demo"
            assert teil_entry["last_history_id"] == newest
            assert teil_entry["file_id"] == teil["id"]
            assert teil_entry["in_library"] is True

            andere = next(e for e in recent if e["filename"] == "Andere.gcode")
            assert andere["print_count"] == 1
            assert andere["last_printed_at"] == "2026-12-29T09:00:00+00:00"
            assert andere["file_id"] is None
            assert andere["in_library"] is False

            frequent = overview["frequent"]
            assert [e["filename"] for e in frequent] == [
                "teil.gcode",
                "Dritte.gcode",
                "Andere.gcode",
            ]
            assert frequent[0]["print_count"] == 2
        finally:
            await db.close()

    _run(body())


def test_recent_limited_to_10_and_file_id_uses_highest_id(tmp_path: Path, settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            now = "2026-12-29T10:00:00+00:00"
            first_id = await db.execute(
                """
                INSERT INTO files(filename, stored_name, size_bytes, uploaded_at, updated_at)
                VALUES ('Gleich.gcode', 'eins.gcode', 1, ?, ?)
                """,
                (now, now),
            )
            second_id = await db.execute(
                """
                INSERT INTO files(filename, stored_name, size_bytes, uploaded_at, updated_at)
                VALUES ('gleich.gcode', 'zwei.gcode', 1, ?, ?)
                """,
                (now, now),
            )
            assert second_id > first_id

            for i in range(12):
                await _add_history(
                    db, f"job-{i}", f"Datei{i}.gcode",
                    started_at=f"2026-12-29T{i:02d}:00:00+00:00",
                    ended_at=f"2026-12-29T{i:02d}:30:00+00:00",
                )
            await _add_history(
                db, "gleich", "GLEICH.GCODE",
                started_at="2026-12-29T12:00:00+00:00",
                ended_at="2026-12-29T12:10:00+00:00",
            )

            svc = TemplateService(db)
            overview = await svc.overview()
            assert len(overview["recent"]) == 10
            assert overview["recent"][0]["filename"] == "GLEICH.GCODE"
            assert overview["recent"][0]["file_id"] == second_id
            assert overview["recent"][0]["in_library"] is True
            assert len(overview["frequent"]) == 10
        finally:
            await db.close()

    _run(body())


def test_api_templates_overview(tmp_path: Path, settings):
    async def setup():
        db = Database(settings.db_path)
        await db.connect()
        return db

    db = _run(setup())
    try:
        lib = FileLibrary(db, settings)
        created = _run(_add_file(db, lib, "Teil.gcode", GOOD_GCODE.encode()))
        _run(lib.update_file(created["id"], {"favorite": True, "notes": "Gut"}))
        _run(_add_history(db, "a1", "Teil.gcode"))
        _run(_add_history(db, "a2", "Fremd.gcode"))

        svc = TemplateService(db, files=lib)
        app = FastAPI()
        app.include_router(templates_router)
        app.state.templates = svc
        app.state.controller = FakeController(demo=True)
        client = TestClient(app)

        resp = client.get("/api/templates")
        assert resp.status_code == 200
        data = resp.json()
        assert data["demo"] is True
        assert [f["id"] for f in data["favorites"]] == [created["id"]]
        assert [f["id"] for f in data["noted"]] == [created["id"]]
        assert len(data["recent"]) == 2
        assert len(data["frequent"]) == 2
        assert data["notes"]

        app.state.controller = FakeController(demo=False)
        assert client.get("/api/templates").json()["demo"] is False
        client.close()
    finally:
        _run(db.close())


def test_api_templates_without_service_returns_503():
    app = FastAPI()
    app.include_router(templates_router)
    client = TestClient(app)
    resp = client.get("/api/templates")
    assert resp.status_code == 503
    client.close()
