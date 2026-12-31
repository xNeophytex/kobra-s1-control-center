"""Tests für die Steuerungs-API (Welle 3): Demo-Simulation und Live-Pfad mit Fake-Cloud."""

from __future__ import annotations

from dataclasses import replace

from conftest import make_jwt

from kobra.cloud import CloudCommandFailed, CloudUnavailable
from kobra.schemas import (
    Ace,
    AceSlot,
    Job,
    PrinterState,
    Speed,
    SpeedModeOption,
    TempValue,
    Temps,
)


# ------------------------------------------------------------------ Helfer
def enable_demo(client):
    r = client.put("/api/setup/demo", json={"enabled": True})
    assert r.status_code == 200


def status_of(client) -> PrinterState:
    r = client.get("/api/status")
    assert r.status_code == 200
    return PrinterState.model_validate(r.json())


def make_live_state(
    status: str = "printing",
    *,
    model_id: int = 40001,
    slots: list[AceSlot] | None = None,
    with_ace: bool = True,
    modes: list[SpeedModeOption] | None = None,
) -> PrinterState:
    if slots is None:
        slots = [
            AceSlot(index=1, present=True, material="PLA", color_hex="#2F3138"),
            AceSlot(index=2, present=False),
            AceSlot(index=3, present=True, material="PLA", color_hex="#FF7A2F", loaded=True),
            AceSlot(index=4, present=False),
        ]
    ace = (
        Ace(model="ACE Pro Gen 1" if model_id == 40001 else "ACE 2 Pro", model_id=model_id, slots=slots)
        if with_ace
        else None
    )
    if modes is None:
        modes = [
            SpeedModeOption(mode=0, title="Quiet"),
            SpeedModeOption(mode=1, title="Standard"),
            SpeedModeOption(mode=2, title="Sport"),
        ]
    job = (
        Job(filename="Benchy.gcode", progress_pct=42.0)
        if status in ("printing", "paused")
        else None
    )
    return PrinterState(
        source="live",
        online=True,
        status=status,  # type: ignore[arg-type]
        job=job,
        temps=Temps(nozzle=TempValue(actual=215.0, target=215)),
        speed=Speed(mode="Standard", pct=100, available_modes=modes),
        ace=ace,
    )


def go_live(client, fake_cloud, state: PrinterState) -> None:
    r = client.put("/api/setup/token", json={"token": make_jwt()})
    assert r.status_code == 200
    fake_cloud.commands.clear()
    fake_cloud.live_state_value = state


# ------------------------------------------------------------------ Keine Quelle / Demo an/aus
def test_control_without_source_is_409(client):
    r = client.post("/api/control/print", json={"action": "pause"})
    assert r.status_code == 409
    assert r.json()["detail"] == "Keine Datenquelle verbunden."
    r = client.post("/api/control/light", json={"on": True})
    assert r.status_code == 409
    assert r.json()["detail"] == "Keine Datenquelle verbunden."


def test_control_unknown_group_endpoint_is_german_404(client):
    # Unbekannte Pfade unter /api liefert der Static-Mount; GET gibt 404,
    # POST auf einen unbekannten Pfad 405 – jeweils mit deutscher Meldung.
    r = client.get("/api/control/gibtsnicht")
    assert r.status_code == 404
    assert r.json()["detail"] == "Nicht gefunden."
    r = client.post("/api/control/gibtsnicht", json={})
    assert r.status_code == 405
    assert r.json()["detail"] == "Methode nicht erlaubt."


def test_control_non_object_body_is_german_422(client):
    r = client.post("/api/control/print", json=["pause"])
    assert r.status_code == 422
    assert r.json()["detail"] == "Die Anfrage enthält ungültige oder fehlende Werte."


# ------------------------------------------------------------------ Demo: Drucksteuerung
def test_demo_pause_resume_cancel_flow(client):
    enable_demo(client)
    assert status_of(client).status == "printing"

    r = client.post("/api/control/print", json={"action": "pause"})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "message": "Demo: Druck pausiert (simuliert)."}
    state = status_of(client)
    assert state.status == "paused"
    assert state.job is not None  # Auftrag bleibt sichtbar

    # Zweites Pausieren ist ein Zustandsfehler
    r = client.post("/api/control/print", json={"action": "pause"})
    assert r.status_code == 409
    assert r.json()["detail"] == "Es läuft gerade kein Druck, der pausiert werden kann."

    r = client.post("/api/control/print", json={"action": "resume"})
    assert r.status_code == 200
    assert r.json()["message"] == "Demo: Druck fortgesetzt (simuliert)."
    assert status_of(client).status == "printing"

    # Abbruch ohne Bestätigung
    r = client.post("/api/control/print", json={"action": "cancel"})
    assert r.status_code == 422
    assert r.json()["detail"] == "Ein Abbruch braucht eine Bestätigung (confirm=true)."
    r = client.post("/api/control/print", json={"action": "cancel", "confirm": False})
    assert r.status_code == 422

    r = client.post("/api/control/print", json={"action": "cancel", "confirm": True})
    assert r.status_code == 200
    assert r.json()["message"] == "Demo: Druck abgebrochen (simuliert)."
    state = status_of(client)
    assert state.status == "idle"
    assert state.job is None

    r = client.post("/api/control/print", json={"action": "pause"})
    assert r.status_code == 409
    r = client.post("/api/control/print", json={"action": "resume"})
    assert r.status_code == 409
    assert r.json()["detail"] == "Der Druck ist nicht pausiert."
    r = client.post("/api/control/print", json={"action": "cancel", "confirm": True})
    assert r.status_code == 409
    assert r.json()["detail"] == "Es läuft gerade kein Druck, der abgebrochen werden kann."


