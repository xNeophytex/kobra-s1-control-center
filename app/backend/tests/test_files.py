"""Tests für Dateibibliothek, Upload-Endpunkte und Cloud-Cache (Welle 4)."""

from __future__ import annotations

import asyncio
import base64
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kobra.api import files as files_api
from kobra.cloud import CloudCommandFailed, CloudUnavailable
from kobra.db import Database
from kobra.file_service import FileError, FileLibrary

TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

GOOD_GCODE = "\n".join(
    [
        "; filament used [g] = 12.5",
        "; filament used [mm] = 4200",
        "; filament_type = PLA",
        "; nozzle_temperature = 215",
        "; bed_temperature = 60",
        "; layer_height = 0.2",
        "; estimated printing time (normal mode) = 45m",
        "; thumbnail begin 160x160 100",
        TINY_PNG_B64,
        "; thumbnail end",
        "G1 X1 Y1",
    ]
)


class FakeCloud:
    def __init__(self) -> None:
        self.files: list[dict] = [
            {
                "cloud_file_id": 11,
                "name": "Cloud_Teil.gcode",
                "gcode_id": 901,
                "size_mb": 1.5,
                "thumbnail": None,
                "estimated_seconds": 600,
                "material": "PLA",
                "layer_height": 0.2,
                "filament_mm": 1200.0,
                "dimensions": None,
            }
        ]
        self.list_error: Exception | None = None
        self.delete_error: Exception | None = None
        self.upload_error: Exception | None = None
        self.deleted: list[int] = []
        self.uploaded: list[tuple[str, bytes]] = []
        self.list_calls = 0

    async def list_cloud_files(self, page: int = 1, limit: int = 100):
        self.list_calls += 1
        if self.list_error is not None:
            raise self.list_error
        return list(self.files)

    async def delete_cloud_file(self, cloud_file_id: int) -> None:
        if self.delete_error is not None:
            raise self.delete_error
        self.deleted.append(cloud_file_id)
        self.files = [f for f in self.files if f["cloud_file_id"] != cloud_file_id]

    async def upload_file_to_cloud(self, filename: str, data: bytes) -> int:
        if self.upload_error is not None:
            raise self.upload_error
        self.uploaded.append((filename, data))
        return 777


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


