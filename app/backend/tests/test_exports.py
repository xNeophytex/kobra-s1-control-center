"""Tests für Exporte (JSON, Spulen-CSV, Historie-CSV; Welle 5, Agent 13)."""

from __future__ import annotations

import asyncio
import csv
import io
import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from kobra.api.export import router as export_router
from kobra.config import ensure_data_dirs
from kobra.db import Database
from kobra.exports import build_history_csv, build_json_export, build_spools_csv

SECRET_FILE_CONTENT = "eyJhbGciOiJIUzI1NiJ9.ZXhwb3J0LXRlc3Q.c2VjcmV0"

SPOOLS_HEADER = (
    "Code;Hersteller;Material;Farbe;Farbcode;Netto_g;Rest_g;Restquelle;"
    "Preis_pro_kg_EUR;Kaufpreis_EUR;Lagerort;Fach;Status;Angelegt"
)
HISTORY_HEADER = (
    "ID;Dateiname;Status;Quelle;Start;Ende;Dauer_Min;Material;Farbe;Gramm;"
    "Kosten_EUR;Spulen;Notiz;Fehlercode;Fehlermeldung"
)


def run(coro):
    return asyncio.run(coro)


def _iso(dt: datetime | None = None) -> str:
    return (dt or datetime.now(timezone.utc)).isoformat(timespec="seconds")


async def _open(settings):
    ensure_data_dirs(settings)
    db = Database(settings.db_path)
    await db.connect()
    return db


def test_json_export_contains_tables_parsed_values_and_no_secrets(settings):
    async def body():
        db = await _open(settings)
        try:
            now = _iso()
            await db.set_setting("demo_mode", "0")
            await db.set_setting("my_secret_value", "darf-nicht-raus")
            await db.set_setting("notify_smtp_password", "auch-geheim")
            (settings.secrets_dir / "anycubic_token.txt").write_text(
                SECRET_FILE_CONTENT, encoding="utf-8"
            )
            await db.execute(
                "INSERT INTO spools(code, material, created_at, updated_at) VALUES (?,?,?,?)",
                ("SP-0001", "PLA", now, now),
            )
            await db.execute(
                "INSERT INTO spool_usage(spool_id, grams, cost_eur, material, source, job_ref, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (1, 12.5, 0.25, "PLA", "job", "job-1", now),
            )
            await db.execute(
                "INSERT INTO files(filename, stored_name, size_bytes, uploaded_at, updated_at, "
                "analysis_json, favorite, notes) VALUES (?,?,?,?,?,?,?,?)",
                (
                    "Benchy.gcode",
                    "abc.gcode",
                    1234,
                    now,
                    now,
                    json.dumps({"layers": 10}),
                    1,
                    "Lieblingsdruck",
                ),
            )
            await db.execute(
                "INSERT INTO cloud_files_cache(cloud_file_id, data_json, fetched_at) VALUES (?,?,?)",
                (55, json.dumps({"name": "Wolke.gcode", "gcode_id": 77}), now),
            )
            await db.execute(
                "INSERT INTO queue_items(position, source, filename, status, created_at, "
                "slot_map_json, required_json, check_json, note) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    1,
                    "local",
                    "Benchy.gcode",
                    "queued",
                    now,
                    json.dumps({"1": 3}),
                    json.dumps([{"slot": "1", "material": "PLA"}]),
                    json.dumps({"ok": True}),
                    "Queue-Notiz",
                ),
            )
            await db.execute(
                "INSERT INTO print_history(job_ref, status, source, filename, started_at, ended_at, "
                "duration_s, note, usage_json, attributed_json, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "job-1",
                    "finished",
                    "live",
                    "Benchy.gcode",
                    now,
                    now,
                    3600.0,
                    "Schön geworden",
                    json.dumps([{"material": "PLA", "grams": 12.5, "cost_eur": 0.25}]),
                    json.dumps([{"slot": "1", "booked": True}]),
                    now,
                    now,
                ),
            )
            await db.execute(
                "INSERT INTO notifications(created_at, kind, severity, title, message, data_json, "
                "dedupe_key, delivery_json) VALUES (?,?,?,?,?,?,?,?)",
                (
                    now,
                    "print_finished",
                    "info",
                    "Druck abgeschlossen",
                    "Fertig.",
                    json.dumps({"demo": False}),
                    "secret-dedupe-key",
                    json.dumps({"telegram": "disabled"}),
                ),
            )
            await db.execute(
                "INSERT INTO maintenance_tasks(name, created_at, updated_at) VALUES (?,?,?)",
                ("Eigene Wartung", now, now),
            )
            await db.execute(
                "INSERT INTO material_profiles(material, nozzle_temp_c, is_builtin, created_at, updated_at) "
                "VALUES (?,?,?,?,?)",
                ("PLA", 210, 1, now, now),
            )

            export = await build_json_export(db, version="0.1.0")
            text = json.dumps(export, ensure_ascii=False)
            assert export["export_version"] == 1
            assert export["app_version"] == "0.1.0"
            assert export["exported_at"]
            data = export["data"]
            expected_tables = {
                "spools",
                "spool_usage",
                "spool_dryings",
                "ace_assignments",
                "nozzle_state",
                "nozzle_resets",
                "job_tracking",
                "files",
                "cloud_files_cache",
                "queue_items",
                "print_history",
                "maintenance_tasks",
                "maintenance_logs",
                "material_profiles",
                "notifications",
                "settings",
            }
            assert expected_tables <= set(data)

            assert len(data["spools"]) == 1
            assert data["spool_usage"][0]["grams"] == 12.5
            file_row = data["files"][0]
            assert file_row["favorite"] is True
            assert file_row["analysis_json"] == {"layers": 10}
            assert file_row["notes"] == "Lieblingsdruck"
            assert data["cloud_files_cache"][0]["data"]["name"] == "Wolke.gcode"
            queue_row = data["queue_items"][0]
            assert queue_row["slot_map"] == {"1": 3}
            assert queue_row["required"] == [{"slot": "1", "material": "PLA"}]
            assert queue_row["check"] == {"ok": True}
            assert "slot_map_json" not in queue_row
            history_row = data["print_history"][0]
            assert history_row["usage"][0]["grams"] == 12.5
            assert history_row["attributed"] == [{"slot": "1", "booked": True}]
            notification = data["notifications"][0]
            assert notification["data"] == {"demo": False}
            assert notification["delivery"] == {"telegram": "disabled"}
            assert "dedupe_key" not in notification

            settings_keys = {row["key"] for row in data["settings"]}
            assert "demo_mode" in settings_keys
            assert "my_secret_value" not in settings_keys
            assert "notify_smtp_password" not in settings_keys
            assert SECRET_FILE_CONTENT not in text
            assert "darf-nicht-raus" not in text
            assert "auch-geheim" not in text
            assert "secret-dedupe-key" not in text
        finally:
            await db.close()

    run(body())


