"""Tests für Diagnose, Systemwerte, Kamera-Status und Log-Ansicht (Welle 5, Agent 13)."""

from __future__ import annotations

import logging
import os
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient

from conftest import make_jwt
from kobra.api.diagnostics import router as diagnostics_router
from kobra.config import ensure_data_dirs
from kobra.logbuffer import (
    RingBufferHandler,
    get_entries,
    install_log_buffer,
    sanitize_log_text,
)
from kobra.schemas import Connection, DiagnosticsResponse, PrinterState, TokenShort


class FakeCamera:
    def __init__(self, result=None, error: Exception | None = None) -> None:
        self.result = result or {
            "available": True,
            "streaming": False,
            "push_state": None,
            "session": {"active": False},
        }
        self.error = error

    async def status(self):
        if self.error is not None:
            raise self.error
        return self.result


class FakeController:
    def __init__(self, settings, demo: bool = False) -> None:
        self.settings = settings
        self.demo = demo
        self.connection = Connection(
            cloud="unknown" if demo else "connected",
            mqtt="off" if demo else "connected",
            last_update="2026-12-29T12:00:00+00:00",
        )
        self.state = PrinterState(
            source="demo" if demo else "live",
            online=True if demo else None,
            status="printing" if demo else "unknown",
            connection=self.connection,
        )

    async def diagnostics(self) -> DiagnosticsResponse:
        return DiagnosticsResponse(
            version="0.1.0",
            python="3.12.0",
            platform="TestOS",
            openssl="OpenSSL Test",
            uptime_s=1.5,
            data_dir=str(self.settings.data_dir),
            db_size_bytes=4096,
            demo_mode=self.demo,
            connection=self.connection,
            token=TokenShort(present=False, state="missing", days_left=None),
        )

    async def get_state(self) -> PrinterState:
        return self.state


def _build_app(settings, controller=None, camera=...) -> FastAPI:
    ensure_data_dirs(settings)
    app = FastAPI()
    app.state.settings = settings
    app.state.controller = controller if controller is not None else FakeController(settings)
    app.state.camera = FakeCamera() if camera is ... else camera
    app.include_router(diagnostics_router)
    return app


def test_diagnostics_response_has_old_and_new_fields(settings):
    (settings.uploads_dir).mkdir(parents=True, exist_ok=True)
    (settings.uploads_dir / "a.bin").write_bytes(b"12345")
    (settings.uploads_dir / "b.bin").write_bytes(b"123")
    controller = FakeController(settings)
    camera = FakeCamera(
        {
            "available": True,
            "streaming": False,
            "push_state": "idle",
            "session": {"active": False},
        }
    )
    app = _build_app(settings, controller, camera)
    with TestClient(app) as client:
        res = client.get("/api/diagnostics")
        assert res.status_code == 200
        body = res.json()
        for key in (
            "version",
            "python",
            "platform",
            "openssl",
            "uptime_s",
            "data_dir",
            "db_size_bytes",
            "demo_mode",
            "connection",
            "token",
        ):
            assert key in body
        assert body["version"] == "0.1.0"
        assert body["demo_mode"] is False

        assert set(body["cpu"]) == {"load_1m", "load_5m", "load_15m", "cores"}
        assert body["cpu"]["cores"] == os.cpu_count()
        assert set(body["memory"]) == {"total_bytes", "available_bytes"}
        assert set(body["disk"]) == {"total_bytes", "used_bytes", "free_bytes"}
        assert isinstance(body["disk"]["total_bytes"], int)
        assert body["disk"]["total_bytes"] > 0
        assert body["uploads"] == {"file_count": 2, "size_bytes": 8}

        cam = body["camera"]
        assert cam["state"] == "idle"
        assert cam["available"] is True
        assert cam["streaming"] is False
        assert cam["push_state"] == "idle"
        assert cam["session_active"] is False
        assert cam["transport"] is None
        assert cam["started_at"] is None
        assert cam["error"] is None

        assert body["printer"] == {"source": "live", "status": "unknown", "online": None}
        assert body["last_data_update"] == "2026-12-29T12:00:00+00:00"
        assert isinstance(body["last_errors"], list)


