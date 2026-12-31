"""Tests für Backups (Welle 5, Agent 13): Service, CLI-Bausteine, API."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kobra.api.backup import router as backup_router
from kobra.backup import BACKUP_NAME_RE, BackupError, BackupService
from kobra.config import ensure_data_dirs
from kobra.db import Database

SECRET_TOKEN = "eyJhbGciOiJIUzI1NiJ9.c2VjcmV0LXRlc3Q.bnVyLXRlc3Q"


def run(coro):
    return asyncio.run(coro)


def _iso(dt: datetime | None = None) -> str:
    return (dt or datetime.now(timezone.utc)).isoformat(timespec="seconds")


async def _open(settings):
    ensure_data_dirs(settings)
    db = Database(settings.db_path)
    await db.connect()
    svc = BackupService(db, settings, version="0.1.0")
    return db, svc


def _insert_spool(db: Database, code: str) -> None:
    now = _iso()
    return db.execute(
        "INSERT INTO spools(code, material, created_at, updated_at) VALUES (?, ?, ?, ?)",
        (code, "PLA", now, now),
    )


def _zip_entries(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path, "r") as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def _write_zip(path: Path, entries: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)


def _rewrite_manifest(path: Path, **changes) -> None:
    entries = _zip_entries(path)
    manifest = json.loads(entries["manifest.json"].decode("utf-8"))
    manifest.update(changes)
    entries["manifest.json"] = json.dumps(manifest).encode("utf-8")
    _write_zip(path, entries)


def _seed_secret(settings) -> None:
    ensure_data_dirs(settings)
    (settings.secrets_dir / "anycubic_token.txt").write_text(SECRET_TOKEN, encoding="utf-8")


def test_update_settings_is_atomic(settings):
    async def body():
        db, svc = await _open(settings)
        try:
            before = await svc.get_settings()
            with pytest.raises(BackupError):
                await svc.update_settings({"auto_enabled": False, "interval_hours": 0})
            assert await svc.get_settings() == before
            updated = await svc.update_settings(
                {"auto_enabled": False, "interval_hours": 6, "keep": 3}
            )
            assert updated == {"auto_enabled": False, "interval_hours": 6, "keep": 3}
        finally:
            await db.close()

    run(body())


def test_create_backup_contains_db_uploads_manifest_and_no_secrets(settings):
    async def body():
        _seed_secret(settings)
        (settings.uploads_dir / "a.gcode").write_bytes(b"G28\n")
        (settings.uploads_dir / "a.gcode.preview.png").write_bytes(b"\x89PNG\r\n")
        db, svc = await _open(settings)
        try:
            await db.set_setting("demo_mode", "1")
            await _insert_spool(db, "SP-0001")
            result = await svc.create_backup("manual")
            assert BACKUP_NAME_RE.match(result["name"])
            assert "-manual" in result["name"]
            assert result["kind"] == "manual"
            assert result["created_at"]
            archive_path = settings.backups_dir / result["name"]
            assert archive_path.is_file()
            assert result["size_bytes"] == archive_path.stat().st_size

            entries = _zip_entries(archive_path)
            assert set(entries) == {
                "manifest.json",
                "kobra.db",
                "uploads/a.gcode",
                "uploads/a.gcode.preview.png",
            }
            manifest = json.loads(entries["manifest.json"].decode("utf-8"))
            assert manifest["format_version"] == 1
            assert manifest["app_version"] == "0.1.0"
            assert manifest["db_schema_version"] == 4
            assert manifest["uploads_count"] == 2
            for name, data in entries.items():
                assert SECRET_TOKEN.encode() not in data, name
                assert b"secrets" not in name.encode()
            assert b"anycubic_token" not in archive_path.read_bytes()

            extract = settings.data_dir / "extract-check.db"
            extract.write_bytes(entries["kobra.db"])
            conn = sqlite3.connect(str(extract))
            try:
                row = conn.execute("SELECT code FROM spools").fetchall()
                setting = conn.execute(
                    "SELECT value FROM settings WHERE key = 'demo_mode'"
                ).fetchone()
            finally:
                conn.close()
            assert row == [("SP-0001",)]
            assert setting == ("1",)
        finally:
            await db.close()

    run(body())


def test_backup_names_do_not_collide(settings):
    async def body():
        db, svc = await _open(settings)
        try:
            first = await svc.create_backup("manual")
            second = await svc.create_backup("manual")
            assert first["name"] != second["name"]
            assert BACKUP_NAME_RE.match(first["name"])
            assert BACKUP_NAME_RE.match(second["name"])
            assert (settings.backups_dir / first["name"]).is_file()
            assert (settings.backups_dir / second["name"]).is_file()
            listed = await svc.list_backups()
            assert {item["name"] for item in listed} == {first["name"], second["name"]}
        finally:
            await db.close()

    run(body())


def test_settings_defaults_and_validation(settings):
    async def body():
        db, svc = await _open(settings)
        try:
            assert await svc.get_settings() == {
                "auto_enabled": True,
                "interval_hours": 24,
                "keep": 14,
            }
            updated = await svc.update_settings(
                {"auto_enabled": False, "interval_hours": 6, "keep": 3, "unbekannt": 1}
            )
            assert updated == {"auto_enabled": False, "interval_hours": 6, "keep": 3}
            assert await svc.get_settings() == updated

            cases = [
                ({"auto_enabled": "ja"}, "auto_enabled muss true oder false sein."),
                ({"interval_hours": 0}, "Backup-Intervall muss zwischen 1 und 8760 Stunden liegen."),
                ({"interval_hours": 9000}, "Backup-Intervall muss zwischen 1 und 8760 Stunden liegen."),
                ({"interval_hours": "24"}, "Backup-Intervall muss zwischen 1 und 8760 Stunden liegen."),
                ({"interval_hours": True}, "Backup-Intervall muss zwischen 1 und 8760 Stunden liegen."),
                ({"keep": 0}, "Anzahl aufzubewahrender Backups muss zwischen 1 und 100 liegen."),
                ({"keep": 101}, "Anzahl aufzubewahrender Backups muss zwischen 1 und 100 liegen."),
                ({"keep": 2.5}, "Anzahl aufzubewahrender Backups muss zwischen 1 und 100 liegen."),
                ({"keep": False}, "Anzahl aufzubewahrender Backups muss zwischen 1 und 100 liegen."),
            ]
            for payload, message in cases:
                with pytest.raises(BackupError) as info:
                    await svc.update_settings(payload)
                assert info.value.message == message
                assert info.value.status_code == 400
            # Fehler dürfen nichts verändern
            assert await svc.get_settings() == updated
        finally:
            await db.close()

    run(body())


def test_retention_keeps_newest_auto_backups_and_all_manual(settings):
    async def body():
        db, svc = await _open(settings)
        try:
            await svc.update_settings({"keep": 2})
            manual = await svc.create_backup("manual")
            autos = []
            for _ in range(4):
                autos.append(await svc.create_backup("auto"))
            listed = await svc.list_backups()
            names = {item["name"] for item in listed}
            remaining_autos = [item for item in listed if item["kind"] == "auto"]
            assert len(remaining_autos) == 2
            assert names == {manual["name"], autos[2]["name"], autos[3]["name"]}
            for old in autos[:2]:
                assert not (settings.backups_dir / old["name"]).exists()
        finally:
            await db.close()

    run(body())


def test_maybe_auto_backup_and_overview(settings):
    async def body():
        db, svc = await _open(settings)
        try:
            overview = await svc.overview()
            assert overview["backups"] == []
            assert overview["last_backup_at"] is None
            assert overview["next_auto_at"] is None
            assert overview["settings"]["auto_enabled"] is True
            assert "keine Tokens" in overview["note"]

            first = await svc.maybe_auto_backup()
            assert first is not None and first["kind"] == "auto"
            assert await svc.maybe_auto_backup() is None

            overview = await svc.overview()
            assert overview["last_backup_at"] == first["created_at"]
            assert overview["next_auto_at"] is not None

            # Backup künstlich altern lassen -> neues Auto-Backup
            old_time = _iso(datetime.now(timezone.utc) - timedelta(hours=30))
            _rewrite_manifest(settings.backups_dir / first["name"], created_at=old_time)
            assert (await svc.list_backups())[0]["created_at"] == old_time
            second = await svc.maybe_auto_backup()
            assert second is not None and second["name"] != first["name"]
            assert await svc.maybe_auto_backup() is None

            await svc.update_settings({"auto_enabled": False})
            overview = await svc.overview()
            assert overview["next_auto_at"] is None
            old_time2 = _iso(datetime.now(timezone.utc) - timedelta(hours=100))
            _rewrite_manifest(settings.backups_dir / second["name"], created_at=old_time2)
            assert await svc.maybe_auto_backup() is None
        finally:
            await db.close()

    run(body())


def test_delete_and_resolve_errors(settings):
    async def body():
        db, svc = await _open(settings)
        try:
            backup = await svc.create_backup("manual")
            result = await svc.delete_backup(backup["name"])
            assert result == {"ok": True, "message": "Backup gelöscht."}
            for name, message, status in (
                (backup["name"], "Backup nicht gefunden.", 404),
                ("kobra-backup-20260101-000000-manual.zip", "Backup nicht gefunden.", 404),
                ("../kobra.db", "Ungültiger Backup-Name.", 400),
                ("kaputt.zip", "Ungültiger Backup-Name.", 400),
                ("kobra-backup-20260101-000000-manual.zip/../x", "Ungültiger Backup-Name.", 400),
            ):
                with pytest.raises(BackupError) as info:
                    await svc.delete_backup(name)
                assert info.value.message == message
                assert info.value.status_code == status
        finally:
            await db.close()

    run(body())


def test_restore_without_hooks_restores_db_uploads_and_settings(settings):
    async def body():
        db, svc = await _open(settings)
        try:
            await db.set_setting("demo_mode", "0")
            await _insert_spool(db, "SP-ALT")
            (settings.uploads_dir / "alt.gcode").write_bytes(b"ALT")
            backup = await svc.create_backup("manual")

            # Daten nach dem Backup verändern
            await db.execute("DELETE FROM spools")
            await _insert_spool(db, "SP-NEU")
            await db.set_setting("demo_mode", "1")
            (settings.uploads_dir / "alt.gcode").unlink()
            (settings.uploads_dir / "neu.gcode").write_bytes(b"NEU")

            result = await svc.restore_backup(backup["name"])
            assert result["ok"] is True
            assert result["message"] == "Backup wiederhergestellt."
            assert result["restored_from"] == backup["name"]
            safety_name = result["safety_backup"]
            assert "-pre_restore" in safety_name
            assert (settings.backups_dir / safety_name).is_file()

            assert await db.schema_version() == 4
            rows = await db.fetchall("SELECT code FROM spools ORDER BY id")
            assert [row["code"] for row in rows] == ["SP-ALT"]
            assert await db.get_setting("demo_mode") == "0"
            upload_names = sorted(p.name for p in settings.uploads_dir.iterdir())
            assert upload_names == ["alt.gcode"]

            # Das Sicherheitsbackup enthält den Zustand vor der Wiederherstellung
            safety_entries = _zip_entries(settings.backups_dir / safety_name)
            safety_db = settings.data_dir / "safety-check.db"
            safety_db.write_bytes(safety_entries["kobra.db"])
            conn = sqlite3.connect(str(safety_db))
            try:
                codes = [row[0] for row in conn.execute("SELECT code FROM spools").fetchall()]
            finally:
                conn.close()
            assert codes == ["SP-NEU"]
            assert "uploads/neu.gcode" in safety_entries
            assert "uploads/alt.gcode" not in safety_entries
            for name, data in safety_entries.items():
                assert SECRET_TOKEN.encode() not in data, name
        finally:
            await db.close()

    run(body())


def test_restore_uses_hooks(settings):
    async def body():
        db, svc = await _open(settings)
        events: list[str] = []
        try:
            await _insert_spool(db, "SP-ALT")
            backup = await svc.create_backup("manual")
            await db.execute("DELETE FROM spools")
            await _insert_spool(db, "SP-NEU")

            async def before() -> None:
                events.append("before")
                await db.close()

            async def after() -> None:
                events.append("after")
                await db.connect()

            result = await svc.restore_backup(
                backup["name"], before_restore=before, after_restore=after
            )
            assert result["ok"] is True
            assert events == ["before", "after"]
            rows = await db.fetchall("SELECT code FROM spools ORDER BY id")
            assert [row["code"] for row in rows] == ["SP-ALT"]
        finally:
            await db.close()

    run(body())


def test_restore_rejects_invalid_backups_without_safety_backup(settings):
    async def body():
        _seed_secret(settings)
        db, svc = await _open(settings)
        try:
            valid = await svc.create_backup("manual")
            valid_entries = _zip_entries(settings.backups_dir / valid["name"])
            valid_manifest = json.loads(valid_entries["manifest.json"].decode("utf-8"))
            before = {b["name"] for b in await svc.list_backups()}

            def name(number: int) -> str:
                return f"kobra-backup-20260101-{number:06d}-manual.zip"

            cases: list[tuple[int, dict[str, bytes] | bytes, str]] = []

            no_manifest = {"kobra.db": valid_entries["kobra.db"]}
            cases.append((1, no_manifest, "Backup-Datei ist ungültig."))

            fmt = dict(valid_entries)
            fmt["manifest.json"] = json.dumps({**valid_manifest, "format_version": 2}).encode()
            cases.append((2, fmt, "Backup-Datei ist ungültig."))

            newer = dict(valid_entries)
            newer["manifest.json"] = json.dumps(
                {**valid_manifest, "db_schema_version": 999}
            ).encode()
            cases.append((3, newer, "Backup stammt von einer neueren Version."))

            corrupt = dict(valid_entries)
            corrupt["kobra.db"] = b"das ist keine sqlite datei"
            cases.append((4, corrupt, "Backup-Datei ist ungültig."))

            traversal = dict(valid_entries)
            traversal["uploads/../boese.txt"] = b"x"
            cases.append((5, traversal, "Backup-Datei ist ungültig."))

            bad_manifest_json = dict(valid_entries)
            bad_manifest_json["manifest.json"] = b"kein json"
            cases.append((6, bad_manifest_json, "Backup-Datei ist ungültig."))

            cases.append((7, b"kein zip", "Backup-Datei ist ungültig."))

            for suffix, content, expected in cases:
                backup_name = name(suffix)
                path = settings.backups_dir / backup_name
                if isinstance(content, bytes):
                    path.write_bytes(content)
                else:
                    _write_zip(path, content)
                with pytest.raises(BackupError) as info:
                    await svc.restore_backup(backup_name)
                assert info.value.message == expected, suffix
                assert info.value.status_code == 400, suffix

            after = {b["name"] for b in await svc.list_backups()}
            assert after == before | {name(number) for number, _, _ in cases}
            assert not (settings.data_dir / "boese.txt").exists()
            assert not (settings.data_dir.parent / "boese.txt").exists()
            # Aufräumen: Temp-Verzeichnisse sind weg
            assert not list(settings.data_dir.glob(".restore_tmp-*"))
            # Bestehende Daten sind unangetastet und die DB funktioniert weiter
            assert await db.schema_version() == 4
        finally:
            await db.close()

    run(body())


def test_restore_after_hook_failure_recovers_and_reports_error(settings):
    async def body():
        db, svc = await _open(settings)
        calls = {"before": 0, "after": 0}
        try:
            await _insert_spool(db, "SP-ALT")
            backup = await svc.create_backup("manual")
            await db.execute("DELETE FROM spools")
            await _insert_spool(db, "SP-NEU")

            async def before() -> None:
                calls["before"] += 1
                await db.close()

            async def after() -> None:
                calls["after"] += 1
                await db.connect()
                if calls["after"] == 1:
                    raise RuntimeError("erster Start fehlgeschlagen")

            with pytest.raises(BackupError) as info:
                await svc.restore_backup(
                    backup["name"], before_restore=before, after_restore=after
                )
            assert info.value.message == "Wiederherstellung fehlgeschlagen."
            assert info.value.status_code == 500
            assert calls == {"before": 1, "after": 2}
            rows = await db.fetchall("SELECT code FROM spools ORDER BY id")
            assert [row["code"] for row in rows] == ["SP-ALT"]
        finally:
            await db.close()

    run(body())


def test_restore_before_hook_failure_attempts_after_recovery(settings):
    async def body():
        db, svc = await _open(settings)
        calls = {"before": 0, "after": 0}
        try:
            await _insert_spool(db, "SP-ALT")
            backup = await svc.create_backup("manual")

            async def before() -> None:
                calls["before"] += 1
                raise RuntimeError("vorher kaputt")

            async def after() -> None:
                calls["after"] += 1
                if not db.is_connected:
                    await db.connect()

            with pytest.raises(BackupError) as info:
                await svc.restore_backup(
                    backup["name"], before_restore=before, after_restore=after
                )
            assert info.value.message == "Wiederherstellung fehlgeschlagen."
            assert info.value.status_code == 500
            assert calls == {"before": 1, "after": 1}
            assert db.is_connected
            rows = await db.fetchall("SELECT code FROM spools ORDER BY id")
            assert [row["code"] for row in rows] == ["SP-ALT"]
        finally:
            if db.is_connected:
                await db.close()

    run(body())


def test_backup_loop_creates_auto_backup(settings):
    async def body():
        db, svc = await _open(settings)
        svc.interval = 0.02
        try:
            await svc.start()
            backups = []
            for _ in range(100):
                await asyncio.sleep(0.02)
                backups = await svc.list_backups()
                if backups:
                    break
            assert len(backups) == 1
            assert backups[0]["kind"] == "auto"
        finally:
            await svc.stop()
            await db.close()

    run(body())


# ------------------------------------------------------------------ API-Tests
def _build_app(settings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        ensure_data_dirs(settings)
        db = Database(settings.db_path)
        await db.connect()
        svc = BackupService(db, settings, version="0.1.0")
        events: list[str] = []

        async def before() -> None:
            events.append("before")
            await db.close()

        async def after() -> None:
            events.append("after")
            await db.connect()

        app.state.db = db
        app.state.backup = svc
        app.state.restore_hooks = {"before": before, "after": after}
        app.state.hook_events = events
        try:
            yield
        finally:
            await db.close()

    app = FastAPI(lifespan=lifespan)
    app.include_router(backup_router)
    return app


def test_backup_api_flow(settings):
    with TestClient(_build_app(settings)) as client:
        res = client.get("/api/backup")
        assert res.status_code == 200
        body = res.json()
        assert body["backups"] == []
        assert body["settings"] == {"auto_enabled": True, "interval_hours": 24, "keep": 14}
        assert body["last_backup_at"] is None
        assert body["next_auto_at"] is None

        res = client.post("/api/backup")
        assert res.status_code == 201
        created = res.json()
        backup = created["backup"]
        assert backup["kind"] == "manual"
        assert BACKUP_NAME_RE.match(backup["name"])
        overview = created["overview"]
        assert len(overview["backups"]) == 1
        assert overview["backups"][0]["name"] == backup["name"]
        assert overview["last_backup_at"] == backup["created_at"]
        name = backup["name"]

        res = client.get(f"/api/backup/{name}/download")
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("application/zip")
        assert "attachment" in res.headers["content-disposition"]
        assert name in res.headers["content-disposition"]
        assert res.content[:2] == b"PK"

        res = client.put(
            "/api/backup/settings",
            json={"auto_enabled": False, "interval_hours": 6, "keep": 4},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["settings"] == {"auto_enabled": False, "interval_hours": 6, "keep": 4}
        assert body["next_auto_at"] is None

        res = client.put("/api/backup/settings", json={"keep": 0})
        assert res.status_code == 400
        assert res.json()["detail"] == (
            "Anzahl aufzubewahrender Backups muss zwischen 1 und 100 liegen."
        )
        res = client.put("/api/backup/settings", json={"auto_enabled": "ja"})
        assert res.status_code == 400
        assert res.json()["detail"] == "auto_enabled muss true oder false sein."

        res = client.post(f"/api/backup/{name}/restore", json={})
        assert res.status_code == 400
        assert res.json()["detail"] == "Bitte Wiederherstellung bestätigen."
        res = client.post(f"/api/backup/{name}/restore", json={"confirm": False})
        assert res.status_code == 400

        res = client.post(f"/api/backup/{name}/restore", json={"confirm": True})
        assert res.status_code == 200
        restored = res.json()
        assert restored["ok"] is True
        assert restored["restored_from"] == name
        assert "-pre_restore" in restored["safety_backup"]
        assert client.app.state.hook_events == ["before", "after"]

        res = client.get("/api/backup")
        assert res.status_code == 200
        names = {b["name"] for b in res.json()["backups"]}
        assert {name, restored["safety_backup"]} <= names
        assert res.json()["last_backup_at"] is not None

        res = client.delete(f"/api/backup/{name}")
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is True
        assert body["message"] == "Backup gelöscht."
        assert name not in {b["name"] for b in body["overview"]["backups"]}

        res = client.delete(f"/api/backup/{name}")
        assert res.status_code == 404
        assert res.json()["detail"] == "Backup nicht gefunden."
        res = client.get("/api/backup/kaputt.zip/download")
        assert res.status_code == 400
        assert res.json()["detail"] == "Ungültiger Backup-Name."
        res = client.get("/api/backup/kobra-backup-20260101-000000-manual.zip/download")
        assert res.status_code == 404
        assert res.json()["detail"] == "Backup nicht gefunden."


def test_backup_api_without_service_returns_503():
    app = FastAPI()
    app.include_router(backup_router)
    with TestClient(app) as client:
        res = client.get("/api/backup")
        assert res.status_code == 503
        assert res.json()["detail"] == (
            "Der Backup-Dienst ist auf diesem Server nicht eingerichtet."
        )
