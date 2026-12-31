"""Tests für den optionalen Zugriffsschutz und Schutz gegen fremde Webseiten."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from conftest import FakeCloud
from kobra.auth import (
    COOKIE_NAME,
    AuthError,
    AuthManager,
    LoginThrottle,
    origin_matches_host,
)
from kobra.main import create_app

HEADERS = {"Origin": "http://testserver", "X-Kobra-Request": "1"}
WRONG_ORIGIN = {"Origin": "http://fremde-seite.example"}


def _app(settings):
    return create_app(settings, cloud_service=FakeCloud())


# ------------------------------------------------------------------ Einheitstests
def test_password_setup_verify_and_files(settings):
    auth = AuthManager(settings.data_dir)
    assert auth.enabled is False
    assert auth.mode is None
    assert auth.authenticated(None) is True

    auth.iterations = 1000
    with pytest.raises(AuthError) as exc:
        auth.set_password("kurz")
    assert exc.value.status_code == 400
    assert "mindestens 8 Zeichen" in exc.value.message

    auth.set_password("geheim123")
    assert auth.enabled is True
    assert auth.mode == "password"
    assert auth.verify_secret("geheim123") is True
    assert auth.verify_secret("falsch123") is False
    assert auth.verify_secret("") is False
    raw = auth.auth_path.read_text(encoding="utf-8")
    assert "geheim123" not in raw
    data = json.loads(raw)
    assert data["mode"] == "password"
    assert data["iterations"] == 1000
    assert auth.key_path.exists()

    # Neuer Manager liest die Dateien wieder ein
    again = AuthManager(settings.data_dir)
    assert again.enabled is True
    assert again.verify_secret("geheim123") is True


def test_token_setup_returns_token_once_and_verifies(settings):
    auth = AuthManager(settings.data_dir)
    token = auth.set_token()
    assert len(token) >= 40
    assert auth.enabled is True
    assert auth.mode == "token"
    assert auth.verify_secret(token) is True
    assert auth.verify_secret(token + "x") is False
    assert token not in auth.auth_path.read_text(encoding="utf-8")


def test_session_cookie_sign_verify_expiry_tamper_and_rotate(settings):
    now = [1_000_000.0]
    auth = AuthManager(settings.data_dir, clock=lambda: now[0])
    auth.iterations = 1000
    auth.set_password("geheim123")
    cookie, exp = auth.make_session()
    assert exp == int(now[0] + auth.session_max_age)
    assert auth.authenticated(cookie) is True
    assert auth.authenticated(cookie + "x") is False
    assert auth.authenticated("kaputt") is False
    tampered = cookie.split(".")
    tampered[0] = str(int(tampered[0]) + 100)
    assert auth.authenticated(".".join(tampered)) is False

    now[0] += auth.session_max_age + 1
    assert auth.authenticated(cookie) is False

    now[0] = 2_000_000.0
    fresh, _ = auth.make_session()
    assert auth.authenticated(fresh) is True
    assert auth.session_remaining(fresh) is not None
    auth.rotate_session_key()
    assert auth.authenticated(fresh) is False
    assert auth.session_remaining(fresh) is None

    auth.clear()
    assert auth.enabled is False
    assert auth.authenticated(None) is True
    assert auth.auth_path.exists() is False
    assert auth.key_path.exists() is False


def test_corrupt_auth_file_fails_closed(settings):
    settings.secrets_dir.mkdir(parents=True, exist_ok=True)
    (settings.secrets_dir / "auth.json").write_text("{kaputt", encoding="utf-8")
    auth = AuthManager(settings.data_dir)
    assert auth.enabled is True
    assert auth.corrupt is True
    assert auth.mode is None
    assert auth.authenticated(None) is False
    assert auth.verify_secret("egal") is False
    status = auth.status(None)
    assert status == {
        "enabled": True,
        "authenticated": False,
        "mode": None,
        "corrupt": True,
    }


def test_login_throttle_locks_and_resets():
    now = [100.0]
    throttle = LoginThrottle(max_attempts=3, lock_seconds=60, clock=lambda: now[0])
    assert throttle.retry_after("a") == 0
    assert throttle.add_failure("a") == 0
    assert throttle.add_failure("a") == 0
    assert throttle.add_failure("a") == 60
    assert throttle.retry_after("a") == 60
    assert throttle.retry_after("b") == 0
    now[0] += 60
    assert throttle.retry_after("a") == 0
    assert throttle.add_failure("a") == 0
    throttle.reset("a")
    assert throttle.retry_after("a") == 0


def test_origin_matches_host():
    assert origin_matches_host("http://192.0.2.5:8000", "192.0.2.5:8000") is True
    assert origin_matches_host("https://kobra.example", "kobra.example") is True
    assert origin_matches_host("https://kobra.example", "kobra.example:443") is True
    assert origin_matches_host("http://kobra.example", "kobra.example:80") is True
    assert origin_matches_host("http://kobra.example", "kobra.example:8000") is False
    assert origin_matches_host("http://fremd.example", "kobra.example") is False
    assert origin_matches_host("null", "kobra.example") is False
    assert origin_matches_host(None, "kobra.example") is False
    assert origin_matches_host("http://kobra.example", None) is False
    assert origin_matches_host("ftp://kobra.example", "kobra.example") is False
    assert origin_matches_host("http://user@kobra.example", "kobra.example") is False
    assert origin_matches_host("http://[::1]:8000", "[::1]:8000") is True


# ------------------------------------------------------------------ Schutz fremder Webseiten
def test_foreign_website_protection_without_auth(settings):
    with TestClient(_app(settings)) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/status").status_code == 200

        # Ohne Header oder mit falscher Herkunft abgelehnt
        res = client.put("/api/setup/demo", json={"enabled": True})
        assert res.status_code == 403
        assert res.json()["detail"] == "Anfrage von einer fremden Webseite abgelehnt."
        res = client.put(
            "/api/setup/demo", json={"enabled": True}, headers=WRONG_ORIGIN
        )
        assert res.status_code == 403
        res = client.put(
            "/api/setup/demo",
            json={"enabled": True},
            headers={"Origin": "http://testserver"},
        )
        assert res.status_code == 403
        res = client.put(
            "/api/setup/demo",
            json={"enabled": True},
            headers={"X-Kobra-Request": "1"},
        )
        assert res.status_code == 403
        res = client.put(
            "/api/setup/demo",
            json={"enabled": True},
            headers={"Origin": "http://testserver", "X-Kobra-Request": "ja"},
        )
        assert res.status_code == 403
        res = client.put("/api/setup/demo", json={"enabled": True}, headers=HEADERS)
        assert res.status_code == 200

        # Sicherheits-Header auf Oberfläche und API
        for path in ("/", "/api/health"):
            res = client.get(path)
            assert res.headers["x-frame-options"] == "DENY"
            assert "frame-ancestors 'none'" in res.headers["content-security-policy"]

        # WebSocket ohne oder mit fremder Herkunft wird beendet
        for headers in ({}, {"Origin": "http://fremde-seite.example"}):
            with client.websocket_connect("/ws", headers=headers) as ws:
                with pytest.raises(WebSocketDisconnect) as exc:
                    ws.receive_json()
                assert exc.value.code == 4403


# ------------------------------------------------------------------ Passwortschutz
def test_auth_password_flow(settings):
    with TestClient(_app(settings), headers=HEADERS) as client:
        auth = client.app.state.auth
        auth.iterations = 1000

        res = client.get("/api/auth/status")
        assert res.status_code == 200
        assert res.json() == {
            "enabled": False,
            "authenticated": True,
            "mode": None,
            "corrupt": False,
        }
        assert res.headers["cache-control"] == "no-store"

        # Zu kurzes Passwort und unbekannter Modus
        res = client.put("/api/auth/setup", json={"mode": "password", "password": "kurz"})
        assert res.status_code == 400
        assert "mindestens 8 Zeichen" in res.json()["detail"]
        res = client.put("/api/auth/setup", json={"mode": "irgendwas"})
        assert res.status_code == 400
        assert res.json()["detail"] == "Unbekannter Schutzmodus."

        # Einschalten
        res = client.put(
            "/api/auth/setup", json={"mode": "password", "password": "geheim123"}
        )
        assert res.status_code == 200
        assert res.json() == {
            "enabled": True,
            "authenticated": True,
            "mode": "password",
            "corrupt": False,
        }
        assert "token" not in res.json()
        set_cookie = res.headers.get("set-cookie", "").lower()
        assert "kobra_session=" in set_cookie
        assert "httponly" in set_cookie
        assert "samesite=strict" in set_cookie
        assert "secure" not in set_cookie
        assert client.get("/api/status").status_code == 200

        # Fremde Herkunft wird auch beim Login abgelehnt
        res = client.post(
            "/api/auth/login",
            json={"secret": "geheim123"},
            headers=WRONG_ORIGIN,
        )
        assert res.status_code == 403

        # Zweiter Browser ohne Anmeldung
        with TestClient(client.app, headers=HEADERS) as other:
            # TestClient teilt keine Cookies mit dem ersten Client.
            res = other.get("/api/status")
            assert res.status_code == 401
            assert res.json()["detail"] == "Anmeldung erforderlich."
            assert other.get("/api/health").status_code == 200
            assert other.get("/").status_code == 200
            status = other.get("/api/auth/status").json()
            assert status["enabled"] is True
            assert status["authenticated"] is False

            # Falsches und richtiges Passwort
            res = other.post("/api/auth/login", json={"secret": "falsch123"})
            assert res.status_code == 401
            assert res.json()["detail"] == "Passwort oder Token ist falsch."
            assert res.headers["cache-control"] == "no-store"
            res = other.post("/api/auth/login", json={"secret": "geheim123"})
            assert res.status_code == 200
            assert res.json()["authenticated"] is True
            assert other.get("/api/status").status_code == 200

            # Aktuelles Passwort ist für Änderungen nötig
            res = other.put(
                "/api/auth/setup",
                json={"mode": "password", "password": "neuespasswort"},
            )
            assert res.status_code == 403
            assert res.json()["detail"] == "Aktuelles Passwort oder Token ist falsch."
            assert res.headers["cache-control"] == "no-store"
            res = other.put(
                "/api/auth/setup",
                json={
                    "mode": "password",
                    "password": "neuespasswort",
                    "current_secret": "falsch123",
                },
            )
            assert res.status_code == 403
            res = other.put(
                "/api/auth/setup",
                json={
                    "mode": "password",
                    "password": "neuespasswort",
                    "current_secret": "geheim123",
                },
            )
            assert res.status_code == 200
            # Alte Sitzung des ersten Browsers ist ungültig
            assert client.get("/api/status").status_code == 401
            assert other.get("/api/status").status_code == 200

            # Abmelden beendet die Sitzung
            res = other.post("/api/auth/logout")
            assert res.status_code == 200
            assert other.get("/api/status").status_code == 401

            # Neu anmelden, dann alle Geräte abmelden
            assert other.post("/api/auth/login", json={"secret": "neuespasswort"}).status_code == 200
            assert client.post("/api/auth/login", json={"secret": "neuespasswort"}).status_code == 200
            assert client.get("/api/status").status_code == 200
            res = client.post("/api/auth/logout-all")
            assert res.status_code == 200
            assert client.get("/api/status").status_code == 401
            assert other.get("/api/status").status_code == 401

            # Ausschalten braucht das aktuelle Passwort
            assert other.post("/api/auth/login", json={"secret": "neuespasswort"}).status_code == 200
            res = other.put("/api/auth/setup", json={"mode": "off"})
            assert res.status_code == 403
            res = other.put(
                "/api/auth/setup",
                json={"mode": "off", "current_secret": "neuespasswort"},
            )
            assert res.status_code == 200
            assert res.json() == {
                "enabled": False,
                "authenticated": True,
                "mode": None,
                "corrupt": False,
            }
            assert other.get("/api/status").status_code == 200
            res = other.put("/api/auth/setup", json={"mode": "off"})
            assert res.status_code == 400
            assert res.json()["detail"] == "Der Zugriffsschutz ist nicht aktiv."

    assert not (settings.secrets_dir / "auth.json").exists()
    assert not (settings.secrets_dir / "session.key").exists()


# ------------------------------------------------------------------ Tokenschutz
def test_auth_token_flow_shows_token_once(settings):
    with TestClient(_app(settings), headers=HEADERS) as client:
        res = client.put("/api/auth/setup", json={"mode": "token"})
        assert res.status_code == 200
        body = res.json()
        assert body["enabled"] is True
        assert body["mode"] == "token"
        token = body["token"]
        assert isinstance(token, str) and len(token) >= 40
        assert "token" not in client.get("/api/auth/status").json()
        assert token not in (settings.secrets_dir / "auth.json").read_text(encoding="utf-8")

        with TestClient(client.app, headers=HEADERS) as other:
            res = other.post("/api/auth/login", json={"secret": token})
            assert res.status_code == 200
            assert other.get("/api/status").status_code == 200

            # Neuen Token erzeugen: alter Token wird ungültig
            res = other.put(
                "/api/auth/setup",
                json={"mode": "token", "current_secret": token},
            )
            assert res.status_code == 200
            new_token = res.json()["token"]
            assert new_token != token
            third = TestClient(client.app, headers=HEADERS)
            assert third.post("/api/auth/login", json={"secret": token}).status_code == 401
            assert third.post("/api/auth/login", json={"secret": new_token}).status_code == 200
            third.close()


def test_auth_cookie_is_secure_over_https(settings):
    with TestClient(_app(settings), base_url="https://testserver", headers={
        "Origin": "https://testserver",
        "X-Kobra-Request": "1",
    }) as client:
        client.app.state.auth.iterations = 1000
        res = client.put(
            "/api/auth/setup", json={"mode": "password", "password": "geheim123"}
        )
        assert res.status_code == 200
        cookie = res.headers.get("set-cookie", "").lower()
        assert "secure" in cookie
        assert "httponly" in cookie


# ------------------------------------------------------------------ Login-Bremse
def test_login_throttle_api(settings):
    with TestClient(_app(settings), headers=HEADERS) as client:
        auth = client.app.state.auth
        auth.iterations = 1000
        assert client.put(
            "/api/auth/setup", json={"mode": "password", "password": "geheim123"}
        ).status_code == 200
        assert client.post("/api/auth/logout").status_code == 200

        now = [1000.0]
        auth.throttle = LoginThrottle(
            max_attempts=2, lock_seconds=60, clock=lambda: now[0]
        )
        res = client.post("/api/auth/login", json={"secret": "falsch"})
        assert res.status_code == 401
        res = client.post("/api/auth/login", json={"secret": "falsch"})
        assert res.status_code == 429
        assert "Zu viele Fehlversuche" in res.json()["detail"]
        assert res.headers["retry-after"] == "60"
        assert res.headers["cache-control"] == "no-store"

        # Auch das richtige Passwort wartet bis zum Ende der Sperre
        res = client.post("/api/auth/login", json={"secret": "geheim123"})
        assert res.status_code == 429
        now[0] += 60
        res = client.post("/api/auth/login", json={"secret": "geheim123"})
        assert res.status_code == 200
        assert client.get("/api/status").status_code == 200


# ------------------------------------------------------------------ WebSocket mit Schutz
def test_websocket_requires_session_when_auth_enabled(settings):
    with TestClient(_app(settings), headers=HEADERS) as client:
        client.app.state.auth.iterations = 1000
        assert client.put(
            "/api/auth/setup", json={"mode": "password", "password": "geheim123"}
        ).status_code == 200

        # Angemeldeter Client mit richtiger Herkunft darf verbinden
        with client.websocket_connect(
            "/ws", headers={"Origin": "http://testserver"}
        ) as ws:
            assert ws.receive_json()["type"] == "hello"

        # Fremde Herkunft wird abgelehnt
        with client.websocket_connect(
            "/ws", headers={"Origin": "http://fremde-seite.example"}
        ) as ws:
            with pytest.raises(WebSocketDisconnect) as exc:
                ws.receive_json()
            assert exc.value.code == 4403

        # Ohne Sitzungscookie wird abgelehnt
        fresh_app = client.app
        with TestClient(fresh_app, headers=HEADERS) as other:
            # TestClient übernimmt keine Cookies vom anderen Client.
            with other.websocket_connect(
                "/ws", headers={"Origin": "http://testserver"}
            ) as ws:
                with pytest.raises(WebSocketDisconnect) as exc:
                    ws.receive_json()
                assert exc.value.code == 4401


# ------------------------------------------------------------------ Offene Sockets bei Sitzungswechsel
def test_websocket_is_closed_after_logout_all_and_password_change(settings):
    with TestClient(_app(settings), headers=HEADERS) as client:
        client.app.state.auth.iterations = 1000
        assert client.put(
            "/api/auth/setup", json={"mode": "password", "password": "geheim123"}
        ).status_code == 200

        with client.websocket_connect(
            "/ws", headers={"Origin": "http://testserver"}
        ) as ws:
            assert ws.receive_json()["type"] == "hello"
            assert ws.receive_json()["type"] == "state"
            res = client.post("/api/auth/logout-all")
            assert res.status_code == 200
            with pytest.raises(WebSocketDisconnect) as exc:
                ws.receive_json()
            assert exc.value.code == 4401

        # Neu anmelden, offener Socket wird auch beim Passwortwechsel getrennt
        assert client.post(
            "/api/auth/login", json={"secret": "geheim123"}
        ).status_code == 200
        with client.websocket_connect(
            "/ws", headers={"Origin": "http://testserver"}
        ) as ws:
            assert ws.receive_json()["type"] == "hello"
            assert ws.receive_json()["type"] == "state"
            res = client.put(
                "/api/auth/setup",
                json={
                    "mode": "password",
                    "password": "neuespasswort",
                    "current_secret": "geheim123",
                },
            )
            assert res.status_code == 200
            with pytest.raises(WebSocketDisconnect) as exc:
                ws.receive_json()
            assert exc.value.code == 4401


def test_websocket_is_closed_when_session_expires(settings):
    with TestClient(_app(settings), headers=HEADERS) as client:
        auth = client.app.state.auth
        auth.iterations = 1000
        auth.session_max_age = 2
        assert client.put(
            "/api/auth/setup", json={"mode": "password", "password": "geheim123"}
        ).status_code == 200
        with client.websocket_connect(
            "/ws", headers={"Origin": "http://testserver"}
        ) as ws:
            assert ws.receive_json()["type"] == "hello"
            assert ws.receive_json()["type"] == "state"
            while True:
                try:
                    ws.receive_json()
                except WebSocketDisconnect as exc:
                    assert exc.code == 4401
                    break


# ------------------------------------------------------------------ Beschädigte Datei
def test_corrupt_auth_rejects_login_and_setup(settings):
    settings.secrets_dir.mkdir(parents=True, exist_ok=True)
    (settings.secrets_dir / "auth.json").write_text("{kaputt", encoding="utf-8")
    with TestClient(_app(settings), headers=HEADERS) as client:
        status = client.get("/api/auth/status").json()
        assert status["enabled"] is True
        assert status["corrupt"] is True
        assert status["authenticated"] is False
        assert client.get("/api/status").status_code == 401
        res = client.post("/api/auth/login", json={"secret": "egal"})
        assert res.status_code == 503
        assert "scripts/auth-reset.sh" in res.json()["detail"]
        res = client.put("/api/auth/setup", json={"mode": "password", "password": "geheim123"})
        assert res.status_code == 401  # Middleware: keine gültige Sitzung