def test_spools_csv_format_empty_db_and_formula_protection(settings):
    async def body():
        db = await _open(settings)
        try:
            empty = await build_spools_csv(db)
            assert empty.startswith("\ufeff")
            assert empty[1:].split("\r\n")[0] == SPOOLS_HEADER
            rows = list(csv.reader(io.StringIO(empty[1:]), delimiter=";"))
            assert len(rows) == 1

            now = _iso()
            await db.execute(
                "INSERT INTO spools(code, manufacturer, material, color_name, color_hex, "
                "net_weight_g, remaining_g, remaining_source, price_per_kg_eur, purchase_price_eur, "
                "storage_location, shelf, status, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "=SP-1",
                    "+Hersteller",
                    "PLA",
                    "-Rot;Spezial",
                    "#ff0000",
                    1000,
                    480.5,
                    "manual",
                    19.99,
                    None,
                    "Regal A",
                    "2",
                    "active",
                    "2026-12-29T10:00:00+00:00",
                    now,
                ),
            )
            await db.execute(
                "INSERT INTO spools(code, material, created_at, updated_at) VALUES (?,?,?,?)",
                ("SP-0002", "PETG", now, now),
            )
            text = await build_spools_csv(db)
            assert text.startswith("\ufeff")
            rows = list(csv.reader(io.StringIO(text[1:]), delimiter=";"))
            assert rows[0] == SPOOLS_HEADER.split(";")
            assert len(rows) == 3
            first = rows[1]
            assert len(first) == len(SPOOLS_HEADER.split(";"))
            assert first[0] == "'=SP-1"
            assert first[1] == "'+Hersteller"
            assert first[3] == "'-Rot;Spezial"
            assert first[5] == "1000,00"
            assert first[6] == "480,50"
            assert first[8] == "19,99"
            assert first[9] == ""
            second = rows[2]
            assert second[0] == "SP-0002"
            assert second[5] == ""
            assert second[6] == ""
        finally:
            await db.close()

    run(body())


