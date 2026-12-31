"""Tests für Filament-Service, Job-Tracking, Düsenzähler und Startprüfung."""

from __future__ import annotations

import asyncio
import json

import pytest

from kobra import filament_calc as fc
from kobra.db import Database
from kobra.filament import (
    FilamentError,
    FilamentService,
    add_nozzle_use,
    check_filament_for_slots,
)
from kobra.schemas import Ace, AceSlot, Job, PrinterError, PrinterState


def _slot(
    index: int,
    material: str | None = "PLA",
    loaded: bool = False,
    remaining: float | None = 500.0,
    color_hex: str | None = "#ff7a2f",
    color_name: str | None = None,
) -> AceSlot:
    return AceSlot(
        index=index,
        present=material is not None,
        material=material,
        color_hex=color_hex,
        color_name=color_name,
        loaded=loaded,
        remaining_g=remaining,
    )


def make_state(
    status: str = "printing",
    usage: float | None = None,
    loaded: int | None = 3,
    slots: list[AceSlot] | None = None,
    source: str = "demo",
    with_job: bool = True,
    error: PrinterError | None = None,
    model_id: int = 40001,
    filename: str = "Test.gcode",
    progress: float = 10.0,
) -> PrinterState:
    if slots is None:
        slots = [
            _slot(1, "PLA", color_hex="#2f3138"),
            _slot(2, "PETG", color_hex="#e9e4d9"),
            _slot(3, "PLA", color_hex="#ff7a2f"),
            _slot(4, "PLA", color_hex="#8a8c93"),
        ]
    for slot in slots:
        slot.loaded = loaded is not None and slot.index == loaded
    job = None
    if with_job and status in ("printing", "paused"):
        job = Job(filename=filename, progress_pct=progress, filament_used_mm=usage)
    return PrinterState(
        source=source,  # type: ignore[arg-type]
        online=True,
        status=status,  # type: ignore[arg-type]
        job=job,
        ace=Ace(model="ACE Pro Gen 1", model_id=model_id, slots=slots),
        error=error,
    )


class FakeController:
    def __init__(self, state: PrinterState) -> None:
        self.state = state

    async def get_state(self) -> PrinterState:
        return self.state


def _run(body):
    asyncio.run(body())


async def _open_db(tmp_path) -> Database:
    db = Database(tmp_path / "data" / "kobra.db")
    await db.connect()
    return db