def test_camera_states_active_unavailable_demo_error_and_missing(settings):
    controller = FakeController(settings)
    camera = FakeCamera()
    app = _build_app(settings, controller, camera)
    with TestClient(app) as client:
        # Aktive Sitzung
        camera.result = {
            "available": True,
            "streaming": True,
            "push_state": "streaming",
            "session": {
                "active": True,
                "transport": "agora",
                "started_at": "2026-12-29T12:30:00+00:00",
            },
        }
        cam = client.get("/api/diagnostics").json()["camera"]
        assert cam["state"] == "active"
        assert cam["session_active"] is True
        assert cam["transport"] == "agora"
        assert cam["started_at"] == "2026-12-29T12:30:00+00:00"
        assert cam["streaming"] is True

        # Keine Kamera gemeldet
        camera.result = {
            "available": False,
            "streaming": False,
            "push_state": None,
            "session": {"active": False},
        }
        cam = client.get("/api/diagnostics").json()["camera"]
        assert cam["state"] == "unavailable"
        assert cam["available"] is False

        # Demo-Modus
        controller.demo = True
        camera.result = {
            "available": None,
            "streaming": None,
            "push_state": None,
            "session": {"active": False},
        }
        body = client.get("/api/diagnostics").json()
        assert body["demo_mode"] is True
        assert body["camera"]["state"] == "demo"

        # Fehler beim Statusholen
        controller.demo = False
        camera.error = RuntimeError("kaputt")
        cam = client.get("/api/diagnostics").json()["camera"]
        assert cam["state"] == "error"
        assert "Kamerastatus konnte nicht gelesen werden (RuntimeError)" in cam["error"]

        # Ganz ohne Kamera-Objekt
        client.app.state.camera = None
        cam = client.get("/api/diagnostics").json()["camera"]
        assert cam["state"] == "unavailable"
        assert cam["session_active"] is False


def test_diagnostics_without_controller_returns_503(settings):
    app = FastAPI()
    app.include_router(diagnostics_router)
    with TestClient(app) as client:
        res = client.get("/api/diagnostics")
        assert res.status_code == 503
        assert res.json()["detail"] == (
            "Die Diagnose ist auf diesem Server nicht eingerichtet."
        )


def test_logs_endpoint_filters_orders_and_limits(settings):
    handler = install_log_buffer(level=logging.DEBUG, capacity=400)
    assert handler.level == logging.DEBUG
    root = logging.getLogger()
    old_level = root.level
    root.setLevel(logging.DEBUG)
    log = logging.getLogger("kobra.test_diagnostics")
    marker = uuid.uuid4().hex
    try:
        log.debug("DEBUGMARK_%s", marker)
        log.info("INFOMARK_%s", marker)
        log.warning("WARNMARK_%s", marker)
        log.error("ERRMARK_%s", marker)
    finally:
        root.setLevel(old_level)

    app = _build_app(settings)
    with TestClient(app) as client:
        res = client.get("/api/diagnostics/logs", params={"level": "warning", "limit": 100})
        assert res.status_code == 200
        body = res.json()
        assert body["level"] == "warning"
        assert body["count"] == len(body["entries"])
        assert body["buffer_size"] >= 4
        assert "Nur Meldungen seit Serverstart" in body["note"]
        messages = [entry["message"] for entry in body["entries"]]
        assert any(f"WARNMARK_{marker}" in m for m in messages)
        assert any(f"ERRMARK_{marker}" in m for m in messages)
        assert not any(f"INFOMARK_{marker}" in m for m in messages)
        assert not any(f"DEBUGMARK_{marker}" in m for m in messages)
        # Neueste zuerst
        warn_index = next(i for i, m in enumerate(messages) if f"WARNMARK_{marker}" in m)
        error_index = next(i for i, m in enumerate(messages) if f"ERRMARK_{marker}" in m)
        assert error_index < warn_index
        entry = body["entries"][error_index]
        assert set(entry) == {"time", "level", "logger", "message"}
        assert entry["level"] == "ERROR"
        assert entry["logger"] == "kobra.test_diagnostics"
        assert entry["time"].endswith("+00:00")

        res = client.get("/api/diagnostics/logs", params={"level": "error", "limit": 100})
        messages = [entry["message"] for entry in res.json()["entries"]]
        assert any(f"ERRMARK_{marker}" in m for m in messages)
        assert not any(f"WARNMARK_{marker}" in m for m in messages)

        res = client.get("/api/diagnostics/logs", params={"level": "info", "limit": 100})
        messages = [entry["message"] for entry in res.json()["entries"]]
        assert any(f"INFOMARK_{marker}" in m for m in messages)
        assert any(f"WARNMARK_{marker}" in m for m in messages)
        assert not any(f"DEBUGMARK_{marker}" in m for m in messages)

        res = client.get("/api/diagnostics/logs", params={"level": "all", "limit": 100})
        messages = [entry["message"] for entry in res.json()["entries"]]
        indexes = [
            next(i for i, m in enumerate(messages) if f"{name}MARK_{marker}" in m)
            for name in ("ERR", "WARN", "INFO", "DEBUG")
        ]
        assert indexes == sorted(indexes)

        res = client.get("/api/diagnostics/logs", params={"level": "all", "limit": 2})
        assert res.status_code == 200
        body = res.json()
        assert len(body["entries"]) == 2
        assert body["count"] == 2

        res = client.get("/api/diagnostics/logs", params={"level": "warning", "limit": 100})
        body = res.json()
        assert body["entries"][-1]["message"] != ""
        assert get_entries(limit=1, level="warning")

        for params, detail in (
            ({"level": "kaputt"}, "Ungültige Log-Stufe."),
            ({"level": "warning", "limit": 0}, "Limit muss zwischen 1 und 300 liegen."),
            ({"level": "warning", "limit": 301}, "Limit muss zwischen 1 und 300 liegen."),
        ):
            res = client.get("/api/diagnostics/logs", params=params)
            assert res.status_code == 400
            assert res.json()["detail"] == detail