def test_demo_unknown_print_action_is_422(client):
    enable_demo(client)
    r = client.post("/api/control/print", json={"action": "explode"})
    assert r.status_code == 422
    assert r.json()["detail"] == "Unbekannte Aktion."


# ------------------------------------------------------------------ Demo: Temperaturen
def test_demo_temperature_limits_and_targets(client):
    enable_demo(client)

    r = client.post("/api/control/temperature", json={"nozzle": 210, "bed": 65})
    assert r.status_code == 200
    assert r.json()["message"] == "Demo: Zieltemperatur gesetzt: Düse 210 °C, Bett 65 °C (simuliert)."
    state = status_of(client)
    assert state.temps.nozzle.target == 210
    assert state.temps.bed.target == 65

    # Nur Düse setzen lässt das Bett unverändert
    r = client.post("/api/control/temperature", json={"nozzle": 0})
    assert r.status_code == 200
    assert r.json()["message"] == "Demo: Düsenheizung aus (simuliert)."
    state = status_of(client)
    assert state.temps.nozzle.target == 0
    assert state.temps.bed.target == 65

    # Grenzwerte
    assert client.post("/api/control/temperature", json={"nozzle": 320}).status_code == 200
    assert client.post("/api/control/temperature", json={"bed": 120}).status_code == 200
    r = client.post("/api/control/temperature", json={"nozzle": 321})
    assert r.status_code == 422
    assert r.json()["detail"] == "Düsentemperatur muss zwischen 0 und 320 °C liegen."
    r = client.post("/api/control/temperature", json={"nozzle": -1})
    assert r.status_code == 422
    r = client.post("/api/control/temperature", json={"bed": 121})
    assert r.status_code == 422
    assert r.json()["detail"] == "Betttemperatur muss zwischen 0 und 120 °C liegen."
    r = client.post("/api/control/temperature", json={"bed": -5})
    assert r.status_code == 422
    # Booleans und Strings sind keine Zahlen
    assert client.post("/api/control/temperature", json={"nozzle": True}).status_code == 422
    assert client.post("/api/control/temperature", json={"bed": "60"}).status_code == 422
    r = client.post("/api/control/temperature", json={"nozzle": None, "bed": None})
    assert r.status_code == 422
    assert r.json()["detail"] == "Bitte Düse oder Bett angeben."

    # Heizung aus
    r = client.post("/api/control/temperature", json={"nozzle": 0, "bed": 0})
    assert r.status_code == 200
    assert r.json()["message"] == "Demo: Heizung aus (simuliert)."
    state = status_of(client)
    assert state.temps.nozzle.target == 0 and state.temps.bed.target == 0


# ------------------------------------------------------------------ Demo: Lüfter
def test_demo_fan_and_validation(client):
    enable_demo(client)
    for fan, attr in (("part", "part"), ("aux", "aux"), ("ace", "ace")):
        r = client.post("/api/control/fan", json={"fan": fan, "pct": 35})
        assert r.status_code == 200
        assert r.json()["message"] == "Demo: Lüfterleistung auf 35 % gesetzt (simuliert)."
        state = status_of(client)
        assert getattr(state.fans, attr) == 35

    assert client.post("/api/control/fan", json={"fan": "part", "pct": 0}).status_code == 200
    assert client.post("/api/control/fan", json={"fan": "part", "pct": 100}).status_code == 200
    r = client.post("/api/control/fan", json={"fan": "part", "pct": 101})
    assert r.status_code == 422
    assert r.json()["detail"] == "Lüfterleistung muss zwischen 0 und 100 % liegen."
    assert client.post("/api/control/fan", json={"fan": "part", "pct": -1}).status_code == 422
    assert client.post("/api/control/fan", json={"fan": "part", "pct": True}).status_code == 422
    r = client.post("/api/control/fan", json={"fan": "laser", "pct": 10})
    assert r.status_code == 422
    assert r.json()["detail"] == "Unbekannter Lüfter."