# ------------------------------------------------------------------ FileLibrary
def test_upload_analyzes_stores_preview_and_deduplicates(tmp_path: Path, settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            lib = FileLibrary(db, settings)
            file_dict, duplicate = await lib.add_upload("Teil.gcode", GOOD_GCODE.encode("latin-1"))
            assert duplicate is False
            assert file_dict["filename"] == "Teil.gcode"
            assert file_dict["size_bytes"] == len(GOOD_GCODE.encode("latin-1"))
            assert file_dict["analysis"]["filament_used_g"] == pytest.approx(12.5)
            assert file_dict["analysis"]["materials"] == ["PLA"]
            assert file_dict["has_preview"] is True
            assert file_dict["preview_url"] == f"/api/files/{file_dict['id']}/preview"
            assert file_dict["requirements"] == [
                {"paint_index": None, "material": "PLA", "grams": 12.5}
            ]
            assert file_dict["analysis_error"] is None
            row = await lib.get_row(file_dict["id"])
            assert lib.file_path(row).is_file()
            preview = lib.preview_path(row)
            assert preview is not None and preview.is_file()

            again, duplicate2 = await lib.add_upload("Anderer_Name.gcode", GOOD_GCODE.encode("latin-1"))
            assert duplicate2 is True
            assert again["id"] == file_dict["id"]

            listed = await lib.list_files()
            assert [f["id"] for f in listed] == [file_dict["id"]]
        finally:
            await db.close()

    _run(body())


def test_upload_sanitizes_filename_and_validates(tmp_path: Path, settings, monkeypatch):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            lib = FileLibrary(db, settings)
            with pytest.raises(FileError) as exc:
                await lib.add_upload("teil.stl", b"x")
            assert exc.value.status_code == 415
            assert exc.value.message == "Nur .gcode-Dateien werden unterstützt."

            with pytest.raises(FileError) as exc:
                await lib.add_upload("leer.gcode", b"")
            assert exc.value.message == "Datei ist leer."

            with pytest.raises(FileError) as exc:
                await lib.add_upload("", b"x")
            assert exc.value.message == "Dateiname fehlt."

            file_dict, _ = await lib.add_upload("..\\..\\boese\x00.gcode", b"; filament used [g] = 1\n")
            assert file_dict["filename"] == "boese.gcode"

            import kobra.file_service as fs

            monkeypatch.setattr(fs, "MAX_UPLOAD_BYTES", 5)
            with pytest.raises(FileError) as exc:
                await lib.add_upload("gross.gcode", b"123456")
            assert exc.value.status_code == 413
            assert "zu groß" in exc.value.message
        finally:
            await db.close()

    _run(body())


def test_analysis_failure_is_recorded_without_losing_file(tmp_path: Path, settings, monkeypatch):
    import kobra.file_service as fs

    def broken(_path):
        raise RuntimeError("kaputt")

    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            lib = FileLibrary(db, settings)
            monkeypatch.setattr(fs, "analyze_gcode", broken)
            file_dict, _ = await lib.add_upload("Teil.gcode", b"G1 X1\n")
            assert file_dict["analysis"] is None
            assert file_dict["analysis_error"] == "Analyse fehlgeschlagen."
            assert file_dict["requirements"] == []
            row = await lib.get_row(file_dict["id"])
            assert lib.file_path(row).is_file()

            # Neu analysieren mit funktionierender Analyse setzt den Fehler zurück
            monkeypatch.undo()
            refreshed = await lib.analyze(file_dict["id"])
            assert refreshed["analysis_error"] is None
            assert refreshed["analysis"] is not None
        finally:
            await db.close()

    _run(body())


def test_delete_file_blocked_while_in_queue(tmp_path: Path, settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            lib = FileLibrary(db, settings)
            file_dict, _ = await lib.add_upload("Teil.gcode", GOOD_GCODE.encode("latin-1"))
            row = await lib.get_row(file_dict["id"])
            gcode_path = lib.file_path(row)
            item_id = await db.execute(
                """
                INSERT INTO queue_items(position, source, file_id, filename, status, created_at)
                VALUES (1, 'local', ?, 'Teil.gcode', 'queued', '2026-01-01T00:00:00+00:00')
                """,
                (file_dict["id"],),
            )
            with pytest.raises(FileError) as exc:
                await lib.delete_file(file_dict["id"])
            assert exc.value.status_code == 409
            assert exc.value.message == "Datei ist in der Warteschlange oder wird gedruckt."
            assert gcode_path.is_file()

            await db.execute("UPDATE queue_items SET status = 'done' WHERE id = ?", (item_id,))
            await lib.delete_file(file_dict["id"])
            assert not gcode_path.exists()
            with pytest.raises(FileError) as exc:
                await lib.get_file(file_dict["id"])
            assert exc.value.status_code == 404
        finally:
            await db.close()

    _run(body())


def test_cloud_cache_not_reported_ok_when_disconnected(tmp_path: Path, settings):
    class SnapCloud(FakeCloud):
        def __init__(self, state: str) -> None:
            super().__init__()
            self.state = state

        def snapshot(self):
            from types import SimpleNamespace

            return SimpleNamespace(state=self.state)

    async def body():
        db = Database(tmp_path / "offline" / "kobra.db")
        await db.connect()
        try:
            cloud = SnapCloud("ok")
            lib = FileLibrary(db, settings, cloud=cloud)
            first = await lib.cloud_list(refresh=True)
            assert first["available"] is True
            cloud.state = "rejected"
            off = await lib.cloud_list(refresh=False)
            assert off["available"] is False
            assert off["files"] == []
            assert off["message"] == "Keine Verbindung zur Anycubic Cloud."
            # Nach erneuter Verbindung kommt der Cache zurück
            cloud.state = "ok"
            back = await lib.cloud_list(refresh=False)
            assert back["available"] is True
            assert [f["cloud_file_id"] for f in back["files"]] == [11]
        finally:
            await db.close()

    _run(body())


def test_cloud_list_cache_delete_and_upload(tmp_path: Path, settings):
    async def body():
        db = Database(settings.db_path)
        await db.connect()
        try:
            cloud = FakeCloud()
            lib = FileLibrary(db, settings, cloud=cloud)
            first = await lib.cloud_list(refresh=True)
            assert first["available"] is True and first["state"] == "ok"
            assert cloud.list_calls == 1
            assert [f["cloud_file_id"] for f in first["files"]] == [11]
            fetched_at = first["fetched_at"]
            assert fetched_at

            # Ohne refresh kommt der Cache, kein zweiter Cloud-Aufruf
            cloud.files = []
            cached = await lib.cloud_list(refresh=False)
            assert cloud.list_calls == 1
            assert [f["cloud_file_id"] for f in cached["files"]] == [11]
            assert cached["fetched_at"] == fetched_at

            # Upload einer lokalen Datei setzt cloud_file_id
            file_dict, _ = await lib.add_upload("Teil.gcode", GOOD_GCODE.encode("latin-1"))
            uploaded = await lib.cloud_upload(file_dict["id"])
            assert uploaded["cloud_file_id"] == 777
            assert uploaded["cloud_uploaded_at"]
            assert cloud.uploaded[0][0] == "Teil.gcode"

            # Löschen entfernt Cache-Eintrag und Cloud-Bezug
            await lib.cloud_delete(11)
            assert cloud.deleted == [11]
            assert await db.fetchone("SELECT * FROM cloud_files_cache") is None
            refreshed = await lib.get_file(file_dict["id"])
            assert refreshed["cloud_file_id"] == 777  # anderer Cloud-Eintrag bleibt

            # Fehler werden ehrlich gemeldet
            cloud.list_error = CloudUnavailable("Keine Verbindung zur Anycubic Cloud.")
            failed = await lib.cloud_list(refresh=True)
            assert failed["available"] is False
            assert failed["message"] == "Keine Verbindung zur Anycubic Cloud."
            assert failed["files"] == []

            cloud.delete_error = CloudCommandFailed("Cloud-Datei konnte nicht gelöscht werden.")
            with pytest.raises(CloudCommandFailed):
                await lib.cloud_delete(11)

            cloud.upload_error = CloudUnavailable("Keine Verbindung zur Anycubic Cloud.")
            with pytest.raises(CloudUnavailable):
                await lib.cloud_upload(file_dict["id"])

            # Ohne Cloud-Dienst: ehrlich nicht verfügbar
            offline = FileLibrary(db, settings, cloud=None)
            result = await offline.cloud_list(refresh=True)
            assert result["available"] is False
            assert result["message"] == "Cloud nicht verfügbar."
        finally:
            await db.close()

    _run(body())


# ----------------------------------------------------------------------- API
def test_api_upload_list_preview_delete(tmp_path: Path, settings):
    async def setup():
        db = Database(settings.db_path)
        await db.connect()
        return db

    db = _run(setup())
    try:
        lib = FileLibrary(db, settings)
        client = TestClient(_api_app(lib, demo=True))

        resp = client.post(
            "/api/files/upload", params={"filename": "Teil.gcode"}, content=GOOD_GCODE.encode("latin-1")
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["duplicate"] is False
        file_id = body["file"]["id"]

        resp2 = client.post(
            "/api/files/upload", params={"filename": "Kopie.gcode"}, content=GOOD_GCODE.encode("latin-1")
        )
        assert resp2.status_code == 200
        assert resp2.json()["duplicate"] is True
        assert resp2.json()["file"]["id"] == file_id

        bad_ext = client.post("/api/files/upload", params={"filename": "x.txt"}, content=b"abc")
        assert bad_ext.status_code == 415
        assert bad_ext.json()["detail"] == "Nur .gcode-Dateien werden unterstützt."
        empty = client.post("/api/files/upload", params={"filename": "x.gcode"}, content=b"")
        assert empty.status_code == 400
        assert empty.json()["detail"] == "Datei ist leer."
        missing_name = client.post("/api/files/upload", content=b"x")
        assert missing_name.status_code == 400
        assert missing_name.json()["detail"] == "Dateiname fehlt."

        listing = client.get("/api/files")
        assert listing.status_code == 200
        data = listing.json()
        assert data["demo"] is True
        assert data["cloud"]["available"] is False
        assert data["cloud"]["state"] == "demo"
        assert data["cloud"]["message"] == "Demo-Modus: Keine Cloud-Bibliothek."
        assert [f["id"] for f in data["files"]] == [file_id]

        detail = client.get(f"/api/files/{file_id}")
        assert detail.status_code == 200
        assert detail.json()["analysis"]["filament_used_g"] == pytest.approx(12.5)

        preview = client.get(f"/api/files/{file_id}/preview")
        assert preview.status_code == 200
        assert preview.headers["content-type"].startswith("image/png")
        assert preview.content.startswith(b"\x89PNG")

        # Cloud-Aktionen sind im Demo-Modus ehrlich gesperrt
        assert client.get("/api/files/cloud").status_code == 403
        assert client.get("/api/files/cloud").json()["detail"] == "Im Demo-Modus nicht verfügbar."
        assert client.post(f"/api/files/{file_id}/cloud-upload").status_code == 403
        assert client.delete("/api/files/cloud/11").status_code == 403

        analyzed = client.post(f"/api/files/{file_id}/analyze")
        assert analyzed.status_code == 200
        assert analyzed.json()["id"] == file_id

        deleted = client.delete(f"/api/files/{file_id}")
        assert deleted.status_code == 200
        assert deleted.json() == {"ok": True, "message": "Datei gelöscht."}
        assert client.get(f"/api/files/{file_id}").status_code == 404
        assert client.get(f"/api/files/{file_id}/preview").status_code == 404
    finally:
        _run(db.close())


def test_api_cloud_actions_live_and_without_preview(tmp_path: Path, settings):
    async def setup():
        db = Database(settings.db_path)
        await db.connect()
        return db

    db = _run(setup())
    try:
        cloud = FakeCloud()
        lib = FileLibrary(db, settings, cloud=cloud)
        client = TestClient(_api_app(lib, demo=False))

        created = client.post(
            "/api/files/upload", params={"filename": "OhneBild.gcode"}, content=b"; filament used [g] = 3\nG1 X1\n"
        )
        assert created.status_code == 201
        file_id = created.json()["file"]["id"]
        assert created.json()["file"]["has_preview"] is False

        nopreview = client.get(f"/api/files/{file_id}/preview")
        assert nopreview.status_code == 404
        assert nopreview.json()["detail"] == "Keine Vorschau vorhanden."

        listing = client.get("/api/files")
        assert listing.json()["demo"] is False
        assert listing.json()["cloud"]["available"] is False or "files" in listing.json()["cloud"]

        cloud_resp = client.get("/api/files/cloud", params={"refresh": 1})
        assert cloud_resp.status_code == 200
        assert cloud_resp.json()["available"] is True
        assert [f["cloud_file_id"] for f in cloud_resp.json()["files"]] == [11]

        upload = client.post(f"/api/files/{file_id}/cloud-upload")
        assert upload.status_code == 200
        assert upload.json()["cloud_file_id"] == 777

        delete_cloud = client.delete("/api/files/cloud/11")
        assert delete_cloud.status_code == 200
        assert delete_cloud.json() == {"ok": True, "message": "Cloud-Datei gelöscht."}

        cloud.delete_error = CloudUnavailable("Keine Verbindung zur Anycubic Cloud.")
        unavailable = client.delete("/api/files/cloud/11")
        assert unavailable.status_code == 503
        assert unavailable.json()["detail"] == "Keine Verbindung zur Anycubic Cloud."

        cloud.delete_error = CloudCommandFailed("Cloud-Datei konnte nicht gelöscht werden.")
        failed = client.delete("/api/files/cloud/11")
        assert failed.status_code == 502
        assert failed.json()["detail"] == "Cloud-Datei konnte nicht gelöscht werden."
    finally:
        _run(db.close())


def test_api_without_library_returns_503(tmp_path: Path):
    app = FastAPI()
    app.include_router(files_api.router)
    client = TestClient(app)
    assert client.get("/api/files").status_code == 503
