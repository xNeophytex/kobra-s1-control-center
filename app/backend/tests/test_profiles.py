"""Tests für Materialprofile (Welle 5, Agent 12)."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kobra.api.profiles import router as profiles_router
from kobra.db import Database
from kobra.filament_calc import normalize_material
from kobra.profiles import (
    BUILTIN_PROFILES,
    DISCLAIMER,
    ProfileError,
    ProfileService,
)


async def _open_db(tmp_path) -> Database:
    db = Database(tmp_path / "data" / "kobra.db")
    await db.connect()
    return db


# ------------------------------------------------------------------ Seeding / Liste
def test_seeding_idempotent_and_list(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = ProfileService(db)
        try:
            await svc.ensure_seeded()
            await svc.ensure_seeded()
            rows = await db.fetchall("SELECT * FROM material_profiles")
            assert len(rows) == 12
            assert all(int(r["is_builtin"]) == 1 for r in rows)

            data = await svc.list_profiles()
            assert data["disclaimer"] == DISCLAIMER
            assert "ACE Pro Gen 1" in data["disclaimer"]
            profiles = data["profiles"]
            assert len(profiles) == 12
            materials = [p["material"] for p in profiles]
            assert materials == sorted(materials, key=str.casefold)
            assert set(materials) == {
                "PLA",
                "PLA+",
                "PETG",
                "ABS",
                "ASA",
                "TPU",
                "PA",
                "PC",
                "PAHT-CF",
                "PETG-CF",
                "PLA-CF",
                "HIPS",
            }
            by_name = {p["material"]: p for p in profiles}
            pla = by_name["PLA"]
            assert pla["nozzle_temp_c"] == 210
            assert pla["bed_temp_c"] == 60
            assert pla["drying_temp_c"] == 45
            assert pla["drying_hours"] == 6.0
            assert pla["max_nozzle_temp_c"] == 230
            assert pla["max_bed_temp_c"] == 70
            assert pla["is_builtin"] is True
            assert "Standardmaterial" in pla["notes"]
            petg = by_name["PETG"]
            assert (petg["nozzle_temp_c"], petg["bed_temp_c"]) == (240, 80)
            assert (petg["drying_temp_c"], petg["drying_hours"]) == (65, 6.0)
            paht = by_name["PAHT-CF"]
            assert (paht["nozzle_temp_c"], paht["max_nozzle_temp_c"]) == (270, 290)
            assert paht["drying_hours"] == 12.0
            # alle 12 Definitionen vollständig
            for item in BUILTIN_PROFILES:
                for key in (
                    "material",
                    "nozzle_temp_c",
                    "bed_temp_c",
                    "drying_temp_c",
                    "drying_hours",
                    "max_nozzle_temp_c",
                    "max_bed_temp_c",
                    "notes",
                ):
                    assert item[key] not in (None, "")
                assert normalize_material(item["material"]) == item["material"]
        finally:
            await db.close()

    asyncio.run(body())


# ------------------------------------------------------------------------ CRUD
def test_custom_profile_crud_and_validation(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = ProfileService(db)
        try:
            await svc.ensure_seeded()
            created = await svc.create_profile(
                {
                    "material": "  petg-hf  ",
                    "nozzle_temp_c": 245,
                    "bed_temp_c": 75,
                    "drying_temp_c": 65,
                    "drying_hours": 8,
                    "max_nozzle_temp_c": 265,
                    "max_bed_temp_c": 90,
                    "notes": "Schnelldruck",
                    "is_builtin": True,  # wird ignoriert
                    "unbekannt": 1,
                }
            )
            assert created["material"] == "PETG-HF"
            assert created["is_builtin"] is False
            assert created["drying_hours"] == 8.0
            pid = created["id"]

            fetched = await svc.get_profile(pid)
            assert fetched["material"] == "PETG-HF"
            assert fetched["notes"] == "Schnelldruck"

            # Duplikat (case-insensitiv)
            with pytest.raises(ProfileError) as err:
                await svc.create_profile({"material": "PETG-HF"})
            assert err.value.status_code == 409
            assert err.value.message == "Materialprofil existiert bereits."
            with pytest.raises(ProfileError) as err:
                await svc.create_profile({"material": "pla"})
            assert err.value.status_code == 409
            assert err.value.message == "Materialprofil existiert bereits."

            # material Pflicht
            with pytest.raises(ProfileError) as err:
                await svc.create_profile({})
            assert err.value.message == "Material fehlt."
            with pytest.raises(ProfileError) as err:
                await svc.create_profile({"material": "  "})
            assert err.value.message == "Material fehlt."
            with pytest.raises(ProfileError) as err:
                await svc.create_profile({"material": "x" * 61})
            assert err.value.message == "Materialname ist zu lang (maximal 60 Zeichen)."

            # Temperaturen
            for field in (
                "nozzle_temp_c",
                "bed_temp_c",
                "drying_temp_c",
                "max_nozzle_temp_c",
                "max_bed_temp_c",
            ):
                for bad in (-1, 501, "200", 210.5, True, [200]):
                    with pytest.raises(ProfileError) as err:
                        await svc.create_profile({"material": "TestX", field: bad})
                    assert (
                        err.value.message
                        == "Temperatur muss eine Zahl zwischen 0 und 500 sein."
                    )
            # Trocknungsdauer
            for bad in (0, -1, 200.5, "6", True, float("inf")):
                with pytest.raises(ProfileError) as err:
                    await svc.create_profile({"material": "TestX", "drying_hours": bad})
                assert err.value.message == "Trocknungsdauer muss größer als 0 sein."
            # Notizen
            with pytest.raises(ProfileError) as err:
                await svc.create_profile({"material": "TestX", "notes": "x" * 2001})
            assert err.value.message == "Notiz ist zu lang (maximal 2000 Zeichen)."

            # Update: Teilfelder, null löscht optionale Werte
            updated = await svc.update_profile(
                pid, {"nozzle_temp_c": 250, "drying_hours": None, "notes": None}
            )
            assert updated["nozzle_temp_c"] == 250
            assert updated["drying_hours"] is None
            assert updated["notes"] is None
            assert updated["bed_temp_c"] == 75
            assert updated["is_builtin"] is False

            # Umbenennen auf existierenden Namen → 409
            with pytest.raises(ProfileError) as err:
                await svc.update_profile(pid, {"material": "PLA"})
            assert err.value.status_code == 409
            with pytest.raises(ProfileError) as err:
                await svc.update_profile(pid, {"material": None})
            assert err.value.message == "Material fehlt."
            with pytest.raises(ProfileError) as err:
                await svc.update_profile(pid, {"material": "Pla"})
            assert err.value.status_code == 409

            # eigenes Profil nicht zurücksetzbar
            with pytest.raises(ProfileError) as err:
                await svc.reset_profile(pid)
            assert err.value.status_code == 409
            assert err.value.message == "Nur Standardprofile können zurückgesetzt werden."

            # eigenes Profil löschbar
            res = await svc.delete_profile(pid)
            assert res == {"ok": True, "message": "Materialprofil gelöscht."}
            with pytest.raises(ProfileError) as err:
                await svc.get_profile(pid)
            assert err.value.status_code == 404
            assert err.value.message == "Materialprofil nicht gefunden."
            with pytest.raises(ProfileError) as err:
                await svc.update_profile(9999, {"notes": "x"})
            assert err.value.status_code == 404
            with pytest.raises(ProfileError) as err:
                await svc.delete_profile(9999)
            assert err.value.status_code == 404
            with pytest.raises(ProfileError) as err:
                await svc.reset_profile(9999)
            assert err.value.status_code == 404
        finally:
            await db.close()

    asyncio.run(body())


def test_builtin_protected_update_and_reset(tmp_path):
    async def body():
        db = await _open_db(tmp_path)
        svc = ProfileService(db)
        try:
            data = await svc.list_profiles()
            pla = next(p for p in data["profiles"] if p["material"] == "PLA")
            pid = pla["id"]

            # Builtin löschen → 409
            with pytest.raises(ProfileError) as err:
                await svc.delete_profile(pid)
            assert err.value.status_code == 409
            assert err.value.message == "Standardprofil kann nicht gelöscht werden."

            # Material eines Builtins nicht änderbar
            with pytest.raises(ProfileError) as err:
                await svc.update_profile(pid, {"material": "MeinPLA"})
            assert err.value.message == "Material von Standardprofilen kann nicht geändert werden."

            # Werte änderbar (auch bei Builtin)
            changed = await svc.update_profile(
                pid, {"nozzle_temp_c": 225, "bed_temp_c": 65, "notes": "Eigener Hinweis"}
            )
            assert changed["is_builtin"] is True
            assert changed["nozzle_temp_c"] == 225
            assert changed["bed_temp_c"] == 65
            assert changed["notes"] == "Eigener Hinweis"

            # Zurücksetzen stellt Standardwerte wieder her
            reset = await svc.reset_profile(pid)
            assert reset["nozzle_temp_c"] == 210
            assert reset["bed_temp_c"] == 60
            assert reset["drying_temp_c"] == 45
            assert reset["drying_hours"] == 6.0
            assert reset["max_nozzle_temp_c"] == 230
            assert reset["max_bed_temp_c"] == 70
            assert "Standardmaterial" in reset["notes"]
            assert reset["is_builtin"] is True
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
        app.state.profiles = ProfileService(db)
        try:
            yield
        finally:
            await db.close()

    app = FastAPI(lifespan=lifespan)
    app.include_router(profiles_router)
    return app


@pytest.fixture
def api(settings):
    with TestClient(build_app(settings)) as client:
        yield client


def test_api_profiles(api):
    res = api.get("/api/profiles")
    assert res.status_code == 200
    body = res.json()
    assert len(body["profiles"]) == 12
    assert body["disclaimer"] == DISCLAIMER
    pla = next(p for p in body["profiles"] if p["material"] == "PLA")

    res = api.post(
        "/api/profiles",
        json={
            "material": "Carbon-PA",
            "nozzle_temp_c": 285,
            "bed_temp_c": 95,
            "drying_hours": 10,
            "notes": "Eigenes Profil",
        },
    )
    assert res.status_code == 201
    created = res.json()
    cid = created["id"]
    assert created["material"] == "CARBON-PA"
    assert created["nozzle_temp_c"] == 285
    assert created["bed_temp_c"] == 95
    assert created["drying_temp_c"] is None
    assert created["drying_hours"] == 10.0
    assert created["is_builtin"] is False
    assert "Hinweis" not in created["notes"]

    res = api.post("/api/profiles", json={"material": "Carbon-PA"})
    assert res.status_code == 409
    assert res.json()["detail"] == "Materialprofil existiert bereits."

    res = api.post("/api/profiles", json={"nozzle_temp_c": 200})
    assert res.status_code == 400
    assert res.json()["detail"] == "Material fehlt."

    res = api.post("/api/profiles", json={"material": "Test", "nozzle_temp_c": 999})
    assert res.status_code == 400
    assert res.json()["detail"] == "Temperatur muss eine Zahl zwischen 0 und 500 sein."

    res = api.get(f"/api/profiles/{cid}")
    assert res.status_code == 200
    assert res.json()["material"] == "CARBON-PA"

    res = api.put(f"/api/profiles/{cid}", json={"bed_temp_c": None, "notes": "Neu"})
    assert res.status_code == 200
    assert res.json()["bed_temp_c"] is None
    assert res.json()["notes"] == "Neu"

    pid = pla["id"]
    res = api.post(f"/api/profiles/{pid}/reset")
    assert res.status_code == 200
    assert res.json()["nozzle_temp_c"] == 210

    res = api.post(f"/api/profiles/{cid}/reset")
    assert res.status_code == 409
    assert res.json()["detail"] == "Nur Standardprofile können zurückgesetzt werden."

    res = api.delete(f"/api/profiles/{pid}")
    assert res.status_code == 409
    assert res.json()["detail"] == "Standardprofil kann nicht gelöscht werden."

    res = api.delete(f"/api/profiles/{cid}")
    assert res.status_code == 200
    assert res.json() == {"ok": True, "message": "Materialprofil gelöscht."}

    res = api.get(f"/api/profiles/{cid}")
    assert res.status_code == 404
    assert res.json()["detail"] == "Materialprofil nicht gefunden."

    res = api.put("/api/profiles/9999", json={"notes": "X"})
    assert res.status_code == 404
    res = api.delete("/api/profiles/9999")
    assert res.status_code == 404
    res = api.post("/api/profiles/9999/reset")
    assert res.status_code == 404


def test_api_without_service():
    app = FastAPI()
    app.include_router(profiles_router)
    with TestClient(app) as client:
        res = client.get("/api/profiles")
        assert res.status_code == 503
        assert res.json()["detail"] == "Der Profildienst ist nicht eingerichtet."