# ------------------------------------------------------------------ Demo: Geschwindigkeit
def test_demo_speed_modes_and_state_rules(client):
    enable_demo(client)
    state = status_of(client)
    assert state.speed is not None
    assert [m.title for m in (state.speed.available_modes or [])] == [
        "Quiet",
        "Standard",
        "Sport",
    ]

    r = client.post("/api/control/speed", json={"mode": 0})
    assert r.status_code == 200
    assert r.json()["message"] == "Demo: Geschwindigkeitsmodus „Quiet“ gesetzt (simuliert)."
    state = status_of(client)
    assert state.speed.mode == "Quiet" and state.speed.pct == 70

    r = client.post("/api/control/speed", json={"mode": 2})
    assert r.status_code == 200
    state = status_of(client)
    assert state.speed.mode == "Sport" and state.speed.pct == 130

    r = client.post("/api/control/speed", json={"mode": 99})
    assert r.status_code == 422
    assert r.json()["detail"] == "Diesen Geschwindigkeitsmodus bietet der Drucker nicht an."
    assert client.post("/api/control/speed", json={"mode": "sport"}).status_code == 422

    # Nach Abbruch ist kein Tempo-Wechsel mehr möglich
    client.post("/api/control/print", json={"action": "cancel", "confirm": True})
    r = client.post("/api/control/speed", json={"mode": 1})
    assert r.status_code == 409
    assert r.json()["detail"] == "Der Geschwindigkeitsmodus geht nur während eines Drucks."


# ------------------------------------------------------------------ Demo: Licht
def test_demo_light_toggle(client):
    enable_demo(client)
    assert status_of(client).light is False
    r = client.post("/api/control/light", json={"on": True})
    assert r.status_code == 200
    assert r.json()["message"] == "Demo: Licht eingeschaltet (simuliert)."
    assert status_of(client).light is True
    r = client.post("/api/control/light", json={"on": False})
    assert r.status_code == 200
    assert status_of(client).light is False
    r = client.post("/api/control/light", json={"on": "yes"})
    assert r.status_code == 422
    assert r.json()["detail"] == "Lichtstatus muss true oder false sein."


# ------------------------------------------------------------------ Demo: Achsen
def test_demo_axes_blocked_while_printing_and_paused(client):
    enable_demo(client)
    for body in (
        {"action": "move", "axis": "x", "direction": "plus", "step": 15},
        {"action": "home", "target": "xy"},
        {"action": "home", "target": "z"},
        {"action": "home", "target": "all"},
        {"action": "disengage", "confirm": True},
    ):
        r = client.post("/api/control/axis", json=body)
        assert r.status_code == 409
        assert r.json()["detail"] == "Während eines Drucks sind Achsenbefehle gesperrt."

    client.post("/api/control/print", json={"action": "pause"})
    r = client.post("/api/control/axis", json={"action": "home", "target": "xy"})
    assert r.status_code == 409


def test_demo_axes_homing_rules_after_cancel(client):
    enable_demo(client)
    client.post("/api/control/print", json={"action": "cancel", "confirm": True})

    # Vor dem Homen ist keine Bewegung erlaubt
    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "x", "direction": "plus", "step": 15},
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "X/Y zuerst homen."
    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "z", "direction": "plus", "step": 1, "confirm": True},
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "Z zuerst separat homen."

    # X/Y homen
    r = client.post("/api/control/axis", json={"action": "home", "target": "xy"})
    assert r.status_code == 200
    assert r.json()["message"] == "Demo: X/Y werden gehomt (simuliert)."
    # Z bleibt gesperrt
    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "z", "direction": "plus", "step": 1, "confirm": True},
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "Z zuerst separat homen."

    # X/Y-Bewegung mit erlaubten Schrittweiten
    for step in (1, 15, 50):
        for axis in ("x", "y"):
            for direction in ("plus", "minus"):
                r = client.post(
                    "/api/control/axis",
                    json={"action": "move", "axis": axis, "direction": direction, "step": step},
                )
                assert r.status_code == 200
                sign = "+" if direction == "plus" else "−"
                assert r.json()["message"] == f"Demo: Achse {axis.upper()} bewegt: {sign}{step} mm (simuliert)."
    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "x", "direction": "plus", "step": 10},
    )
    assert r.status_code == 422
    assert r.json()["detail"] == "Nur die Schrittweiten 1, 15 und 50 mm sind erlaubt."
    assert (
        client.post(
            "/api/control/axis",
            json={"action": "move", "axis": "x", "direction": "up", "step": 15},
        ).status_code
        == 422
    )

    # Z separat homen, dann nur mit Bestätigung bewegen
    r = client.post("/api/control/axis", json={"action": "home", "target": "z"})
    assert r.status_code == 200
    assert r.json()["message"] == "Demo: Z wird gehomt (simuliert)."
    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "z", "direction": "minus", "step": 15},
    )
    assert r.status_code == 422
    assert r.json()["detail"] == "Z-Bewegungen brauchen eine Bestätigung (confirm=true)."
    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "z", "direction": "minus", "step": 15, "confirm": True},
    )
    assert r.status_code == 200
    assert r.json()["message"] == "Demo: Achse Z bewegt: −15 mm (simuliert)."

    # Motoren lösen: Bestätigung nötig, setzt Homing zurück
    r = client.post("/api/control/axis", json={"action": "disengage"})
    assert r.status_code == 422
    assert r.json()["detail"] == "Motoren lösen braucht eine Bestätigung (confirm=true)."
    r = client.post("/api/control/axis", json={"action": "disengage", "confirm": True})
    assert r.status_code == 200
    assert r.json()["message"].startswith("Demo: Motoren gelöst")
    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "x", "direction": "plus", "step": 15},
    )
    assert r.status_code == 409
    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "z", "direction": "plus", "step": 15, "confirm": True},
    )
    assert r.status_code == 409

    # Alle Achsen homen setzt beide Merker
    r = client.post("/api/control/axis", json={"action": "home", "target": "all"})
    assert r.status_code == 200
    assert r.json()["message"] == "Demo: Alle Achsen werden gehomt (simuliert)."
    assert (
        client.post(
            "/api/control/axis",
            json={"action": "move", "axis": "x", "direction": "plus", "step": 50},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/control/axis",
            json={"action": "move", "axis": "z", "direction": "plus", "step": 50, "confirm": True},
        ).status_code
        == 200
    )

    # Unbekannte Aktionen / Ziele
    assert client.post("/api/control/axis", json={"action": "fly"}).status_code == 422
    r = client.post("/api/control/axis", json={"action": "home", "target": "mars"})
    assert r.status_code == 422
    assert r.json()["detail"] == "Unbekanntes Homing-Ziel."


