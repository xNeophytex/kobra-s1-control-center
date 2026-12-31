"""API-Tests für /api/filament (Welle 4, Agent 8)."""

from __future__ import annotations

from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kobra.api.filament import router as filament_router
from kobra.db import Database
from kobra.filament import FilamentService
from kobra.schemas import Ace, AceSlot, PrinterState


def _slot(
    index: int,
    material: str,
    color_hex: str,
    color_name: str,
    remaining: float,
    loaded: bool = False,
) -> AceSlot:
    return AceSlot(
        index=index,
        present=True,
        material=material,
        color_hex=color_hex,
        color_name=color_name,
        loaded=loaded,
        remaining_g=remaining,
    )


def make_state(loaded: int | None = 3) -> PrinterState:
    slots = [
        _slot(1, "PLA", "#2f3138", "Schwarz", 742, loaded == 1),
        _slot(2, "PETG", "#e9e4d9", "Weiß", 310, loaded == 2),
        _slot(3, "PLA", "#ff7a2f", "Orange", 480, loaded == 3),
        _slot(4, "PLA", "#8a8c93", "Grau", 890, loaded == 4),
    ]
    return PrinterState(
        source="demo",
        online=True,
        status="idle",
        ace=Ace(model="ACE Pro Gen 1", model_id=40001, slots=slots),
    )


class FakeController:
    def __init__(self, state: PrinterState) -> None:
        self.state = state

    async def get_state(self) -> PrinterState:
        return self.state


