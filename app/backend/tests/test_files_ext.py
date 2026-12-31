"""Tests für Datei-Erweiterungen (Favorit, Notiz, Umbenennen, QR-Code; Welle 5)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kobra.api import files as files_api
from kobra.db import Database
from kobra.file_service import FileError, FileLibrary

GOOD_GCODE = "; filament used [g] = 5\nG1 X1 Y1\n"


class FakeController:
    def __init__(self, demo: bool = False) -> None:
        self.demo = demo

    async def demo_mode_enabled(self) -> bool:
        return self.demo


def _api_app(library: FileLibrary, demo: bool = False) -> FastAPI:
    app = FastAPI()
    app.include_router(files_api.router)
    app.state.files = library
    app.state.controller = FakeController(demo=demo)
    return app


def _run(coro):
    return asyncio.run(coro)


def test_file_dict_has_favorite_notes_qr(tmp_path: Path, settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            lib = FileLibrary(db, settings)
            created, _ = await lib.add_upload("Teil.gcode", GOOD_GCODE.encode())
            assert created["favorite"] is False
            assert created["notes"] is None
            assert created["qr_url"] == f"/api/files/{created['id']}/qr.svg"
        finally:
            await db.close()

    _run(body())


def test_update_filename_favorite_notes_and_queue_sync(tmp_path: Path, settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            lib = FileLibrary(db, settings)
            created, _ = await lib.add_upload("Alt.gcode", GOOD_GCODE.encode())
            file_id = created["id"]
            row_before = await lib.get_row(file_id)
            stored_before = row_before["stored_name"]

            queued_id = await db.execute(
                """
                INSERT INTO queue_items(position, source, file_id, filename, status, created_at)
                VALUES (1, 'local', ?, 'Alt.gcode', 'queued', '2026-01-01T00:00:00+00:00')
                """,
                (file_id,),
            )
            done_id = await db.execute(
                """
                INSERT INTO queue_items(position, source, file_id, filename, status, created_at)
                VALUES (2, 'local', ?, 'Alt.gcode', 'done', '2026-01-01T00:00:00+00:00')
                """,
                (file_id,),
            )

            updated = await lib.update_file(file_id, {"filename": "Neu.gcode"})
            assert updated["filename"] == "Neu.gcode"
            row_after = await lib.get_row(file_id)
            assert row_after["stored_name"] == stored_before
            assert (Path(settings.uploads_dir) / stored_before).is_file()

            queued = await db.fetchone("SELECT filename FROM queue_items WHERE id = ?", (queued_id,))
            done = await db.fetchone("SELECT filename FROM queue_items WHERE id = ?", (done_id,))
            assert queued["filename"] == "Neu.gcode"
            assert done["filename"] == "Alt.gcode"

            fav = await lib.update_file(file_id, {"favorite": True})
            assert fav["favorite"] is True
            assert fav["filename"] == "Neu.gcode"
            unfav = await lib.update_file(file_id, {"favorite": False})
            assert unfav["favorite"] is False
            assert unfav["filename"] == "Neu.gcode"

            noted = await lib.update_file(file_id, {"notes": "  Erste Wahl  "})
            assert noted["notes"] == "Erste Wahl"
            assert noted["favorite"] is False
            cleared = await lib.update_file(file_id, {"notes": "   "})
            assert cleared["notes"] is None
            explicit_clear = await lib.update_file(file_id, {"notes": None})
            assert explicit_clear["notes"] is None
        finally:
            await db.close()

    _run(body())


def test_update_file_validation(tmp_path: Path, settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            lib = FileLibrary(db, settings)
            created, _ = await lib.add_upload("Teil.gcode", GOOD_GCODE.encode())
            file_id = created["id"]

            with pytest.raises(FileError) as exc:
                await lib.update_file(file_id, {"filename": "   "})
            assert exc.value.status_code == 400
            assert exc.value.message == "Dateiname fehlt."

            with pytest.raises(FileError) as exc:
                await lib.update_file(file_id, {"filename": "teil.stl"})
            assert exc.value.status_code == 415
            assert exc.value.message == "Nur .gcode-Dateien werden unterstützt."

            with pytest.raises(FileError) as exc:
                await lib.update_file(file_id, {"filename": "a" * 197 + ".gcode"})
            assert exc.value.status_code == 400
            assert exc.value.message == "Dateiname ist zu lang (maximal 200 Zeichen)."

            with pytest.raises(FileError) as exc:
                await lib.update_file(file_id, {"favorite": "ja"})
            assert exc.value.status_code == 400
            assert exc.value.message == "favorite muss true oder false sein."

            with pytest.raises(FileError) as exc:
                await lib.update_file(file_id, {"notes": "x" * 2001})
            assert exc.value.status_code == 400
            assert exc.value.message == "Notizen sind zu lang (maximal 2000 Zeichen)."

            with pytest.raises(FileError) as exc:
                await lib.update_file(file_id, {"notes": 123})
            assert exc.value.status_code == 400

            with pytest.raises(FileError) as exc:
                await lib.update_file(9999, {"favorite": True})
            assert exc.value.status_code == 404
            assert exc.value.message == "Datei nicht gefunden."

            # Nichts wurde durch die Fehlversuche verändert
            unchanged = await lib.get_file(file_id)
            assert unchanged["filename"] == "Teil.gcode"
            assert unchanged["favorite"] is False
            assert unchanged["notes"] is None

            # Fehlende Datei bei qr_content
            with pytest.raises(FileError) as exc:
                await lib.qr_content(9999, "http://127.0.0.1:8000/")
            assert exc.value.status_code == 404
        finally:
            await db.close()

    _run(body())


def test_qr_content_url(tmp_path: Path, settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            lib = FileLibrary(db, settings)
            created, _ = await lib.add_upload("Teil.gcode", GOOD_GCODE.encode())
            url = await lib.qr_content(created["id"], "http://127.0.0.1:8000/")
            assert url == f"http://127.0.0.1:8000/#/files?file={created['id']}"
            url2 = await lib.qr_content(created["id"], "https://beispiel.local")
            assert url2 == f"https://beispiel.local/#/files?file={created['id']}"
        finally:
            await db.close()

    _run(body())


def test_api_put_update_and_qr(tmp_path: Path, settings):
    async def setup():
        db = Database(settings.db_path)
        await db.connect()
        return db

    db = _run(setup())
    try:
        lib = FileLibrary(db, settings)
        client = TestClient(_api_app(lib, demo=True))

        resp = client.post(
            "/api/files/upload",
            params={"filename": "Teil.gcode"},
            content=GOOD_GCODE.encode(),
        )
        assert resp.status_code == 201
        file_id = resp.json()["file"]["id"]

        put = client.put(
            f"/api/files/{file_id}",
            json={"filename": "Umbenannt.gcode", "favorite": True, "notes": "Wichtig"},
        )
        assert put.status_code == 200
        body = put.json()
        assert body["filename"] == "Umbenannt.gcode"
        assert body["favorite"] is True
        assert body["notes"] == "Wichtig"
        assert body["qr_url"] == f"/api/files/{file_id}/qr.svg"

        listing = client.get("/api/files").json()
        assert listing["files"][0]["favorite"] is True

        bad = client.put(f"/api/files/{file_id}", json={"favorite": 1})
        assert bad.status_code == 400
        assert bad.json()["detail"] == "favorite muss true oder false sein."

        missing = client.put("/api/files/9999", json={"favorite": True})
        assert missing.status_code == 404
        assert missing.json()["detail"] == "Datei nicht gefunden."

        svg = client.get(f"/api/files/{file_id}/qr.svg")
        assert svg.status_code == 200
        assert svg.headers["content-type"].startswith("image/svg+xml")
        assert svg.headers.get("cache-control") == "no-store"
        assert b"<svg" in svg.content.lower()

        png = client.get(f"/api/files/{file_id}/qr.png")
        assert png.status_code == 200
        assert png.headers["content-type"].startswith("image/png")
        assert png.content.startswith(b"\x89PNG")
        assert png.headers.get("cache-control") == "no-store"

        no_qr = client.get("/api/files/9999/qr.svg")
        assert no_qr.status_code == 404
        assert no_qr.json()["detail"] == "Datei nicht gefunden."
        no_qr_png = client.get("/api/files/9999/qr.png")
        assert no_qr_png.status_code == 404
    finally:
        _run(db.close())


def test_api_qr_without_segno_returns_503(tmp_path: Path, settings, monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "segno":
            raise ImportError("kein segno")
        return real_import(name, *args, **kwargs)

    async def setup():
        db = Database(settings.db_path)
        await db.connect()
        lib = FileLibrary(db, settings)
        created, _ = await lib.add_upload("Teil.gcode", GOOD_GCODE.encode())
        return db, lib, created

    db, lib, created = _run(setup())
    try:
        client = TestClient(_api_app(lib))
        monkeypatch.setattr(builtins, "__import__", fake_import)
        resp = client.get(f"/api/files/{created['id']}/qr.svg")
        assert resp.status_code == 503
        assert resp.json()["detail"] == "QR-Code-Erzeugung ist nicht verfügbar."
        client.close()
    finally:
        _run(db.close())