# ------------------------------------------------------------------ Demo: ACE
def test_demo_ace_feed_retract_and_validation(client):
    enable_demo(client)
    # Während des Drucks gesperrt
    for body in (
        {"action": "feed", "slot": 1},
        {"action": "feed_finish", "slot": 1},
        {"action": "retract"},
    ):
        r = client.post("/api/control/ace", json=body)
        assert r.status_code == 409
        assert r.json()["detail"] == "Während eines Drucks darf kein Filament zu- oder zurückgeführt werden."

    client.post("/api/control/print", json={"action": "cancel", "confirm": True})
    assert [s.loaded for s in status_of(client).ace.slots] == [False, False, True, False]

    r = client.post("/api/control/ace", json={"action": "feed", "slot": 1})
    assert r.status_code == 200
    assert r.json()["message"] == "Demo: Filament von Slot 1 wird zugeführt (simuliert)."
    assert [s.loaded for s in status_of(client).ace.slots] == [True, False, False, False]

    r = client.post("/api/control/ace", json={"action": "feed_finish", "slot": 1})
    assert r.status_code == 200
    assert r.json()["message"] == "Demo: Zuführen beendet (simuliert)."

    r = client.post("/api/control/ace", json={"action": "retract"})
    assert r.status_code == 200
    assert r.json()["message"] == "Demo: Filament wird zurückgezogen (simuliert)."
    assert [s.loaded for s in status_of(client).ace.slots] == [False, False, False, False]

    r = client.post("/api/control/ace", json={"action": "feed", "slot": 9})
    assert r.status_code == 422
    assert r.json()["detail"] == "Ungültiger Slot. Erlaubt sind 1 bis 4."
    assert client.post("/api/control/ace", json={"action": "feed"}).status_code == 422
    assert client.post("/api/control/ace", json={"action": "feed", "slot": True}).status_code == 422
    assert client.post("/api/control/ace", json={"action": "teleport"}).status_code == 422


def test_demo_ace_auto_feed(client):
    enable_demo(client)
    assert status_of(client).ace.auto_feed is False
    r = client.post("/api/control/ace", json={"action": "auto_feed", "enabled": True})
    assert r.status_code == 200
    assert r.json()["message"] == "Demo: Auto-Refill eingeschaltet (ungetestet) (simuliert)."
    assert status_of(client).ace.auto_feed is True
    r = client.post("/api/control/ace", json={"action": "auto_feed", "enabled": False})
    assert r.status_code == 200
    assert status_of(client).ace.auto_feed is False
    r = client.post("/api/control/ace", json={"action": "auto_feed", "enabled": "ja"})
    assert r.status_code == 422
    assert r.json()["detail"] == "Auto-Refill braucht enabled=true oder false."