def build_app(settings, state: PrinterState | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db = Database(settings.db_path)
        await db.connect()
        svc = FilamentService(db, settings)
        svc._controller = FakeController(state or make_state())
        app.state.filament = svc
        try:
            yield
        finally:
            await db.close()

    app = FastAPI(lifespan=lifespan)
    app.include_router(filament_router)
    return app


@pytest.fixture
def api(settings):
    with TestClient(build_app(settings)) as client:
        yield client


def _create(client, **overrides):
    payload = {
        "material": "PLA",
        "color_name": "Orange",
        "color_hex": "#ff7a2f",
        "net_weight_g": 1000,
        "remaining_g": 480,
        "purchase_price_eur": 20,
    }
    payload.update(overrides)
    return client.post("/api/filament/spools", json=payload)


def test_overview_empty(api):
    res = api.get("/api/filament/overview")
    assert res.status_code == 200
    body = res.json()
    assert body["spools"] == []
    assert len(body["slots"]) == 4
    assert [s["index"] for s in body["slots"]] == [1, 2, 3, 4]
    assert body["slots"][2]["loaded"] is True
    assert body["slots"][2]["material"] == "PLA"
    assert body["active_job"] is None
    assert body["demo"] is True
    assert body["summary"] == {
        "spool_count": 0,
        "active_count": 0,
        "low_count": 0,
        "total_remaining_g": None,
    }
    nozzle = body["nozzle"]
    assert nozzle["total_g"] == 0
    assert nozzle["abrasive_g"] == 0
    assert nozzle["soft_limit_g"] == 1000.0
    assert nozzle["soft_limit_reached"] is False
    assert "keine Gerätewerte" in nozzle["counters_note"]


def test_create_get_update_remaining_dry_usage(api):
    res = _create(api)
    assert res.status_code == 201
    spool = res.json()
    sid = spool["id"]
    assert spool["code"] == "SP-0001"
    assert spool["material"] == "PLA"
    assert spool["remaining_pct"] == 48.0
    assert spool["price_per_kg_effective"] == 20.0
    assert spool["used_g"] == 0.0
    assert spool["used_cost_eur"] is None
    assert spool["low"] is False
    assert spool["drying_count"] == 0
    assert spool["qr_url"] == f"/api/filament/spools/{sid}/qr.svg"
    assert spool["usage"] == []
    assert spool["dryings"] == []

    res = api.get(f"/api/filament/spools/{sid}")
    assert res.status_code == 200
    assert res.json()["code"] == "SP-0001"

    res = api.get("/api/filament/spools/999")
    assert res.status_code == 404
    assert res.json()["detail"] == "Spool nicht gefunden."

    res = api.put(f"/api/filament/spools/{sid}", json={"color_name": "Rot", "notes": "Test"})
    assert res.status_code == 200
    assert res.json()["color_name"] == "Rot"
    assert res.json()["remaining_g"] == 480
    assert res.json()["remaining_source"] == "manual"

    # Rest setzen/leeren
    res = api.post(f"/api/filament/spools/{sid}/remaining", json={"remaining_g": 0})
    assert res.status_code == 200
    assert res.json()["status"] == "empty"
    assert res.json()["remaining_source"] == "manual"
    res = api.post(f"/api/filament/spools/{sid}/remaining", json={"remaining_g": None})
    assert res.status_code == 200
    assert res.json()["remaining_g"] is None
    assert res.json()["remaining_source"] is None
    res = api.post(f"/api/filament/spools/{sid}/remaining", json={"remaining_g": 400})
    assert res.status_code == 200
    assert res.json()["status"] == "active"
    assert res.json()["remaining_g"] == 400
    res = api.post(f"/api/filament/spools/{sid}/remaining", json={"remaining_g": -1})
    assert res.status_code == 400
    assert res.json()["detail"] == "Restmenge darf nicht negativ sein."

    # Trocknen
    res = api.post(
        f"/api/filament/spools/{sid}/dry",
        json={"temp_c": 45, "duration_min": 360, "note": "Ofen"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["drying_count"] == 1
    assert body["last_dried_at"] is not None
    assert body["dryings"][0]["temp_c"] == 45
    assert body["dryings"][0]["note"] == "Ofen"
    # PETG-Vorschlag mit ACE-Pro-Begrenzung
    petg = _create(api, material="PETG", color_hex="#e9e4d9", color_name="Weiß").json()
    detail = api.get(f"/api/filament/spools/{petg['id']}").json()
    assert detail["suggested_drying"] == {"temp_c": 55, "duration_min": 360, "clamped": True}

    # Verbrauch buchen
    res = api.post(f"/api/filament/spools/{sid}/usage", json={"grams": 50, "note": "Hand"})
    assert res.status_code == 201
    body = res.json()
    assert body["usage"]["source"] == "manual"
    assert body["usage"]["grams"] == 50
    assert body["usage"]["cost_eur"] == 1.0
    assert body["spool"]["remaining_g"] == 350
    assert body["spool"]["remaining_source"] == "calculated"
    assert body["spool"]["used_g"] == 50
    assert body["spool"]["used_cost_eur"] == 1.0

    res = api.post(f"/api/filament/spools/{sid}/usage", json={"grams": 0})
    assert res.status_code == 400
    assert res.json()["detail"] == "Menge muss größer als 0 sein."

    # Düsenzähler wurde mitgebucht
    nozzle = api.get("/api/filament/nozzle").json()
    assert nozzle["total_g"] == 50
    assert nozzle["abrasive_g"] == 0

    # Verbrauchsliste und Job-Liste
    usage = api.get("/api/filament/usage").json()["usage"]
    assert len(usage) == 1
    assert usage[0]["spool_code"] == spool["code"]
    assert usage[0]["spool_name"] == "PLA Rot"
    jobs = api.get("/api/filament/jobs").json()["jobs"]
    assert jobs == []


def test_create_validation_errors(api):
    res = api.post("/api/filament/spools", json={"color_name": "Rot"})
    assert res.status_code == 400
    assert res.json()["detail"] == "Material fehlt."

    res = _create(api, color_hex="rot")
    assert res.status_code == 400
    assert res.json()["detail"] == "Farbe muss ein Hex-Wert wie #ff7a2f sein."

    res = _create(api, remaining_g=-3)
    assert res.status_code == 400
    assert res.json()["detail"] == "Restmenge darf nicht negativ sein."

    res = _create(api, net_weight_g=0)
    assert res.status_code == 400
    assert res.json()["detail"] == "Nettogewicht muss größer als 0 sein."

    res = _create(api, status="kaputt")
    assert res.status_code == 400

    # Erste gültige Spule bekommt SP-0001, die nächste SP-0002
    first = _create(api).json()
    assert first["code"] == "SP-0001"
    second = _create(api, color_name="Grau", color_hex="#8a8c93").json()
    assert second["code"] == "SP-0002"


def test_slots_assign_mismatch_and_errors(api):
    spool = _create(api).json()
    pid = spool["id"]

    res = api.put("/api/filament/slots/3", json={"spool_id": pid})
    assert res.status_code == 200
    slot = res.json()
    assert slot["index"] == 3
    assert slot["loaded"] is True
    assert slot["spool"]["id"] == pid
    assert slot["assigned_spool_id"] == pid
    assert slot["mismatch"] is False
    assert slot["mismatch_note"] is None

    # Falscher Slot: PETG-Slot 2 mit PLA-Spule
    res = api.put("/api/filament/slots/2", json={"spool_id": pid})
    assert res.status_code == 200
    slot = res.json()
    assert slot["mismatch"] is True
    assert "Zuordnung weicht ab" in slot["mismatch_note"]

    # Farbe weicht ab (gleiche Familie PLA, andere Farbe)
    other = _create(api, color_name="Schwarz", color_hex="#2f3138").json()
    res = api.put("/api/filament/slots/3", json={"spool_id": other["id"]})
    assert res.status_code == 200
    slot = res.json()
    assert slot["mismatch"] is True

    res = api.put("/api/filament/slots/3", json={"spool_id": None})
    assert res.status_code == 200
    assert res.json()["assigned_spool_id"] is None
    assert res.json()["spool"] is None

    res = api.put("/api/filament/slots/5", json={"spool_id": pid})
    assert res.status_code == 400
    assert res.json()["detail"] == "Slot muss zwischen 1 und 4 liegen."

    res = api.put("/api/filament/slots/1", json={"spool_id": 999})
    assert res.status_code == 404
    assert res.json()["detail"] == "Spool nicht gefunden."

    overview = api.get("/api/filament/overview").json()
    assert overview["slots"][1]["assigned_spool_id"] == pid


def test_qr_codes_svg_and_png(api):
    spool = _create(api).json()
    sid = spool["id"]

    res = api.get(f"/api/filament/spools/{sid}/qr.svg")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("image/svg+xml")
    assert res.headers["cache-control"] == "no-store"
    assert "<svg" in res.text

    res = api.get(f"/api/filament/spools/{sid}/qr.png")
    assert res.status_code == 200
    assert res.headers["content-type"] == "image/png"
    assert res.headers["cache-control"] == "no-store"
    assert res.content[:8] == b"\x89PNG\r\n\x1a\n"

    res = api.get("/api/filament/spools/999/qr.svg")
    assert res.status_code == 404
    assert res.json()["detail"] == "Spool nicht gefunden."


def test_delete_spool(api):
    spool = _create(api).json()
    sid = spool["id"]
    api.post(f"/api/filament/spools/{sid}/usage", json={"grams": 10})
    res = api.delete(f"/api/filament/spools/{sid}")
    assert res.status_code == 200
    assert res.json() == {"ok": True, "message": "Spool gelöscht."}
    res = api.get(f"/api/filament/spools/{sid}")
    assert res.status_code == 404
    usage = api.get("/api/filament/usage").json()["usage"]
    assert len(usage) == 1
    assert usage[0]["spool_id"] is None
    assert usage[0]["spool_code"] is None


def test_nozzle_endpoints(api):
    spool = _create(api, material="PAHT-CF", remaining_g=900).json()
    api.post(f"/api/filament/spools/{spool['id']}/usage", json={"grams": 25})
    nozzle = api.get("/api/filament/nozzle").json()
    assert nozzle["total_g"] == 25
    assert nozzle["abrasive_g"] == 25

    res = api.put(
        "/api/filament/nozzle",
        json={"nozzle_type": "hardened_steel", "diameter_mm": 0.6},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["nozzle_type"] == "hardened_steel"
    assert body["diameter_mm"] == 0.6
    assert body["total_g"] == 0
    assert body["abrasive_g"] == 0
    assert body["last_changed_at"] is not None
    assert len(body["resets"]) == 1
    assert body["resets"][0]["old_abrasive_g"] == 25

    res = api.put("/api/filament/nozzle", json={"diameter_mm": 1.5})
    assert res.status_code == 400
    assert res.json()["detail"] == "Durchmesser muss zwischen 0,2 und 1,2 mm liegen."
    res = api.put("/api/filament/nozzle", json={"nozzle_type": "gold"})
    assert res.status_code == 400

    api.post(f"/api/filament/spools/{spool['id']}/usage", json={"grams": 5})
    before = api.get("/api/filament/nozzle").json()
    assert before["total_g"] == 5

    res = api.put("/api/filament/nozzle", json={"reset_counters": False})
    assert res.status_code == 200
    assert res.json()["total_g"] == 5
    assert len(res.json()["resets"]) == 1

    res = api.post("/api/filament/nozzle/reset", json={"note": "Düse neu"})
    assert res.status_code == 200
    body = res.json()
    assert body["total_g"] == 0
    assert len(body["resets"]) == 2
    assert body["resets"][0]["note"] == "Düse neu"