def test_history_csv_format_and_formula_protection(settings):
    async def body():
        db = await _open(settings)
        try:
            empty = await build_history_csv(db)
            assert empty.startswith("\ufeff")
            assert empty[1:].split("\r\n")[0] == HISTORY_HEADER
            rows = list(csv.reader(io.StringIO(empty[1:]), delimiter=";"))
            assert len(rows) == 1

            now = _iso()
            usage = [
                {"material": "PLA", "color_name": "Orange", "color_hex": "#ff7a2f",
                 "spool_code": "SP-0001", "grams": 10.0, "cost_eur": 0.2},
                {"material": "PLA", "color_name": "Schwarz", "color_hex": "#000000",
                 "spool_code": "SP-0002", "grams": 2.5, "cost_eur": None},
            ]
            await db.execute(
                "INSERT INTO print_history(job_ref, status, source, filename, started_at, ended_at, "
                "duration_s, note, usage_json, attributed_json, created_at, updated_at, error_code, error_message) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "job-1",
                    "failed",
                    "live",
                    "=CMD|' /C calc'!A0.gcode",
                    "2026-12-29T10:00:00+00:00",
                    "2026-12-29T11:30:00+00:00",
                    5400.0,
                    "Zeile1\nZeile2",
                    json.dumps(usage),
                    "[]",
                    now,
                    now,
                    11801,
                    "Spaghetti erkannt",
                ),
            )
            await db.execute(
                "INSERT INTO print_history(job_ref, status, source, filename, started_at, ended_at, "
                "duration_s, note, usage_json, attributed_json, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "job-2",
                    "finished",
                    "live",
                    "Ohne_Verbrauch.gcode",
                    "2026-12-28T10:00:00+00:00",
                    "2026-12-28T11:00:00+00:00",
                    None,
                    None,
                    "[]",
                    "[]",
                    now,
                    now,
                ),
            )
            text = await build_history_csv(db)
            assert text.startswith("\ufeff")
            rows = list(csv.reader(io.StringIO(text[1:]), delimiter=";"))
            assert rows[0] == HISTORY_HEADER.split(";")
            assert len(rows) == 3
            first = rows[1]
            assert len(first) == len(HISTORY_HEADER.split(";"))
            assert first[0] == "1"
            assert first[1] == "'=CMD|' /C calc'!A0.gcode"
            assert first[2] == "failed"
            assert first[3] == "live"
            assert first[6] == "90,0"
            assert first[7] == "PLA"
            assert first[8] == "Orange | Schwarz"
            assert first[9] == "12,50"
            assert first[10] == "0,20"
            assert first[11] == "SP-0001 | SP-0002"
            assert first[12] == "Zeile1 Zeile2"
            assert first[13] == "11801"
            assert first[14] == "Spaghetti erkannt"

            second = rows[2]
            assert second[1] == "Ohne_Verbrauch.gcode"
            assert second[6] == ""
            assert second[7] == ""
            assert second[8] == ""
            assert second[9] == ""
            assert second[10] == ""
            assert second[11] == ""
            assert second[12] == ""
        finally:
            await db.close()

    run(body())


def _build_app(settings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db = await _open(settings)
        app.state.db = db
        try:
            yield
        finally:
            await db.close()

    app = FastAPI(lifespan=lifespan)
    app.include_router(export_router)
    return app


def test_export_api_downloads(settings):
    with TestClient(_build_app(settings)) as client:
        res = client.get("/api/export/json")
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("application/json")
        assert res.headers["cache-control"] == "no-store"
        disposition = res.headers["content-disposition"]
        assert "attachment" in disposition
        assert "kobra-export-" in disposition and ".json" in disposition
        body = res.json()
        assert body["export_version"] == 1
        assert "spools" in body["data"]

        res = client.get("/api/export/spools.csv")
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/csv")
        assert res.headers["cache-control"] == "no-store"
        assert "spulen-" in res.headers["content-disposition"]
        assert ".csv" in res.headers["content-disposition"]
        assert res.content.startswith(b"\xef\xbb\xbf")
        assert res.content.decode("utf-8-sig").startswith("Code;Hersteller;Material;")

        res = client.get("/api/export/history.csv")
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/csv")
        assert res.headers["cache-control"] == "no-store"
        assert "druckhistorie-" in res.headers["content-disposition"]
        assert res.content.startswith(b"\xef\xbb\xbf")
        assert res.content.decode("utf-8-sig").startswith("ID;Dateiname;Status;")


def test_export_api_without_db_returns_503():
    app = FastAPI()
    app.include_router(export_router)
    with TestClient(app) as client:
        for path in ("/api/export/json", "/api/export/spools.csv", "/api/export/history.csv"):
            res = client.get(path)
            assert res.status_code == 503
            assert res.json()["detail"] == (
                "Die Datenbank ist auf diesem Server nicht eingerichtet."
            )