# ------------------------------------------------------------------ Spulen-CRUD
def test_spool_code_remaining_and_prices(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        try:
            first = await svc.create_spool(
                {
                    "material": "pla",
                    "color_name": "Orange",
                    "color_hex": "#FF7A2F",
                    "net_weight_g": 1000,
                    "remaining_g": 480,
                    "purchase_price_eur": 20,
                    "purchase_date": "2026-01-15",
                    "vendor": "Testshop",
                    "storage_location": "Regal A",
                }
            )
            assert first["code"] == "SP-0001"
            assert first["material"] == "PLA"
            assert first["color_hex"] == "#ff7a2f"
            assert first["remaining_g"] == 480
            assert first["remaining_source"] == "manual"
            assert first["remaining_pct"] == 48.0
            assert first["price_per_kg_effective"] == 20.0
            assert first["low"] is False
            assert first["qr_url"] == "/api/filament/spools/1/qr.svg"
            assert first["usage"] == []
            assert first["dryings"] == []
            assert first["suggested_drying"] is None or isinstance(
                first["suggested_drying"], dict
            )

            second = await svc.create_spool({"material": "PETG"})
            assert second["code"] == "SP-0002"
            assert second["remaining_g"] is None
            assert second["remaining_source"] is None
            assert second["remaining_pct"] is None
            assert second["price_per_kg_effective"] is None
            assert second["diameter_mm"] == 1.75

            # Restmenge 0 → empty, Restmenge > 0 → wieder active
            await svc.set_remaining(first["id"], 0)
            detail = await svc.detail(first["id"])
            assert detail["status"] == "empty"
            assert detail["remaining_source"] == "manual"
            assert detail["low"] is True
            await svc.set_remaining(first["id"], 120)
            detail = await svc.detail(first["id"])
            assert detail["status"] == "active"
            assert detail["remaining_pct"] == 12.0
            assert detail["low"] is True  # <= 15 %
            # Restmenge leeren → unbekannt
            detail = await svc.set_remaining(first["id"], None)
            assert detail["remaining_g"] is None
            assert detail["remaining_source"] is None
            assert detail["remaining_pct"] is None
        finally:
            await db.close()

    _run(body)


def test_spool_validation_messages(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        try:
            with pytest.raises(FilamentError) as exc:
                await svc.create_spool({"color_name": "Rot"})
            assert exc.value.message == "Material fehlt."
            assert exc.value.status_code == 400

            with pytest.raises(FilamentError) as exc:
                await svc.create_spool({"material": "PLA", "color_hex": "rot"})
            assert exc.value.message == "Farbe muss ein Hex-Wert wie #ff7a2f sein."

            with pytest.raises(FilamentError) as exc:
                await svc.create_spool({"material": "PLA", "remaining_g": -5})
            assert exc.value.message == "Restmenge darf nicht negativ sein."

            with pytest.raises(FilamentError) as exc:
                await svc.create_spool({"material": "PLA", "net_weight_g": 0})
            assert exc.value.message == "Nettogewicht muss größer als 0 sein."

            with pytest.raises(FilamentError) as exc:
                await svc.create_spool({"material": "PLA", "status": "kaputt"})
            assert exc.value.message == "Status muss active oder empty sein."

            with pytest.raises(FilamentError) as exc:
                await svc.create_spool({"material": "PLA", "color_style": "matt"})
            assert exc.value.message == "Farbe-Stil muss normal, gradient oder silk sein."

            with pytest.raises(FilamentError) as exc:
                await svc.create_spool({"material": "PLA", "purchase_date": "15.01.2026"})
            assert exc.value.message == "Kaufdatum muss im Format JJJJ-MM-TT sein."

            with pytest.raises(FilamentError) as exc:
                await svc.detail(999)
            assert exc.value.status_code == 404
            assert exc.value.message == "Spool nicht gefunden."
        finally:
            await db.close()

    _run(body)


def test_spool_update_partial_and_delete_keeps_history(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        try:
            spool = await svc.create_spool(
                {"material": "PLA", "net_weight_g": 1000, "remaining_g": 900}
            )
            sid = spool["id"]
            updated = await svc.update_spool(sid, {"color_name": "Blau"})
            assert updated["color_name"] == "Blau"
            assert updated["remaining_g"] == 900
            assert updated["remaining_source"] == "manual"

            updated = await svc.update_spool(sid, {"remaining_g": 700})
            assert updated["remaining_g"] == 700
            assert updated["remaining_source"] == "manual"

            # Verbrauch buchen, dann löschen: Historie bleibt ohne Spool-Bezug
            await svc.add_manual_usage(sid, {"grams": 50, "note": "Test"})
            await svc.assign_slot(2, sid)
            result = await svc.delete_spool(sid)
            assert result == {"ok": True, "message": "Spool gelöscht."}
            usage_rows = await db.fetchall("SELECT * FROM spool_usage")
            assert len(usage_rows) == 1
            assert usage_rows[0]["spool_id"] is None
            assignments = await db.fetchall("SELECT * FROM ace_assignments")
            assert all(row["spool_id"] is None for row in assignments)
        finally:
            await db.close()

    _run(body)


def test_manual_usage_books_costs_and_nozzle(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        try:
            spool = await svc.create_spool(
                {
                    "material": "PAHT-CF",
                    "net_weight_g": 1000,
                    "remaining_g": 500,
                    "price_per_kg_eur": 30,
                }
            )
            result = await svc.add_manual_usage(spool["id"], {"grams": 25, "note": "Rest"})
            assert result["usage"]["source"] == "manual"
            assert result["usage"]["cost_eur"] == 0.75
            assert result["spool"]["remaining_g"] == 475
            assert result["spool"]["remaining_source"] == "calculated"
            assert result["spool"]["used_g"] == 25
            assert result["spool"]["used_cost_eur"] == 0.75
            nozzle = await svc.nozzle_info()
            assert nozzle["total_g"] == 25
            assert nozzle["abrasive_g"] == 25
            assert nozzle["soft_limit_reached"] is False

            # Spule ohne Preis: Kosten bleiben None, nie 0
            cheap = await svc.create_spool(
                {"material": "PLA", "remaining_g": 100, "net_weight_g": 1000}
            )
            res = await svc.add_manual_usage(cheap["id"], {"grams": 10})
            assert res["usage"]["cost_eur"] is None
            assert res["spool"]["used_cost_eur"] is None
            nozzle = await svc.nozzle_info()
            assert nozzle["total_g"] == 35
            assert nozzle["abrasive_g"] == 25

            with pytest.raises(FilamentError) as exc:
                await svc.add_manual_usage(spool["id"], {"grams": 0})
            assert exc.value.message == "Menge muss größer als 0 sein."
        finally:
            await db.close()

    _run(body)


# ------------------------------------------------------------------ Trocknen
def test_dry_spool_and_suggestion_with_clamp(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        svc._controller = FakeController(make_state(status="idle", with_job=False))
        try:
            petg = await svc.create_spool({"material": "PETG"})
            detail = await svc.detail(petg["id"])
            assert detail["suggested_drying"] == {
                "temp_c": 55,
                "duration_min": 360,
                "clamped": True,
            }
            pla = await svc.create_spool({"material": "PLA"})
            detail = await svc.detail(pla["id"])
            assert detail["suggested_drying"] == {
                "temp_c": 45,
                "duration_min": 360,
                "clamped": False,
            }
            dried = await svc.dry_spool(
                petg["id"], {"temp_c": 55, "duration_min": 360, "note": "ACE Pro"}
            )
            assert len(dried["dryings"]) == 1
            assert dried["dryings"][0]["note"] == "ACE Pro"
            assert dried["last_dried_at"] is not None
            assert dried["drying_count"] == 1
            with pytest.raises(FilamentError) as exc:
                await svc.dry_spool(petg["id"], {"temp_c": -1})
            assert exc.value.message == "Temperatur muss größer als 0 sein."
        finally:
            await db.close()

    _run(body)


# ------------------------------------------------------------------ Düsenzähler
def test_nozzle_update_and_reset_archives_counters(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        try:
            spool = await svc.create_spool(
                {"material": "PAHT-CF", "remaining_g": 1000, "net_weight_g": 1000}
            )
            await svc.add_manual_usage(spool["id"], {"grams": 30})
            nozzle = await svc.nozzle_info()
            assert nozzle["total_g"] == 30
            assert nozzle["abrasive_g"] == 30
            assert nozzle["nozzle_type"] == "brass"
            assert nozzle["diameter_mm"] == 0.4
            assert nozzle["counters_note"].startswith("Zähler dieser App")

            updated = await svc.update_nozzle(
                {"nozzle_type": "hardened_steel", "diameter_mm": 0.6}
            )
            assert updated["nozzle_type"] == "hardened_steel"
            assert updated["diameter_mm"] == 0.6
            assert updated["total_g"] == 0
            assert updated["abrasive_g"] == 0
            assert updated["last_changed_at"] is not None
            assert updated["installed_at"] is not None
            assert len(updated["resets"]) == 1
            assert updated["resets"][0]["old_total_g"] == 30
            assert updated["resets"][0]["old_abrasive_g"] == 30
            assert updated["resets"][0]["old_nozzle_type"] == "brass"

            await svc.add_manual_usage(spool["id"], {"grams": 5})
            unchanged = await svc.update_nozzle({"reset_counters": False})
            assert unchanged["total_g"] == 5
            assert len(unchanged["resets"]) == 1

            with pytest.raises(FilamentError) as exc:
                await svc.update_nozzle({"diameter_mm": 1.5})
            assert exc.value.message == "Durchmesser muss zwischen 0,2 und 1,2 mm liegen."
            with pytest.raises(FilamentError) as exc:
                await svc.update_nozzle({"nozzle_type": "gold"})
            assert "Düsentyp" in exc.value.message

            reset = await svc.reset_nozzle({"note": "Neue Düse"})
            assert reset["total_g"] == 0
            assert len(reset["resets"]) == 2
            assert reset["resets"][0]["note"] == "Neue Düse"
            assert reset["resets"][0]["old_total_g"] == 5

            # Abrasiv-Richtwert
            await add_nozzle_use(db, 1000.0, "CF-PLA")
            nozzle = await svc.nozzle_info()
            assert nozzle["soft_limit_reached"] is True
        finally:
            await db.close()

    _run(body)


# ------------------------------------------------------------------ Job-Tracking
def test_job_finish_books_slots_and_nozzle(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        try:
            a = await svc.create_spool(
                {
                    "material": "PLA",
                    "color_name": "Orange",
                    "net_weight_g": 1000,
                    "remaining_g": 800,
                    "price_per_kg_eur": 20,
                }
            )
            b = await svc.create_spool(
                {
                    "material": "PETG",
                    "color_name": "Weiß",
                    "net_weight_g": 1000,
                    "remaining_g": 600,
                    "purchase_price_eur": 30,
                }
            )
            await svc.assign_slot(1, a["id"])
            await svc.assign_slot(2, b["id"])

            await svc.process_state(make_state(usage=10, loaded=1))
            await svc.process_state(make_state(usage=30, loaded=1))
            await svc.process_state(make_state(usage=50, loaded=2))
            await svc.process_state(make_state(usage=70, loaded=2))
            running = await svc.list_jobs(5)
            assert len(running) == 1
            assert running[0]["status"] == "running"
            assert running[0]["fed_mm"] == {"1": 40.0, "2": 20.0}

            # Druckende: Zustand finished ohne Job
            await svc.process_state(
                make_state(status="finished", usage=70, loaded=None, with_job=False)
            )
            jobs = await svc.list_jobs(5)
            assert len(jobs) == 1
            job = jobs[0]
            assert job["status"] == "finished"
            assert job["charged"] is True
            assert job["supplies_usage_mm"] == 70
            assert len(job["attributed"]) == 2

            mm1 = 70 * 40 / 60
            mm2 = 70 * 20 / 60
            g1 = round(fc.mm_to_grams(mm1, "PLA"), 2)
            g2 = round(fc.mm_to_grams(mm2, "PETG"), 2)
            attr = {e["slot_index"]: e for e in job["attributed"]}
            assert attr[1]["booked"] is True
            assert attr[1]["spool_code"] == a["code"]
            assert attr[1]["grams"] == g1
            assert attr[2]["booked"] is True
            assert attr[2]["grams"] == g2

            a_detail = await svc.detail(a["id"])
            b_detail = await svc.detail(b["id"])
            assert a_detail["remaining_g"] == round(800 - g1, 2)
            assert a_detail["remaining_source"] == "calculated"
            assert b_detail["remaining_g"] == round(600 - g2, 2)
            assert a_detail["usage"][0]["source"] == "job"
            assert a_detail["usage"][0]["cost_eur"] == fc.cost_of(g1, 20)
            assert b_detail["usage"][0]["cost_eur"] == fc.cost_of(g2, 30)

            nozzle = await svc.nozzle_info()
            assert nozzle["total_g"] == pytest.approx(g1 + g2, abs=0.02)
            assert nozzle["abrasive_g"] == 0

            # Keine weitere running-Zeile
            row = await db.fetchone(
                "SELECT COUNT(*) AS c FROM job_tracking WHERE status = 'running'"
            )
            assert row["c"] == 0
        finally:
            await db.close()

    _run(body)


def test_job_offline_grace_does_not_split_or_book(tmp_path, monkeypatch):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        try:
            spool = await svc.create_spool(
                {"material": "PLA", "net_weight_g": 1000, "remaining_g": 500}
            )
            await svc.assign_slot(3, spool["id"])
            await svc.process_state(make_state(usage=5, loaded=3))
            await svc.process_state(make_state(usage=15, loaded=3))
            offline = make_state(status="offline", usage=None, loaded=None, with_job=False)
            # Kurzer Aussetzer beendet den Job nicht
            await svc.process_state(offline)
            await svc.process_state(
                make_state(status="unknown", usage=None, loaded=None, with_job=False, source="none")
            )
            jobs = await svc.list_jobs(5)
            assert len(jobs) == 1
            assert jobs[0]["status"] == "running"
            # Verbindung kommt zurück, Druck läuft weiter
            await svc.process_state(make_state(usage=25, loaded=3))
            job = (await svc.list_jobs(5))[0]
            assert job["status"] == "running"
            assert job["supplies_usage_mm"] == 25
            # Dauerhaft unerreichbar: ehrlich als nicht gebucht vermerken
            monkeypatch.setattr("kobra.filament._UNREACHABLE_GRACE_SECONDS", 0.0)
            await svc.process_state(offline)
            jobs = await svc.list_jobs(5)
            job = jobs[0]
            assert job["status"] == "tracked"
            assert job["charged"] is False
            assert "nicht gebucht" in job["note"]
            assert job["supplies_usage_mm"] == 25
            detail = await svc.detail(spool["id"])
            assert detail["remaining_g"] == 500.0
            assert await db.fetchall("SELECT * FROM spool_usage") == []
            # Neuer Druck nach Rückkehr: neue Zeile, keine Doppelbuchung
            await svc.process_state(make_state(usage=10, loaded=3))
            jobs = await svc.list_jobs(5)
            assert len(jobs) == 2
            assert jobs[0]["status"] == "running"
            assert jobs[0]["supplies_usage_mm"] == 10
        finally:
            await db.close()

    _run(body)


def test_stop_resets_tracking_memory_and_reloads_from_db(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        try:
            spool = await svc.create_spool(
                {"material": "PLA", "net_weight_g": 1000, "remaining_g": 500}
            )
            await svc.assign_slot(3, spool["id"])
            await svc.process_state(make_state(usage=5, loaded=3))
            assert svc._active_ref is not None
            # Veraltete Speicherwerte simulieren (z. B. aus der Zeit vor einem Restore).
            svc._prev_usage = 100.0
            svc._fed = {3: 90.0}
            await svc.stop()
            assert svc._active_ref is None
            assert svc._prev_usage is None
            assert svc._fed == {}
            # Laufender Job wird frisch aus der Datenbank geladen.
            await svc.process_state(make_state(usage=15, loaded=3))
            await svc.process_state(make_state(usage=25, loaded=3))
            job = (await svc.list_jobs(5))[0]
            assert job["status"] == "running"
            assert job["supplies_usage_mm"] == 25
            assert job["fed_mm"] == {"3": 10.0}
        finally:
            await db.close()

    _run(body)


def test_job_cancel_books_actual_usage(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        try:
            spool = await svc.create_spool(
                {"material": "PLA", "net_weight_g": 1000, "remaining_g": 500}
            )
            await svc.assign_slot(2, spool["id"])
            await svc.process_state(make_state(usage=5, loaded=2))
            await svc.process_state(make_state(usage=15, loaded=2))
            # Abbruch: Drucker idle, kein Job
            await svc.process_state(
                make_state(status="idle", usage=None, loaded=None, with_job=False)
            )
            jobs = await svc.list_jobs(5)
            job = jobs[0]
            assert job["status"] == "cancelled"
            assert job["charged"] is True
            grams = round(fc.mm_to_grams(15, "PLA"), 2)
            assert job["attributed"][0]["slot_index"] == 2
            assert job["attributed"][0]["grams"] == grams
            detail = await svc.detail(spool["id"])
            assert detail["remaining_g"] == round(500 - grams, 2)
            assert detail["usage"][0]["source"] == "job"
        finally:
            await db.close()

    _run(body)


def test_job_error_marks_failed(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        try:
            await svc.process_state(make_state(usage=10, loaded=3))
            await svc.process_state(
                make_state(
                    status="error",
                    usage=10,
                    loaded=None,
                    with_job=False,
                    error=PrinterError(code=5, message="Düse verstopft"),
                )
            )
            job = (await svc.list_jobs(5))[0]
            assert job["status"] == "failed"
            assert job["note"] == "Düse verstopft"
            # Kein Slot zugewiesen → nichts gebucht, aber Versuch dokumentiert
            assert job["charged"] is False
            assert job["attributed"][0]["booked"] is False
            assert job["attributed"][0]["reason"] == "Kein Spool zugeordnet"
        finally:
            await db.close()

    _run(body)


def test_job_without_slot_books_nothing(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        try:
            spool = await svc.create_spool(
                {"material": "PLA", "net_weight_g": 1000, "remaining_g": 500}
            )
            await svc.assign_slot(1, spool["id"])
            await svc.process_state(make_state(usage=10, loaded=None))
            await svc.process_state(make_state(usage=20, loaded=None))
            await svc.process_state(
                make_state(status="finished", usage=20, loaded=None, with_job=False)
            )
            job = (await svc.list_jobs(5))[0]
            assert job["status"] == "finished"
            assert job["charged"] is False
            assert job["attributed"] == []
            assert "Keine Slot-Zuordnung" in job["note"]
            assert await db.fetchall("SELECT * FROM spool_usage") == []
            detail = await svc.detail(spool["id"])
            assert detail["remaining_g"] == 500
            nozzle = await svc.nozzle_info()
            assert nozzle["total_g"] == 0
        finally:
            await db.close()

    _run(body)


def test_job_unknown_remaining_not_booked(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        try:
            spool = await svc.create_spool({"material": "PLA"})
            await svc.assign_slot(3, spool["id"])
            await svc.process_state(make_state(usage=10, loaded=3))
            await svc.process_state(make_state(usage=30, loaded=3))
            await svc.process_state(
                make_state(status="finished", usage=30, loaded=None, with_job=False)
            )
            job = (await svc.list_jobs(5))[0]
            assert job["charged"] is False
            assert job["attributed"][0]["booked"] is False
            assert job["attributed"][0]["reason"] == "Restmenge unbekannt"
            assert await db.fetchall("SELECT * FROM spool_usage") == []
            detail = await svc.detail(spool["id"])
            assert detail["remaining_g"] is None
        finally:
            await db.close()

    _run(body)


def test_job_restart_resume_and_restart_finalize(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc1 = FilamentService(db, None)
        try:
            spool = await svc1.create_spool(
                {"material": "PLA", "net_weight_g": 1000, "remaining_g": 500}
            )
            await svc1.assign_slot(1, spool["id"])
            await svc1.process_state(make_state(usage=10, loaded=1))

            # Neustart: neuer Service auf derselben DB
            svc2 = FilamentService(db, None)
            await svc2.process_state(make_state(usage=30, loaded=1))
            await svc2.process_state(make_state(usage=50, loaded=1))
            await svc2.process_state(
                make_state(status="finished", usage=50, loaded=None, with_job=False)
            )
            jobs = await svc2.list_jobs(5)
            assert len(jobs) == 1
            job = jobs[0]
            assert job["status"] == "finished"
            assert job["charged"] is True
            grams = round(fc.mm_to_grams(50, "PLA"), 2)
            assert job["attributed"][0]["slot_index"] == 1
            assert job["attributed"][0]["grams"] == grams
            detail = await svc2.detail(spool["id"])
            assert detail["remaining_g"] == round(500 - grams, 2)
        finally:
            await db.close()

    _run(body)


def test_restart_finalizes_running_row_when_printer_idle(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc1 = FilamentService(db, None)
        try:
            spool = await svc1.create_spool(
                {"material": "PLA", "net_weight_g": 1000, "remaining_g": 500}
            )
            await svc1.assign_slot(1, spool["id"])
            await svc1.process_state(make_state(usage=10, loaded=1))

            svc2 = FilamentService(db, None)
            await svc2.process_state(
                make_state(status="idle", usage=None, loaded=None, with_job=False)
            )
            jobs = await svc2.list_jobs(5)
            assert len(jobs) == 1
            job = jobs[0]
            assert job["status"] == "cancelled"
            assert job["charged"] is True
            grams = round(fc.mm_to_grams(10, "PLA"), 2)
            assert job["attributed"][0]["grams"] == grams
            detail = await svc2.detail(spool["id"])
            assert detail["remaining_g"] == round(500 - grams, 2)
        finally:
            await db.close()

    _run(body)


def test_live_source_job_and_paused_does_not_break(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        try:
            await svc.process_state(make_state(source="live", usage=1, loaded=3))
            await svc.process_state(make_state(source="live", status="paused", usage=1, loaded=3))
            job = (await svc.list_jobs(5))[0]
            assert job["source"] == "live"
            assert job["status"] == "running"
            assert job["attributed"] is None
        finally:
            await db.close()

    _run(body)


# ------------------------------------------------------- Prüfung vor dem Start
def _slots_for_check():
    return [
        _slot(1, "PLA", color_hex="#2f3138", remaining=742, color_name="Schwarz"),
        _slot(2, "PETG", color_hex="#e9e4d9", remaining=310, color_name="Weiß"),
        _slot(3, "PLA", color_hex="#ff7a2f", remaining=480, color_name="Orange"),
        _slot(4, "PLA", color_hex="#8a8c93", remaining=890, color_name="Grau"),
    ]


def test_check_no_ace_and_no_state(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        try:
            state = PrinterState(source="demo", online=True, status="idle")
            result = await check_filament_for_slots(
                db, state, [{"material": "PLA", "grams": 100, "paint_index": None, "slot_index": None}]
            )
            assert result["checked"] is False
            assert result["ok"] is True
            assert result["items"] == []
            assert "Kein ACE" in result["warnings"][0]

            result = await check_filament_for_slots(db, None, [])
            assert result["checked"] is False
            assert result["ok"] is True
        finally:
            await db.close()

    _run(body)


def test_check_ok_shortfall_mismatch_and_alternatives(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        try:
            petg = await svc.create_spool(
                {"material": "PETG", "color_name": "Weiß", "net_weight_g": 1000, "remaining_g": 310}
            )
            pla = await svc.create_spool(
                {"material": "PLA", "color_name": "Orange", "net_weight_g": 1000, "remaining_g": 480}
            )
            alt = await svc.create_spool(
                {
                    "material": "PLA",
                    "color_name": "Grau",
                    "net_weight_g": 1000,
                    "remaining_g": 890,
                    "storage_location": "Regal B",
                }
            )
            await svc.create_spool(
                {"material": "PLA", "color_name": "Leer", "remaining_g": 0, "status": "empty"}
            )
            await svc.assign_slot(2, petg["id"])
            await svc.assign_slot(3, pla["id"])
            state = make_state(status="idle", loaded=3, slots=_slots_for_check(), with_job=False)

            # Ausreichend
            res = await check_filament_for_slots(
                db, state, [{"material": "PLA", "grams": 100, "paint_index": 1, "slot_index": 3}]
            )
            assert res["checked"] is True
            assert res["ok"] is True
            assert res["warnings"] == []
            item = res["items"][0]
            assert item["slot_index"] == 3
            assert item["available_g"] == 480
            assert item["required_g"] == 100
            assert item["ok"] is True
            assert item["reason"] is None
            assert item["spool_id"] == pla["id"]
            assert item["spool_code"] == pla["code"]
            assert item["spool_name"] == "PLA Orange"
            assert item["alternatives"][0]["spool_id"] == alt["id"]
            assert item["alternatives"][0]["remaining_g"] == 890
            assert all(x["spool_id"] != pla["id"] for x in item["alternatives"])

            # Mangel
            res = await check_filament_for_slots(
                db, state, [{"material": "PLA", "grams": 600, "paint_index": 1, "slot_index": 3}]
            )
            assert res["ok"] is False
            item = res["items"][0]
            assert item["ok"] is False
            assert item["reason"] == "Restmenge zu klein: 480 g vorhanden, 600 g nötig"
            assert res["warnings"] == [item["reason"]]
            # Alternative 890 g reicht, 480 g nicht
            assert [x["spool_id"] for x in item["alternatives"]] == [alt["id"]]

            # Material passt nicht
            res = await check_filament_for_slots(
                db, state, [{"material": "PETG", "grams": 50, "paint_index": 1, "slot_index": 3}]
            )
            assert res["ok"] is False
            assert res["items"][0]["reason"] == "Material passt nicht (Slot 3: PLA, benötigt PETG)"

            # Kein Slot zugeordnet (Material nirgends)
            res = await check_filament_for_slots(
                db, state, [{"material": "TPU", "grams": 50, "paint_index": 1, "slot_index": None}]
            )
            assert res["ok"] is True  # None blockiert nicht
            item = res["items"][0]
            assert item["slot_index"] is None
            assert item["ok"] is None
            assert item["reason"] == "Kein Slot zugeordnet"
            assert item["alternatives"] == []

            # Automatische Slot-Suche über geladenen Slot
            res = await check_filament_for_slots(
                db, state, [{"material": "PLA", "grams": 100, "paint_index": None, "slot_index": None}]
            )
            item = res["items"][0]
            assert item["slot_index"] == 3
            assert item["ok"] is True

            # Verbrauch unbekannt
            res = await check_filament_for_slots(
                db, state, [{"material": "PLA", "grams": None, "paint_index": 1, "slot_index": 3}]
            )
            item = res["items"][0]
            assert item["ok"] is None
            assert item["reason"] == "Verbrauch unbekannt"
            assert item["available_g"] == 480
        finally:
            await db.close()

    _run(body)


def test_check_slot_without_assignment_uses_live_remaining_and_unknown(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        try:
            state = make_state(status="idle", loaded=None, slots=_slots_for_check(), with_job=False)
            # Kein Spool zugewiesen: Live-Restmenge des Slots zählt
            res = await check_filament_for_slots(
                db, state, [{"material": "PLA", "grams": 100, "paint_index": None, "slot_index": 4}]
            )
            item = res["items"][0]
            assert item["spool_id"] is None
            assert item["available_g"] == 890
            assert item["ok"] is True

            # Zugewiesener Spool mit unbekannter Restmenge
            unknown = await svc.create_spool({"material": "PLA", "color_name": "Grau"})
            await svc.assign_slot(4, unknown["id"])
            res = await check_filament_for_slots(
                db, state, [{"material": "PLA", "grams": 10, "paint_index": None, "slot_index": 4}]
            )
            item = res["items"][0]
            assert item["spool_id"] == unknown["id"]
            assert item["available_g"] is None
            assert item["ok"] is None
            assert item["reason"] == "Restmenge unbekannt"

            # Alternativen auf 5 begrenzt, absteigend sortiert
            for idx in range(6):
                await svc.create_spool(
                    {
                        "material": "PLA",
                        "color_name": f"Alt{idx}",
                        "net_weight_g": 1000,
                        "remaining_g": 200 + idx * 50,
                    }
                )
            res = await check_filament_for_slots(
                db, state, [{"material": "PLA", "grams": 100, "paint_index": None, "slot_index": 4}]
            )
            alts = res["items"][0]["alternatives"]
            assert len(alts) == 5
            remaining_values = [a["remaining_g"] for a in alts]
            assert remaining_values == sorted(remaining_values, reverse=True)
            assert remaining_values[0] == 450
        finally:
            await db.close()

    _run(body)


def test_overview_slots_mismatch_and_qr_content(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        slots = [
            _slot(1, "PLA", color_hex="#2f3138", remaining=700, color_name="Schwarz"),
            _slot(2, "PETG", color_hex="#e9e4d9", remaining=310, color_name="Weiß", loaded=True),
            _slot(3, "PLA", color_hex="#ff7a2f", remaining=480, color_name="Orange"),
            _slot(4, "PLA", color_hex="#8a8c93", remaining=890, color_name="Grau"),
        ]
        svc._controller = FakeController(make_state(status="idle", loaded=2, slots=slots, with_job=False))
        try:
            pla = await svc.create_spool(
                {
                    "material": "PLA",
                    "color_name": "Orange",
                    "color_hex": "#ff7a2f",
                    "net_weight_g": 1000,
                    "remaining_g": 480,
                }
            )
            petg = await svc.create_spool(
                {
                    "material": "PETG",
                    "color_name": "Weiß",
                    "color_hex": "#e9e4d9",
                    "net_weight_g": 1000,
                    "remaining_g": 310,
                }
            )
            # Passende Zuordnung
            slot2 = await svc.assign_slot(2, petg["id"])
            assert slot2["index"] == 2
            assert slot2["spool"]["code"] == petg["code"]
            assert slot2["assigned_spool_id"] == petg["id"]
            assert slot2["mismatch"] is False
            # Falsche Zuordnung: PLA Orange auf PETG-Slot 2
            mismatch = await svc.assign_slot(2, pla["id"])
            assert mismatch["mismatch"] is True
            assert "Zuordnung weicht ab" in mismatch["mismatch_note"]
            assert "Slot meldet PETG" in mismatch["mismatch_note"]
            assert "PLA Orange" in mismatch["mismatch_note"]

            await svc.assign_slot(1, pla["id"])
            overview = await svc.overview()
            assert overview["demo"] is True
            assert overview["summary"]["spool_count"] == 2
            assert overview["summary"]["active_count"] == 2
            assert overview["summary"]["total_remaining_g"] == 790
            assert len(overview["slots"]) == 4
            slot1 = overview["slots"][0]
            assert slot1["index"] == 1
            assert slot1["assigned_spool_id"] == pla["id"]
            assert slot1["spool"]["remaining_g"] == 480
            assert overview["nozzle"]["total_g"] == 0
            assert overview["active_job"] is None

            # Falsche Slot-Nummer / unbekannter Spool
            with pytest.raises(FilamentError) as exc:
                await svc.assign_slot(5, pla["id"])
            assert exc.value.message == "Slot muss zwischen 1 und 4 liegen."
            with pytest.raises(FilamentError) as exc:
                await svc.assign_slot(1, 999)
            assert exc.value.message == "Spool nicht gefunden."
            # Zuordnung lösen
            free = await svc.assign_slot(1, None)
            assert free["assigned_spool_id"] is None
            assert free["spool"] is None

            content = await svc.qr_content(pla["id"], "http://192.0.2.5:8000/")
            assert content == f"http://192.0.2.5:8000/#/filament?spool={pla['code']}"
            with pytest.raises(FilamentError) as exc:
                await svc.qr_content(999, "http://x/")
            assert exc.value.status_code == 404
        finally:
            await db.close()

    _run(body)


def test_usage_listing_join_and_job_parsing(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = FilamentService(db, None)
        try:
            spool = await svc.create_spool(
                {"material": "PLA", "color_name": "Orange", "remaining_g": 500, "net_weight_g": 1000}
            )
            await svc.add_manual_usage(spool["id"], {"grams": 12.5, "note": "Test"})
            usage = await svc.list_usage(10)
            assert len(usage) == 1
            assert usage[0]["spool_code"] == spool["code"]
            assert usage[0]["spool_name"] == "PLA Orange"
            assert usage[0]["spool_material"] == "PLA"
            assert usage[0]["spool_color_name"] == "Orange"

            await db.execute(
                "INSERT INTO job_tracking(job_ref, source, filename, status, started_at, fed_mm_json, "
                "attributed_json, charged, updated_at) VALUES ('t:1', 'demo', 'X.gcode', 'finished', "
                "'2026-01-01T00:00:00+00:00', ?, ?, 1, '2026-01-01T00:00:00+00:00')",
                (json.dumps({"1": 10.0}), json.dumps([{"slot_index": 1, "booked": True}])),
            )
            jobs = await svc.list_jobs(10)
            assert jobs[0]["fed_mm"] == {"1": 10.0}
            assert jobs[0]["attributed"] == [{"slot_index": 1, "booked": True}]
            assert jobs[0]["charged"] is True
        finally:
            await db.close()

    _run(body)