def test_demo_ace_drying_limits_and_state(client):
    enable_demo(client)
    base = {"action": "drying_start", "temp": 50, "duration_min": 120}

    r = client.post("/api/control/ace", json=base)
    assert r.status_code == 422
    assert r.json()["detail"] == "Trocknung braucht eine Bestätigung (confirm=true)."

    # ACE Pro Gen 1: höchstens 55 °C, auch wenn 60 im allgemeinen Bereich läge
    r = client.post("/api/control/ace", json={**base, "confirm": True, "temp": 60})
    assert r.status_code == 422
    assert r.json()["detail"] == "ACE Pro Gen 1 erlaubt höchstens 55 °C Trocknungstemperatur."
    # Allgemeine Grenzen 35–70
    for bad in (34, 71, True, "50"):
        r = client.post("/api/control/ace", json={**base, "confirm": True, "temp": bad})
        assert r.status_code == 422
        assert r.json()["detail"] == "Trocknungstemperatur muss zwischen 35 und 70 °C liegen."
    for bad in (0, 721, True, "60"):
        r = client.post("/api/control/ace", json={**base, "confirm": True, "duration_min": bad})
        assert r.status_code == 422
        assert r.json()["detail"] == "Trocknungsdauer muss zwischen 1 und 720 Minuten liegen."

    r = client.post(
        "/api/control/ace",
        json={"action": "drying_start", "temp": 55, "duration_min": 120, "confirm": True},
    )
    assert r.status_code == 200
    assert r.json()["message"] == "Demo: Trocknung gestartet: 55 °C für 120 Minuten (simuliert)."
    drying = status_of(client).ace.drying
    assert drying is not None
    assert drying.active is True
    assert drying.target_temp == 55
    assert drying.remaining_min == 120
    assert drying.total_min == 120

    r = client.post("/api/control/ace", json={"action": "drying_stop"})
    assert r.status_code == 200
    assert r.json()["message"] == "Demo: Trocknung gestoppt (simuliert)."
    drying = status_of(client).ace.drying
    assert drying.active is False
    assert drying.remaining_min == 0

    # Untergrenze erlaubt
    assert (
        client.post(
            "/api/control/ace",
            json={"action": "drying_start", "temp": 35, "duration_min": 1, "confirm": True},
        ).status_code
        == 200
    )


# ------------------------------------------------------------------ Live-Pfad mit Fake-Cloud
def test_live_not_connected_gives_503(client, fake_cloud):
    client.put("/api/setup/token", json={"token": make_jwt()})
    # FakeCloud ist verbunden; MQTT auf connecting setzen
    fake_cloud.snapshot_value = replace(fake_cloud.snapshot_value, mqtt="connecting")
    r = client.post("/api/control/print", json={"action": "pause"})
    assert r.status_code == 503
    assert r.json()["detail"] == "Keine Verbindung zur Anycubic Cloud."
    fake_cloud.snapshot_value = replace(fake_cloud.snapshot_value, mqtt="connected", state="checking")
    r = client.post("/api/control/light", json={"on": True})
    assert r.status_code == 503
    assert fake_cloud.commands == []


def test_live_state_overlaid_on_status(client, fake_cloud):
    state = make_live_state()
    go_live(client, fake_cloud, state)
    body = client.get("/api/status").json()
    assert body["source"] == "live"
    assert body["status"] == "printing"
    assert body["job"]["filename"] == "Benchy.gcode"
    assert body["connection"]["cloud"] == "connected"
    assert body["connection"]["mqtt"] == "connected"


def test_live_print_commands(client, fake_cloud):
    go_live(client, fake_cloud, make_live_state("printing"))
    r = client.post("/api/control/print", json={"action": "pause"})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "message": "Druck pausiert."}
    assert fake_cloud.commands == [("pause", {})]

    # resume nur bei paused
    r = client.post("/api/control/print", json={"action": "resume"})
    assert r.status_code == 409
    fake_cloud.live_state_value = make_live_state("paused")
    r = client.post("/api/control/print", json={"action": "resume"})
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("resume", {})

    r = client.post("/api/control/print", json={"action": "cancel"})
    assert r.status_code == 422
    r = client.post("/api/control/print", json={"action": "cancel", "confirm": True})
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("cancel", {})


def test_live_temperature_uses_print_settings_while_printing(client, fake_cloud):
    go_live(client, fake_cloud, make_live_state("printing"))
    r = client.post("/api/control/temperature", json={"nozzle": 220, "bed": 70})
    assert r.status_code == 200
    assert fake_cloud.commands == [
        ("set_nozzle_temp_print", {"value": 220}),
        ("set_bed_temp_print", {"value": 70}),
    ]
    fake_cloud.commands.clear()
    r = client.post("/api/control/temperature", json={"nozzle": 0})
    assert r.status_code == 200
    assert r.json()["message"] == "Düsenheizung aus."
    assert fake_cloud.commands == [("set_nozzle_temp_print", {"value": 0})]

    # Im Leerlauf geht set_target_temperature (auch Vorheizen)
    fake_cloud.live_state_value = make_live_state("idle")
    fake_cloud.commands.clear()
    r = client.post("/api/control/temperature", json={"nozzle": 200, "bed": None})
    assert r.status_code == 200
    assert fake_cloud.commands == [("set_temperature_idle", {"nozzle": 200, "bed": None})]
    fake_cloud.commands.clear()
    r = client.post("/api/control/temperature", json={"nozzle": 0, "bed": 0})
    assert r.status_code == 200
    assert r.json()["message"] == "Heizung aus."
    assert fake_cloud.commands == [("set_temperature_idle", {"nozzle": 0, "bed": 0})]
    # Grenzen gelten auch live
    r = client.post("/api/control/temperature", json={"nozzle": 400})
    assert r.status_code == 422


