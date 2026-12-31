"""API-, Setup-, Demo- und WebSocket-Tests mit TestClient (kein Netzwerk)."""

from __future__ import annotations

from conftest import make_jwt


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["version"] == "0.1.0"
    assert body["time"]


def test_setup_initial(client):
    r = client.get("/api/setup")
    assert r.status_code == 200
    body = r.json()
    assert body["version"] == "0.1.0"
    assert body["demo_mode"] is False
    assert body["token"] == {
        "present": False,
        "state": "missing",
        "expires_at": None,
        "days_left": None,
        "warning": None,
    }
    assert body["cloud"] == {"state": "none", "message": None}


def test_status_without_source_is_empty(client):
    r = client.get("/api/status")
    assert r.status_code == 200
    body = r.json()
    assert body["source"] == "none"
    assert body["online"] is None
    assert body["status"] == "unknown"
    assert body["job"] is None
    assert body["temps"]["nozzle"] == {"actual": None, "target": None}
    assert body["fans"] == {"part": None, "aux": None, "ace": None}
    assert body["ace"] is None
    assert body["connection"]["cloud"] == "unknown"
    assert body["connection"]["mqtt"] == "off"


def test_diagnostics(client):
    r = client.get("/api/diagnostics")
    assert r.status_code == 200
    body = r.json()
    assert body["version"] == "0.1.0"
    assert body["python"]
    assert body["platform"]
    assert body["openssl"]
    assert body["demo_mode"] is False
    assert isinstance(body["db_size_bytes"], int) and body["db_size_bytes"] > 0
    assert body["token"] == {"present": False, "state": "missing", "days_left": None}
    assert body["connection"]["cloud"] == "unknown"
    assert "token" not in str(body["data_dir"]).lower()
    for secret_key in ("anycubic_token", "eyJ", "hdt_"):
        assert secret_key not in r.text


def test_invalid_token_is_rejected_with_german_message(client):
    for bad in ("", "abc", "eyJhbGciOiJIUzI1NiJ9.nur.zwei", "kein.jwt.token"):
        r = client.put("/api/setup/token", json={"token": bad})
        assert r.status_code == 422
        detail = r.json()["detail"]
        assert isinstance(detail, str) and detail
        if bad:
            assert bad not in detail


def test_missing_fields_give_german_validation_error(client):
    r = client.put("/api/setup/demo", json={})
    assert r.status_code == 422
    assert r.json() == {"detail": "Die Anfrage enthält ungültige oder fehlende Werte."}


def test_save_and_delete_token_flow(client, settings, fake_cloud):
    token = make_jwt(90 * 86400)
    r = client.put("/api/setup/token", json={"token": token})
    assert r.status_code == 200
    body = r.json()
    assert body["token"]["present"] is True
    assert body["token"]["state"] == "valid"
    assert body["token"]["days_left"] in (89, 90)
    assert body["cloud"]["state"] == "ok"
    assert fake_cloud.started == [token]
    # Der Tokenwert darf in keiner Antwort und keiner Datei außer der Token-Datei stehen
    assert token not in r.text
    assert token in (settings.data_dir / "secrets" / "anycubic_token.txt").read_text("utf-8")

    status = client.get("/api/status").json()
    assert status["source"] == "live"
    assert status["connection"]["cloud"] == "connected"
    assert status["connection"]["mqtt"] == "connected"
    assert status["online"] is None
    assert status["job"] is None
    assert status["temps"]["nozzle"]["actual"] is None

    setup = client.get("/api/setup").json()
    assert token not in str(setup)

    r = client.delete("/api/setup/token")
    assert r.status_code == 200
    body = r.json()
    assert body["token"]["present"] is False
    assert body["token"]["state"] == "missing"
    assert body["cloud"]["state"] == "none"
    assert fake_cloud.stop_calls >= 1
    assert client.get("/api/status").json()["source"] == "none"


def test_demo_toggle_changes_source(client, fake_cloud):
    r = client.put("/api/setup/demo", json={"enabled": True})
    assert r.status_code == 200
    assert r.json()["demo_mode"] is True

    state = client.get("/api/status").json()
    assert state["source"] == "demo"
    assert state["online"] is True
    assert state["status"] == "printing"
    assert state["job"]["filename"] == "Torso_Benchy_v3.gcode"
    assert state["job"]["progress_pct"] == 61.7
    assert state["temps"]["humidity"] is None
    assert state["ace"]["model"] == "ACE Pro Gen 1"
    assert state["ace"]["model_id"] == 40001
    slots = state["ace"]["slots"]
    assert len(slots) == 4
    assert [s["index"] for s in slots] == [1, 2, 3, 4]
    assert [s["loaded"] for s in slots] == [False, False, True, False]
    assert all(s["remaining_source"] == "calculated" for s in slots)
    assert all(s["percent_from_device"] is None for s in slots)
    assert fake_cloud.stop_calls >= 1

    diag = client.get("/api/diagnostics").json()
    assert diag["demo_mode"] is True
    # Im Demo-Modus darf die Diagnose keine echte Cloud-/MQTT-Verbindung melden.
    assert diag["connection"]["cloud"] == "unknown"
    assert diag["connection"]["mqtt"] == "off"

    r = client.put("/api/setup/demo", json={"enabled": False})
    assert r.status_code == 200
    assert r.json()["demo_mode"] is False
    state = client.get("/api/status").json()
    assert state["source"] == "none"
    assert state["job"] is None


