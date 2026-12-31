"""Tests für Konfiguration und Datenbank."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from kobra.config import load_settings, parse_env_file
from kobra.db import Database


def test_defaults(tmp_path: Path):
    settings = load_settings(env={}, project_root=tmp_path)
    assert settings.host == "127.0.0.1"
    assert settings.port == 8000
    assert settings.data_dir == tmp_path / "data"
    assert settings.demo_mode_default is False
    assert settings.log_level == "info"


def test_env_file_and_env_override(tmp_path: Path):
    (tmp_path / ".env").write_text(
        "# Kommentar\nKOBRA_PORT=8123\nKOBRA_HOST=0.0.0.0\n"
        "KOBRA_DEMO_MODE=1\nKOBRA_DATA_DIR='meine_daten'\n",
        encoding="utf-8",
    )
    settings = load_settings(env={"KOBRA_PORT": "9000"}, project_root=tmp_path)
    assert settings.port == 9000
    assert settings.host == "0.0.0.0"
    assert settings.demo_mode_default is True
    assert settings.data_dir == (tmp_path / "meine_daten").resolve()


def test_env_file_parser_ignores_invalid_lines():
    parsed = parse_env_file(Path("/gibt/es/nicht/.env"))
    assert parsed == {}


def test_invalid_port_falls_back(tmp_path: Path):
    settings = load_settings(env={"KOBRA_PORT": "99999"}, project_root=tmp_path)
    assert settings.port == 8000
    settings = load_settings(env={"KOBRA_PORT": "abc"}, project_root=tmp_path)
    assert settings.port == 8000


def test_db_migration_and_idempotency(tmp_path: Path):
    async def body():
        path = tmp_path / "data" / "kobra.db"
        db1 = Database(path)
        await db1.connect()
        assert await db1.schema_version() == 4
        tables = {row["name"] for row in await db1.fetchall("SELECT name FROM sqlite_master WHERE type='table'")}
        for name in (
            "spools", "spool_usage", "ace_assignments", "nozzle_state", "job_tracking", "files",
            "queue_items", "print_history", "notifications", "maintenance_tasks",
            "maintenance_logs", "material_profiles", "notification_dedupe",
        ):
            assert name in tables
        tasks = await db1.fetchall("SELECT name FROM maintenance_tasks ORDER BY id")
        assert [row["name"] for row in tasks][:3] == [
            "Düsenwechsel", "Düse reinigen", "Druckbett reinigen"
        ]
        assert len(tasks) == 9
        file_cols = {row["name"] for row in await db1.fetchall("PRAGMA table_info(files)")}
        assert {"favorite", "notes"} <= file_cols
        job_cols = {row["name"] for row in await db1.fetchall("PRAGMA table_info(job_tracking)")}
        assert {"error_code", "error_message"} <= job_cols
        nozzle = await db1.fetchone("SELECT * FROM nozzle_state WHERE id = 1")
        assert nozzle is not None and nozzle["total_g"] == 0
        assert await db1.get_setting("demo_mode") is None
        await db1.set_setting("demo_mode", "1")
        assert await db1.get_setting("demo_mode") == "1"
        await db1.set_setting("demo_mode", "0")
        assert await db1.get_setting("demo_mode") == "0"
        await db1.close()

        # Zweiter Start auf derselben Datei: keine doppelte Migration
        db2 = Database(path)
        await db2.connect()
        assert await db2.schema_version() == 4
        assert await db2.get_setting("demo_mode") == "0"
        assert db2.size_bytes() > 0
        await db2.close()

    asyncio.run(body())


def test_set_settings_rolls_back_on_write_error(tmp_path: Path):
    async def body():
        db = Database(tmp_path / "data" / "kobra.db")
        await db.connect()
        try:
            await db.execute(
                "CREATE TRIGGER settings_no_bad BEFORE INSERT ON settings "
                "WHEN NEW.value = 'bad' BEGIN SELECT RAISE(ABORT, 'bad'); END"
            )
            with pytest.raises(Exception):
                await db.set_settings({"test_ok": "1", "test_bad": "bad"})
            assert await db.get_setting("test_ok") is None
            assert await db.get_setting("test_bad") is None
            await db.set_settings({"test_ok": "1", "test_two": "2"})
            assert await db.get_setting("test_ok") == "1"
            assert await db.get_setting("test_two") == "2"
        finally:
            await db.close()

    asyncio.run(body())


def test_migration_4_backfills_dedupe_marks_from_existing_notifications(tmp_path: Path):
    async def body():
        path = tmp_path / "data" / "kobra.db"
        db = Database(path)
        await db.connect()
        # Bestehende Datenbank im Stand von Migration 3 nachstellen.
        await db.execute("DROP TABLE notification_dedupe")
        await db.execute("DELETE FROM schema_migrations WHERE version = 4")
        await db.execute(
            "INSERT INTO notifications(created_at, kind, severity, title, message, "
            "data_json, read, dedupe_key, delivery_json) "
            "VALUES (?, ?, ?, ?, ?, ?, 0, ?, NULL)",
            (
                "2026-01-01T00:00:00+00:00",
                "maintenance_due",
                "warn",
                "Wartung fällig",
                "Text",
                "{}",
                "maintenance_due:1:never:1.0:None",
            ),
        )
        await db.close()

        db2 = Database(path)
        await db2.connect()
        assert await db2.schema_version() == 4
        tables = {
            row["name"]
            for row in await db2.fetchall("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert "notification_dedupe" in tables
        marks = await db2.fetchall("SELECT dedupe_key FROM notification_dedupe")
        assert [row["dedupe_key"] for row in marks] == [
            "maintenance_due:1:never:1.0:None"
        ]
        notes = await db2.fetchall("SELECT title FROM notifications")
        assert [row["title"] for row in notes] == ["Wartung fällig"]
        await db2.close()

    asyncio.run(body())