def test_live_fan_speed_light_mapping(client, fake_cloud):
    go_live(client, fake_cloud, make_live_state("printing"))
    r = client.post("/api/control/fan", json={"fan": "part", "pct": 55})
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("set_fan", {"key": "fan_speed_pct", "pct": 55})
    client.post("/api/control/fan", json={"fan": "aux", "pct": 40})
    assert fake_cloud.commands[-1] == ("set_fan", {"key": "aux_fan_speed_pct", "pct": 40})
    client.post("/api/control/fan", json={"fan": "ace", "pct": 100})
    assert fake_cloud.commands[-1] == ("set_fan", {"key": "box_fan_level", "pct": 100})

    r = client.post("/api/control/speed", json={"mode": 2})
    assert r.status_code == 200
    assert r.json()["message"] == "Geschwindigkeitsmodus „Sport“ gesetzt."
    assert fake_cloud.commands[-1] == ("set_speed_mode", {"mode": 2})
    r = client.post("/api/control/speed", json={"mode": 7})
    assert r.status_code == 422

    r = client.post("/api/control/light", json={"on": True})
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("set_light", {"on": True})
    r = client.post("/api/control/light", json={"on": False})
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("set_light", {"on": False})

    # Idle: Tempo nicht erlaubt, Lüfter/Licht schon
    fake_cloud.live_state_value = make_live_state("idle")
    r = client.post("/api/control/speed", json={"mode": 1})
    assert r.status_code == 409
    assert client.post("/api/control/fan", json={"fan": "part", "pct": 10}).status_code == 200


def test_live_speed_without_available_modes(client, fake_cloud):
    state = make_live_state("printing")
    state.speed = Speed(mode=None, pct=None, available_modes=None)
    go_live(client, fake_cloud, state)
    r = client.post("/api/control/speed", json={"mode": 1})
    assert r.status_code == 422
    assert r.json()["detail"] == "Diesen Geschwindigkeitsmodus bietet der Drucker nicht an."


def test_live_axis_sequence_and_homing_memory(client, fake_cloud):
    go_live(client, fake_cloud, make_live_state("idle"))

    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "x", "direction": "plus", "step": 15},
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "X/Y zuerst homen."

    r = client.post("/api/control/axis", json={"action": "home", "target": "xy"})
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("axis_home", {"axis": 4})

    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "x", "direction": "plus", "step": 15},
    )
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("axis_move", {"axis": 1, "move_type": 1, "distance": 15})
    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "y", "direction": "minus", "step": 50},
    )
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("axis_move", {"axis": 2, "move_type": 0, "distance": 50})

    # Z erst nach Z-Homing und nur mit Bestätigung
    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "z", "direction": "plus", "step": 1, "confirm": True},
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "Z zuerst separat homen."
    r = client.post("/api/control/axis", json={"action": "home", "target": "z"})
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("axis_home", {"axis": 3})
    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "z", "direction": "plus", "step": 1},
    )
    assert r.status_code == 422
    assert r.json()["detail"] == "Z-Bewegungen brauchen eine Bestätigung (confirm=true)."
    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "z", "direction": "minus", "step": 15, "confirm": True},
    )
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("axis_move", {"axis": 3, "move_type": 0, "distance": 15})

    # Schrittweite 10 ist verboten
    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "x", "direction": "plus", "step": 10},
    )
    assert r.status_code == 422

    # Motoren lösen setzt Homing zurück
    r = client.post("/api/control/axis", json={"action": "disengage", "confirm": True})
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("disengage", {})
    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "x", "direction": "plus", "step": 15},
    )
    assert r.status_code == 409
    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "z", "direction": "plus", "step": 15, "confirm": True},
    )
    assert r.status_code == 409

    # Alle Achsen homen (eine Cloud-Sequenz, setzt beide Merker)
    r = client.post("/api/control/axis", json={"action": "home", "target": "all"})
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("axis_home_all", {})
    assert (
        client.post(
            "/api/control/axis",
            json={"action": "move", "axis": "z", "direction": "plus", "step": 15, "confirm": True},
        ).status_code
        == 200
    )