def test_demo_ignores_token_until_disabled(client, fake_cloud):
    client.put("/api/setup/demo", json={"enabled": True})
    token = make_jwt()
    r = client.put("/api/setup/token", json={"token": token})
    assert r.status_code == 200
    # Im Demo-Modus bleibt die Cloud aus, der Token wird aber gespeichert
    assert fake_cloud.started == []
    assert r.json()["token"]["present"] is True
    assert client.get("/api/status").json()["source"] == "demo"

    r = client.put("/api/setup/demo", json={"enabled": False})
    assert r.status_code == 200
    assert fake_cloud.started == [token]
    assert r.json()["cloud"]["state"] == "ok"
    assert client.get("/api/status").json()["source"] == "live"


def test_demo_state_is_persisted_across_restart(settings, fake_cloud):
    from fastapi.testclient import TestClient

    from kobra.main import create_app

    headers = {"Origin": "http://testserver", "X-Kobra-Request": "1"}
    with TestClient(create_app(settings, cloud_service=fake_cloud), headers=headers) as c1:
        c1.put("/api/setup/demo", json={"enabled": True})
        assert c1.get("/api/setup").json()["demo_mode"] is True

    with TestClient(create_app(settings, cloud_service=fake_cloud), headers=headers) as c2:
        assert c2.get("/api/setup").json()["demo_mode"] is True
        assert c2.get("/api/status").json()["source"] == "demo"


def test_websocket_hello_state_ping(client):
    with client.websocket_connect("/ws", headers={"Origin": "http://testserver"}) as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        assert hello["data"]["version"] == "0.1.0"
        assert hello["data"]["source"] == "none"
        assert hello["data"]["demo_mode"] is False
        assert hello["data"]["server_time"]

        state = ws.receive_json()
        assert state["type"] == "state"
        assert state["data"]["printer"]["source"] == "none"
        assert state["data"]["timestamp"]

        ws.send_json({"type": "ping"})
        pong = ws.receive_json()
        # Normalerweise sofort pong; ein Heartbeat-state ist ebenfalls erlaubt.
        if pong["type"] == "state":
            pong = ws.receive_json()
        assert pong == {"type": "pong"}


def test_websocket_gets_setup_and_demo_state_events(client):
    with client.websocket_connect("/ws", headers={"Origin": "http://testserver"}) as ws:
        assert ws.receive_json()["type"] == "hello"
        assert ws.receive_json()["type"] == "state"

        client.put("/api/setup/demo", json={"enabled": True})
        got_setup = False
        got_demo_state = False
        for _ in range(6):
            msg = ws.receive_json()
            if msg["type"] == "setup" and msg["data"]["demo_mode"] is True:
                got_setup = True
            if msg["type"] == "state" and msg["data"]["printer"]["source"] == "demo":
                got_demo_state = True
            if got_setup and got_demo_state:
                break
        assert got_setup and got_demo_state


def test_websocket_demo_progress_updates(client):
    client.put("/api/setup/demo", json={"enabled": True})
    with client.websocket_connect("/ws", headers={"Origin": "http://testserver"}) as ws:
        assert ws.receive_json()["type"] == "hello"
        first = ws.receive_json()
        assert first["type"] == "state"
        first_pct = first["data"]["printer"]["job"]["progress_pct"]

        later = None
        for _ in range(5):
            msg = ws.receive_json()
            if msg["type"] == "state" and "job" in (msg["data"]["printer"] or {}) and msg["data"]["printer"]["job"]:
                if msg["data"]["printer"]["job"]["progress_pct"] > first_pct:
                    later = msg
                    break
        assert later is not None
        assert later["data"]["printer"]["source"] == "demo"


def test_unknown_api_route_is_404(client):
    r = client.get("/api/gibtsnicht")
    assert r.status_code == 404
    assert r.json()["detail"] == "Nicht gefunden."


def test_wrong_method_gives_german_405(client):
    r = client.post("/api/health")
    assert r.status_code == 405
    assert r.json()["detail"] == "Methode nicht erlaubt."


def test_token_never_appears_in_logs(client, caplog):
    import logging

    caplog.set_level(logging.DEBUG, logger="kobra")
    token = make_jwt()
    r = client.put("/api/setup/token", json={"token": token})
    assert r.status_code == 200
    assert token not in r.text
    assert token not in caplog.text
    r = client.delete("/api/setup/token")
    assert r.status_code == 200
    assert token not in r.text
    assert token not in caplog.text