def test_logs_endpoint_masks_secrets(settings):
    install_log_buffer(level=logging.DEBUG, capacity=400)
    log = logging.getLogger("kobra.test_secrets")
    jwt = make_jwt()
    telegram_token = "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef"
    bearer_value = "super.geheim.wert"
    log.error("JWT im Log: %s", jwt)
    log.error("Telegram: %s", telegram_token)
    log.error("Header: Bearer %s", bearer_value)
    log.error(
        "password=GeheimPasswort123 token=GeheimToken456 Authorization: SecretHeader789"
    )
    app = _build_app(settings)
    with TestClient(app) as client:
        res = client.get("/api/diagnostics/logs", params={"level": "all", "limit": 300})
        assert res.status_code == 200
        body = res.json()
        text = res.text
        assert jwt not in text
        assert telegram_token not in text
        assert bearer_value not in text
        for secret in ("GeheimPasswort123", "GeheimToken456", "SecretHeader789"):
            assert secret not in text
        assert "***" in text
        messages = [entry["message"] for entry in body["entries"]]
        assert any("JWT im Log: ***" in m for m in messages)
        assert any("Telegram: ***" in m for m in messages)
        assert any("Header: Bearer ***" in m for m in messages)
        for entry in body["entries"]:
            assert jwt not in entry["message"]
            assert telegram_token not in entry["message"]


def test_sanitize_log_text_unit():
    assert sanitize_log_text("normale Meldung") == "normale Meldung"
    assert sanitize_log_text("Bearer abc.def-123") == "Bearer ***"
    assert sanitize_log_text("eyJabc.def.ghi") == "***"
    assert sanitize_log_text("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ") == "***"
    assert "geheim" not in sanitize_log_text("password=geheim")
    assert "geheim" not in sanitize_log_text("passwort: geheim")
    assert "geheim" not in sanitize_log_text("secret=geheim")
    assert "geheim" not in sanitize_log_text("token=geheim")
    assert "geheim" not in sanitize_log_text("Authorization: geheim")
    # JSON- und Quoted-Schlüssel sowie zusammengesetzte Namen
    assert sanitize_log_text('dict {"token": "abc123", "password": "geheim"}') == (
        'dict {"token": "***", "password": "***"}'
    )
    assert sanitize_log_text("{'smtp_password': 'geheim'}") == "{'smtp_password': '***'}"
    assert sanitize_log_text("api_key=geheim&x=1") == "api_key=***&x=1"
    assert sanitize_log_text('{"telegram_token": "123:abc"}') == '{"telegram_token": "***"}'
    assert sanitize_log_text("Druck gestartet: Teil.gcode") == "Druck gestartet: Teil.gcode"
    long_text = sanitize_log_text("x" * 5000)
    assert len(long_text) <= 2000


def test_install_log_buffer_is_idempotent():
    install_log_buffer(level=logging.INFO, capacity=400)
    first = install_log_buffer(level=logging.INFO, capacity=123)
    second = install_log_buffer(level=logging.WARNING, capacity=123)
    assert first is second
    assert isinstance(second, RingBufferHandler)
    handlers = [
        h for h in logging.getLogger().handlers if isinstance(h, RingBufferHandler)
    ]
    assert len(handlers) == 1
    assert second.level == logging.WARNING
    assert second.capacity == 400
    install_log_buffer(level=logging.DEBUG, capacity=400)