def test_live_axis_blocked_while_printing(client, fake_cloud):
    go_live(client, fake_cloud, make_live_state("printing"))
    r = client.post("/api/control/axis", json={"action": "home", "target": "all"})
    assert r.status_code == 409
    assert r.json()["detail"] == "Während eines Drucks sind Achsenbefehle gesperrt."
    fake_cloud.live_state_value = make_live_state("paused")
    r = client.post("/api/control/axis", json={"action": "disengage", "confirm": True})
    assert r.status_code == 409
    assert fake_cloud.commands == []


def test_live_homing_memory_resets_on_new_connection_epoch(client, fake_cloud):
    go_live(client, fake_cloud, make_live_state("idle"))
    client.post("/api/control/axis", json={"action": "home", "target": "xy"})
    assert (
        client.post(
            "/api/control/axis",
            json={"action": "move", "axis": "x", "direction": "plus", "step": 15},
        ).status_code
        == 200
    )
    # Neue Verbindung (epoch hoch) -> Homing-Erinnerung gilt nicht mehr
    fake_cloud.snapshot_value = replace(
        fake_cloud.snapshot_value, epoch=fake_cloud.snapshot_value.epoch + 1
    )
    r = client.post(
        "/api/control/axis",
        json={"action": "move", "axis": "x", "direction": "plus", "step": 15},
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "X/Y zuerst homen."


def test_live_ace_commands(client, fake_cloud):
    go_live(client, fake_cloud, make_live_state("printing"))
    for body in (
        {"action": "feed", "slot": 3},
        {"action": "feed_finish", "slot": 3},
        {"action": "retract"},
    ):
        r = client.post("/api/control/ace", json=body)
        assert r.status_code == 409
        assert r.json()["detail"] == "Während eines Drucks darf kein Filament zu- oder zurückgeführt werden."

    fake_cloud.live_state_value = make_live_state("idle")
    r = client.post("/api/control/ace", json={"action": "feed", "slot": 3})
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("ace_feed", {"slot": 3})
    r = client.post("/api/control/ace", json={"action": "feed", "slot": 2})
    assert r.status_code == 422
    assert r.json()["detail"] == "Slot 2 ist nicht belegt."
    r = client.post("/api/control/ace", json={"action": "feed_finish", "slot": 3})
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("ace_feed_finish", {"slot": 3})
    r = client.post("/api/control/ace", json={"action": "retract"})
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("ace_retract", {})
    r = client.post("/api/control/ace", json={"action": "auto_feed", "enabled": True})
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("ace_auto_feed", {"enabled": True})


def test_live_ace_missing_gives_409(client, fake_cloud):
    go_live(client, fake_cloud, make_live_state("idle", with_ace=False))
    for body in (
        {"action": "feed", "slot": 1},
        {"action": "retract"},
        {"action": "auto_feed", "enabled": True},
        {"action": "drying_start", "temp": 45, "duration_min": 60, "confirm": True},
        {"action": "drying_stop"},
    ):
        r = client.post("/api/control/ace", json=body)
        assert r.status_code == 409
        assert r.json()["detail"] == "Kein ACE erkannt."


def test_live_ace_drying_model_limits(client, fake_cloud):
    go_live(client, fake_cloud, make_live_state("idle", model_id=40001))
    r = client.post(
        "/api/control/ace",
        json={"action": "drying_start", "temp": 60, "duration_min": 60, "confirm": True},
    )
    assert r.status_code == 422
    assert r.json()["detail"] == "ACE Pro Gen 1 erlaubt höchstens 55 °C Trocknungstemperatur."
    r = client.post(
        "/api/control/ace",
        json={"action": "drying_start", "temp": 55, "duration_min": 240, "confirm": True},
    )
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("ace_drying_start", {"temp": 55, "duration_min": 240})
    r = client.post("/api/control/ace", json={"action": "drying_stop"})
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("ace_drying_stop", {})

    # ACE 2 Pro: 70 °C zulässig (am S1 im Cloud-Modus ungetestet)
    fake_cloud.live_state_value = make_live_state("idle", model_id=40002)
    fake_cloud.commands.clear()
    r = client.post(
        "/api/control/ace",
        json={"action": "drying_start", "temp": 70, "duration_min": 1, "confirm": True},
    )
    assert r.status_code == 200
    assert fake_cloud.commands[-1] == ("ace_drying_start", {"temp": 70, "duration_min": 1})
    r = client.post(
        "/api/control/ace",
        json={"action": "drying_start", "temp": 70, "duration_min": 721, "confirm": True},
    )
    assert r.status_code == 422
    assert r.json()["detail"] == "Trocknungsdauer muss zwischen 1 und 720 Minuten liegen."


def test_live_cloud_errors_map_to_502_and_503(client, fake_cloud):
    go_live(client, fake_cloud, make_live_state("printing"))
    fake_cloud.command_error = CloudCommandFailed("Der Drucker hat den Befehl nicht angenommen.")
    r = client.post("/api/control/print", json={"action": "pause"})
    assert r.status_code == 502
    assert r.json()["detail"] == "Der Drucker hat den Befehl nicht angenommen."

    fake_cloud.command_error = CloudUnavailable("Keine Verbindung zur Anycubic Cloud.")
    r = client.post("/api/control/print", json={"action": "pause"})
    assert r.status_code == 503
    assert r.json()["detail"] == "Keine Verbindung zur Anycubic Cloud."


def test_token_never_in_control_responses_or_logs(client, fake_cloud, caplog):
    import logging

    caplog.set_level(logging.DEBUG, logger="kobra")
    token = make_jwt()
    r = client.put("/api/setup/token", json={"token": token})
    assert r.status_code == 200
    fake_cloud.live_state_value = make_live_state("printing")
    r1 = client.post("/api/control/print", json={"action": "pause"})
    r2 = client.post("/api/control/temperature", json={"nozzle": 200})
    r3 = client.post("/api/control/print", json={"action": "cancel"})  # 422
    r4 = client.post("/api/control/axis", json={"action": "home", "target": "all"})  # 409
    for response in (r1, r2, r3, r4):
        assert token not in response.text
    assert token not in caplog.text


# ------------------------------------------------------------------ Kamera-Haken am Controller
def test_controller_stops_camera_on_token_demo_and_shutdown(settings, fake_cloud):
    from fastapi.testclient import TestClient

    from kobra.main import create_app

    class FakeCamera:
        def __init__(self, fail: bool = False) -> None:
            self.reasons: list[str | None] = []
            self.fail = fail

        async def stop_session(self, reason=None):
            self.reasons.append(reason)
            if self.fail:
                raise RuntimeError("Kamera kaputt")

    app = create_app(settings, cloud_service=fake_cloud)
    with TestClient(
        app,
        headers={"Origin": "http://testserver", "X-Kobra-Request": "1"},
    ) as client:
        controller = app.state.controller
        cam = FakeCamera()
        controller.attach_camera(cam)

        client.put("/api/setup/token", json={"token": make_jwt()})
        assert len(cam.reasons) == 1  # neuer Token stoppt alte Sitzung
        client.put("/api/setup/demo", json={"enabled": True})
        assert len(cam.reasons) == 2
        client.put("/api/setup/demo", json={"enabled": False})
        assert len(cam.reasons) == 3
        client.put("/api/setup/token", json={"token": make_jwt()})
        client.delete("/api/setup/token")
        assert len(cam.reasons) == 5
        assert all(reason == "quelle" for reason in cam.reasons)
        # Kamera-Fehler dürfen Token-/Demo-Wechsel nicht stören
        controller.attach_camera(FakeCamera(fail=True))
        r = client.put("/api/setup/demo", json={"enabled": True})
        assert r.status_code == 200
    # Beim Herunterfahren wurde der Kamera-Stopp ebenfalls versucht
    assert len(controller.camera.reasons) >= 2


# ------------------------------------------------------------------ Gebündelte Cloud-Ereignisse
def test_cloud_change_events_are_throttled(client, fake_cloud):
    import asyncio

    with client.websocket_connect("/ws", headers={"Origin": "http://testserver"}) as ws:
        assert ws.receive_json()["type"] == "hello"
        assert ws.receive_json()["type"] == "state"
        client.put("/api/setup/token", json={"token": make_jwt()})
        # Alle Ereignisse vom Token-Speichern abräumen
        ws.send_json({"type": "ping"})
        while ws.receive_json().get("type") != "pong":
            pass

        controller = client.app.state.controller

        async def burst():
            for i in range(8):
                fake_cloud.snapshot_value = replace(
                    fake_cloud.snapshot_value,
                    last_update=f"2026-12-29T14:32:0{i}+00:00",
                )
                await controller._cloud_changed()
            await asyncio.sleep(0.45)

        client.portal.call(burst)
        states = 0
        setups = 0
        ws.send_json({"type": "ping"})
        while True:
            msg = ws.receive_json()
            if msg.get("type") == "pong":
                break
            if msg.get("type") == "state":
                states += 1
            elif msg.get("type") == "setup":
                setups += 1
        # Acht Änderungen in kurzer Zeit werden zu höchstens zwei state-Events
        # gebündelt; ohne Statuswechsel gibt es kein setup-Event.
        assert 1 <= states <= 2
        assert setups == 0

        # Statuswechsel (MQTT getrennt) sendet genau ein setup-Event
        fake_cloud.snapshot_value = replace(fake_cloud.snapshot_value, mqtt="disconnected")
        client.portal.call(controller._cloud_changed)
        client.portal.call(controller._cloud_changed)
        setups = 0
        ws.send_json({"type": "ping"})
        while True:
            msg = ws.receive_json()
            if msg.get("type") == "pong":
                break
            if msg.get("type") == "setup":
                setups += 1
        assert setups == 1
